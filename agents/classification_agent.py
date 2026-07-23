"""Agent de classification des marches (v10) — parsing de texte canonique.

Recoit la sortie canonique de Llama Vision (MATCH, COMPETITION, HEURE, SECTION, etc.)
et produit des ExtractionVisionItem structures via DeepSeek V4 Pro.

v10 : prend le texte canonique comme entrée (pas du JSON market_blocks).
Utilise des principes (pas une grammaire rigide) pour classer les marches.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from agents.base import AgentExecutionError, AgentOutputValidationError, BaseAgent
from agents.schemas import ExtractionVisionItem, VisionSegmentationOutput
from config.llm_provider import BaseLLMProvider

logger = logging.getLogger(__name__)


class ClassificationAgent(BaseAgent):
    """Agent qui classifie le texte canonique en paris structures avec DeepSeek.

    v10: utilise le format canonique (MATCH, SECTION, - Target, Selection: odds)
    plutot que le JSON market_blocks.
    """

    PROMPT_FILE = "classification_paris.md"

    def __init__(self, provider: BaseLLMProvider, version: str = "10.0.0") -> None:
        super().__init__(provider, version)
        self._system_prompt = self._load_prompt()

    # ------------------------------------------------------------------
    # Interface publique
    # ------------------------------------------------------------------

    async def classify_from_canonical(
        self,
        canonical_text: str,
        parsed_items: list[ExtractionVisionItem] | None = None,
        *,
        model: str | None = None,
    ) -> list[ExtractionVisionItem]:
        """Classifie le texte canonique en ExtractionVisionItem via DeepSeek.

        Args:
            canonical_text: Sortie texte canonique de Llama Vision.
            parsed_items: Items deja parsees (pour fallback si DeepSeek echoue).
            model: Modele a utiliser.

        Returns:
            Liste d'ExtractionVisionItem structures.
        """
        logger.info("Classification v10 — %d chars de texte canonique", len(canonical_text))

        user_message = (
            "Classify the following canonical betting grid output into structured JSON.\n\n"
            "CANONICAL TEXT:\n"
            "```\n"
            f"{canonical_text}\n"
            "```\n\n"
            "Follow the output schema EXACTLY as described in your instructions."
        )

        try:
            response = await self.provider.generate_text(
                system_prompt=self._system_prompt,
                user_message=user_message,
                model=model,
                max_tokens=8192,
            )
        except Exception as e:
            logger.warning("Echec classification DeepSeek: %s", e)
            # Fallback aux items parses
            if parsed_items:
                logger.info("Fallback: utilisation des %d items parses", len(parsed_items))
                return parsed_items
            raise AgentExecutionError(f"Echec classification DeepSeek : {e}") from e

        items = self._parse_response(response.content, parsed_items)
        if not items and parsed_items:
            logger.info("DeepSeek n'a rien produit, fallback aux items parses")
            return parsed_items
        return items

    async def classify(
        self,
        segmentation: dict[str, Any],
        *,
        model: str | None = None,
    ) -> list[ExtractionVisionItem]:
        """Classifie les market_blocks en ExtractionVisionItem (compatibilite v9)."""
        logger.info("Classification v9 compat — %d blocks", len(segmentation.get("market_blocks", [])))

        user_message = json.dumps(
            {"vision_output": segmentation}, ensure_ascii=False, indent=2
        )

        try:
            response = await self.provider.generate_text(
                system_prompt=self._system_prompt,
                user_message=user_message,
                model=model,
                max_tokens=8192,
            )
        except Exception as e:
            raise AgentExecutionError(f"Echec classification DeepSeek : {e}") from e

        return self._parse_response(response.content)

    async def classify_from_segmentation(
        self,
        segmentation: VisionSegmentationOutput,
        *,
        model: str | None = None,
    ) -> list[ExtractionVisionItem]:
        """Classifie depuis un objet VisionSegmentationOutput valide."""
        return await self.classify(segmentation.model_dump(), model=model)

    # ------------------------------------------------------------------
    # Interface BaseAgent
    # ------------------------------------------------------------------

    async def execute(self, input_data: dict[str, Any]) -> dict[str, Any]:
        if "canonical_text" in input_data:
            items = await self.classify_from_canonical(input_data["canonical_text"])
        elif "segmentation" in input_data:
            items = await self.classify(input_data["segmentation"])
        else:
            raise ValueError("input_data doit contenir 'canonical_text' ou 'segmentation'")
        return {"extractions": [it.model_dump() for it in items], "agent_version": self.version}

    def get_output_schema(self) -> type[BaseModel]:
        return ExtractionVisionItem

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------

    def _parse_response(
        self, raw_content: str, fallback_items: list[ExtractionVisionItem] | None = None,
    ) -> list[ExtractionVisionItem]:
        """Parse la reponse JSON de DeepSeek en ExtractionVisionItem.

        Format attendu (v10 — canonical):
        {
          "match": {"equipe_domicile": "...", "equipe_exterieur": "...", "competition": "...", "heure": "..."},
          "markets": [
            {
              "section_title": "...",
              "market_type": "...",
              "is_combined": true/false,
              "periode": "fin_de_match",
              "items": [
                {"cible": "Over 1.5" or null, "selection": "1", "cote": 1.40, "confiance": "eleve"}
              ]
            }
          ]
        }
        """
        content = raw_content.strip()
        if content.startswith("```"):
            lines = content.split("\n")
            content = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            logger.error("JSON invalide: %s", e)
            if fallback_items:
                return fallback_items
            raise AgentOutputValidationError(f"Classification non JSON : {e}") from e

        items: list[ExtractionVisionItem] = []

        # Extraire le contexte match
        match_data = data.get("match", {})
        dom = str(match_data.get("equipe_domicile", "")).strip().lower() if isinstance(match_data, dict) else ""
        ext = str(match_data.get("equipe_exterieur", "")).strip().lower() if isinstance(match_data, dict) else ""
        competition = str(match_data.get("competition", "")) if isinstance(match_data, dict) else ""
        heure = str(match_data.get("heure", "")) if isinstance(match_data, dict) else ""

        if not dom or not ext:
            # Essayer de parser depuis le match string
            match_str = str(match_data) if not isinstance(match_data, dict) else ""
            if " vs " in match_str.lower() or " - " in match_str:
                dom, ext = self._parse_match(match_str)

        markets = data.get("markets", [])
        if not isinstance(markets, list):
            if fallback_items:
                return fallback_items
            raise AgentOutputValidationError("markets doit etre une liste")

        group_counter = 0
        for market in markets:
            if not isinstance(market, dict):
                continue

            section_title = str(market.get("section_title", ""))
            market_type = str(market.get("market_type", ""))
            is_combined = bool(market.get("is_combined", False))
            periode = str(market.get("periode", "fin_de_match"))
            market_items = market.get("items", [])

            if not isinstance(market_items, list):
                continue

            # Group ID — uniquement si le marche est vraiment une combinaison
            # de plusieurs types distincts (ex: 1X2 + Over/Under en items separes)
            # Pour les marches combines de type "1X2_OverUnder" (un seul type),
            # on ne met pas de combination_group car tous les items sont du meme marche.
            combined_market_types = {"1X2_OverUnder", "1X2_BTTS", "DC_BTTS", "DC_OverUnder"}
            if market_type in combined_market_types:
                combination_group = None  # Type combine unifie, pas besoin de groupe
            elif is_combined:
                group_counter += 1
                combination_group = f"group_{group_counter}"
            else:
                combination_group = None

            for line in market_items:
                if not isinstance(line, dict):
                    continue

                try:
                    odds_raw = line.get("cote")
                    if odds_raw is None:
                        continue
                    cote = float(odds_raw)
                    if not (1.01 <= cote <= 100.0):
                        continue
                except (ValueError, TypeError):
                    continue

                cible = str(line.get("cible")) if line.get("cible") not in (None, "null", "None", "") else None
                selection = str(line.get("selection", ""))

                if not selection:
                    continue

                conf = line.get("confiance", "eleve")
                if isinstance(conf, str):
                    conf_map = {"high": "eleve", "medium": "moyen", "low": "faible", 
                                "eleve": "eleve", "moyen": "moyen", "faible": "faible"}
                    niveau_confiance = conf_map.get(conf.lower(), "moyen")
                else:
                    niveau_confiance = "eleve"

                status = "ok" if niveau_confiance in ("eleve", "moyen") else "needs_review"

                # Valider la competition : ne pas accepter un nom d'equipe comme competition
                comp_clean = competition.strip() if competition else ""
                if comp_clean and (" vs " in comp_clean.lower() or comp_clean.lower() in (dom.lower(), ext.lower())):
                    comp_clean = ""  # C'est un nom d'equipe, pas une competition

                item = ExtractionVisionItem(
                    equipe_domicile_texte_brut=dom,
                    equipe_exterieure_texte_brut=ext,
                    competition_texte_brut=comp_clean if comp_clean and comp_clean != "Non visible" else None,
                    marche=market_type if market_type else section_title,
                    periode=periode,
                    cible=cible,
                    selection=selection,
                    cote_extraite=cote,
                    heure_coup_envoi_texte_brut=heure if heure and heure != "Non visible" else None,
                    niveau_confiance_extraction=niveau_confiance,
                    elements_illisibles=[],
                    combination_group=combination_group,
                    status=status,
                )
                items.append(item)

        logger.info("Classification v10 OK — %d paris", len(items))
        return items

    @staticmethod
    def _parse_match(match_str: str) -> tuple[str, str]:
        """Parse 'EquipeA vs EquipeB' ou 'EquipeA - EquipeB'."""
        match_str = match_str.strip()
        for sep in (" vs ", " VS ", " - "):
            if sep in match_str:
                parts = match_str.split(sep, 1)
                return parts[0].strip().lower(), parts[1].strip().split(",")[0].strip().lower()
        return "", ""

    # ------------------------------------------------------------------
    # Chargement
    # ------------------------------------------------------------------

    def _load_prompt(self) -> str:
        prompt_path = Path(__file__).parent / "prompts" / self.PROMPT_FILE
        if not prompt_path.exists():
            raise FileNotFoundError(f"Prompt introuvable : {prompt_path}")
        return prompt_path.read_text(encoding="utf-8")
