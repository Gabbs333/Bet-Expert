import asyncio
import os
import sys
from pathlib import Path

# Ajouter le répertoire racine au PYTHONPATH
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Charger manuellement le fichier .env
def load_dotenv_manually():
    env_path = Path(__file__).parent.parent / ".env"
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, val = line.split("=", 1)
                os.environ[key.strip()] = val.strip().strip('"').strip("'")

load_dotenv_manually()

from config.loader import Config
from config.llm_provider import get_llm_provider
from agents.extraction_vision import VisionExtractionAgent

async def test_extraction():
    print("Initialisation du test d'extraction avec Tokencnn...")
    config = Config()
    
    # Force l'utilisation du provider vision 'tokencnn'
    provider = get_llm_provider(config, provider_name="tokencnn")
    
    # Test : Lister les modèles
    print("Liste des modèles disponibles :")
    try:
        models = await provider._client.models.list()
        for m in models.data:
            print(f"- {m.id}")
    except Exception as e:
        print(f"Impossible de lister les modèles : {e}")
    
    agent = VisionExtractionAgent(provider)
    
    # Chercher une image de test si disponible, sinon en demander une
    # Mise à jour pour accepter .jpg
    image_path = "/Volumes/Extension Native Data System/Bet Expert/le-parieur-de-luxe-agent/tests/fixtures/sample_bet.jpeg"
    
    if not os.path.exists(image_path):
        print(f"Erreur: Fichier de test '{image_path}' introuvable.")
        return

    print(f"Extraction en cours pour {image_path}...")
    try:
        results = await agent.extract_from_image(image_path, model="qwen-vl")
        print("\n--- Succès ! Données extraites : ---")
        for i, item in enumerate(results):
            print(f"Extraction {i+1}: {item.equipe_domicile_texte_brut} vs {item.equipe_exterieure_texte_brut} | Cote: {item.cote_extraite}")
    except Exception as e:
        print(f"\n--- Échec de l'extraction : {e} ---")

if __name__ == "__main__":
    asyncio.run(test_extraction())
