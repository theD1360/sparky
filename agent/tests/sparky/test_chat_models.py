"""Provider-agnostic model naming, catalog rules and embeddings."""

from __future__ import annotations

from typing import List

import pytest
from langchain_core.embeddings import Embeddings

from database.embeddings import LangChainEmbeddingProvider
from services import model_catalog
from sparky.chat_models import create_chat_model, default_agent_model, split_model_name
from sparky.providers import LangChainProvider, ProviderConfig


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in (
        "SPARKY_MODEL_PROVIDER",
        "AGENT_MODEL",
        "GOOGLE_API_KEY",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_API_BASE",
        "SPARKY_SUMMARY_MODEL",
        "SPARKY_MODEL_CONTEXT_WINDOW",
        "SPARKY_EMBEDDING_MODEL",
        "SPARKY_EMBEDDING_DIM",
    ):
        monkeypatch.delenv(var, raising=False)
    # Keep the developer's real .env out of the tests.
    monkeypatch.setattr(
        "sparky.providers.langchain_provider.load_dotenv", lambda *a, **k: False
    )
    monkeypatch.setattr("database.embeddings.load_dotenv", lambda *a, **k: False)


@pytest.mark.parametrize(
    "name, expected",
    [
        ("gemini-2.5-flash", ("google_genai", "gemini-2.5-flash")),
        ("google_genai:gemini-2.5-pro", ("google_genai", "gemini-2.5-pro")),
        ("openai:gemini/gemini-2.5-flash", ("openai", "gemini/gemini-2.5-flash")),
        ("openai:auto", ("openai", "auto")),
        ("llama3:8b", (None, "llama3:8b")),  # colon, but not a provider prefix
        ("auto", (None, "auto")),
    ],
)
def test_split_model_name(name, expected):
    assert split_model_name(name) == expected


def test_bare_name_uses_env_provider(monkeypatch):
    monkeypatch.setenv("SPARKY_MODEL_PROVIDER", "openai")
    assert split_model_name("auto") == ("openai", "auto")
    # An explicit prefix still wins.
    assert split_model_name("anthropic:claude-x") == ("anthropic", "claude-x")


def test_default_agent_model(monkeypatch):
    assert default_agent_model() == "gemini-2.5-flash"
    monkeypatch.setenv("AGENT_MODEL", "openai:auto")
    assert default_agent_model() == "openai:auto"


def test_create_chat_model_per_provider():
    google = create_chat_model("gemini-2.5-flash", api_key="k", temperature=0.2)
    assert type(google).__name__ == "ChatGoogleGenerativeAI"

    gateway = create_chat_model(
        "openai:gemini/gemini-2.5-flash", api_key="k", base_url="http://omniroute:20128/v1"
    )
    assert type(gateway).__name__ == "ChatOpenAI"
    assert gateway.model_name == "gemini/gemini-2.5-flash"
    assert str(gateway.openai_api_base) == "http://omniroute:20128/v1"


def test_provider_configure_checks_the_right_key(monkeypatch):
    with pytest.raises(ValueError, match="GOOGLE_API_KEY"):
        LangChainProvider(ProviderConfig(model_name="gemini-2.5-flash")).configure()
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        LangChainProvider(ProviderConfig(model_name="openai:auto")).configure()

    monkeypatch.setenv("OPENAI_API_KEY", "omni-key")
    provider = LangChainProvider(ProviderConfig(model_name="openai:auto"))
    provider.configure()
    assert provider.config.api_key == "omni-key"


def test_summary_model_and_context_window(monkeypatch):
    gemini = LangChainProvider(ProviderConfig(model_name="gemini-2.5-pro", api_key="k"))
    assert gemini._summary_model_name() == "google_genai:gemini-2.5-flash"
    gemini.initialize_model()
    assert gemini.get_model_context_window() == 1_048_576  # from the model profile

    gateway = LangChainProvider(ProviderConfig(model_name="openai:auto", api_key="k"))
    assert gateway._summary_model_name() == "openai:auto"
    gateway.initialize_model()
    assert gateway.get_model_context_window() == 128_000  # unknown model default
    monkeypatch.setenv("SPARKY_MODEL_CONTEXT_WINDOW", "200000")
    assert gateway.get_model_context_window() == 200_000
    monkeypatch.setenv("SPARKY_SUMMARY_MODEL", "openai:small")
    assert gateway._summary_model_name() == "openai:small"


def test_is_allowed_model():
    assert model_catalog.is_allowed_model("gemini-2.5-pro")
    assert model_catalog.is_allowed_model("openai:gemini/gemini-2.5-flash")
    assert not model_catalog.is_allowed_model("not-a-provider:thing")
    assert not model_catalog.is_allowed_model("some-random-model")
    assert not model_catalog.is_allowed_model("")


def test_catalog_merges_configured_sources(monkeypatch):
    monkeypatch.setenv("AGENT_MODEL", "openai:auto")
    monkeypatch.setenv("GOOGLE_API_KEY", "g")
    monkeypatch.setattr(
        model_catalog,
        "list_google_models",
        lambda: [{"id": "gemini-9", "display_name": "G9", "description": ""}],
    )
    monkeypatch.setattr(
        model_catalog,
        "list_openai_compatible_models",
        lambda: [{"id": "openai:auto", "display_name": "auto", "description": ""}],
    )
    models = model_catalog.list_available_models()
    ids = [m["id"] for m in models]
    assert ids[:3] == ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"]
    assert {"gemini-9", "openai:auto"} <= set(ids)
    assert [m["id"] for m in models if m["is_default"]] == ["openai:auto"]


def test_catalog_survives_listing_failures(monkeypatch):
    def boom():
        raise RuntimeError("down")

    monkeypatch.setenv("AGENT_MODEL", "openai:auto")
    monkeypatch.setattr(model_catalog, "list_google_models", boom)
    monkeypatch.setattr(model_catalog, "list_openai_compatible_models", boom)
    # No Google key: only the configured default is offered.
    assert [m["id"] for m in model_catalog.list_available_models()] == ["openai:auto"]


class _FakeEmbeddings(Embeddings):
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.seen: List[List[str]] = []

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        if self.fail:
            raise ValueError("bad request")
        self.seen.append(texts)
        return [[3.0, 4.0] for _ in texts]

    def embed_query(self, text: str) -> List[float]:
        return self.embed_documents([text])[0]


def test_embedding_provider_normalizes_and_skips_empty_texts():
    fake = _FakeEmbeddings()
    provider = LangChainEmbeddingProvider(
        model_name="openai:text-embedding-3-small", dimension=2, embeddings=fake
    )
    assert provider.embed_batch(["a", "  ", "b"]) == [[0.6, 0.8], [0.0, 0.0], [0.6, 0.8]]
    assert fake.seen == [["a", "b"]]
    assert provider.embed_text("a") == [0.6, 0.8]
    assert provider.embed_text("") == [0.0, 0.0]
    assert provider.get_dimension() == 2


def test_embedding_provider_returns_zero_vectors_on_error():
    provider = LangChainEmbeddingProvider(
        model_name="openai:x", dimension=2, embeddings=_FakeEmbeddings(fail=True)
    )
    assert provider.embed_batch(["a", "b"]) == [[0.0, 0.0], [0.0, 0.0]]


def test_embedding_provider_kwargs_request_the_dimension():
    kwargs = LangChainEmbeddingProvider._provider_kwargs
    assert kwargs("google_genai:gemini-embedding-001", 768, "k") == {
        "task_type": "SEMANTIC_SIMILARITY",
        "output_dimensionality": 768,
        "google_api_key": "k",
    }
    assert kwargs("openai:text-embedding-3-small", 768, None) == {
        "dimensions": 768,
        "check_embedding_ctx_length": False,
    }
    # Default model keeps the pre-migration Gemini vectors comparable.
    default = LangChainEmbeddingProvider(api_key="k")
    assert default.model_name == "google_genai:gemini-embedding-001"
    assert default.dimension == 768
    assert type(default._embeddings).__name__ == "GoogleGenerativeAIEmbeddings"


def test_summarization_works_for_model_without_profile():
    """Gateway aliases have no LangChain profile; fractional triggers still need one."""
    from langchain_core.tools import tool

    @tool
    def ping() -> str:
        """Ping."""
        return "pong"

    provider = LangChainProvider(ProviderConfig(model_name="openai:auto", api_key="k"))
    agent, _ = provider.initialize_model(
        langchain_tools=[ping], summary_token_threshold=0.85
    )
    assert agent is provider.agent
    assert provider.model.profile["max_input_tokens"] == 128_000
