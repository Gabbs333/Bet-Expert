"""Agent de base — Interface commune pour tous les agents LLM du système.

Dépend de l'interface abstraite BaseLLMProvider, pas d'une implémentation concrète.

Référence : REGLEMENT_DEVELOPPEMENT.md, section 6.1
"""

from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, ValidationError

from config.llm_provider import BaseLLMProvider

logger = logging.getLogger(__name__)


class AgentError(Exception):
    """Erreur de base pour tous les agents."""


class AgentOutputValidationError(AgentError):
    """La sortie de l'agent ne respecte pas le schéma attendu."""


class AgentExecutionError(AgentError):
    """Erreur lors de l'exécution de l'agent (timeout, API, etc.)."""


class BaseAgent(ABC):
    """Interface commune pour tous les agents LLM du système.

    Les agents dépendent de BaseLLMProvider (abstraction), jamais d'un provider concret.
    """

    def __init__(self, provider: BaseLLMProvider, version: str = "0.1.0") -> None:
        """Initialise l'agent.

        Args:
            provider: Provider LLM (Anthropic, OpenAI, etc.) — interface abstraite.
            version: Version de l'agent pour le suivi de performance.
        """
        self.provider = provider
        self.version = version

    @abstractmethod
    async def execute(self, input_data: dict[str, Any]) -> dict[str, Any]:
        """Exécute l'agent et retourne un résultat structuré validé."""

    @abstractmethod
    def get_output_schema(self) -> type[BaseModel]:
        """Retourne le schéma Pydantic de validation de la sortie."""

    @property
    def agent_version(self) -> str:
        """Version de l'agent pour le suivi de performance."""
        return self.version

    def parse_and_validate(self, raw_output: str, schema: type[BaseModel]) -> BaseModel:
        """Parse le JSON brut et valide contre le schéma Pydantic.

        Args:
            raw_output: Sortie texte brute du LLM.
            schema: Classe Pydantic pour la validation.

        Returns:
            Instance validée du schéma.

        Raises:
            AgentOutputValidationError: Si le parsing ou la validation échoue.
        """
        try:
            data = json.loads(raw_output)
        except json.JSONDecodeError as e:
            logger.error("Échec parsing JSON : %s", e)
            logger.debug("Sortie brute : %s", raw_output[:500])
            raise AgentOutputValidationError(f"Sortie LLM non JSON : {e}") from e

        try:
            return schema.model_validate(data)
        except ValidationError as e:
            logger.error("Échec validation schéma : %s", e)
            logger.debug("Données parsées : %s", json.dumps(data, indent=2)[:1000])
            raise AgentOutputValidationError(f"Sortie LLM invalide : {e}") from e
