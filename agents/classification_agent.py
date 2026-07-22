"""Agent de classification des marches (v19) — parsing de market_blocks.

Recoit la sortie de segmentation visuelle (market_blocks avec raw_lines + bbox)
et produit des ExtractionVisionItem structures via DeepSeek V4 Pro.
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
    """Agent qui classifie les market_blocks en paris structures avec DeepSeek.

    v19: utilise le format market_blocks (segmentation visuelle avec bbox)
    plutot que raw_lines avec roles semantiques.
    """

    PROMPT_FILE = "classification_paris.md"

    def __init__(self, provider: BaseLLMProvider, version: str = "9.0.0") -> None:
        super().__init__(provider, version)
        self._system_prompt = self._load_prompt()

    # ------------------------------------------------------------------
    # Interface publique
    # ------------------------------------------------------------------

    async def classify(
        self,
        segmentation: dict[str, Any],
        *,
        model: str | None = None,
    ) -> list[ExtractionVisionItem]:
        """Classifie les market_blocks en ExtractionVisionItem.

        Args:
            segmentation: Sortie de Llama Vision (market_blocks).
            model: Modele a utiliser.

        Returns:
            Liste d'ExtractionVisionItem structures.
        """
        logger.info("Classification v19 — %d blocks", len(segmentation.get("market_blocks", [])))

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
        if "segmentation" not in input_data:
            raise ValueError("input_data doit contenir 'segmentation'")
        items = await self.classify(input_data["segmentation"])
        return {"extractions": [it.model_dump() for it in items], "agent_version": self.version}

    def get_output_schema(self) -> type[BaseModel]:
        return ExtractionVisionItem

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------

    def _parse_response(self, raw_content: str) -> list[ExtractionVisionItem]:
        """Parse la reponse JSON de DeepSeek (format market_blocks) en ExtractionVisionItem."""
        content = raw_content.strip()
        if content.startswith("```"):
            lines = content.split("\n")
            content = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            logger.error("JSON invalide: %s", e)
            raise AgentOutputValidationError(f"Classification non JSON : {e}") from e

        items: list[ExtractionVisionItem] = []
        blocks = data.get("market_blocks", [])
        if not isinstance(blocks, list):
            raise AgentOutputValidationError("market_blocks doit etre une liste")

        # Extraire le contexte match
        match_name = ""
        competition = None
        heure = None
        for block in blocks:
            if isinstance(block, dict):
                if block.get("match"):
                    match_name = str(block["match"])
                if block.get("competition"):
                    competition = str(block["competition"])
                if block.get("heure"):
                    heure = str(block["heure"])

        dom, ext = self._parse_match(match_name) if match_name else ("", "")

        # Construire les items
        group_counter = 0
        for block in blocks:
            if not isinstance(block, dict):
                continue

            block_title = str(block.get("title", ""))
            market_type = str(block.get("market_type", ""))
            lines = block.get("lines", [])
            if not isinstance(lines, list):
                continue

            # Detecter si c'est un marche combine
            is_combined = any(sep in block_title.lower() for sep in (" et ", " & ", " and ", " + "))

            for line in lines:
                if not isinstance(line, dict):
                    continue

                try:
                    odds_raw = line.get("odds")
                    if odds_raw is None:
                        continue
                    cote = float(odds_raw)
                    if not (1.01 <= cote <= 1000.0):
                        continue
                except (ValueError, TypeError):
                    continue

                target = str(line.get("target")) if line.get("target") else None
                selection = str(line.get("selection", target or ""))

                if is_combined and target:
                    group_counter += 1
                    combination_group = f"group_{group_counter}"
                else:
                    combination_group = None

                conf = line.get("confidence", "high")
                confidence_map = {"high": "eleve", "medium": "moyen", "low": "faible"}
                niveau_confiance = confidence_map.get(str(conf).lower(), "moyen")

                status = "ok" if conf == "high" else ("needs_review" if conf == "medium" else "low_confidence")

                item = ExtractionVisionItem(
                    equipe_domicile_texte_brut=dom,
                    equipe_exterieure_texte_brut=ext,
                    competition_texte_brut=competition,
                    marche=market_type,
                    periode="fin_de_match",
                    cible=target,
                    selection=selection,
                    cote_extraite=cote,
                    heure_coup_envoi_texte_brut=heure,
                    niveau_confiance_extraction=niveau_confiance,
                    elements_illisibles=[],
                    combination_group=combination_group,
                    status=status,
                )
                items.append(item)

        logger.info("Classification v19 OK — %d paris", len(items))
        return items

    @staticmethod
    def _parse_match(match_str: str) -> tuple[str, str]:
        """Parse 'EquipeA vs EquipeB' ou 'EquipeA - EquipeB'."""
        match_str = match_str.strip()
        for sep in (" vs ", " VS ", " - "):
            if sep in match_str:
                parts = match_str.split(sep, 1)
                return parts[0].strip(), parts[1].strip().split(",")[0].strip()
        return match_str, ""

    # ------------------------------------------------------------------
    # Chargement
    # ------------------------------------------------------------------

    def _load_prompt(self) -> str:
        prompt_path = Path(__file__).parent / "prompts" / self.PROMPT_FILE
        if not prompt_path.exists():
            raise FileNotFoundError(f"Prompt introuvable : {prompt_path}")
        return prompt_path.read_text(encoding="utf-8")
