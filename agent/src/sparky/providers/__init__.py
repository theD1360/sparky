"""LLM Provider implementations for Sparky.

``LangChainProvider`` drives any LangChain chat model (Google GenAI, an
OpenAI-compatible gateway such as OmniRoute, Anthropic, ...), selected by a
``provider:model`` name.
"""

from .base import LLMProvider, ProviderConfig
from .claude_provider import ClaudeProvider
from .langchain_provider import LangChainProvider
from .openai_provider import OpenAIProvider

# Backwards-compatible name from when Gemini was the only supported provider.
GeminiProvider = LangChainProvider

__all__ = [
    "LLMProvider",
    "ProviderConfig",
    "LangChainProvider",
    "GeminiProvider",
    "ClaudeProvider",
    "OpenAIProvider",
]

