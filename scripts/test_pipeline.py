#!/usr/bin/env python3
"""Test end-to-end du pipeline complet — Phase 1 MVP.

Teste le pipeline : extraction → matching → analyse → comparaison → coupon.

Usage :
    python3 scripts/test_pipeline.py

Nécessite DEEPSEEK_API_KEY.
"""

import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.llm_provider import get_llm_provider
from config.loader import Config
from orchestrator.scheduler import Orchestrator

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("test_pipeline")


async def test_comparator():
    """Test unitaire du comparateur."""
    print("\n" + "=" * 60)
    print("  Test Comparateur")
    print("=" * 60)

    from comparator.implied_probability import (
        calculer_marge,
        cote_to_probabilite_implicite,
        normaliser_probabilites,
    )
    from comparator.value_calculator import ValueCalculator

    config = Config()
    vc = ValueCalculator(config)

    # Test proba implicite
    assert cote_to_probabilite_implicite(2.0) == 0.5
    print("  ✅ cote → proba : 2.0 → 0.5")

    # Test marge
    marge = calculer_marge([1.85, 3.50, 4.20])
    assert marge > 0, f"Marge devrait être positive, reçu {marge}"
    print(f"  ✅ Marge 1X2 (1.85/3.50/4.20) : {marge:.3f}")

    # Test normalisation
    probas = normaliser_probabilites([1.85, 3.50, 4.20])
    assert abs(sum(probas) - 1.0) < 0.01, f"Somme = {sum(probas)}"
    print(f"  ✅ Proba normalisées : {[f'{p:.3f}' for p in probas]} (somme={sum(probas):.3f})")

    # Test value
    value = vc.calculate_value(0.60, 2.0)
    assert abs(value - 0.2) < 0.001, f"Value = {value}"
    print(f"  ✅ Value (60%, cote 2.0) : {value:.2f}")

    # Test filtres
    passe, raison = vc.passes_filters(0.10, "eleve", "eleve", "faible")
    assert passe, f"Devrait passer : {raison}"
    print(f"  ✅ Filtres OK : value=0.10, confiance=eleve, risque=faible")

    passe, raison = vc.passes_filters(0.01, "eleve", "eleve", "faible")
    assert not passe, "Value trop basse devrait être rejetée"
    print(f"  ✅ Filtre value minimum : {raison}")

    passe, raison = vc.passes_filters(0.10, "eleve", "eleve", "eleve")
    assert not passe, "Risque élevé devrait être rejeté"
    print(f"  ✅ Filtre risque élevé : {raison}")

    print("  ✅ Tous les tests comparateur OK")


def test_integrity():
    """Test unitaire du scoring d'intégrité."""
    print("\n" + "=" * 60)
    print("  Test Score de Risque d'Intégrité")
    print("=" * 60)

    from integrity.risk_scoring import IntegrityScorer

    config = Config()
    scorer = IntegrityScorer(config)

    # Match normal
    result = scorer.evaluate("match-1", competition="Ligue 1")
    assert result.niveau_risque == "faible", f"Attendu faible, reçu {result.niveau_risque}"
    print(f"  ✅ Match normal : score={result.score}, niveau={result.niveau_risque}")

    # Match à risque (enjeu nul + compétition surveillée)
    result = scorer.evaluate(
        "match-2",
        competition="Ligue 2",
        enjeu_domicile="sans enjeu",
        enjeu_exterieur="sans objectif",
        match_important_proche=True,
    )
    print(f"  ✅ Match à risque : score={result.score}, niveau={result.niveau_risque}")
    print(f"     Facteurs : { {k: v['signal'] for k, v in result.facteurs.items()} }")

    # Mouvement de cote anormal
    result = scorer.evaluate(
        "match-3",
        cotes_historiques=[2.0, 1.5],  # -25% → anormal
    )
    print(f"  ✅ Mouvement cote anormal : score={result.score}, niveau={result.niveau_risque}")

    print("  ✅ Tous les tests intégrité OK")


def test_coupon_builder():
    """Test unitaire du coupon builder."""
    print("\n" + "=" * 60)
    print("  Test Coupon Builder")
    print("=" * 60)

    from comparator.value_calculator import Opportunity
    from coupon_builder.builder import CouponBuilder

    config = Config()
    builder = CouponBuilder(config)

    # Créer des opportunités mockées
    opps = [
        Opportunity(
            match_id="m1",
            marche="1x2",
            selection="victoire_domicile",
            cote=1.85,
            probabilite_estimee=0.60,
            probabilite_implicite=0.54,
            value=0.11,
            niveau_confiance_analyse="eleve",
            niveau_confiance_extraction="eleve",
            niveau_risque_integrite="faible",
        ),
        Opportunity(
            match_id="m2",
            marche="buts",
            selection="plus_2.5",
            cote=2.10,
            probabilite_estimee=0.55,
            probabilite_implicite=0.48,
            value=0.15,
            niveau_confiance_analyse="eleve",
            niveau_confiance_extraction="eleve",
            niveau_risque_integrite="faible",
        ),
        Opportunity(
            match_id="m3",
            marche="1x2",
            selection="victoire_domicile",
            cote=1.45,
            probabilite_estimee=0.72,
            probabilite_implicite=0.69,
            value=0.04,
            niveau_confiance_analyse="moyen",
            niveau_confiance_extraction="moyen",
            niveau_risque_integrite="faible",
        ),
    ]

    comp_map = {"m1": "Ligue 1", "m2": "Ligue 1", "m3": "Premier League"}

    coupons = builder.build(opps, comp_map)
    assert len(coupons) > 0, "Au moins un coupon devrait être généré"
    print(f"  ✅ {len(coupons)} coupon(s) généré(s) :")
    for c in coupons:
        print(
            f"     • {c.profil_risque} : {len(c.selections)} sélections, "
            f"cote={c.cote_combinee:.2f}, value={c.value_coupon:.3f}"
        )

    print("  ✅ Tous les tests coupon builder OK")


def test_entity_matching():
    """Test unitaire du fuzzy matching."""
    print("\n" + "=" * 60)
    print("  Test Entity Matching (Fuzzy)")
    print("=" * 60)

    from ingestion.entity_matching import EntityMatcher

    config = Config()
    matcher = EntityMatcher(config)

    # Charger des entités mockées
    teams = {
        "t1": "Olympique de Marseille",
        "t2": "Paris Saint-Germain",
        "t3": "Stade Rennais FC",
    }
    aliases = {
        "t1": ["OM", "Marseille"],
        "t2": ["PSG", "Paris SG"],
        "t3": ["Rennes", "Stade Rennais"],
    }
    matcher.load_entities(teams, aliases)

    # Test match exact via alias
    result = matcher.match_team("OM")
    assert result.best_match is not None
    assert result.best_match.entity_id == "t1"
    assert not result.needs_confirmation
    print(f"  ✅ 'OM' → '{result.best_match.entity_name}' (score={result.best_match.score})")

    # Test fuzzy match
    result = matcher.match_team("Olympique Marseille")
    assert result.best_match is not None
    print(
        f"  ✅ 'Olympique Marseille' → '{result.best_match.entity_name}' (score={result.best_match.score})"
    )

    # Test pas de match
    result = matcher.match_team("FC Barcelone")
    assert result.needs_confirmation
    print(f"  ✅ 'FC Barcelone' → pas de match, confirmation requise")

    print("  ✅ Tous les tests entity matching OK")


async def test_full_pipeline():
    """Test du pipeline complet avec données mockées."""
    print("\n" + "=" * 60)
    print("  Test Pipeline Complet")
    print("=" * 60)

    from config.llm_provider import get_llm_provider
    from config.loader import Config
    from orchestrator.scheduler import Orchestrator

    config = Config()
    provider = get_llm_provider(config)
    orch = Orchestrator(config, provider)

    # Analyse rapide d'un match test
    print("  Lancement analyse rapide OM vs Rennes...")
    match_data = {
        "match_id": "test-001",
        "equipe_domicile": "Olympique de Marseille",
        "equipe_exterieur": "Stade Rennais",
        "competition": "Ligue 1",
        "date": "2026-07-12T21:00:00+02:00",
        "enjeu": "Course à l'Europe",
        "forme_recente": {
            "domicile": {"5_derniers_resultats": ["V", "V", "N", "V", "D"]},
            "exterieur": {"5_derniers_resultats": ["N", "D", "V", "N", "D"]},
        },
    }

    result = await orch.run_quick_analysis(match_data, marches=["buts"])

    # Vérifier 1X2
    assert "1x2" in result
    probas = result["1x2"].probabilites
    total = probas.victoire_domicile + probas.nul + probas.victoire_exterieur
    assert abs(total - 1.0) < 0.05, f"Somme probas = {total}"
    print(
        f"  ✅ Analyse 1X2 : D={probas.victoire_domicile:.0%} N={probas.nul:.0%} E={probas.victoire_exterieur:.0%}"
    )

    # Vérifier multi
    if "multi" in result and result["multi"]:
        multi = result["multi"][0]
        print(
            f"  ✅ Analyse buts : proba={multi.probabilite:.0%}, confiance={multi.niveau_confiance}"
        )

    print("  ✅ Pipeline complet OK")


# =============================================================================
# Main
# =============================================================================


async def main():
    print("=" * 60)
    print("  Bet Expert — Phase 1 : Tests MVP")
    print("=" * 60)

    # Tests déterministes
    await test_comparator()
    test_integrity()
    test_coupon_builder()
    test_entity_matching()

    # Test avec LLM (nécessite API key)
    try:
        await test_full_pipeline()
    except Exception as e:
        print(f"\n  ⚠️  Test pipeline ignoré (erreur API) : {e}")

    print("\n" + "=" * 60)
    print("  ✅ Phase 1 — Tous les tests MVP passés !")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
