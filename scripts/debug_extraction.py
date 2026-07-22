#!/usr/bin/env python3
"""Debug extraction — affiche output brut + parser used."""
import asyncio, sys, json, logging
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=True)
logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")

from config.llm_provider import get_llm_provider
from config.loader import Config
from agents.extraction_vision import VisionExtractionAgent

async def main(image_path: str):
    config = Config()
    vision_provider = get_llm_provider(config, "nvidia")
    agent = VisionExtractionAgent(vision_provider)

    from PIL import Image
    from io import BytesIO
    img = Image.open(image_path)
    buf = BytesIO()
    img.save(buf, format="PNG")
    img_bytes = buf.getvalue()

    # Appel direct pour voir le RAW
    system_prompt = "Tu es un OCR BetPawa. Extrais UNIQUEMENT les paris. Format strict demande ci-dessous. Pas de markdown, pas de commentaires."
    user_text = (
        "Extrais TOUS les paris de cette capture BetPawa.\n\n"
        "FORMAT STRICT :\n"
        "MATCH: EquipeA vs EquipeB\n"
        "SECTION: Nom exact du marche\n"
        "COLONNES: col1 | col2 | col3\n"
        "Ligne 1 (label): cote1 | cote2 | cote3\n"
        "Ligne 2 (label): cote1 | cote2 | cote3\n\n"
        "EXEMPLE CONCRET :\n"
        "MATCH: Barcelone vs Real Madrid\n"
        "SECTION: 1X2 et Plus de/Moins de\n"
        "COLONNES: 1 | X | 2\n"
        "Ligne 1 (Plus de 1.5): 1.40 | 7.49 | 14.12\n"
        "Ligne 2 (Moins de 1.5): 7.47 | 17.59 | 25.89\n"
        "Ligne 3 (Plus de 2.5): 1.71 | 22.64 | 18.03\n\n"
        "REGLES:\n"
        "- Plusieurs Ligne N sous la MEME section = un seul tableau\n"
        "- Remplace 'label' par le TEXTE REEL a gauche de chaque ligne\n"
        "- COLONNES = les entetes EN HAUT du tableau\n"
        "- IGNORE: Head to head, Form, Team stats, Matches\n"
        "- N'invente RIEN. Cotes entre 1.01 et 100.0\n"
        "- Sois EXHAUSTIF"
    )

    print("=" * 60)
    print("RAW LLM OUTPUT:")
    print("=" * 60)
    response = await vision_provider.generate_vision(
        system_prompt=system_prompt, user_text=user_text,
        images=[img_bytes], model="meta/llama-3.2-11b-vision-instruct", max_tokens=6000,
    )
    raw = response.content.strip()
    print(raw)
    print(f"\n({len(raw)} chars)")

    print("\n" + "=" * 60)
    print("PARSED:")
    print("=" * 60)
    items = agent._parse_canonical(raw)
    for i, item in enumerate(items):
        cible_str = f" | cible={item.cible}" if item.cible else ""
        print(f"  [{i}] marche={item.marche} | sel={item.selection}{cible_str} | cote={item.cote_extraite}")
    print(f"\nTotal: {len(items)}")

if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
