"""Abstract embedding interface and a LangChain-backed implementation.

The embedding model is ``provider:model`` (``SPARKY_EMBEDDING_MODEL``), built with
LangChain ``init_embeddings``. The default is Google's ``gemini-embedding-001``.

Stored vectors are only comparable with vectors from the same model and
dimension: changing either means re-embedding existing data, and the dimension
must match the database's vector column.
"""

import logging
import math
import os
import random
import time
from abc import ABC, abstractmethod
from typing import Callable, List, Optional, TypeVar

from dotenv import load_dotenv
from langchain.embeddings import init_embeddings
from langchain_core.embeddings import Embeddings

logger = logging.getLogger(__name__)

# Defaults match the vectors already stored by earlier (Gemini-only) versions.
DEFAULT_EMBEDDING_MODEL = "google_genai:gemini-embedding-001"
DEFAULT_EMBEDDING_DIM = 768
GOOGLE_EMBEDDING_PROVIDER = "google_genai"

T = TypeVar("T")

# Transient provider / network failures worth retrying
_TRANSIENT_EMBED_MARKERS = (
    "503",
    "429",
    "unavailable",
    "dns resolution",
    "failed to connect",
    "timeout",
    "temporarily",
    "connection reset",
    "deadline exceeded",
    "resource exhausted",
)


def _is_transient_embed_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(marker in msg for marker in _TRANSIENT_EMBED_MARKERS)


def _call_with_embed_retry(
    fn: Callable[[], T],
    *,
    what: str,
    max_attempts: int = 4,
    base_delay: float = 1.0,
    max_delay: float = 20.0,
) -> T:
    """Retry transient embedding failures with exponential backoff."""
    last_exc: Optional[BaseException] = None
    for attempt in range(1, max_attempts + 1):
        try:
            return fn()
        except Exception as e:
            last_exc = e
            if attempt >= max_attempts or not _is_transient_embed_error(e):
                raise
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            delay += random.uniform(0, min(0.5, delay * 0.25))
            logger.warning(
                "Transient embedding error on %s (attempt %s/%s): %s; retrying in %.1fs",
                what,
                attempt,
                max_attempts,
                e,
                delay,
            )
            time.sleep(delay)
    assert last_exc is not None
    raise last_exc


class EmbeddingProvider(ABC):
    """Abstract interface for text embedding providers."""

    @abstractmethod
    def embed_text(self, text: str) -> List[float]:
        """Generate embedding for a single text.

        Args:
            text: The text to embed

        Returns:
            List of floats representing the embedding vector
        """
        pass

    @abstractmethod
    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        """Generate embeddings for multiple texts efficiently.

        Args:
            texts: List of texts to embed

        Returns:
            List of embedding vectors
        """
        pass

    @abstractmethod
    def get_dimension(self) -> int:
        """Get the dimension of embeddings produced by this provider.

        Returns:
            Dimension of the embedding vectors
        """
        pass


class LangChainEmbeddingProvider(EmbeddingProvider):
    """Embedding provider backed by any LangChain embeddings integration."""

    def __init__(
        self,
        model_name: Optional[str] = None,
        dimension: Optional[int] = None,
        api_key: Optional[str] = None,
        embeddings: Optional[Embeddings] = None,
    ):
        """Initialize the embedding provider.

        Args:
            model_name: ``provider:model``; defaults to ``SPARKY_EMBEDDING_MODEL``
                then ``DEFAULT_EMBEDDING_MODEL``. A bare name is Google GenAI.
            dimension: Output dimension; defaults to ``SPARKY_EMBEDDING_DIM``
                then ``DEFAULT_EMBEDDING_DIM``.
            api_key: API key (if None, the provider's own env var is used)
            embeddings: Pre-built LangChain embeddings, bypassing ``init_embeddings``
        """
        load_dotenv()
        model_name = (
            model_name
            or (os.getenv("SPARKY_EMBEDDING_MODEL") or "").strip()
            or DEFAULT_EMBEDDING_MODEL
        )
        if ":" not in model_name:
            model_name = f"{GOOGLE_EMBEDDING_PROVIDER}:{model_name}"
        self.model_name = model_name
        self.dimension = dimension or int(
            os.getenv("SPARKY_EMBEDDING_DIM") or DEFAULT_EMBEDDING_DIM
        )
        self._embeddings = embeddings or init_embeddings(
            model_name, **self._provider_kwargs(model_name, self.dimension, api_key)
        )

        logger.info(
            "Initialized LangChainEmbeddingProvider with model=%s, dim=%s",
            self.model_name,
            self.dimension,
        )

    @staticmethod
    def _provider_kwargs(
        model_name: str, dimension: int, api_key: Optional[str]
    ) -> dict:
        """Constructor kwargs that request ``dimension`` from each provider."""
        provider = model_name.partition(":")[0]
        kwargs: dict = {}
        if provider == GOOGLE_EMBEDDING_PROVIDER:
            kwargs["task_type"] = "SEMANTIC_SIMILARITY"
            kwargs["output_dimensionality"] = dimension
            if api_key:
                kwargs["google_api_key"] = api_key
        elif provider == "openai":
            kwargs["dimensions"] = dimension
            # Send plain text: OpenAI-compatible gateways don't accept the
            # pre-tokenized input LangChain sends to OpenAI itself.
            kwargs["check_embedding_ctx_length"] = False
            if api_key:
                kwargs["api_key"] = api_key
        elif api_key:
            kwargs["api_key"] = api_key
        return kwargs

    def embed_text(self, text: str) -> List[float]:
        """Generate embedding for a single text.

        Args:
            text: The text to embed

        Returns:
            List of floats representing the embedding vector
        """
        return self.embed_batch([text])[0]

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        """Generate embeddings for multiple texts in one provider call.

        Empty texts, and every text when the provider call fails, get a zero
        vector.

        Args:
            texts: List of texts to embed

        Returns:
            List of embedding vectors
        """
        if not texts:
            return []

        results: List[List[float]] = [[0.0] * self.dimension for _ in texts]
        indices = [i for i, text in enumerate(texts) if text and text.strip()]
        if not indices:
            return results

        try:
            vectors = _call_with_embed_retry(
                lambda: self._embeddings.embed_documents([texts[i] for i in indices]),
                what="embed_batch",
            )
        except Exception as e:
            logger.error(f"Error generating embeddings: {e}", exc_info=True)
            return results

        if len(vectors) != len(indices):
            logger.warning(
                "Embedding provider returned %d vectors for %d texts",
                len(vectors),
                len(indices),
            )
            return results

        for i, vector in zip(indices, vectors):
            results[i] = self._normalize_embedding(list(vector))
        return results

    def get_dimension(self) -> int:
        """Get the dimension of embeddings produced by this provider.

        Returns:
            Dimension of the embedding vectors
        """
        return self.dimension

    @staticmethod
    def _normalize_embedding(embedding: List[float]) -> List[float]:
        """Normalize embedding vector to unit length using pure Python.

        Args:
            embedding: The embedding vector to normalize

        Returns:
            Normalized embedding vector
        """
        # Calculate L2 norm
        norm = math.sqrt(sum(v * v for v in embedding))

        # Return original if norm is zero (avoid division by zero)
        if norm == 0:
            return embedding

        # Normalize by dividing each component by the norm
        return [v / norm for v in embedding]


# Backwards-compatible name from when Gemini was the only embedding provider.
GeminiEmbeddingProvider = LangChainEmbeddingProvider


class EmbeddingManager:
    """Singleton manager for embedding provider instances."""

    _instance: Optional["EmbeddingManager"] = None
    _provider: Optional[EmbeddingProvider] = None

    def __init__(self):
        """Initialize embedding manager (private, use get_instance())."""
        if EmbeddingManager._instance is not None:
            raise RuntimeError("EmbeddingManager is a singleton. Use get_instance()")

    @classmethod
    def get_instance(cls) -> "EmbeddingManager":
        """Get the singleton instance of EmbeddingManager.

        Returns:
            The singleton EmbeddingManager instance
        """
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def get_provider(self) -> EmbeddingProvider:
        """Get the current embedding provider.

        Returns:
            The configured EmbeddingProvider instance

        Raises:
            RuntimeError: If no provider has been set
        """
        if self._provider is None:
            # Default: SPARKY_EMBEDDING_MODEL / DEFAULT_EMBEDDING_MODEL
            self._provider = LangChainEmbeddingProvider()
        return self._provider

    def set_provider(self, provider: EmbeddingProvider) -> None:
        """Set the embedding provider to use.

        Args:
            provider: The EmbeddingProvider instance to use
        """
        self._provider = provider
        logger.info(f"EmbeddingProvider set to {type(provider).__name__}")

    def embed_text(self, text: str) -> List[float]:
        """Convenience method to embed a single text.

        Args:
            text: The text to embed

        Returns:
            List of floats representing the embedding vector
        """
        return self.get_provider().embed_text(text)

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        """Convenience method to embed multiple texts.

        Args:
            texts: List of texts to embed

        Returns:
            List of embedding vectors
        """
        return self.get_provider().embed_batch(texts)

    def get_dimension(self) -> int:
        """Get the dimension of embeddings from the current provider.

        Returns:
            Dimension of the embedding vectors
        """
        return self.get_provider().get_dimension()
