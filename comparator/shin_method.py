"""Méthode de Shin pour le retrait de la marge bookmaker.

Corrige le "favorite-longshot bias" : les bookmakers chargent plus de marge
sur les outsiders que sur les favoris. La méthode de Shin modélise une proportion
d'"insiders" (z) pour redistribuer la marge de façon non uniforme.

Référence : SPEC_TECHNIQUE_v5.md, section 7.2
"""

from __future__ import annotations

import logging
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)


# =============================================================================
# Algorithme principal
# =============================================================================


def shin_probabilities(
    cotes: List[float],
    z_max: float = 0.2,
    tolerance: float = 1e-6,
    max_iterations: int = 100,
) -> Tuple[List[float], float, bool]:
    """Calcule les probabilités implicites corrigées par la méthode de Shin.

    Formule (pour N issues avec cotes c_i) :
        On cherche z ∈ [0, z_max] tel que Σ f_i(z) = 1, où :
        f_i(z) = ( sqrt(z² + 4(1-z) × p_i² / Σ p_j) − z ) / ( 2(1-z) )
        avec p_i = 1 / cote_i

    Args:
        cotes: Liste des cotes décimales (toutes les issues du marché).
        z_max: Borne supérieure pour z (défaut 0.2).
        tolerance: Précision de convergence.
        max_iterations: Nombre max d'itérations de bissection.

    Returns:
        Tuple (probabilités_corrigées, z_trouvé, a_convergé).
        - probabilités_corrigées: liste de N probabilités (somme = 1.0)
        - z_trouvé: paramètre z solution
        - a_convergé: True si la bissection a convergé

    Raises:
        ValueError: Si cotes est vide ou contient une cote < 1.
    """
    if not cotes:
        raise ValueError("Liste de cotes vide.")
    if any(c < 1.0 for c in cotes):
        raise ValueError(f"Toutes les cotes doivent être ≥ 1, reçu {cotes}")

    n = len(cotes)

    # Cas trivial : une seule issue → proba = 1.0
    if n == 1:
        return [1.0], 0.0, True

    # Probabilités implicites brutes : p_i = 1 / cote_i
    p = [1.0 / c for c in cotes]
    somme_p = sum(p)

    # Fonction objectif : f(z) = Σ f_i(z) - 1
    # On cherche z tel que objectif(z) == 0
    def objectif(z: float) -> float:
        if z >= 1.0:
            z = 0.999  # Éviter division par zéro (1-z)
        if z < 0.0:
            z = 0.0

        total = 0.0
        for pi in p:
            pi_norm = pi / somme_p  # p_i normalisé
            discriminant = z * z + 4.0 * (1.0 - z) * pi_norm * pi_norm
            if discriminant < 0:
                discriminant = 0.0
            f_i = (discriminant ** 0.5 - z) / (2.0 * (1.0 - z))
            total += f_i
        return total - 1.0

    # Recherche par bissection sur [0, z_max]
    z_low, z_high = 0.0, z_max
    f_low = objectif(z_low)

    # Vérifier si z=0 est déjà solution (marché parfaitement efficient)
    if abs(f_low) < tolerance:
        # z=0, probabilités = proportionnelles simples
        return [pi / somme_p for pi in p], 0.0, True

    f_high = objectif(z_high)

    # Si f(0) et f(z_max) ont le même signe, pas de racine dans l'intervalle
    if f_low * f_high > 0:
        logger.warning(
            "Shin : pas de convergence — f(0)=%.6f, f(%.2f)=%.6f. "
            "Retour à la normalisation proportionnelle.",
            f_low, z_max, f_high,
        )
        return [pi / somme_p for pi in p], 0.0, False

    # Bissection
    for iteration in range(max_iterations):
        z_mid = (z_low + z_high) / 2.0
        f_mid = objectif(z_mid)

        if abs(f_mid) < tolerance:
            # Convergé
            probs = _compute_probs(p, somme_p, z_mid)
            logger.debug("Shin convergé en %d itérations — z=%.6f", iteration + 1, z_mid)
            return probs, z_mid, True

        if f_low * f_mid < 0:
            z_high = z_mid
        else:
            z_low = z_mid
            f_low = f_mid

    # Non convergé après max_iterations — retour proportionnel
    logger.warning(
        "Shin : non convergé après %d itérations. Retour proportionnel.", max_iterations
    )
    return [pi / somme_p for pi in p], (z_low + z_high) / 2.0, False


def _compute_probs(p: List[float], somme_p: float, z: float) -> List[float]:
    """Calcule les probabilités Shin pour un z donné."""
    probs = []
    for pi in p:
        pi_norm = pi / somme_p
        disc = z * z + 4.0 * (1.0 - z) * pi_norm * pi_norm
        f_i = (disc ** 0.5 - z) / (2.0 * (1.0 - z))
        probs.append(f_i)
    return probs


# =============================================================================
# Interface pratique
# =============================================================================


def extract_margin(
    cotes: List[float],
    z_max: float = 0.2,
    fallback_margin: Optional[float] = None,
) -> Tuple[List[float], bool]:
    """Interface unifiée pour extraire la marge d'un marché.

    Essaie la méthode de Shin ; si elle échoue, repli sur la marge par défaut.

    Args:
        cotes: Cotes de toutes les issues du marché.
        z_max: Borne supérieure pour z.
        fallback_margin: Marge par défaut si Shin échoue (ex: 0.05 pour 1X2).

    Returns:
        Tuple (probabilités_corrigées, marge_estimee).
        - marge_estimee = True si repli sur marge par défaut (Shin a échoué)

    Raises:
        ValueError: Si cotes est vide.
    """
    if not cotes:
        raise ValueError("Liste de cotes vide.")

    probs, z, converged = shin_probabilities(cotes, z_max)

    if converged:
        return probs, False

    # Repli : marge par défaut
    if fallback_margin is not None:
        somme_brute = sum(1.0 / c for c in cotes)
        if somme_brute > 0:
            probs = [(1.0 / c) / somme_brute for c in cotes]
            return probs, True

    # Dernier recours : proportionnel simple
    somme_brute = sum(1.0 / c for c in cotes)
    probs = [(1.0 / c) / somme_brute for c in cotes]
    return probs, True


def implied_probability_shin(
    cote_selection: float,
    toutes_les_cotes: List[float],
    z_max: float = 0.2,
    fallback_margin: Optional[float] = None,
) -> Tuple[float, bool]:
    """Calcule la probabilité implicite corrigée Shin pour une sélection.

    Args:
        cote_selection: La cote de la sélection qui nous intéresse.
        toutes_les_cotes: Toutes les cotes du marché.
        z_max: Borne z pour Shin.
        fallback_margin: Marge par défaut si Shin échoue.

    Returns:
        Tuple (probabilite_implicite, marge_estimee).
    """
    if cote_selection not in toutes_les_cotes:
        toutes_les_cotes = list(toutes_les_cotes) + [cote_selection]

    probs, estimee = extract_margin(toutes_les_cotes, z_max, fallback_margin)
    idx = toutes_les_cotes.index(cote_selection)
    return probs[idx], estimee
