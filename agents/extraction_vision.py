"""Agent d'extraction vision — lecture de captures d'écran de paris sportifs.

Utilise le provider LLM (agnostique) avec capacités vision pour extraire
les données structurées des captures uploadées par l'utilisateur.

Référence : SPEC_TECHNIQUE_v2.md, section 6.1
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from agents.base import AgentExecutionError, AgentOutputValidationError, BaseAgent
from agents.schemas import ExtractionVisionItem, ExtractionVisionOutput
from config.llm_provider import BaseLLMProvider, LLMResponse

logger = logging.getLogger(__name__)


class VisionExtractionAgent(BaseAgent):
    """Agent qui extrait les cotes et marchés à partir d'une capture d'écran.

    Usage :
        agent = VisionExtractionAgent(provider)
        results = await agent.extract_from_image("capture.png")
        for item in results:
            print(item.equipe_domicile_texte_brut, item.cote_extraite)
    """

    PROMPT_FILE = "extraction_vision.md"

    def __init__(self, provider: BaseLLMProvider, version: str = "0.1.0") -> None:
        super().__init__(provider, version)
        self._system_prompt = self._load_prompt()

    # ------------------------------------------------------------------
    # Interface publique
    # ------------------------------------------------------------------

    async def extract_from_image(
        self,
        image: bytes | str | Path,
        *,
        model: str | None = None,
    ) -> list[ExtractionVisionItem]:
        """Extrait les données d'une capture d'écran de bookmaker."""
        logger.info("Extraction vision — image en cours de traitement")

        # Redimensionner l'image pour accélérer le traitement (max 1200px)
        image = self._resize_if_needed(image)

        try:
            response = await asyncio.wait_for(
                self.provider.generate_vision(
                    system_prompt=self._system_prompt,
                    user_text="Extrais UNIQUEMENT le JSON. Sois concis.",
                    images=[image],
                    model=model,
                    max_tokens=1500,
                ),
                timeout=90,  # 90s max par image
            )
        except asyncio.TimeoutError:
            logger.warning("Extraction vision timeout après 90s")
            raise AgentExecutionError("Timeout extraction vision (90s)") from None
        except Exception as e:
            raise AgentExecutionError(f"Échec de l'appel vision : {e}") from e

        return self._parse_response(response.content)

    async def extract_from_images(
        self,
        images: list[bytes | str | Path],
        *,
        model: str | None = None,
    ) -> list[ExtractionVisionItem]:
        """Extrait les données de plusieurs captures simultanément.

        Args:
            images: Liste d'images à traiter ensemble.
            model: Modèle vision à utiliser.

        Returns:
            Liste fusionnée d'ExtractionVisionItem.
        """
        logger.info("Extraction vision — %d images en traitement", len(images))

        try:
            response: LLMResponse = await self.provider.generate_vision(
                system_prompt=self._system_prompt,
                user_text=(
                    "Extrais toutes les sélections visibles sur CHACUNE des captures "
                    "d'écran ci-dessous. Regroupe tous les résultats dans une seule liste JSON."
                ),
                images=images,
                model=model,
            )
        except Exception as e:
            raise AgentExecutionError(f"Échec de l'appel vision multiple : {e}") from e

        return self._parse_response(response.content)

    # ------------------------------------------------------------------
    # Interface BaseAgent
    # ------------------------------------------------------------------

    async def execute(self, input_data: dict[str, Any]) -> dict[str, Any]:
        """Point d'entrée générique pour l'orchestrateur.

        Attend : {"image": <bytes|str|Path>} ou {"images": [<...>, ...]}
        """
        if "images" in input_data:
            items = await self.extract_from_images(input_data["images"])
        elif "image" in input_data:
            items = await self.extract_from_image(input_data["image"])
        else:
            raise ValueError("input_data doit contenir 'image' ou 'images'")

        # Sérialisation en dict pour l'orchestrateur
        return {
            "extractions": [item.model_dump() for item in items],
            "agent_version": self.version,
        }

    def get_output_schema(self) -> type[BaseModel]:
        """Schéma Pydantic de validation."""
        # Retourne une liste, on utilise le type list directement
        # (cf schemas.py: ExtractionVisionOutput = list[ExtractionVisionItem])
        return ExtractionVisionItem  # type: ignore[return-value]

    # ------------------------------------------------------------------
    # Méthodes privées
    # ------------------------------------------------------------------

    def _load_prompt(self) -> str:
        """Charge le prompt système depuis le fichier markdown."""
        prompt_path = Path(__file__).parent / "prompts" / self.PROMPT_FILE
        if not prompt_path.exists():
            raise FileNotFoundError(f"Prompt introuvable : {prompt_path}")
        return prompt_path.read_text(encoding="utf-8")

    @staticmethod
    def _resize_if_needed(image: bytes | str | Path, max_dim: int = 1200) -> bytes:
        """Redimensionne l'image si elle dépasse max_dim pixels.

        Réduit considérablement le temps de traitement des modèles de vision
        sans perte significative de lisibilité pour du texte/cotes.
        """
        try:
            from io import BytesIO
            from PIL import Image

            if isinstance(image, (str, Path)):
                img = Image.open(image)
            else:
                img = Image.open(BytesIO(image))

            w, h = img.size
            if max(w, h) <= max_dim:
                # Déjà assez petit, reconvertir en bytes
                buf = BytesIO()
                img.save(buf, format="PNG", optimize=True)
                return buf.getvalue()

            # Redimensionner proportionnellement
            ratio = max_dim / max(w, h)
            new_size = (int(w * ratio), int(h * ratio))
            img = img.resize(new_size, Image.LANCZOS)
            buf = BytesIO()
            img.save(buf, format="PNG", optimize=True)
            logger.info("Image redimensionnée: %dx%d → %dx%d", w, h, new_size[0], new_size[1])
            return buf.getvalue()

        except ImportError:
            # PIL non installé, retourner tel quel
            if isinstance(image, (str, Path)):
                return Path(image).read_bytes()
            return image if isinstance(image, bytes) else image.encode()
        except Exception as e:
            logger.warning("Redimensionnement échoué: %s", e)
            if isinstance(image, (str, Path)):
                return Path(image).read_bytes()
            return image if isinstance(image, bytes) else image.encode()

    def _parse_response(self, raw_content: str) -> list[ExtractionVisionItem]:
        """Parse et valide la réponse JSON du LLM.

        La réponse peut être un objet unique ou un tableau. On normalise en tableau.
        """
        # Nettoyer le markdown éventuel (```json ... ```)
        content = raw_content.strip()
        if content.startswith("```"):
            # Enlever les délimiteurs de bloc de code
            lines = content.split("\n")
            content = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            logger.error("JSON invalide dans la réponse vision : %s", e)
            logger.debug("Contenu brut : %s", raw_content[:800])
            raise AgentOutputValidationError(f"Réponse vision non JSON : {e}") from e

        # Normaliser : accepter objet seul ou tableau
        if isinstance(data, dict):
            data = [data]

        if not isinstance(data, list):
            raise AgentOutputValidationError(
                f"Format inattendu : attendu list ou dict, reçu {type(data).__name__}"
            )

        # Valider chaque élément
        items: list[ExtractionVisionItem] = []
        for i, item_data in enumerate(data):
            try:
                # Normaliser les champs v5
                if "periode" not in item_data:
                    item_data["periode"] = "fin_de_match"
                if "cible" not in item_data:
                    item_data["cible"] = None
                # Normaliser les accents dans niveau_confiance_extraction
                if "niveau_confiance_extraction" in item_data:
                    val = str(item_data["niveau_confiance_extraction"])
                    val = val.replace("é", "e").replace("è", "e").replace("ê", "e")
                    item_data["niveau_confiance_extraction"] = val
                items.append(ExtractionVisionItem.model_validate(item_data))
            except Exception as e:
                logger.warning("Élément %d invalide ignoré : %s", i, e)
                # On continue avec les éléments valides plutôt que de tout rejeter

        if not items:
            raise AgentOutputValidationError("Aucun élément valide dans la réponse vision.")

        logger.info("Extraction vision OK — %d sélections extraites", len(items))
        return items
