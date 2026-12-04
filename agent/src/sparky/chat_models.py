"""Provider-agnostic chat model construction via LangChain ``init_chat_model``.

Model names are ``provider:model`` (for example ``google_genai:gemini-2.5-flash``
or ``openai:gemini/gemini-2.5-flash`` for an OpenAI-compatible gateway such as
OmniRoute). A bare name falls back to ``SPARKY_MODEL_PROVIDER``; bare
``gemini*`` names keep working as Google GenAI.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional, Tuple

from langchain.chat_models import init_chat_model
from langchain.chat_models.base import _BUILTIN_PROVIDERS
from langchain_core.language_models.chat_models import BaseChatModel

logger = logging.getLogger(__name__)

DEFAULT_AGENT_MODEL = "gemini-2.5-flash"
GOOGLE_PROVIDER = "google_genai"

# Environment variable holding the API key for providers sparky checks up front.
PROVIDER_API_KEY_ENV = {
    GOOGLE_PROVIDER: "GOOGLE_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}


def split_model_name(model_name: str) -> Tuple[Optional[str], str]:
    """Split ``provider:model`` into ``(provider, model)``.

    The prefix only counts as a provider when LangChain knows it, so names that
    merely contain a colon (``llama3:8b``) are left whole. Without a prefix the
    provider comes from ``SPARKY_MODEL_PROVIDER``, then from a ``gemini`` name;
    ``None`` lets ``init_chat_model`` infer it.
    """
    name = (model_name or "").strip()
    prefix, sep, rest = name.partition(":")
    if sep and rest and prefix.lower() in _BUILTIN_PROVIDERS:
        return prefix.lower(), rest

    env_provider = (os.getenv("SPARKY_MODEL_PROVIDER") or "").strip().lower()
    if env_provider:
        return env_provider, name
    if name.lower().startswith(("gemini", "models/gemini")):
        return GOOGLE_PROVIDER, name
    return None, name


def model_provider(model_name: str) -> Optional[str]:
    """Provider a model name resolves to, or ``None`` when left to inference."""
    return split_model_name(model_name)[0]


def create_chat_model(
    model_name: str,
    *,
    api_key: Optional[str] = None,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    **kwargs: Any,
) -> BaseChatModel:
    """Build a LangChain chat model for ``model_name`` (see module docstring).

    Credentials and base URLs not passed here are read from each provider's own
    environment variables (``GOOGLE_API_KEY``, ``OPENAI_API_KEY``,
    ``OPENAI_BASE_URL``, ...).
    """
    provider, model = split_model_name(model_name)
    params: dict[str, Any] = dict(kwargs)
    if api_key:
        params["api_key"] = api_key
    if temperature is not None:
        params["temperature"] = temperature
    if max_tokens is not None:
        params["max_tokens"] = max_tokens
    logger.debug("Creating chat model provider=%s model=%s", provider, model)
    return init_chat_model(model, model_provider=provider, **params)


def default_agent_model() -> str:
    """Model name from ``AGENT_MODEL``, falling back to ``DEFAULT_AGENT_MODEL``."""
    return (os.getenv("AGENT_MODEL") or "").strip() or DEFAULT_AGENT_MODEL
