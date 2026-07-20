"""Calcul du score de risque d'intégrité par match.

Référence : SPEC_TECHNIQUE_v2.md, section 8
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class IntegrityResult:
    """Résultat de l'évaluation du risque d'intégrité."""

    match_id: str
    score: float  # 0.0 à 1.0
    niveau_risque: str  # faible | moyen | eleve
    facteurs: Dict[str, Dict[str, float]] = field(default_factory=dict)
    # Ex: {"enjeu_nul": {"signal": 1.0, "poids": 0.35, "contribution": 0.35}}


class IntegrityScorer:
    """Calcule un score de risque structurel d'intégrité par match.

    Ce score est un facteur de prudence statistique, PAS une accusation.
    L'interface utilisateur n'affiche que le niveau catégoriel.
    """

    def __init__(self, config) -> None:
        """Initialise le scorer avec la configuration.

        Args:
            config: Instance de Config.
        """
        self._poids = {
            "enjeu_nul": config.get("risque_integrite", "poids", "enjeu_nul", default=0.35),
            "niveau_competition": config.get(
                "risque_integrite", "poids", "niveau_competition", default=0.20
            ),
            "calendrier_charge": config.get(
                "risque_integrite", "poids", "calendrier_charge", default=0.20
            ),
            "mouvement_cote_anormal": config.get(
                "risque_integrite", "poids", "mouvement_cote_anormal", default=0.25
            ),
        }
        self._seuil_faible = config.get("risque_integrite", "seuils", "faible_max", default=0.3)
        self._seuil_moyen = config.get("risque_integrite", "seuils", "moyen_max", default=0.6)
        self._competitions_surveillees: List[str] = config.get(
            "risque_integrite", "competitions_a_surveiller", default=[]
        )
        self._seuil_mouvement_pct = config.get(
            "risque_integrite", "mouvement_cote_pourcentage_seuil", default=15
        )

    # ------------------------------------------------------------------
    # Évaluation des signaux individuels
    # ------------------------------------------------------------------

    def _signal_enjeu_nul(
        self, enjeu_domicile: Optional[str], enjeu_exterieur: Optional[str]
    ) -> float:
        """Détecte un match sans enjeu sportif pour les deux équipes.

        Returns:
            1.0 si aucune équipe n'a d'enjeu, 0.0 sinon.
        """
        if enjeu_domicile and enjeu_exterieur:
            # Si les deux ont un enjeu explicitement "nul" ou "sans objectif"
            enjeux_nuls = {
                "nul",
                "sans enjeu",
                "sans objectif",
                "rien à jouer",
                "maintenu",
                "condamné",
            }
            domicile_nul = any(mot in (enjeu_domicile or "").lower() for mot in enjeux_nuls)
            exterieur_nul = any(mot in (enjeu_exterieur or "").lower() for mot in enjeux_nuls)
            if domicile_nul and exterieur_nul:
                return 1.0
        return 0.0

    def _signal_niveau_competition(self, competition: str) -> float:
        """Vérifie si la compétition est sur la liste de surveillance.

        Returns:
            1.0 si la compétition est surveillée, 0.0 sinon.
        """
        if not self._competitions_surveillees:
            return 0.0
        for comp in self._competitions_surveillees:
            if comp.lower() in competition.lower():
                return 1.0
        return 0.0

    def _signal_calendrier_charge(self, match_important_proche: bool) -> float:
        """Détecte un match plus important dans les 4 jours.

        Returns:
            1.0 si un match important est proche (rotation probable), 0.0 sinon.
        """
        return 1.0 if match_important_proche else 0.0

    def _signal_mouvement_cote(self, cotes_historiques: Optional[List[float]] = None) -> float:
        """Détecte un mouvement de cote anormal si plusieurs captures sont disponibles.

        Args:
            cotes_historiques: Liste des cotes successives (de la plus ancienne à la plus récente).

        Returns:
            1.0 si mouvement anormal détecté, 0.0 si une seule capture ou pas d'anomalie.
        """
        if not cotes_historiques or len(cotes_historiques) < 2:
            return 0.0  # Signal indisponible sans historique

        premiere = cotes_historiques[0]
        derniere = cotes_historiques[-1]
        if premiere == 0:
            return 0.0

        variation_pct = abs((derniere - premiere) / premiere) * 100
        return 1.0 if variation_pct >= self._seuil_mouvement_pct else 0.0

    # ------------------------------------------------------------------
    # Calcul principal
    # ------------------------------------------------------------------

    def evaluate(
        self,
        match_id: str,
        competition: str = "",
        enjeu_domicile: Optional[str] = None,
        enjeu_exterieur: Optional[str] = None,
        match_important_proche: bool = False,
        cotes_historiques: Optional[List[float]] = None,
    ) -> IntegrityResult:
        """Évalue le risque d'intégrité pour un match.

        Args:
            match_id: Identifiant du match.
            competition: Nom de la compétition.
            enjeu_domicile: Description de l'enjeu pour l'équipe à domicile.
            enjeu_exterieur: Description de l'enjeu pour l'équipe à l'extérieur.
            match_important_proche: True si un match plus important a lieu dans <4 jours.
            cotes_historiques: Cotes successives si disponibles.

        Returns:
            IntegrityResult avec score, niveau, et détail des facteurs.
        """
        # Calcul des signaux
        signaux = {
            "enjeu_nul": self._signal_enjeu_nul(enjeu_domicile, enjeu_exterieur),
            "niveau_competition": self._signal_niveau_competition(competition),
            "calendrier_charge": self._signal_calendrier_charge(match_important_proche),
            "mouvement_cote_anormal": self._signal_mouvement_cote(cotes_historiques),
        }

        # Score pondéré
        score = 0.0
        facteurs: Dict[str, Dict[str, float]] = {}
        for facteur, signal in signaux.items():
            poids = self._poids.get(facteur, 0.0)
            contribution = signal * poids
            score += contribution
            facteurs[facteur] = {
                "signal": signal,
                "poids": poids,
                "contribution": contribution,
            }

        # Normalisation
        score = min(score, 1.0)
        score = round(score, 3)

        # Niveau catégoriel
        if score < self._seuil_faible:
            niveau = "faible"
        elif score < self._seuil_moyen:
            niveau = "moyen"
        else:
            niveau = "eleve"

        logger.info(
            "Risque intégrité [%s] : score=%.3f, niveau=%s, signaux=%s",
            match_id,
            score,
            niveau,
            {k: v["signal"] for k, v in facteurs.items()},
        )

        return IntegrityResult(
            match_id=match_id,
            score=score,
            niveau_risque=niveau,
            facteurs=facteurs,
        )
