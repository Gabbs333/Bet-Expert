#!/usr/bin/env python3
"""Script de test manuel — Phase 0 : validation des agents LLM.

Teste les 3 agents (extraction vision, analyste 1X2, analyste multi-marchés).
Nécessite une clé API valide (Anthropic par défaut, configurable).

Usage :
    python scripts/test_agents.py --all
    python scripts/test_agents.py --vision --image captures/exemple.png
    python scripts/test_agents.py --analyste-1x2
    python scripts/test_agents.py --analyste-multi
    python scripts/test_agents.py --dry-run

Référence : SPEC_TECHNIQUE_v2.md, section 11 — Phase 0
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.analyste_multi_marches import AnalysteMultiMarchesAgent
from agents.analyste_principal import AnalystePrincipalAgent
from agents.extraction_vision import VisionExtractionAgent
from config.llm_provider import BaseLLMProvider, get_llm_provider

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("phase0_test")


# ---------------------------------------------------------------------------
# Données de test mockées
# ---------------------------------------------------------------------------

SAMPLE_MATCH_1X2 = {
    "match_id": "test-match-001",
    "equipe_domicile": "Olympique de Marseille",
    "equipe_exterieur": "Stade Rennais",
    "competition": "Ligue 1",
    "date": "2026-07-12T21:00:00+02:00",
    "forme_recente": {
        "domicile": {
            "5_derniers_resultats": ["V", "V", "N", "V", "D"],
            "xG_moyen_5_derniers": 1.8,
            "buts_marques_moyen": 2.0,
            "buts_encaisses_moyen": 0.8,
        },
        "exterieur": {
            "5_derniers_resultats": ["N", "D", "V", "N", "D"],
            "xG_moyen_5_derniers": 1.2,
            "buts_marques_moyen": 1.0,
            "buts_encaisses_moyen": 1.4,
        },
    },
    "effectif": {
        "domicile_blessures": ["Joueur A (titulaire habituel)"],
        "exterieur_blessures": [],
        "domicile_suspensions": [],
        "exterieur_suspensions": ["Joueur B (défenseur central)"],
    },
    "confrontations_directes": {
        "5_derniers": [
            {"date": "2026-01-15", "score": "2-1", "domicile": "Marseille"},
            {"date": "2025-09-10", "score": "1-1", "domicile": "Rennes"},
            {"date": "2025-04-20", "score": "3-0", "domicile": "Marseille"},
        ]
    },
    "enjeu": "Marseille joue une place européenne, Rennes est maintenu sans objectif",
    "classement": {"domicile": 5, "exterieur": 12},
    "stats_domicile_exterieur": {
        "domicile_domicile_victoires_pct": 0.65,
        "exterieur_exterieur_victoires_pct": 0.25,
    },
}

SAMPLE_MATCH_BUTS = {
    "match_id": "test-match-001",
    "marche": "buts",
    "selection_evaluee": "plus_2.5_buts",
    "contexte_general": "Ligue 1, Marseille (5e) vs Rennes (12e). Marseille en forme.",
    "stats_offensives": {
        "domicile_buts_moyen_8_matchs": 2.1,
        "exterieur_buts_moyen_8_matchs": 1.1,
        "domicile_xG_moyen": 1.8,
        "exterieur_xG_moyen": 1.2,
        "xG_combine_attendu": 3.0,
    },
    "style_jeu": "Marseille : pressing haut, jeu vertical. Rennes : bloc médian.",
    "enjeu_defensif": "Faible — Marseille doit gagner, Rennes sans pression.",
}

SAMPLE_MATCH_CARTONS = {
    "match_id": "test-match-001",
    "marche": "cartons",
    "selection_evaluee": "plus_4.5_cartons",
    "contexte_general": "Derby de la Méditerranée — forte rivalité historique.",
    "arbitre": {"nom": "M. Letexier", "moyenne_cartons_saison": 4.2},
    "intensite_attendue": "Élevée — derby, enjeu européen pour Marseille",
    "disciplinaire": {
        "domicile_cartons_moyen_5_matchs": 2.4,
        "exterieur_cartons_moyen_5_matchs": 2.8,
    },
    "style_defensif": "Les deux équipes pratiquent un pressing intense.",
}

SAMPLE_MATCH_BUTEUR = {
    "match_id": "test-match-001",
    "marche": "buteur_passeur",
    "selection_evaluee": "Aubameyang buteur",
    "contexte_general": "Ligue 1, Marseille à domicile.",
    "joueur": {
        "nom": "Pierre-Emerick Aubameyang",
        "poste": "Attaquant",
        "titulaire_confirme": True,
        "forme_5_derniers": {"buts": 4, "passes": 1, "titularisations": 5},
    },
    "profil_defensif_adversaire": "Rennes a encaissé 8 buts sur 5 matchs.",
    "role_tactique": "Avant-centre, principal finisseur.",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def header(title: str) -> None:
    print(f"\n{'=' * 70}\n  {title}\n{'=' * 70}")


def check(ok: bool, label: str) -> None:
    print(f"  {'✅' if ok else '❌'} {label}")


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


async def test_vision(provider: BaseLLMProvider, image_path: str | None = None) -> bool:
    header("Agent Extraction Vision")
    agent = VisionExtractionAgent(provider)

    if not image_path:
        print("  ⚠️  Aucune image (--image). Test ignoré.")
        return True

    image = Path(image_path)
    if not image.exists():
        print(f"  ❌ Fichier introuvable : {image_path}")
        return False

    print(f"  Image : {image.name} ({image.stat().st_size / 1024:.1f} Ko)")

    try:
        results = await agent.extract_from_image(image)
        print(f"\n  ✅ {len(results)} sélection(s) extraite(s) :\n")
        for i, item in enumerate(results, 1):
            print(
                f"  ┌─ #{i} {item.equipe_domicile_texte_brut} vs {item.equipe_exterieure_texte_brut}"
            )
            print(f"  ├─ Marché: {item.marche} | Sélection: {item.selection}")
            print(
                f"  ├─ Cote: {item.cote_extraite} | Confiance: {item.niveau_confiance_extraction}"
            )
            print(f"  └─ Compétition: {item.competition_texte_brut or 'N/A'}")

        high_medium = sum(1 for r in results if r.niveau_confiance_extraction in ("eleve", "moyen"))
        ratio = high_medium / len(results) if results else 0
        print(f"\n  📊 Confiance acceptable : {high_medium}/{len(results)} ({ratio:.0%})")
        check(ratio >= 0.9, "Critère Phase 0 : ≥ 90% confiance acceptable")
        return True
    except Exception as e:
        print(f"  ❌ Erreur : {e}")
        logger.exception("Erreur vision")
        return False


async def test_analyste_1x2(provider: BaseLLMProvider) -> bool:
    header("Agent Analyste 1X2")
    agent = AnalystePrincipalAgent(provider)

    print(
        f"  Match : {SAMPLE_MATCH_1X2['equipe_domicile']} vs {SAMPLE_MATCH_1X2['equipe_exterieur']}"
    )

    try:
        result = await agent.analyze(SAMPLE_MATCH_1X2)
        print(f"\n  ✅ Analyse :")
        print(f"  ├─ Domicile : {result.probabilites.victoire_domicile:.1%}")
        print(f"  ├─ Nul      : {result.probabilites.nul:.1%}")
        print(f"  ├─ Extérieur: {result.probabilites.victoire_exterieur:.1%}")
        total = sum(vars(result.probabilites).values())
        print(f"  ├─ Somme    : {total:.3f}")
        print(f"  ├─ Confiance: {result.niveau_confiance}")
        print(f"  └─ Justif.  : {result.justification[:100]}...")

        checks_ok = all(
            [
                result.validate_probabilities_sum(),
                len(result.justification) >= 10,
                result.niveau_confiance in ("faible", "moyen", "eleve"),
            ]
        )
        check(checks_ok, "Validations schéma OK")
        return checks_ok
    except Exception as e:
        print(f"  ❌ Erreur : {e}")
        logger.exception("Erreur analyste 1X2")
        return False


async def test_analyste_multi(provider: BaseLLMProvider) -> bool:
    header("Agent Analyste Multi-Marchés")
    agent = AnalysteMultiMarchesAgent(provider)
    all_ok = True

    tests = [
        ("Buts (Over/Under)", SAMPLE_MATCH_BUTS),
        ("Cartons", SAMPLE_MATCH_CARTONS),
        ("Buteur/Passeur", SAMPLE_MATCH_BUTEUR),
    ]

    for name, data in tests:
        try:
            result = await agent.analyze(data)
            print(
                f"  ✅ {name}: proba={result.probabilite:.1%}, confiance={result.niveau_confiance}"
            )
        except Exception as e:
            print(f"  ❌ {name}: {e}")
            all_ok = False

    return all_ok


async def test_dry_run() -> bool:
    header("Dry-Run — Configuration")
    all_ok = True

    # Provider
    try:
        provider = get_llm_provider()
        check(True, f"Provider LLM : {type(provider).__name__}")
    except Exception as e:
        check(False, f"Provider LLM : {e}")
        all_ok = False

    # Prompts
    prompts_dir = Path(__file__).resolve().parent.parent / "agents" / "prompts"
    for f in ["extraction_vision.md", "analyste_principal.md", "analyste_multi_marches.md"]:
        ok = (prompts_dir / f).exists()
        check(ok, f"Prompt {f}")
        all_ok = all_ok and ok

    # Schémas
    try:
        from agents.schemas import (
            AnalysteMultiOutput,
            AnalystePrincipalOutput,
            ExtractionVisionItem,
        )

        ExtractionVisionItem.model_validate(
            {
                "equipe_domicile_texte_brut": "PSG",
                "equipe_exterieure_texte_brut": "OM",
                "marche": "1x2",
                "selection": "victoire_domicile",
                "cote_extraite": 1.85,
                "niveau_confiance_extraction": "eleve",
            }
        )
        check(True, "Schémas Pydantic : import + validation OK")
    except Exception as e:
        check(False, f"Schémas Pydantic : {e}")
        all_ok = False

    # Config
    try:
        from config.loader import Config

        cfg = Config()
        vmin = cfg.get("seuils_comparateur", "value_minimum")
        check(True, f"Config YAML : value_minimum={vmin}")
    except Exception as e:
        check(False, f"Config YAML : {e}")
        all_ok = False

    return all_ok


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


async def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 0 — Test des agents LLM")
    parser.add_argument("--all", action="store_true", help="Tous les tests")
    parser.add_argument("--vision", action="store_true", help="Test extraction vision")
    parser.add_argument("--analyste-1x2", action="store_true", help="Test analyste 1X2")
    parser.add_argument("--analyste-multi", action="store_true", help="Test analyste multi-marchés")
    parser.add_argument("--dry-run", action="store_true", help="Vérifier la config sans appel API")
    parser.add_argument("--image", type=str, help="Image pour --vision")

    args = parser.parse_args()

    if not any([args.all, args.vision, args.analyste_1x2, args.analyste_multi, args.dry_run]):
        parser.print_help()
        return 1

    print("=" * 70)
    print("  Bet Expert — Phase 0 : Validation des Agents LLM")
    print("=" * 70)

    # Toujours faire le dry-run
    if not await test_dry_run():
        print("\n❌ Configuration incorrecte. Corriger avant de continuer.")
        return 1

    if args.dry_run:
        print("\n✅ Dry-run OK.")
        return 0

    provider = get_llm_provider()
    print(f"\n  Provider actif : {type(provider).__name__}")

    results: dict[str, bool] = {}

    if args.all or args.vision:
        results["Vision"] = await test_vision(provider, args.image)
    if args.all or args.analyste_1x2:
        results["Analyste 1X2"] = await test_analyste_1x2(provider)
    if args.all or args.analyste_multi:
        results["Analyste Multi"] = await test_analyste_multi(provider)

    header("Résumé Phase 0")
    for name, ok in results.items():
        check(ok, name)

    all_ok = all(results.values())
    if all_ok:
        print("\n✅ Phase 0 validée. Prochaine étape : Phase 1 (MVP).")
    else:
        print("\n⚠️  Certains tests ont échoué.")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
