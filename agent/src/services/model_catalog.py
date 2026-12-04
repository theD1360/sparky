"""Model catalog for UI selection, across the configured LLM providers.

Sources, each used only when its credentials are configured:

- Google GenAI (``GOOGLE_API_KEY``): ids are bare ``gemini-*`` names.
- An OpenAI-compatible endpoint such as OmniRoute (``OPENAI_BASE_URL`` +
  ``OPENAI_API_KEY``): ids are ``openai:<model>``.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional, Set

from sparky.chat_models import GOOGLE_PROVIDER, default_agent_model, split_model_name

logger = logging.getLogger(__name__)

# Seconds to wait on a provider's model-listing call before falling back.
CATALOG_TIMEOUT_SECONDS = 5.0

# Safe fallback when the Google model listing is unavailable.
DEFAULT_GEMINI_MODELS: List[Dict[str, str]] = [
    {
        "id": "gemini-2.5-flash",
        "display_name": "Gemini 2.5 Flash",
        "description": "Fast, cost-efficient default",
    },
    {
        "id": "gemini-2.5-pro",
        "display_name": "Gemini 2.5 Pro",
        "description": "Higher quality for complex tasks",
    },
    {
        "id": "gemini-2.0-flash",
        "display_name": "Gemini 2.0 Flash",
        "description": "Previous flash generation",
    },
]

__all__ = [
    "DEFAULT_GEMINI_MODELS",
    "default_agent_model",
    "is_allowed_model",
    "list_available_models",
    "list_google_models",
    "list_openai_compatible_models",
    "resolve_chat_model",
]


def _google_api_key() -> Optional[str]:
    key = (os.getenv("GOOGLE_API_KEY") or "").strip()
    if not key or key in ("your_api_key_here", "your_google_api_key_here"):
        return None
    return key


def _openai_endpoint() -> Optional[tuple[str, str]]:
    """``(base_url, api_key)`` of the OpenAI-compatible endpoint, if configured."""
    base_url = (os.getenv("OPENAI_BASE_URL") or os.getenv("OPENAI_API_BASE") or "").strip()
    api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not base_url or not api_key:
        return None
    return base_url, api_key


def list_google_models() -> List[Dict[str, str]]:
    """Live Gemini text-generation models; raises if the listing call fails."""
    api_key = _google_api_key()
    if not api_key:
        return []
    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=int(CATALOG_TIMEOUT_SECONDS * 1000)),
    )
    models: List[Dict[str, str]] = []
    for model in client.models.list():
        if "generateContent" not in (model.supported_actions or []):
            continue
        model_id = (model.name or "").replace("models/", "")
        if not model_id.startswith("gemini-"):
            continue
        models.append(
            {
                "id": model_id,
                "display_name": model.display_name or model_id,
                "description": model.description or "",
            }
        )
    return models


def list_openai_compatible_models() -> List[Dict[str, str]]:
    """Models served by the OpenAI-compatible endpoint; raises if the call fails."""
    endpoint = _openai_endpoint()
    if not endpoint:
        return []
    from openai import OpenAI

    base_url, api_key = endpoint
    client = OpenAI(
        base_url=base_url,
        api_key=api_key,
        timeout=CATALOG_TIMEOUT_SECONDS,
        max_retries=0,
    )
    return [
        {
            "id": f"openai:{model.id}",
            "display_name": model.id,
            "description": f"via {base_url}",
        }
        for model in client.models.list()
    ]


def is_allowed_model(model_name: str) -> bool:
    """Whether a model name may be assigned to a chat.

    Accepts the configured default, bare ``gemini-*`` ids, and any
    ``provider:model`` name with a provider LangChain knows.
    """
    if not model_name or not isinstance(model_name, str):
        return False
    name = model_name.strip()
    if not name:
        return False
    if name == default_agent_model() or name.startswith("gemini-"):
        return True
    prefix, sep, rest = name.partition(":")
    return bool(sep and rest) and split_model_name(name) == (prefix.lower(), rest)


def list_available_models() -> List[Dict[str, Any]]:
    """List models for the UI from every configured provider.

    Makes blocking network calls (bounded by ``CATALOG_TIMEOUT_SECONDS`` each);
    call it off the event loop.
    """
    default = default_agent_model()
    ordered: List[Dict[str, str]] = []
    seen: Set[str] = set()

    def add(models: List[Dict[str, str]]) -> None:
        for model in models:
            if model["id"] not in seen:
                seen.add(model["id"])
                ordered.append(model)

    google_configured = _google_api_key() is not None
    if google_configured:
        # Curated order first, then live extras alphabetically.
        add(DEFAULT_GEMINI_MODELS)
        try:
            add(sorted(list_google_models(), key=lambda m: m["id"]))
        except Exception as exc:
            logger.warning("Google model listing failed, using curated list: %s", exc)

    try:
        add(sorted(list_openai_compatible_models(), key=lambda m: m["id"]))
    except Exception as exc:
        logger.warning("OpenAI-compatible model listing failed: %s", exc)

    if default not in seen:
        add(
            [
                {
                    "id": default,
                    "display_name": default,
                    "description": "Configured AGENT_MODEL",
                }
            ]
        )
    if not google_configured and split_model_name(default)[0] == GOOGLE_PROVIDER:
        # Nothing configured yet: still show the usual Gemini choices.
        add(DEFAULT_GEMINI_MODELS)

    return [{**model, "is_default": model["id"] == default} for model in ordered]


def resolve_chat_model(chat_model: Optional[str]) -> str:
    """Resolve effective model: chat override → env → default."""
    if chat_model and isinstance(chat_model, str) and chat_model.strip():
        return chat_model.strip()
    return default_agent_model()
