"""Provider Hugging Face natif pour la vision.

Florence-2 est un modèle de vision Microsoft spécialisé dans :
  - OCR / lecture de texte
  - Detection d'objets / régions
  - Description dense d'image

Contrairement aux modèles de chat (Gemini, GPT), il est optimisé
pour l'extraction structurée et fonctionne bien en gratuit.

API : POST https://api-inference.huggingface.co/models/microsoft/Florence-2-large
Body : {"inputs": base64_image_string}
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from config.llm_provider import BaseLLMProvider, LLMProviderError, LLMResponse, LLMUsage
from config.loader import Config

logger = logging.getLogger(__name__)


class HuggingFaceVisionProvider(BaseLLMProvider):
    """Provider HF natif pour l'extraction vision (Florence-2).

    Utilise l'API d'inférence Hugging Face directement,
    pas le wrapper OpenAI-compatible (qui ne supporte pas bien la vision).

    Usage :
        provider = HuggingFaceVisionProvider()
        result = await provider.extract_text(image_bytes)
        items = await provider.extract_betting_data(image_bytes)
    """

    MODEL = "microsoft/Florence-2-large"
    BASE_URL = "https://api-inference.huggingface.co/models"

    def __init__(self, config: Optional[Config] = None) -> None:
        super().__init__(config or Config())
        self._api_key = os.getenv("HF_API_KEY", "")
        self._url = f"{self.BASE_URL}/{self.MODEL}"
        self.vision_model = self.MODEL
        self.default_model = self.MODEL
        self._client = httpx.AsyncClient(timeout=120)
        logger.info("HF Vision provider: %s (key=%s...)", self.MODEL, self._api_key[:8] if self._api_key else "none")

    # ------------------------------------------------------------------
    # Interface BaseLLMProvider (générique)
    # ------------------------------------------------------------------

    async def generate_text(self, system_prompt, user_message, *, model=None, max_tokens=None, temperature=None) -> LLMResponse:
        raise NotImplementedError("HFVisionProvider ne supporte que la vision, pas le texte.")

    async def generate_vision(self, system_prompt, user_text, images, *, model=None, max_tokens=None, temperature=None) -> LLMResponse:
        """Pipeline complet : Florence-2 OCR → DeepSeek JSON parsing."""
        if not images:
            raise LLMProviderError("Aucune image fournie")

        start = time.monotonic()

        # Récupérer l'image
        img = images[0]
        if isinstance(img, (str, Path)):
            img = Path(img).read_bytes()
        data_b64 = base64.b64encode(img).decode("utf-8")

        # Étape 1: Florence-2 OCR
        ocr = await self._call_florence(data_b64, "<OCR>")
        if isinstance(ocr, Exception):
            ocr = ""
        ocr_time = time.monotonic() - start

        # Étape 2: DeepSeek JSON parsing du texte OCR
        parsing_prompt = f"""Parse the following OCR text from a betting website screenshot into JSON.

OCR TEXT:
{ocr}

Extract all betting selections into this JSON array format:
[
  {{
    "equipe_domicile_texte_brut": "team name",
    "equipe_exterieure_texte_brut": "team name", 
    "competition_texte_brut": "league or null",
    "marche": "resultat|total_buts|btts|cartons|butteur_passeur|double_chance|cage_inviolee|handicap_asiatique",
    "periode": "fin_de_match|1ere_mi_temps|2eme_mi_temps",
    "cible": null,
    "selection": "selection text",
    "cote_extraite": 1.85,
    "heure_coup_envoi_texte_brut": null,
    "niveau_confiance_extraction": "moyen",
    "elements_illisibles": []
  }}
]

Return ONLY the JSON array, no markdown, no other text."""

        try:
            deepseek = await self._call_deepseek(parsing_prompt)
            json_text = deepseek.strip()
            if json_text.startswith("```"):
                json_text = json_text.split("```")[1]
                if json_text.startswith("json"):
                    json_text = json_text[4:]
        except Exception as e:
            logger.error("DeepSeek parsing failed: %s", e)
            json_text = "[]"

        total_time = time.monotonic() - start
        logger.info("HF+DeepSeek: OCR=%.1fs, Parse=%.1fs, total=%.1fs",
                     ocr_time, total_time - ocr_time, total_time)

        return LLMResponse(
            content=json_text,
            usage=LLMUsage(input_tokens=len(ocr), output_tokens=len(json_text),
                          model="florence-2+deepseek", duration_seconds=total_time),
        )

    # ------------------------------------------------------------------
    # Méthode spécifique : extraction de données de paris
    # ------------------------------------------------------------------

    async def extract_betting_json(self, image: bytes | str | Path) -> str:
        """Extrait les données de paris et retourne le texte brut.

        Le parsing en JSON structuré est fait par DeepSeek ensuite.
        """
        if isinstance(image, (str, Path)):
            image = Path(image).read_bytes()

        data_b64 = base64.b64encode(image).decode("utf-8")

        # Appels Florence-2 en parallèle
        tasks = [
            self._call_florence(data_b64, "<OCR>"),
            self._call_florence(data_b64, "<OD>"),  # Object detection
            self._call_florence(data_b64, "<DETAILED_CAPTION>"),
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        parts = []
        labels = ["OCR", "Détection d'objets", "Description"]
        for label, result in zip(labels, results):
            if isinstance(result, Exception):
                logger.warning("Florence %s échoué: %s", label, result)
                parts.append(f"{label}: ERREUR")
            else:
                text = str(result) if result else "(vide)"
                parts.append(f"{label}: {text}")

        return "\n\n".join(parts)

    # ------------------------------------------------------------------
    # Appel HTTP à Hugging Face
    # ------------------------------------------------------------------

    async def _call_florence(self, image_b64: str, task: str) -> str:
        """Appelle Florence-2 avec une tâche spécifique.

        Tâches supportées : <OCR>, <OD>, <DETAILED_CAPTION>, <MORE_DETAILED_CAPTION>,
        <CAPTION>, <REGION_TO_DESCRIPTION>, <OPEN_VOCABULARY_DETECTION>
        """
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        payload = {
            "inputs": image_b64,
            "parameters": {"task_prompt": task},
        }

        for attempt in range(self.max_retries):
            try:
                resp = await self._client.post(
                    self._url,
                    headers=headers,
                    json=payload,
                    timeout=self.timeout,
                )

                if resp.status_code == 200:
                    result = resp.json()
                    return self._parse_florence_response(result, task)

                elif resp.status_code == 503:
                    # Modèle en cours de chargement, attendre
                    wait = (attempt + 1) * 5
                    logger.info("Florence loading (attempt %d), wait %ds...", attempt + 1, wait)
                    await asyncio.sleep(wait)

                elif resp.status_code == 429:
                    wait = self.backoff_base ** attempt
                    await asyncio.sleep(wait)

                else:
                    raise LLMProviderError(f"HF API error {resp.status_code}: {resp.text[:200]}")

            except asyncio.TimeoutError:
                logger.warning("Florence timeout (attempt %d)", attempt + 1)
            except Exception as e:
                logger.warning("Florence error (attempt %d): %s", attempt + 1, e)

            if attempt < self.max_retries - 1:
                await asyncio.sleep(self.backoff_base ** attempt)

        raise LLMProviderError(f"Échec Florence-2 après {self.max_retries} tentatives")

    @staticmethod
    def _parse_florence_response(result: Any, task: str) -> str:
        """Parse la réponse JSON de Florence-2 en texte."""
        if isinstance(result, str):
            return result
        if isinstance(result, list):
            texts = []
            for item in result:
                if isinstance(item, dict):
                    if "generated_text" in item:
                        texts.append(item["generated_text"])
                    elif "label" in item and "text" in item.get("quad", {}):
                        texts.append(f"{item['label']}: {item.get('quad', {}).get('text', '')}")
                    elif "label" in item:
                        texts.append(f"{item['label']}")
                    else:
                        texts.append(json.dumps(item, ensure_ascii=False))
                elif isinstance(item, str):
                    texts.append(item)
            return "\n".join(texts) if texts else str(result)
        if isinstance(result, dict):
            return result.get("generated_text", json.dumps(result, ensure_ascii=False))
        return str(result)

    async def close(self) -> None:
        await self._client.aclose()

    async def _call_deepseek(self, prompt: str) -> str:
        """Appelle DeepSeek pour parser le texte OCR en JSON."""
        import openai
        api_key = os.getenv("DEEPSEEK_API_KEY", "")
        if not api_key:
            raise LLMProviderError("DEEPSEEK_API_KEY non définie")
        client = openai.AsyncOpenAI(api_key=api_key, base_url="https://api.deepseek.com/v1")
        resp = await client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=2000,
            temperature=0.0,
        )
        return resp.choices[0].message.content or "[]"
