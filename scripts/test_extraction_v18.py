#!/usr/bin/env python3
"""Test du pipeline d'extraction v19 sur sample_bet.jpeg."""

import asyncio
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Charger .env
env_path = Path(__file__).resolve().parent.parent / ".env"
if env_path.exists():
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, val = line.partition("=")
            os.environ[key.strip()] = val.strip()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("extraction_test")


async def main():
    from config.loader import Config
    from config.llm_provider import get_llm_provider
    from agents.extraction_vision import VisionExtractionAgent

    config = Config()
    text_provider = get_llm_provider(config, "deepseek")
    vision_provider = get_llm_provider(config, "nvidia")
    logger.info("Text: %s | Vision: %s", type(text_provider).__name__, type(vision_provider).__name__)

    agent = VisionExtractionAgent(vision_provider, classifier_provider=text_provider)

    image_path = Path("tests/fixtures/sample_bet.jpeg")
    logger.info("Image: %s (%.1f Ko)", image_path.name, image_path.stat().st_size / 1024)

    # Pipeline complet v19
    items = await agent.extract_simple(image_path, model="meta/llama-3.2-11b-vision-instruct")
    logger.info("Total: %d paris extraits", len(items))

    # Afficher les resultats
    for i, item in enumerate(items, 1):
        print(f"\n  #{i} {item.equipe_domicile_texte_brut or '?'} vs {item.equipe_exterieure_texte_brut or '?'}")
        print(f"     Competition: {item.competition_texte_brut or 'N/A'}")
        print(f"     Heure: {item.heure_coup_envoi_texte_brut or 'N/A'}")
        print(f"     Marche: {item.marche} | Cible: {item.cible or '-'} | Selection: {item.selection}")
        print(f"     Cote: {item.cote_extraite} | Confiance: {item.niveau_confiance_extraction}")
        print(f"     Groupe: {item.combination_group or '-'} | Status: {item.status or '-'}")

    # Validation
    from extraction_validator import ExtractionValidator
    validator = ExtractionValidator()
    validated = validator.validate(items)
    needs_review = sum(1 for it in validated if it.status == "needs_review")
    low_conf = sum(1 for it in validated if it.niveau_confiance_extraction == "faible")
    print(f"\n  Validation: {len(validated)-needs_review}/{len(validated)} OK, "
          f"{needs_review} needs_review, {low_conf} low_confidence")


if __name__ == "__main__":
    asyncio.run(main())
