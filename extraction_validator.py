"""Validateur post-classification — verification de coherence des extractions.

Applique des regles metier pour valider les selections extraites,
particulierement les marches combines. S'inspire des directives
d'optimisation de la stack d'extraction, section 4.

Reference : Directive d'optimisation stack extraction
"""

from __future__ import annotations

import logging
import re
from typing import List

from agents.schemas import ExtractionVisionItem

logger = logging.getLogger(__name__)


class ExtractionValidator:
    """Valide les selections extraites apres classification.

    Usage :
        validator = ExtractionValidator()
        validated = validator.validate(items)
        for item in validated:
            if item.status == "needs_review":
                logger.warning("Item a revoir : %s", item.selection)
    """

    # Seuils de validation
    MIN_ODDS = 1.01
    MAX_ODDS = 100.0

    # Patterns de validation par type de marche
    MARKET_VALIDATORS = {
        "1X2": ["1", "X", "2"],
        "Double Chance": ["1X", "12", "X2"],
        "BTTS": ["Oui", "Non", "Yes", "No"],
        "Cage Inviolee": ["Oui", "Non", "Yes", "No"],
    }

    def validate(self, items: List[ExtractionVisionItem]) -> List[ExtractionVisionItem]:
        """Valide une liste d'items et met a jour leur statut.

        Ne modifie pas les donnees, uniquement le champ `status` et
        potentiellement `niveau_confiance_extraction`.

        Args:
            items: Liste d'items extraits a valider.

        Returns:
            La meme liste avec les statuts mis a jour.
        """
        for item in items:
            self._validate_item(item)

        # Validation cross-item : verification des groupes combines
        self._validate_combination_groups(items)

        return items

    def _validate_item(self, item: ExtractionVisionItem) -> None:
        """Valide un item individuel."""
        issues: list[str] = []

        # 1. Validation de la cote
        if item.cote_extraite < self.MIN_ODDS or item.cote_extraite > self.MAX_ODDS:
            issues.append(f"cote hors plage: {item.cote_extraite}")
        elif item.cote_extraite == 0:
            issues.append("cote manquante")

        # 2. Validation du type de marche
        if not item.marche or item.marche.strip() == "":
            issues.append("marche vide")
            item.status = "needs_review"
            item.niveau_confiance_extraction = "faible"
            return

        # 3. Validation de la selection
        if not item.selection or item.selection.strip() == "":
            issues.append("selection vide")

        # 4. Validation de la cible selon le type de marche
        target_issue = self._validate_target(item)
        if target_issue:
            issues.append(target_issue)

        # 5. Validation des equipes
        if not item.equipe_domicile_texte_brut or item.equipe_domicile_texte_brut.strip() == "":
            issues.append("equipe domicile manquante")
        if not item.equipe_exterieure_texte_brut or item.equipe_exterieure_texte_brut.strip() == "":
            issues.append("equipe exterieure manquante")

        # Decision
        if issues:
            logger.debug("Validation issues pour %s/%s: %s", item.marche, item.selection, issues)
            if item.status is None or item.status == "ok":
                item.status = "needs_review"
            if item.niveau_confiance_extraction == "eleve":
                item.niveau_confiance_extraction = "moyen"

    def _validate_target(self, item: ExtractionVisionItem) -> str | None:
        """Valide la coherence marche/target/selection.

        Returns:
            Une description du probleme, ou None si OK.
        """
        marche = item.marche.lower()
        target = (item.cible or "").lower()
        selection = item.selection.lower()

        # 1X2 : target doit etre 1, X, 2 ou un nom d'equipe
        if marche in ("1x2", "resultat"):
            valid_targets = {"1", "x", "2", "home", "draw", "away"}
            if target and target not in valid_targets:
                # Verifier si c'est un nom d'equipe
                if target not in (item.equipe_domicile_texte_brut.lower(),
                                  item.equipe_exterieure_texte_brut.lower()):
                    return f"target 1X2 incoherente: '{item.cible}'"

        # Over/Under : target doit contenir un seuil numerique
        if any(kw in marche for kw in ("over/under", "total_buts", "plus/moins", "total buts")):
            if target:
                # Chercher un nombre dans la target
                numbers = re.findall(r'\d+\.?\d*', target)
                if not numbers:
                    return f"target Over/Under sans seuil: '{item.cible}'"
            else:
                # Verifier si la selection contient le seuil
                sel_numbers = re.findall(r'\d+\.?\d*', selection)
                if not sel_numbers:
                    return f"selection Over/Under sans seuil: '{item.selection}'"

        # BTTS : target doit etre Oui/Non/Yes/No
        if any(kw in marche for kw in ("btts", "les deux")):
            valid = {"oui", "non", "yes", "no"}
            if target and target not in valid:
                return f"target BTTS invalide: '{item.cible}'"
            if selection and selection not in valid:
                return f"selection BTTS invalide: '{item.selection}'"

        # Double Chance : target = 1X, 12, X2
        if "double chance" in marche:
            valid = {"1x", "12", "x2"}
            if target and target not in valid:
                return f"target Double Chance invalide: '{item.cible}'"

        return None

    def _validate_combination_groups(self, items: List[ExtractionVisionItem]) -> None:
        """Valide la coherence des groupes combines.

        Pour les marches combines, verifie que :
        - Les items d'un meme groupe ont la meme cote
        - Le nombre d'items par groupe correspond au nombre de marches combines
        """
        groups: dict[str, list[ExtractionVisionItem]] = {}

        for item in items:
            if item.combination_group:
                groups.setdefault(item.combination_group, []).append(item)

        for group_id, group_items in groups.items():
            if len(group_items) < 2:
                # Un groupe combine avec 1 seul item = suspect
                for item in group_items:
                    item.status = "needs_review"
                    logger.warning(
                        "Groupe combine %s avec 1 seul item: %s/%s",
                        group_id, item.marche, item.selection,
                    )
                continue

            # Verifier que les cotes sont identiques dans le groupe
            # (sauf pour les types combines unifies ou les cotes sont naturellement differentes)
            combined_unified_types = {"1X2_OverUnder", "1X2_BTTS", "DC_BTTS", "DC_OverUnder"}
            marche_types = {item.marche for item in group_items}
            if not any(mt in combined_unified_types for mt in marche_types):
                odds_set = {round(item.cote_extraite, 2) for item in group_items}
                if len(odds_set) > 1:
                    logger.warning(
                        "Groupe combine %s : cotes divergentes %s",
                        group_id, odds_set,
                    )
                    for item in group_items:
                        item.status = "needs_review"

            # Verifier qu'il y a bien differents types de marches
            # (uniquement si le marche n'est pas deja un type combine comme "1X2_OverUnder")
            marche_types = {item.marche for item in group_items}
            combined_unified_types = {"1X2_OverUnder", "1X2_BTTS", "DC_BTTS", "DC_OverUnder"}
            if len(marche_types) < 2 and not any(mt in combined_unified_types for mt in marche_types):
                logger.warning(
                    "Groupe combine %s : un seul type de marche %s (attendu >=2)",
                    group_id, marche_types,
                )
                for item in group_items:
                    item.status = "needs_review"


def validate_extractions(items: List[ExtractionVisionItem]) -> List[ExtractionVisionItem]:
    """Fonction utilitaire pour valider une liste d'extractions."""
    validator = ExtractionValidator()
    return validator.validate(items)
