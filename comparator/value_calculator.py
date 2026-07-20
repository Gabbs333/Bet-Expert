"""Calcul de value et filtrage des opportunités.

Référence : SPEC_TECHNIQUE_v2.md, sections 7.3, 7.4, 7.5
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import List, Optional

from comparator.implied_probability import extraire_probabilite_implicite

logger = logging.getLogger(__name__)


@dataclass
class Opportunity:
    """Une opportunité de value betting après filtrage."""

    match_id: str
    marche: str
    selection: str
    cote: float
    probabilite_estimee: float  # Probabilité estimée par l'agent d'analyse
    probabilite_implicite: float  # Probabilité implicite dérivée de la cote
    value: float  # (proba_estimee × cote) - 1
    niveau_confiance_analyse: str  # faible | moyen | eleve
    niveau_confiance_extraction: str  # faible | moyen | eleve
    niveau_risque_integrite: str  # faible | moyen | eleve
    score_composite: float = 0.0  # Score pour le coupon builder


class ValueCalculator:
    """Calcule la value et filtre les opportunités selon les seuils configurés."""

    def __init__(self, config) -> None:
        """Initialise le calculateur avec la configuration.

        Args:
            config: Instance de Config.
        """
        self._value_min = config.get("seuils_comparateur", "value_minimum", default=0.05)
        self._confiances_acceptees: List[str] = config.get(
            "seuils_comparateur", "confiances_acceptees", default=["moyen", "eleve"]
        )
        self._confiance_extraction_min = config.get(
            "seuils_comparateur", "confiance_extraction_minimum", default="moyen"
        )
        self._marge_defaut = config.get(
            "seuils_comparateur", "marge_bookmaker_par_defaut", default=0.05
        )

    # ------------------------------------------------------------------
    # Calcul de la value
    # ------------------------------------------------------------------

    def calculate_value(self, probabilite_estimee: float, cote: float) -> float:
        """Calcule la value d'une opportunité.

        Formule : value = (probabilité_estimée × cote) - 1

        Args:
            probabilite_estimee: Probabilité estimée par l'agent (entre 0 et 1).
            cote: Cote décimale extraite.

        Returns:
            Value. Positive = opportunité (edge), négative = pas d'avantage.
        """
        if not 0 <= probabilite_estimee <= 1:
            raise ValueError(
                f"probabilite_estimee doit être entre 0 et 1, reçu {probabilite_estimee}"
            )
        if cote < 1:
            raise ValueError(f"cote doit être >= 1, reçu {cote}")
        return (probabilite_estimee * cote) - 1.0

    # ------------------------------------------------------------------
    # Filtrage
    # ------------------------------------------------------------------

    def passes_filters(
        self,
        value: float,
        niveau_confiance_analyse: str,
        niveau_confiance_extraction: str,
        niveau_risque_integrite: str,
    ) -> tuple[bool, str]:
        """Vérifie si une opportunité passe tous les filtres.

        Règles (section 7.4 et 7.5) :
        1. value > seuil minimum
        2. confiance analyse ∈ {moyen, élevé}
        3. confiance extraction ≥ minimum (pas "faible")
        4. risque intégrité ≠ "élevé" (exclu)
        5. Si risque = "moyen", confiance analyse dégradée d'un cran

        Args:
            value: La value calculée.
            niveau_confiance_analyse: Confiance de l'agent d'analyse.
            niveau_confiance_extraction: Confiance de l'extraction vision.
            niveau_risque_integrite: Niveau de risque d'intégrité.

        Returns:
            Tuple (passe, raison) — True si l'opportunité est retenue.
        """
        # Règle 4 : risque élevé → exclusion totale
        if niveau_risque_integrite == "eleve":
            return False, "Risque d'intégrité élevé — match exclu"

        # Règle 1 : value minimum
        if value <= self._value_min:
            return False, f"Value insuffisante ({value:.3f} ≤ {self._value_min})"

        # Règle 3 : confiance extraction minimum
        confiance_order = {"faible": 0, "moyen": 1, "eleve": 2}
        if confiance_order.get(niveau_confiance_extraction, 0) < confiance_order.get(
            self._confiance_extraction_min, 1
        ):
            return False, f"Confiance extraction trop basse ({niveau_confiance_extraction})"

        # Règle 5 : risque moyen → dégrader confiance analyse
        confiance_effective = niveau_confiance_analyse
        if niveau_risque_integrite == "moyen":
            # Dégrader d'un cran
            degradation = {"eleve": "moyen", "moyen": "faible", "faible": "faible"}
            confiance_effective = degradation.get(niveau_confiance_analyse, "faible")
            logger.info(
                "Risque moyen → confiance dégradée de %s à %s",
                niveau_confiance_analyse,
                confiance_effective,
            )

        # Règle 2 : confiance analyse acceptée
        if confiance_effective not in self._confiances_acceptees:
            return False, f"Confiance analyse refusée ({confiance_effective})"

        return True, "OK"

    # ------------------------------------------------------------------
    # Traitement complet d'une opportunité
    # ------------------------------------------------------------------

    def evaluate(
        self,
        match_id: str,
        marche: str,
        selection: str,
        cote: float,
        probabilite_estimee: float,
        toutes_les_cotes: List[float],
        niveau_confiance_analyse: str,
        niveau_confiance_extraction: str,
        niveau_risque_integrite: str,
    ) -> Optional[Opportunity]:
        """Évalue complètement une opportunité : calcul + filtrage.

        Args:
            match_id: Identifiant du match.
            marche: Type de marché.
            selection: La sélection évaluée.
            cote: Cote de la sélection.
            probabilite_estimee: Probabilité estimée par l'agent.
            toutes_les_cotes: Toutes les cotes du marché (pour normalisation).
            niveau_confiance_analyse: Confiance de l'analyse.
            niveau_confiance_extraction: Confiance de l'extraction.
            niveau_risque_integrite: Niveau de risque d'intégrité.

        Returns:
            Opportunity si elle passe les filtres, None sinon.
        """
        # Calcul de la value
        value = self.calculate_value(probabilite_estimee, cote)

        # Probabilité implicite (pour info / scoring)
        try:
            proba_implicite = extraire_probabilite_implicite(
                cote, toutes_les_cotes, self._marge_defaut
            )
        except ValueError:
            proba_implicite = 1.0 / cote  # fallback simple

        # Filtrage
        passe, raison = self.passes_filters(
            value, niveau_confiance_analyse, niveau_confiance_extraction, niveau_risque_integrite
        )

        if not passe:
            logger.info("Opportunité rejetée [%s/%s] : %s", match_id, marche, raison)
            return None

        logger.info(
            "Opportunité retenue [%s/%s] : value=%.3f, proba=%.2f, cote=%.2f",
            match_id,
            marche,
            value,
            probabilite_estimee,
            cote,
        )

        return Opportunity(
            match_id=match_id,
            marche=marche,
            selection=selection,
            cote=cote,
            probabilite_estimee=probabilite_estimee,
            probabilite_implicite=proba_implicite,
            value=value,
            niveau_confiance_analyse=niveau_confiance_analyse,
            niveau_confiance_extraction=niveau_confiance_extraction,
            niveau_risque_integrite=niveau_risque_integrite,
        )
