"""Agent analyste principal — estimation de probabilités 1X2.

Utilise le provider LLM (agnostique) pour estimer les probabilités
victoire domicile / nul / victoire extérieur.

Référence : SPEC_TECHNIQUE_v2.md, section 6.2
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from agents.base import AgentExecutionError, AgentOutputValidationError, BaseAgent
from agents.schemas import AnalystePrincipalOutput
from config.llm_provider import BaseLLMProvider

logger = logging.getLogger(__name__)


class AnalystePrincipalAgent(BaseAgent):
    """Agent qui estime les probabilités 1X2 d'un match de football.

    Usage :
        agent = AnalystePrincipalAgent(provider)
        result = await agent.analyze(match_data)
        print(result.probabilites.victoire_domicile)
    """

    PROMPT_FILE = "analyste_principal.md"

    def __init__(self, provider: BaseLLMProvider, version: str = "0.1.0") -> None:
        super().__init__(provider, version)
        self._system_prompt = self._load_prompt()

    # ------------------------------------------------------------------
    # Interface publique
    # ------------------------------------------------------------------

    async def analyze(
        self,
        match_data: dict[str, Any],
        *,
        model: str | None = None,
    ) -> AnalystePrincipalOutput:
        """Analyse un match et retourne les probabilités 1X2 estimées.

        Args:
            match_data: Données du match au format attendu par le prompt :
                équipes, compétition, date, forme récente, compositions, etc.
            model: Modèle à utiliser (défaut = provider.default_model).

        Returns:
            AnalystePrincipalOutput avec probabilités, confiance, justification.

        Raises:
            AgentExecutionError: Si l'appel LLM échoue.
            AgentOutputValidationError: Si la sortie ne respecte pas le schéma.
        """
        logger.info("Analyse 1X2 — match_id=%s", match_data.get("match_id", "?"))

        user_message = json.dumps(match_data, ensure_ascii=False, indent=2)

        try:
            response = await self.provider.generate_text(
                system_prompt=self._system_prompt,
                user_message=user_message,
                model=model,
            )
        except Exception as e:
            raise AgentExecutionError(f"Échec de l'appel analyse 1X2 : {e}") from e

        return self._parse_response(response.content)

    # ------------------------------------------------------------------
    # Interface BaseAgent
    # ------------------------------------------------------------------

    async def execute(self, input_data: dict[str, Any]) -> dict[str, Any]:
        """Point d'entrée générique pour l'orchestrateur.

        Attend : {"match_data": {...}}
        """
        if "match_data" not in input_data:
            raise ValueError("input_data doit contenir 'match_data'")

        result = await self.analyze(input_data["match_data"])

        # Validation métier supplémentaire : somme des probas = 1.0
        if not result.validate_probabilities_sum():
            logger.warning(
                "Probabilités 1X2 ne somment pas à 1.0 : %.3f + %.3f + %.3f = %.3f",
                result.probabilites.victoire_domicile,
                result.probabilites.nul,
                result.probabilites.victoire_exterieur,
                result.probabilites.victoire_domicile
                + result.probabilites.nul
                + result.probabilites.victoire_exterieur,
            )
            # On normalise
            total = (
                result.probabilites.victoire_domicile
                + result.probabilites.nul
                + result.probabilites.victoire_exterieur
            )
            if total > 0:
                result.probabilites.victoire_domicile /= total
                result.probabilites.nul /= total
                result.probabilites.victoire_exterieur /= total

        return {
            "analysis": result.model_dump(),
            "agent_version": self.version,
        }

    def get_output_schema(self) -> type[BaseModel]:
        return AnalystePrincipalOutput

    # ------------------------------------------------------------------
    # Méthodes privées
    # ------------------------------------------------------------------

    def _load_prompt(self) -> str:
        prompt_path = Path(__file__).parent / "prompts" / self.PROMPT_FILE
        if not prompt_path.exists():
            raise FileNotFoundError(f"Prompt introuvable : {prompt_path}")
        return prompt_path.read_text(encoding="utf-8")

    def _parse_response(self, raw_content: str) -> AnalystePrincipalOutput:
        content = raw_content.strip()
        if content.startswith("```"):
            lines = content.split("\n")
            content = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            raise AgentOutputValidationError(f"Réponse analyse non JSON : {e}") from e

        try:
            result = AnalystePrincipalOutput.model_validate(data)
        except Exception as e:
            raise AgentOutputValidationError(f"Validation schéma échouée : {e}") from e

        logger.info(
            "Analyse 1X2 OK — domicile=%.2f nul=%.2f extérieur=%.2f confiance=%s",
            result.probabilites.victoire_domicile,
            result.probabilites.nul,
            result.probabilites.victoire_exterieur,
            result.niveau_confiance,
        )
        return result
