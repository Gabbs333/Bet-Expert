"""Marchés combinés dérivables — calcul sans nouvel appel LLM.

Certains marchés combinés observés (1X2 + BTTS, double chance + BTTS, etc.)
peuvent être approximés à partir des estimations déjà produites pour leurs
composantes individuelles, sans solliciter le LLM une deuxième fois.

Référence : SPEC_TECHNIQUE_v5.md, section 6.1.3
"""

from __future__ import annotations

import logging
from typing import Dict, Optional

logger = logging.getLogger(__name__)


def derive_1x2_and_btts(
    proba_1x2: Dict[str, float],  # {"victoire_domicile": 0.5, "nul": 0.3, "victoire_exterieur": 0.2}
    proba_btts_oui: float,         # P(BTTS = oui)
) -> Dict[str, float]:
    """Dérive 1X2+BTTS combiné en supposant une indépendance conditionnelle.

    Marché : Victoire domicile + BTTS oui, Nul + BTTS oui, etc. (9 issues)

    Hypothèse : P(1X2 = x ET BTTS = oui) ≈ P(1X2 = x) × P(BTTS = oui)
    Cette hypothèse est raisonnable pour une approximation rapide mais
    sous-estime la corrélation réelle (un match avec beaucoup de buts
    a moins de chances de se terminer par un nul 0-0).

    Returns:
        Dict avec clés "victoire_domicile_et_btts_oui", "victoire_domicile_et_btts_non", etc.
    """
    proba_btts_non = 1.0 - proba_btts_oui
    result = {}
    for outcome, proba in proba_1x2.items():
        result[f"{outcome}_et_btts_oui"] = round(proba * proba_btts_oui, 4)
        result[f"{outcome}_et_btts_non"] = round(proba * proba_btts_non, 4)
    return result


def derive_double_chance_and_btts(
    proba_dc: Dict[str, float],  # {"1x": 0.8, "12": 0.7, "x2": 0.5}
    proba_btts_oui: float,
) -> Dict[str, float]:
    """Dérive Double Chance + BTTS combiné."""
    proba_btts_non = 1.0 - proba_btts_oui
    result = {}
    for outcome, proba in proba_dc.items():
        result[f"{outcome}_et_btts_oui"] = round(proba * proba_btts_oui, 4)
        result[f"{outcome}_et_btts_non"] = round(proba * proba_btts_non, 4)
    return result


def derive_double_chance_from_1x2(
    proba_1x2: Dict[str, float],
) -> Dict[str, float]:
    """Dérive les probabilités Double Chance à partir du 1X2.

    Formules (issues mutuellement exclusives) :
        P(1X) = P(1) + P(X)
        P(12) = P(1) + P(2)
        P(X2) = P(X) + P(2)

    Note : ces 3 probabilités NE somment PAS à 1 (chevauchement structurel).
    """
    p1 = proba_1x2.get("victoire_domicile", 0)
    px = proba_1x2.get("nul", 0)
    p2 = proba_1x2.get("victoire_exterieur", 0)
    return {
        "1x": round(p1 + px, 4),
        "12": round(p1 + p2, 4),
        "x2": round(px + p2, 4),
    }


def derive_handicap_from_1x2(
    proba_1x2: Dict[str, float],
    handicap_ligne: float,  # ex: -1.0, -0.5, +1.0
) -> Dict[str, float]:
    """Estimation simplifiée du handicap à partir du 1X2.

    Note : cette dérivation est une approximation. L'agent multi-marchés
    produit normalement ces estimations directement (voir section 6.4).
    Cette fonction est un fallback si l'analyse dense n'a pas couvert
    une ligne de handicap spécifique.

    Args:
        proba_1x2: Probabilités 1X2 estimées.
        handicap_ligne: Ligne de handicap (ex: -0.5 = l'équipe domicile donne 0.5 but).

    Returns:
        Estimation grossière {"couvre_handicap": ..., "ne_couvre_pas": ...}
    """
    # Méthode ultra-simplifiée : on ajuste la probabilité de victoire
    # en fonction de la ligne de handicap. Pas fiable, mais mieux que rien.
    p1 = proba_1x2.get("victoire_domicile", 0)
    px = proba_1x2.get("nul", 0)
    p2 = proba_1x2.get("victoire_exterieur", 0)

    # Pour un handicap -0.5 domicile : l'équipe doit gagner (couvre = P1)
    # Pour un handicap +0.5 extérieur : l'équipe ne doit pas perdre (couvre = PX + P2)
    if handicap_ligne == -0.5:
        couvre = p1
    elif handicap_ligne == 0.5:
        couvre = px + p2
    elif handicap_ligne == -1.0:
        couvre = p1 * 0.7  # Approximation : gagner par ≥2 buts
    elif handicap_ligne == 1.0:
        couvre = (px + p2) * 0.7
    else:
        # Pour les autres lignes, on fait une interpolation linéaire simple
        # basée sur la différence de force implicite
        force_diff = p1 - p2
        couvre = 0.5 + force_diff * 0.3 + handicap_ligne * 0.1
        couvre = max(0.05, min(0.95, couvre))

    return {
        "couvre_handicap": round(couvre, 4),
        "ne_couvre_pas": round(1.0 - couvre, 4),
    }


def is_derivable(marche: str) -> bool:
    """Vérifie si un marché combiné est dérivable sans appel LLM."""
    derivables = {
        "1x2_et_btts",
        "double_chance_et_btts",
        "1x2_et_total_buts",
        "mi_temps_fin_match",
        "double_chance",  # Dérivable du 1X2
    }
    return marche in derivables
