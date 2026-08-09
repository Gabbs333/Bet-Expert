"""Fournisseur LLM agnostique — interface abstraite + implémentations concrètes.

Architecture :
    BaseLLMProvider            ← interface abstraite
        ├── AnthropicProvider  ← SDK Anthropic natif (Claude)
        └── OpenAICompatProvider ← SDK OpenAI (OpenAI, DeepSeek, GLM/Zhipu, Groq...)

    get_llm_provider()  ← factory, lit config.yaml → instancie le bon provider

Providers supportés :
    - anthropic  : Claude (Sonnet, Opus, Haiku) — vision native
    - deepseek   : DeepSeek-Chat, DeepSeek-Reasoner — compatible OpenAI
    - zhipu      : GLM-4-Plus, GLM-4V-Plus, GLM-4-Flash — compatible OpenAI
    - openai     : GPT-4o, GPT-4o-mini — compatible OpenAI (base)

Ajouter un nouveau provider compatible OpenAI :
    1. Ajouter une section dans config.yaml → llm.providers.<nom>
    2. register_provider("<nom>", lambda cfg: OpenAICompatProvider(cfg, "<nom>"))

Usage :
    from config.llm_provider import get_llm_provider
    provider = get_llm_provider()
    response = await provider.generate_text(system="...", user_message="...")
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from config.loader import Config

logger = logging.getLogger(__name__)


# =============================================================================
# Types de données
# =============================================================================


@dataclass
class LLMUsage:
    """Métriques d'utilisation d'un appel LLM."""

    input_tokens: int
    output_tokens: int
    model: str
    duration_seconds: float
    cost_estimate_usd: float = 0.0


@dataclass
class LLMResponse:
    """Réponse normalisée d'un appel LLM, indépendante du provider."""

    content: str
    usage: LLMUsage


class LLMProviderError(Exception):
    """Erreur de base pour le provider LLM."""


class LLMTimeoutError(LLMProviderError):
    """L'appel a dépassé le timeout."""


class LLMAuthError(LLMProviderError):
    """Erreur d'authentification (clé API invalide ou absente)."""


class LLMRateLimitError(LLMProviderError):
    """Rate limit atteint (HTTP 429)."""


# =============================================================================
# Interface abstraite
# =============================================================================


class BaseLLMProvider(ABC):
    """Interface abstraite que tous les fournisseurs LLM doivent implémenter.

    Les agents dépendent UNIQUEMENT de cette interface.
    """

    def __init__(self, config: Config) -> None:
        self.config = config
        self.default_model: str = ""
        self.vision_model: str = ""
        self.max_tokens: int = config.get("llm", "defaults", "max_tokens", default=4096)
        self.temperature: float = config.get("llm", "defaults", "temperature", default=0.0)
        self.max_retries: int = config.get("llm", "defaults", "max_retries", default=3)
        self.timeout: int = config.get("llm", "defaults", "timeout_seconds", default=60)
        self.backoff_base: int = config.get("llm", "defaults", "retry_backoff_base", default=2)

    @abstractmethod
    async def generate_text(
        self,
        system_prompt: str,
        user_message: str,
        *,
        model: Optional[str] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        reasoning_effort: Optional[str] = None,
    ) -> LLMResponse:
        """Appel texte → texte."""

    @abstractmethod
    async def generate_vision(
        self,
        system_prompt: str,
        user_text: str,
        images: List[Union[bytes, str, Path]],
        *,
        model: Optional[str] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> LLMResponse:
        """Appel vision (image + texte) → texte."""

    @staticmethod
    def encode_image_to_base64(image: Union[bytes, str, Path]) -> tuple[str, str]:
        """Encode une image en base64 et retourne (data_b64, media_type)."""
        if isinstance(image, bytes):
            return base64.b64encode(image).decode("utf-8"), "image/png"
        if isinstance(image, str) and not os.path.exists(image):
            return image, "image/png"
        path = Path(image) if isinstance(image, str) else image
        suffix = path.suffix.lower()
        media_map = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".gif": "image/gif",
            ".webp": "image/webp",
        }
        media_type = media_map.get(suffix)
        if not media_type:
            raise ValueError(f"Format d'image non supporté : {suffix}")
        data = base64.b64encode(path.read_bytes()).decode("utf-8")
        return data, media_type


# =============================================================================
# Implémentation Anthropic (SDK natif)
# =============================================================================


class AnthropicProvider(BaseLLMProvider):
    """Provider Anthropic (Claude) via SDK natif."""

    COST_PER_MTOK_INPUT = 3.0
    COST_PER_MTOK_OUTPUT = 15.0

    def __init__(self, config: Config) -> None:
        super().__init__(config)
        import anthropic

        provider_cfg = config.get("llm", "providers", "anthropic", default={})
        api_key_env = provider_cfg.get("api_key_env", "ANTHROPIC_API_KEY")
        api_key = os.getenv(api_key_env)
        if not api_key:
            raise LLMAuthError(f"Clé API Anthropic introuvable. Définir {api_key_env}.")

        self._client = anthropic.AsyncAnthropic(api_key=api_key)
        self.default_model = provider_cfg.get("model_text", "claude-sonnet-4-20250514")
        self.vision_model = provider_cfg.get("model_vision", "claude-sonnet-4-20250514")

    async def generate_text(
        self, system_prompt, user_message, *, model=None, max_tokens=None, temperature=None, reasoning_effort=None
    ):
        return await self._call(
            system_prompt=system_prompt,
            messages=[{"role": "user", "content": user_message}],
            model=model or self.default_model,
            max_tokens=max_tokens or self.max_tokens,
            temperature=temperature if temperature is not None else self.temperature,
        )

    async def generate_vision(
        self, system_prompt, user_text, images, *, model=None, max_tokens=None, temperature=None
    ):
        content: list[dict[str, Any]] = []
        for img in images:
            data_b64, media_type = self.encode_image_to_base64(img)
            content.append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": media_type, "data": data_b64},
                }
            )
        if user_text:
            content.append({"type": "text", "text": user_text})
        return await self._call(
            system_prompt=system_prompt,
            messages=[{"role": "user", "content": content}],
            model=model or self.vision_model,
            max_tokens=max_tokens or self.max_tokens,
            temperature=temperature if temperature is not None else self.temperature,
        )

    async def _call(self, system_prompt, messages, model, max_tokens, temperature) -> LLMResponse:
        import anthropic

        last_error = None
        for attempt in range(self.max_retries):
            try:
                logger.info(
                    "Anthropic — modèle=%s tentative=%d/%d", model, attempt + 1, self.max_retries
                )
                start = time.monotonic()
                msg = await asyncio.wait_for(
                    self._client.messages.create(
                        model=model,
                        max_tokens=max_tokens,
                        temperature=temperature,
                        system=system_prompt,
                        messages=messages,
                    ),
                    timeout=self.timeout,
                )
                elapsed = time.monotonic() - start
                content = msg.content[0].text if msg.content else ""
                input_tok = msg.usage.input_tokens if msg.usage else 0
                output_tok = msg.usage.output_tokens if msg.usage else 0
                cost = (input_tok / 1_000_000) * self.COST_PER_MTOK_INPUT + (
                    output_tok / 1_000_000
                ) * self.COST_PER_MTOK_OUTPUT
                logger.info(
                    "Anthropic OK — %.1fs in=%d out=%d $%.4f", elapsed, input_tok, output_tok, cost
                )
                return LLMResponse(
                    content=content,
                    usage=LLMUsage(
                        input_tokens=input_tok,
                        output_tokens=output_tok,
                        model=model,
                        duration_seconds=elapsed,
                        cost_estimate_usd=cost,
                    ),
                )
            except asyncio.TimeoutError:
                last_error = LLMTimeoutError(f"Timeout après {self.timeout}s")
            except anthropic.APIStatusError as e:
                if e.status_code == 401:
                    raise LLMAuthError("Clé API Anthropic invalide.") from e
                if e.status_code == 429:
                    last_error = LLMRateLimitError(f"Rate limit: {e.message}")
                elif e.status_code < 500:
                    raise LLMProviderError(f"Erreur API ({e.status_code}): {e.message}") from e
                else:
                    last_error = LLMProviderError(f"Erreur serveur ({e.status_code})")
            except Exception as e:
                last_error = e
            logger.warning(str(last_error))
            if attempt < self.max_retries - 1:
                await asyncio.sleep(self.backoff_base**attempt)
        raise LLMProviderError(f"Échec après {self.max_retries} tentatives.") from last_error


# =============================================================================
# Implémentation OpenAI-Compatible (OpenAI, DeepSeek, GLM/Zhipu, Groq, etc.)
# =============================================================================


class OpenAICompatProvider(BaseLLMProvider):
    """Provider générique pour toute API compatible OpenAI.

    Supporte :
        - OpenAI (GPT-4o, GPT-4o-mini)
        - DeepSeek (deepseek-chat, deepseek-reasoner)
        - Zhipu AI / GLM (glm-4-plus, glm-4v-plus, glm-4-flash)
        - Groq, Together, Fireworks, etc.

    Config requis par provider (dans config.yaml) :
        base_url: "https://api.deepseek.com/v1"   # URL de base de l'API
        api_key_env: "DEEPSEEK_API_KEY"            # Variable d'environnement pour la clé
        model_text: "deepseek-chat"                # Modèle pour le texte
        model_vision: "deepseek-chat"              # Modèle pour la vision (si supporté)
        pricing:                                   # Optionnel — pour l'estimation des coûts
            input_per_mtok: 0.27
            output_per_mtok: 1.10
    """

    # Coûts par défaut (GPT-4o — sera surchargé par la config)
    DEFAULT_COST_INPUT_PER_MTOK = 2.50
    DEFAULT_COST_OUTPUT_PER_MTOK = 10.0

    def __init__(self, config: Config, provider_name: str) -> None:
        """Initialise le provider OpenAI-compatible.

        Args:
            config: Instance Config.
            provider_name: Nom du provider dans config.yaml (ex: "deepseek", "zhipu").
        """
        super().__init__(config)
        import openai

        self._provider_name = provider_name
        provider_cfg = config.get("llm", "providers", provider_name, default={})

        # Clé API
        api_key_env = provider_cfg.get("api_key_env", "OPENAI_API_KEY")
        api_key = os.getenv(api_key_env)
        if not api_key:
            raise LLMAuthError(
                f"Clé API {provider_name} introuvable. Définir la variable {api_key_env}."
            )

        # Base URL (spécifique à chaque provider)
        base_url = provider_cfg.get("base_url", "https://api.openai.com/v1")

        # Client OpenAI configuré pour ce provider
        self._client = openai.AsyncOpenAI(
            api_key=api_key,
            base_url=base_url
        )

        # Modèles
        self.default_model = provider_cfg.get("model_text", "gpt-4o")
        self.vision_model = provider_cfg.get("model_vision", self.default_model)

        # Pricing (optionnel — estimations de coûts)
        pricing = provider_cfg.get("pricing", {})
        self._cost_input_per_mtok = pricing.get("input_per_mtok", self.DEFAULT_COST_INPUT_PER_MTOK)
        self._cost_output_per_mtok = pricing.get(
            "output_per_mtok", self.DEFAULT_COST_OUTPUT_PER_MTOK
        )

    # ------------------------------------------------------------------
    # Interface BaseLLMProvider
    # ------------------------------------------------------------------

    async def generate_text(
        self, system_prompt, user_message, *, model=None, max_tokens=None, temperature=None,
        reasoning_effort=None,
    ) -> LLMResponse:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ]
        return await self._call(
            messages=messages,
            model=model or self.default_model,
            max_tokens=max_tokens or self.max_tokens,
            temperature=temperature if temperature is not None else self.temperature,
            reasoning_effort=reasoning_effort,
        )

    async def generate_vision(
        self, system_prompt, user_text, images, *, model=None, max_tokens=None, temperature=None
    ) -> LLMResponse:
        # Construire le contenu multimodal selon le format du provider
        user_content: list[dict[str, Any]] = []

        # DeepSeek utilise le format Anthropic pour les images inline,
        # OU le format fichier uploadé (file_id) selon le modèle.
        # Pour deepseek-chat, on doit uploader le fichier d'abord.
        use_file_upload = self._provider_name == "deepseek"

        if use_file_upload:
            return await self._generate_vision_file_upload(
                system_prompt, user_text, images, model, max_tokens, temperature
            )

        for img in images:
            data_b64, media_type = self.encode_image_to_base64(img)
            user_content.append({
                "type": "image_url",
                "image_url": {"url": f"data:{media_type};base64,{data_b64}"},
            })

        if user_text:
            user_content.append({"type": "text", "text": user_text})

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]
        return await self._call(
            messages=messages,
            model=model or self.vision_model,
            max_tokens=max_tokens or self.max_tokens,
            temperature=temperature if temperature is not None else self.temperature,
        )

    # ------------------------------------------------------------------
    # Vision avec upload de fichier (DeepSeek)
    # ------------------------------------------------------------------

    async def _generate_vision_file_upload(
        self, system_prompt, user_text, images,
        model, max_tokens, temperature,
    ) -> LLMResponse:
        """Vision via upload de fichier (format DeepSeek).

        DeepSeek nécessite d'uploader l'image d'abord via /v1/files,
        puis de référencer le file_id dans le message.
        """
        import base64 as b64
        import tempfile

        user_content: list[dict[str, Any]] = []

        for img in images:
            data_b64, media_type = self.encode_image_to_base64(img)
            image_bytes = b64.b64decode(data_b64)

            # Déterminer l'extension
            ext_map = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
            suffix = ext_map.get(media_type, ".png")

            # Écrire dans un fichier temporaire
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                tmp.write(image_bytes)
                tmp_path = tmp.name

            try:
                # Uploader le fichier
                with open(tmp_path, "rb") as f:
                    file_resp = await self._client.files.create(file=f, purpose="vision")
                file_id = file_resp.id
                logger.debug("DeepSeek: fichier uploadé %s → %s", tmp_path, file_id)

                # Référencer dans le message
                user_content.append({
                    "type": "file",
                    "file": {"file_id": file_id},
                })
            finally:
                import os
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

        if user_text:
            user_content.append({"type": "text", "text": user_text})

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]
        return await self._call(
            messages=messages,
            model=model or self.vision_model,
            max_tokens=max_tokens or self.max_tokens,
            temperature=temperature if temperature is not None else self.temperature,
        )

    # ------------------------------------------------------------------
    # Appel avec retry
    # ------------------------------------------------------------------

    async def _call(self, messages, model, max_tokens, temperature, reasoning_effort=None) -> LLMResponse:
        import openai

        # DeepSeek V4 Pro : activer le thinking mode avec reasoning_effort configurable
        use_thinking = "v4-pro" in model
        extra_body = {}
        if use_thinking:
            # Récupérer la config thinking du provider
            provider_cfg = self.config.get("llm", "providers", self._provider_name, default={})
            thinking_cfg = provider_cfg.get("thinking", "enabled")
            # Priorité: paramètre d'appel > config > défaut "max"
            effort = reasoning_effort or provider_cfg.get("reasoning_effort", "max")
            if thinking_cfg == "enabled":
                extra_body["thinking"] = {"type": "enabled"}
        
        # DeepSeek ignore temperature en thinking mode, on le retire pour éviter confusion
        api_temperature = temperature if not use_thinking else None
        api_kwargs = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
        }
        if api_temperature is not None:
            api_kwargs["temperature"] = api_temperature
        if use_thinking:
            api_kwargs["reasoning_effort"] = effort
            api_kwargs["extra_body"] = extra_body

        last_error = None
        for attempt in range(self.max_retries):
            try:
                logger.info(
                    "%s — modèle=%s tentative=%d/%d",
                    self._provider_name,
                    model,
                    attempt + 1,
                    self.max_retries,
                )
                start = time.monotonic()

                completion = await asyncio.wait_for(
                    self._client.chat.completions.create(**api_kwargs),
                    timeout=self.timeout,
                )

                elapsed = time.monotonic() - start
                choice = completion.choices[0]
                content = choice.message.content or ""
                
                # DeepSeek V4 Pro : le contenu peut être dans reasoning_content quand le
                # thinking mode est activé.
                reasoning = getattr(choice.message, 'reasoning_content', None) or ""
                if not content and reasoning:
                    # Le modèle a raisonné mais n'a pas produit de contenu final
                    content = reasoning
                    logger.debug("%s: contenu vide, fallback sur reasoning_content (%d chars)",
                                 self._provider_name, len(reasoning))
                # Note: on ne préfixe PAS le reasoning au contenu pour ne pas casser le JSON

                usage_info = completion.usage
                input_tok = usage_info.prompt_tokens if usage_info else 0
                output_tok = usage_info.completion_tokens if usage_info else 0
                cost = (input_tok / 1_000_000) * self._cost_input_per_mtok + (
                    output_tok / 1_000_000
                ) * self._cost_output_per_mtok

                logger.info(
                    "%s OK — %.1fs in=%d out=%d $%.4f",
                    self._provider_name,
                    elapsed,
                    input_tok,
                    output_tok,
                    cost,
                )
                return LLMResponse(
                    content=content,
                    usage=LLMUsage(
                        input_tokens=input_tok,
                        output_tokens=output_tok,
                        model=model,
                        duration_seconds=elapsed,
                        cost_estimate_usd=cost,
                    ),
                )

            except asyncio.TimeoutError:
                last_error = LLMTimeoutError(f"Timeout après {self.timeout}s")
            except openai.AuthenticationError as e:
                raise LLMAuthError(f"Clé API {self._provider_name} invalide.") from e
            except openai.RateLimitError as e:
                last_error = LLMRateLimitError(f"Rate limit {self._provider_name}: {e}")
            except openai.APIStatusError as e:
                if e.status_code < 500:
                    raise LLMProviderError(
                        f"Erreur API {self._provider_name} ({e.status_code}): {e.message}"
                    ) from e
                last_error = LLMProviderError(
                    f"Erreur serveur {self._provider_name} ({e.status_code})"
                )
            except Exception as e:
                last_error = e

            logger.warning(str(last_error))
            if attempt < self.max_retries - 1:
                await asyncio.sleep(self.backoff_base**attempt)

        raise LLMProviderError(
            f"Échec {self._provider_name} après {self.max_retries} tentatives."
        ) from last_error


# =============================================================================
# Factory
# =============================================================================

# Registry : nom → factory function
_PROVIDER_REGISTRY: dict[str, type[BaseLLMProvider] | Any] = {
    "anthropic": AnthropicProvider,
    "openai": lambda cfg: OpenAICompatProvider(cfg, "openai"),
    "deepseek": lambda cfg: OpenAICompatProvider(cfg, "deepseek"),
    "zhipu": lambda cfg: OpenAICompatProvider(cfg, "zhipu"),
    "gemini": lambda cfg: OpenAICompatProvider(cfg, "gemini"),
    "groq": lambda cfg: OpenAICompatProvider(cfg, "groq"),
    "qwen": lambda cfg: OpenAICompatProvider(cfg, "qwen"),
    "tokencnn": lambda cfg: OpenAICompatProvider(cfg, "tokencnn"),
    "hf": lambda cfg: OpenAICompatProvider(cfg, "hf"),
    "openrouter": lambda cfg: OpenAICompatProvider(cfg, "openrouter"),
    "nvidia": lambda cfg: OpenAICompatProvider(cfg, "nvidia"),
}


def get_llm_provider(config: Config | None = None, provider_name: Optional[str] = None) -> BaseLLMProvider:
    """Factory : instancie le provider LLM configuré.

    Args:
        config: Instance Config.
        provider_name: Force un provider spécifique (ex: "anthropic" pour vision).
            Si None, utilise llm.provider de la config.
    """
    if config is None:
        config = Config()

    name = provider_name or config.get("llm", "provider", default="deepseek")
    factory = _PROVIDER_REGISTRY.get(name)

    if factory is None:
        available = ", ".join(_PROVIDER_REGISTRY.keys())
        raise LLMProviderError(
            f"Provider LLM '{provider_name}' non supporté. Disponibles : {available}"
        )

    if isinstance(factory, type):
        return factory(config)
    return factory(config)


def register_provider(name: str, factory: Any) -> None:
    """Enregistre un nouveau provider.

    Args:
        name: Nom du provider (ex: "groq").
        factory: Classe ou lambda cfg → BaseLLMProvider.
    """
    _PROVIDER_REGISTRY[name] = factory
