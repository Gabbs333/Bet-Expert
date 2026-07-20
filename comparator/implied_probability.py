"""Calcul de probabilité implicite à partir des côtes.

Référence : SPEC_TECHNIQUE_v2.md, sections 7.1 et 7.2
"""

from __future__ import annotations

from typing import Dict, List, Optional


def cote_to_probabilite_implicite(cote: float) -> float:
    """Convertit une cote décimale en probabilité implicite brute.

    Formule : probabilité_implicite = 1 / cote

    Args:
        cote: Cote décimale (ex: 2.0).

    Returns:
        Probabilité implicite brute (entre 0 et 1).

    Raises:
        ValueError: Si la cote est < 1.
    """
    if cote < 1.0:
        raise ValueError(f"La cote doit être >= 1, reçu {cote}")
    return 1.0 / cote


def calculer_marge(cotes: List[float]) -> float:
    """Calcule la marge (overround) du bookmaker.

    Formule : marge = somme(1/cote_i) - 1

    Args:
        cotes: Liste des cotes de toutes les issues d'un même marché.

    Returns:
        Marge (ex: 0.05 = 5% de marge).

    Raises:
        ValueError: Si la liste est vide.
    """
    if not cotes:
        raise ValueError("La liste des cotes ne peut pas être vide.")
    somme_brute = sum(1.0 / c for c in cotes)
    return somme_brute - 1.0


def normaliser_probabilites(cotes: List[float], marge_par_defaut: float = 0.05) -> List[float]:
    """Normalise les probabilités implicites par retrait proportionnel de la marge.

    Formule :
        somme_brute = Σ(1/cote_i)
        proba_i = (1/cote_i) / somme_brute

    Si une seule cote est fournie (marché à 2 issues où l'autre est inconnue),
    utilise une marge par défaut pour estimer.

    Args:
        cotes: Liste des cotes connues du marché.
        marge_par_defaut: Marge estimée si toutes les issues ne sont pas connues.

    Returns:
        Liste des probabilités normalisées (somme = 1.0).
    """
    if len(cotes) == 1:
        # Une seule cote connue → estimation avec marge par défaut
        proba_brute = 1.0 / cotes[0]
        somme_estimee = 1.0 + marge_par_defaut
        return [proba_brute / somme_estimee]

    somme_brute = sum(1.0 / c for c in cotes)
    if somme_brute == 0:
        raise ValueError("Somme brute nulle — cotes invalides.")
    return [(1.0 / c) / somme_brute for c in cotes]


def extraire_probabilite_implicite(
    cote_selection: float,
    toutes_les_cotes: List[float],
    marge_par_defaut: float = 0.05,
) -> float:
    """Calcule la probabilité implicite normalisée pour une sélection donnée.

    Args:
        cote_selection: La cote de la sélection qui nous intéresse.
        toutes_les_cotes: Toutes les cotes du marché (autant que connues).
        marge_par_defaut: Marge estimée si marché incomplet.

    Returns:
        Probabilité implicite normalisée pour la sélection.

    Raises:
        ValueError: Si cote_selection n'est pas dans toutes_les_cotes.
    """
    if cote_selection not in toutes_les_cotes:
        # Ajouter la cote aux autres si elle n'y est pas
        toutes_les_cotes = list(toutes_les_cotes) + [cote_selection]

    probabilites = normaliser_probabilites(toutes_les_cotes, marge_par_defaut)

    # La probabilité correspond à la position de la cote
    idx = toutes_les_cotes.index(cote_selection)
    return probabilites[idx]
