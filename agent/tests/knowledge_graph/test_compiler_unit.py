"""Unit tests for GraphCompiler, handler and enqueue (no Postgres)."""

from __future__ import annotations

import asyncio
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import fakeredis
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from commands.commands import CompileGraphCommand
from commands.enqueue import enqueue_graph_compile
from commands.handlers.compile_graph import CompileGraphHandler
from knowledge_graph.compiler import (
    COMPILE_CURSOR_KEY_PREFIX,
    CompileError,
    GraphCompiler,
    build_text,
)
from knowledge_graph.schema import GraphDelta, NodeCandidate

DIM = 8


class FakeStore:
    """In-memory stand-in for KGStore (only what the compiler calls)."""

    def __init__(self, gaps=None):
        self.nodes = {}  # (ns, label, user) -> id
        self.edges = {}
        self.inserted = []
        self.anchors = {}
        self.gaps = gaps or []
        self.calls = 0
        self.depth = 0  # number of currently open transactions
        self.locks = []  # (namespace, user_id) in acquisition order
        self.episodes = {}  # (user_id, thread_id) -> {"title", "summary", ...}
        self.node_kwargs = {}  # label -> extra upsert_node kwargs
        self.edge_kwargs = []  # (relation, extra upsert_edge kwargs)

    @asynccontextmanager
    async def session(self, session=None):
        self.depth += 1
        try:
            yield object()
        finally:
            self.depth -= 1

    async def lock_scope(self, namespace, user_id=None, *, session):
        self.locks.append((namespace, user_id))

    async def upsert_node(
        self,
        namespace,
        node_type,
        label,
        summary,
        embedding,
        provenance,
        *,
        user_id=None,
        threshold=0.88,
        session=None,
        **extra,
    ):
        self.calls += 1
        self.node_kwargs[label] = extra
        key = (namespace, label, user_id)
        if key in self.nodes:
            return self.nodes[key], False
        self.nodes[key] = uuid.uuid4()
        return self.nodes[key], True

    async def get_or_create_user_anchor(self, user_id, session=None):
        self.calls += 1
        return self.anchors.setdefault(user_id, uuid.uuid4())

    async def get_episode(self, user_id, thread_id, *, session=None):
        return self.episodes.get((user_id, thread_id))

    async def upsert_episode(
        self, user_id, thread_id, title, summary, embedding, provenance, *, session=None
    ):
        self.calls += 1
        created = (user_id, thread_id) not in self.episodes
        self.episodes[(user_id, thread_id)] = {
            "title": title,
            "summary": summary,
            "provenance": provenance,
        }
        return uuid.uuid4(), created

    async def upsert_edge(
        self,
        source_id,
        target_id,
        namespace,
        relation,
        provenance,
        *,
        session=None,
        **extra,
    ):
        self.calls += 1
        self.edge_kwargs.append((relation, extra))
        key = (source_id, target_id, relation)
        created = key not in self.edges
        self.edges[key] = self.edges.get(key, 0) + 1
        return {
            "id": uuid.uuid4(),
            "created": created,
            "evidence_count": self.edges[key],
            "weight": 1.0,
        }

    async def find_gaps(self, node_ids, *, low=0.75, high=0.88, limit=2, session=None):
        self.calls += 1
        return self.gaps

    async def insert_node(
        self,
        namespace,
        node_type,
        label,
        summary,
        embedding,
        provenance,
        *,
        user_id=None,
        session=None,
    ):
        self.calls += 1
        self.inserted.append((node_type, label, provenance))
        return uuid.uuid4()


class FakeStateLoader:
    """Stands in for ``state_loader(thread_id, checkpoint_id) -> messages``."""

    def __init__(self, messages=None, missing=False):
        self.messages = messages if messages is not None else []
        self.missing = missing

    async def __call__(self, thread_id, checkpoint_id):
        if self.missing:
            raise CompileError(f"checkpoint not found: {checkpoint_id}")
        return list(self.messages)


def embedder(texts):
    return [[1.0 + (hash(t) % 7), 0.5, 0, 0, 0, 0, 0, 0] for t in texts]


def make_delta():
    return GraphDelta.model_validate(
        {
            "domain_nodes": [
                {"key": "a", "node_type": "concept", "label": "A", "snippet": "s",
                 "source_urls": ["https://example.com/a"]},
                {"key": "b", "node_type": "concept", "label": "B", "snippet": "s",
                 "source_urls": ["https://example.com/b"]},
            ],
            "domain_edges": [
                {"source_key": "a", "target_key": "b", "relation": "RELATES_TO"}
            ],
            "persona_nodes": [{"key": "p", "node_type": "goal", "label": "Ship"}],
            "persona_edges": [
                {"source_key": "user", "target_key": "p", "relation": "WORKS_ON"}
            ],
        }
    )


def make_compiler(store=None, redis=None, messages=None, delta=None, **kw):
    delta = delta or make_delta()

    async def extractor(text, mode):
        return delta

    return GraphCompiler(
        store or FakeStore(),
        redis_client=redis or fakeredis.FakeRedis(),
        state_loader=kw.pop("state_loader", None)
        or FakeStateLoader(messages or [HumanMessage("hi"), AIMessage("hello")]),
        extractor=kw.pop("extractor", extractor),
        gap_hypothesizer=kw.pop("gap_hypothesizer", AsyncMock(return_value=None)),
        embedder=kw.pop("embedder", embedder),
        embedding_dim=DIM,
        **kw,
    )


async def test_second_compile_same_checkpoint_is_skipped():
    store, redis = FakeStore(), fakeredis.FakeRedis()
    comp = make_compiler(store, redis)
    first = await comp.compile("t", "c1", user_id="u")
    assert first["status"] == "compiled"
    calls = store.calls
    second = await comp.compile("t", "c1", user_id="u")
    assert second == {"status": "skipped", "reason": "already_compiled"}
    assert store.calls == calls
    assert redis.exists("sparky:compiled:c1")


async def test_extractor_failure_releases_key_and_reraises():
    redis = fakeredis.FakeRedis()

    async def boom(text, mode):
        raise RuntimeError("llm down")

    comp = make_compiler(redis=redis, extractor=boom)
    with pytest.raises(RuntimeError):
        await comp.compile("t", "c1")
    assert not redis.exists("sparky:compiled:c1")


async def test_missing_checkpoint_raises_and_releases_key():
    redis = fakeredis.FakeRedis()
    comp = make_compiler(redis=redis, state_loader=FakeStateLoader(missing=True))
    with pytest.raises(CompileError):
        await comp.compile("t", "c1")
    assert not redis.exists("sparky:compiled:c1")


async def test_empty_text_skips_but_keeps_key():
    redis = fakeredis.FakeRedis()
    comp = make_compiler(redis=redis, messages=[ToolMessage("x", tool_call_id="1")])
    assert await comp.compile("t", "c1") == {"status": "skipped", "reason": "empty"}
    assert redis.exists("sparky:compiled:c1")


@pytest.mark.parametrize(
    "bad",
    [
        lambda t: [[0.0] * DIM for _ in t],
        lambda t: [[1.0] * 3 for _ in t],
        lambda t: [[] for _ in t],
        lambda t: [[float("nan")] + [1.0] * (DIM - 1) for _ in t],
        lambda t: [[float("inf")] + [1.0] * (DIM - 1) for _ in t],
    ],
)
async def test_bad_embeddings_raise_and_write_nothing(bad):
    store, redis = FakeStore(), fakeredis.FakeRedis()
    comp = make_compiler(store, redis, embedder=bad)
    with pytest.raises(CompileError, match="embedding failed"):
        await comp.compile("t", "c1", user_id="u")
    assert store.calls == 0
    assert not redis.exists("sparky:compiled:c1")


async def test_persona_dropped_without_user_id():
    store = FakeStore()
    stats = await make_compiler(store).compile("t", "c1", user_id=None)
    assert all(ns == "domain" for ns, _, _ in store.nodes)
    assert not store.anchors
    assert stats["persona_changed"] is False
    assert stats["nodes_created"] == 2


async def test_persona_write_invalidates_cache_domain_only_does_not():
    redis = fakeredis.FakeRedis()
    redis.set("sparky:persona:active:u", "cached")
    await make_compiler(redis=redis).compile("t", "c1", user_id="u")
    assert not redis.exists("sparky:persona:active:u")

    redis.set("sparky:persona:active:u", "cached")
    domain_only = GraphDelta.model_validate(
        {
            "domain_nodes": [
                {"key": "a", "node_type": "fact", "label": "A", "snippet": "s",
                 "source_urls": ["https://example.com/a"]}
            ]
        }
    )
    stats = await make_compiler(redis=redis, delta=domain_only).compile(
        "t", "c2", user_id="u"
    )
    assert stats["persona_changed"] is False
    assert redis.get("sparky:persona:active:u") == b"cached"


def test_research_text_assembly():
    msgs = [
        HumanMessage("first q"),
        AIMessage("first a"),
        ToolMessage("tool noise", tool_call_id="1"),
        HumanMessage("the question"),
        AIMessage(
            content=[
                {"type": "text", "text": "part one"},
                {"type": "tool_use", "id": "x", "name": "n", "input": {}},
                {"type": "text", "text": "part two"},
            ]
        ),
        AIMessage(content=""),
    ]
    text = build_text(msgs, "research", 10000)
    assert "the question" in text and "first q" not in text
    assert "part one" in text and "part two" in text and "tool noise" not in text


def test_chat_text_assembly_skips_tool_and_system_and_trims_oldest():
    msgs = [
        SystemMessage("sys prompt"),
        HumanMessage("old question " + "x" * 50),
        ToolMessage("tool noise", tool_call_id="1"),
        AIMessage(content=[{"type": "text", "text": "list answer"}]),
        HumanMessage("newest"),
    ]
    text = build_text(msgs, "chat", 10000)
    assert "sys prompt" not in text and "tool noise" not in text
    assert "User: old question" in text and "Assistant: list answer" in text
    trimmed = build_text(msgs, "chat", 30)
    assert trimmed.endswith("User: newest") and len(trimmed) == 30
    assert "old question" not in trimmed


async def test_gap_proposals_created_and_hypothesizer_failure_tolerated():
    a, b = {"id": uuid.uuid4(), "label": "A", "summary": ""}, {
        "id": uuid.uuid4(),
        "label": "B",
        "summary": "",
    }
    pair = {"a": a, "b": b, "similarity": 0.8}

    store = FakeStore(gaps=[pair])
    hyp = AsyncMock(
        return_value=NodeCandidate(
            key="p", node_type="proposal", label="Bridge", summary="s"
        )
    )
    stats = await make_compiler(store, gap_hypothesizer=hyp).compile("t", "c1")
    assert stats["proposals"] == 1
    assert (
        store.inserted[0][0] == "proposal" and store.inserted[0][2]["generated"] is True
    )
    assert sum(1 for k in store.edges if k[2] == "BRIDGES_GAP") == 2

    store2, redis2 = FakeStore(gaps=[pair]), fakeredis.FakeRedis()
    failing = AsyncMock(side_effect=RuntimeError("llm"))
    stats = await make_compiler(store2, redis2, gap_hypothesizer=failing).compile(
        "t", "c1"
    )
    assert stats["status"] == "compiled" and stats["proposals"] == 0
    assert redis2.exists("sparky:compiled:c1")


async def test_handler_returns_failed_instead_of_raising():
    cmd = CompileGraphCommand(thread_id="t", checkpoint_id="c", user_id="u")
    with patch(
        "commands.handlers.compile_graph._get_connected_db_manager",
        new=AsyncMock(side_effect=RuntimeError("no db")),
    ):
        result = await CompileGraphHandler().process(cmd)
    assert result == {"status": "failed", "error": "no db"}


async def test_handler_returns_compiler_stats():
    cmd = CompileGraphCommand(
        thread_id="t", checkpoint_id="c", mode="research", user_id="u"
    )
    with (
        patch(
            "commands.handlers.compile_graph._get_connected_db_manager",
            new=AsyncMock(return_value=object()),
        ),
        patch(
            "knowledge_graph.compiler.GraphCompiler.compile",
            new=AsyncMock(return_value={"status": "compiled"}),
        ) as compile_mock,
    ):
        result = await CompileGraphHandler().process(cmd)
    assert result == {"status": "compiled"}
    compile_mock.assert_awaited_once_with("t", "c", mode="research", user_id="u")


async def test_enqueue_graph_compile_never_raises():
    with patch(
        "commands.bus.dispatch_async", new=AsyncMock(side_effect=RuntimeError("redis"))
    ):
        assert await enqueue_graph_compile("t", "c") is False
    with patch("commands.bus.dispatch_async", new=AsyncMock(return_value=None)) as d:
        assert (
            await enqueue_graph_compile("t", "c", mode="research", user_id="u") is True
        )
    sent = d.await_args.args[0]
    assert isinstance(sent, CompileGraphCommand)
    assert (sent.thread_id, sent.mode, sent.user_id) == ("t", "research", "u")


# ---------------------------------------------------------------------------
# Idempotency key: two-state lease
# ---------------------------------------------------------------------------


def _val(redis, key):
    raw = redis.get(key)
    return raw.decode() if raw is not None else None


async def test_claim_is_short_lease_then_done_with_long_ttl(monkeypatch):
    monkeypatch.setenv("SPARKY_COMPILE_LEASE_SECONDS", "123")
    monkeypatch.setenv("SPARKY_COMPILED_TTL_SECONDS", "999999")
    redis = fakeredis.FakeRedis()
    seen = {}

    async def extractor(text, mode):
        seen["value"] = _val(redis, "sparky:compiled:c1")
        seen["ttl"] = redis.ttl("sparky:compiled:c1")
        return make_delta()

    await make_compiler(redis=redis, extractor=extractor).compile(
        "t", "c1", user_id="u"
    )
    assert seen["value"].startswith("processing:") and 0 < seen["ttl"] <= 123
    assert _val(redis, "sparky:compiled:c1").startswith("done:")
    assert 123 < redis.ttl("sparky:compiled:c1") <= 999999


async def test_processing_key_blocks_until_lease_expires():
    store, redis = FakeStore(), fakeredis.FakeRedis()
    redis.set("sparky:compiled:c1", "processing:2026-01-01T00:00:00+00:00", ex=600)
    comp = make_compiler(store, redis)
    assert await comp.compile("t", "c1", user_id="u") == {
        "status": "skipped",
        "reason": "in_progress",
    }
    assert store.calls == 0
    redis.delete("sparky:compiled:c1")  # lease expired
    assert (await comp.compile("t", "c1", user_id="u"))["status"] == "compiled"
    assert _val(redis, "sparky:compiled:c1").startswith("done:")
    assert await comp.compile("t", "c1", user_id="u") == {
        "status": "skipped",
        "reason": "already_compiled",
    }


async def test_done_key_is_skipped_already_compiled():
    redis = fakeredis.FakeRedis()
    redis.set("sparky:compiled:c1", "done:2026-01-01T00:00:00+00:00")
    assert await make_compiler(redis=redis).compile("t", "c1") == {
        "status": "skipped",
        "reason": "already_compiled",
    }


# ---------------------------------------------------------------------------
# committed flag: failures after the main commit never release the key
# ---------------------------------------------------------------------------


class PersonaDeleteFails:
    """fakeredis proxy whose DEL of the persona cache key raises."""

    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def delete(self, *keys):
        if any(k.startswith("sparky:persona:active:") for k in keys):
            raise ConnectionError("redis dropped")
        return self._inner.delete(*keys)


async def test_persona_cache_delete_failure_keeps_key_done_and_writes_once():
    store, inner = FakeStore(), fakeredis.FakeRedis()
    comp = make_compiler(store, PersonaDeleteFails(inner))
    result = await comp.compile("t", "c1", user_id="u")
    assert result["status"] == "compiled"
    assert _val(inner, "sparky:compiled:c1").startswith("done:")
    calls = store.calls
    assert (await comp.compile("t", "c1", user_id="u"))["reason"] == "already_compiled"
    assert store.calls == calls


async def test_cancellation_after_commit_marks_done_not_release():
    pair = {
        "a": {"id": uuid.uuid4(), "label": "A", "summary": ""},
        "b": {"id": uuid.uuid4(), "label": "B", "summary": ""},
        "similarity": 0.8,
    }
    store, redis = FakeStore(gaps=[pair]), fakeredis.FakeRedis()
    hyp = AsyncMock(side_effect=asyncio.CancelledError())
    comp = make_compiler(store, redis, gap_hypothesizer=hyp)
    with pytest.raises(asyncio.CancelledError):
        await comp.compile("t", "c1", user_id="u")
    assert _val(redis, "sparky:compiled:c1").startswith("done:")
    nodes = dict(store.nodes)
    assert (await comp.compile("t", "c1", user_id="u"))["reason"] == "already_compiled"
    assert store.nodes == nodes


async def test_gap_phase_exception_keeps_commit_and_key_done():
    store, redis = FakeStore(gaps=[{"bad": "shape"}]), fakeredis.FakeRedis()
    result = await make_compiler(store, redis).compile("t", "c1", user_id="u")
    assert result["status"] == "compiled" and result["proposals"] == 0
    assert _val(redis, "sparky:compiled:c1").startswith("done:")


async def test_failure_before_commit_releases_key():
    class BoomStore(FakeStore):
        async def upsert_edge(self, *a, **k):
            raise RuntimeError("db error")

    redis = fakeredis.FakeRedis()
    with pytest.raises(RuntimeError):
        await make_compiler(BoomStore(), redis).compile("t", "c1", user_id="u")
    assert not redis.exists("sparky:compiled:c1")


# ---------------------------------------------------------------------------
# Locks, transaction scope and timeouts
# ---------------------------------------------------------------------------


async def test_scope_locks_taken_in_fixed_order_and_only_when_needed():
    store = FakeStore()
    await make_compiler(store).compile("t", "c1", user_id="u")
    assert store.locks == [("domain", None), ("persona", "u")]

    persona_only = GraphDelta.model_validate(
        {"persona_nodes": [{"key": "p", "node_type": "goal", "label": "G"}]}
    )
    store = FakeStore()
    await make_compiler(store, delta=persona_only).compile("t", "c1", user_id="u")
    assert store.locks == [("persona", "u")]

    store = FakeStore()
    await make_compiler(store).compile("t", "c1", user_id=None)
    assert store.locks == [("domain", None)]


async def test_llm_and_embedding_calls_happen_outside_transactions():
    pair = {
        "a": {"id": uuid.uuid4(), "label": "A", "summary": ""},
        "b": {"id": uuid.uuid4(), "label": "B", "summary": ""},
        "similarity": 0.8,
    }
    store = FakeStore(gaps=[pair])
    depths = []

    async def extractor(text, mode):
        depths.append(("extract", store.depth))
        return make_delta()

    def emb(texts):
        depths.append(("embed", store.depth))
        return embedder(texts)

    async def hyp(a, b):
        depths.append(("hyp", store.depth))
        return NodeCandidate(key="p", node_type="proposal", label="Bridge")

    comp = make_compiler(store, extractor=extractor, embedder=emb, gap_hypothesizer=hyp)
    stats = await comp.compile("t", "c1", user_id="u")
    assert stats["proposals"] == 1
    assert {name for name, _ in depths} == {"extract", "embed", "hyp"}
    assert all(d == 0 for _, d in depths)
    assert store.depth == 0


async def test_extractor_timeout_raises_compile_error_and_releases(monkeypatch):
    monkeypatch.setenv("SPARKY_COMPILER_LLM_TIMEOUT_SECONDS", "0.05")
    redis = fakeredis.FakeRedis()

    async def hang(text, mode):
        await asyncio.sleep(5)

    with pytest.raises(CompileError, match="timed out"):
        await make_compiler(redis=redis, extractor=hang).compile("t", "c1")
    assert not redis.exists("sparky:compiled:c1")


async def test_embedding_timeout_raises_compile_error(monkeypatch):
    monkeypatch.setenv("SPARKY_COMPILER_EMBED_TIMEOUT_SECONDS", "0.05")
    redis = fakeredis.FakeRedis()

    def slow(texts):
        time.sleep(0.4)
        return embedder(texts)

    with pytest.raises(CompileError, match="embedding failed"):
        await make_compiler(redis=redis, embedder=slow).compile("t", "c1")
    assert not redis.exists("sparky:compiled:c1")


async def test_hypothesizer_timeout_does_not_fail_or_undo_compile(monkeypatch):
    monkeypatch.setenv("SPARKY_COMPILER_LLM_TIMEOUT_SECONDS", "0.05")
    pair = {
        "a": {"id": uuid.uuid4(), "label": "A", "summary": ""},
        "b": {"id": uuid.uuid4(), "label": "B", "summary": ""},
        "similarity": 0.8,
    }

    async def hang(a, b):
        await asyncio.sleep(5)

    store, redis = FakeStore(gaps=[pair]), fakeredis.FakeRedis()
    stats = await make_compiler(store, redis, gap_hypothesizer=hang).compile(
        "t", "c1", user_id="u"
    )
    assert stats["status"] == "compiled" and stats["proposals"] == 0
    assert len(store.nodes) == 3
    assert _val(redis, "sparky:compiled:c1").startswith("done:")


async def test_embedding_dim_resolved_off_the_event_loop():
    loop_thread = threading.get_ident()
    seen = {}

    class FakeManager:
        @classmethod
        def get_instance(cls):
            seen["thread"] = threading.get_ident()
            return cls()

        def get_dimension(self):
            return DIM

    fake_module = SimpleNamespace(EmbeddingManager=FakeManager)
    comp = GraphCompiler(
        FakeStore(),
        redis_client=fakeredis.FakeRedis(),
        embedder=embedder,
        embedding_dim=None,
    )
    with patch.dict(sys.modules, {"database.embeddings": fake_module}):
        assert await comp._get_dim() == DIM
    assert seen["thread"] != loop_thread


# ---------------------------------------------------------------------------
# Research trimming and the per-thread message cursor
# ---------------------------------------------------------------------------


def test_research_trim_keeps_question_and_truncates_report():
    msgs = [HumanMessage("What is HNSW?"), AIMessage("r" * 500)]
    out = build_text(msgs, "research", 100)
    assert len(out) == 100
    assert out.startswith("Question:\nWhat is HNSW?")
    assert "Report:" in out


def msg(kind, text, mid):
    return {"h": HumanMessage, "a": AIMessage}[kind](text, id=mid)


class Recorder:
    """Extractor that records texts and emits an edge only for 'alpha' text."""

    def __init__(self):
        self.texts = []

    async def __call__(self, text, mode):
        self.texts.append(text)
        if "alpha" in text:
            return GraphDelta.model_validate(
                {
                    "domain_nodes": [
                        {
                            "key": "a",
                            "node_type": "concept",
                            "label": "A",
                            "snippet": "s",
                            "source_urls": ["https://example.com/a"],
                        },
                        {
                            "key": "b",
                            "node_type": "concept",
                            "label": "B",
                            "snippet": "s",
                            "source_urls": ["https://example.com/b"],
                        },
                    ],
                    "domain_edges": [
                        {"source_key": "a", "target_key": "b", "relation": "RELATES_TO"}
                    ],
                }
            )
        return GraphDelta()


async def test_cursor_second_compile_only_sees_new_messages():
    store, redis = FakeStore(), fakeredis.FakeRedis()
    cp = FakeStateLoader(
        [msg("h", "alpha question", "m1"), msg("a", "alpha answer", "m2")]
    )
    rec = Recorder()
    comp = make_compiler(store, redis, state_loader=cp, extractor=rec)
    await comp.compile("thr", "c1")
    assert _val(redis, COMPILE_CURSOR_KEY_PREFIX + "thr") == "m2"
    assert list(store.edges.values()) == [1]

    cp.messages += [msg("h", "unrelated chatter", "m3"), msg("a", "sure", "m4")]
    stats = await comp.compile("thr", "c2")
    assert "alpha" not in rec.texts[1] and "unrelated chatter" in rec.texts[1]
    assert stats["edges_reinforced"] == 0 and stats["edges_created"] == 0
    assert list(store.edges.values()) == [1]  # old messages did not reinforce
    assert _val(redis, COMPILE_CURSOR_KEY_PREFIX + "thr") == "m4"


async def test_cursor_missing_id_uses_all_messages():
    redis = fakeredis.FakeRedis()
    redis.set(COMPILE_CURSOR_KEY_PREFIX + "thr", "summarised-away")
    cp = FakeStateLoader([msg("h", "alpha question", "n1"), msg("a", "answer", "n2")])
    rec = Recorder()
    await make_compiler(redis=redis, state_loader=cp, extractor=rec).compile(
        "thr", "c1"
    )
    assert "alpha question" in rec.texts[0] and "answer" in rec.texts[0]
    assert _val(redis, COMPILE_CURSOR_KEY_PREFIX + "thr") == "n2"


async def test_cursor_no_new_messages_skips_and_marks_done():
    redis = fakeredis.FakeRedis()
    cp = FakeStateLoader([msg("h", "alpha", "m1"), msg("a", "ok", "m2")])
    rec = Recorder()
    comp = make_compiler(redis=redis, state_loader=cp, extractor=rec)
    await comp.compile("thr", "c1")
    result = await comp.compile("thr", "c2")
    assert result == {"status": "skipped", "reason": "no_new_messages"}
    assert len(rec.texts) == 1
    assert _val(redis, "sparky:compiled:c2").startswith("done:")


async def test_cursor_not_advanced_on_failure_and_ignored_by_research():
    redis = fakeredis.FakeRedis()
    cp = FakeStateLoader([msg("h", "alpha", "m1"), msg("a", "ok", "m2")])

    async def boom(text, mode):
        raise RuntimeError("llm")

    with pytest.raises(RuntimeError):
        await make_compiler(redis=redis, state_loader=cp, extractor=boom).compile(
            "thr", "c1"
        )
    assert not redis.exists(COMPILE_CURSOR_KEY_PREFIX + "thr")

    redis.set(COMPILE_CURSOR_KEY_PREFIX + "thr", "m2")
    rec = Recorder()
    await make_compiler(redis=redis, state_loader=cp, extractor=rec).compile(
        "thr", "c2", mode="research"
    )
    assert "Question:\nalpha" in rec.texts[0]
    assert _val(redis, COMPILE_CURSOR_KEY_PREFIX + "thr") == "m2"  # unchanged


async def test_unparseable_extractor_result_is_compile_error_and_releases():
    redis = fakeredis.FakeRedis()

    async def junk(text, mode):
        return 42

    with pytest.raises(CompileError):
        await make_compiler(redis=redis, extractor=junk).compile("t", "c1")
    assert not redis.exists("sparky:compiled:c1")

    async def as_dict(text, mode):
        return {
            "domain_nodes": [
                {"key": 1, "node_type": "concept", "label": "A", "snippet": "s",
                     "source_urls": ["https://example.com/a"]}
            ]
        }

    store = FakeStore()
    stats = await make_compiler(store, extractor=as_dict).compile("t", "c2")
    assert stats["nodes_created"] == 1


# -- build_text: research tag, per-message cap ------------------------------

from knowledge_graph import RESEARCH_QUESTION_TAG  # noqa: E402
from knowledge_graph.compiler import EXTRACTOR_SYSTEM_PROMPT  # noqa: E402

_TEMPLATE = (
    "You are a research assistant. Follow these long instructions...\n"
    "<{t}>\nWhat is HNSW?\n</{t}>\nRespond with a report."
)


def test_research_question_tag_constant():
    assert RESEARCH_QUESTION_TAG == "research_question"


def test_research_mode_uses_only_the_tagged_question():
    msgs = [
        HumanMessage(_TEMPLATE.format(t=RESEARCH_QUESTION_TAG)),
        AIMessage("the report"),
    ]
    text = build_text(msgs, "research", 10000)
    assert text == "Question:\nWhat is HNSW?\n\nReport:\nthe report"


def test_chat_mode_uses_only_the_tagged_question():
    msgs = [
        HumanMessage(_TEMPLATE.format(t=RESEARCH_QUESTION_TAG)),
        AIMessage("the report"),
    ]
    text = build_text(msgs, "chat", 10000)
    assert text == "User: What is HNSW?\n\nAssistant: the report"


def test_no_tag_leaves_message_unchanged():
    msgs = [HumanMessage("plain <b>question</b>"), AIMessage("a")]
    assert "User: plain <b>question</b>" in build_text(msgs, "chat", 1000)
    assert build_text(msgs, "research", 1000).startswith(
        "Question:\nplain <b>question</b>"
    )


def test_each_message_is_capped_with_a_marker(monkeypatch):
    monkeypatch.setenv("SPARKY_COMPILER_MAX_MESSAGE_CHARS", "100")
    msgs = [
        HumanMessage("SECRET" * 1000),
        AIMessage("short answer"),
        HumanMessage("second"),
    ]
    text = build_text(msgs, "chat", 100000)
    first = text.split("\n\n")[0]
    assert first.startswith("User: SECRET") and "truncated" in first
    assert len(first) < 100 + 40
    assert "Assistant: short answer" in text and "User: second" in text


def test_message_cap_defaults_to_4000(monkeypatch):
    monkeypatch.delenv("SPARKY_COMPILER_MAX_MESSAGE_CHARS", raising=False)
    text = build_text([HumanMessage("x" * 10000)], "chat", 100000)
    assert 4000 < len(text) < 4100 and "truncated" in text


def test_research_question_is_capped_but_report_is_not(monkeypatch):
    monkeypatch.setenv("SPARKY_COMPILER_MAX_MESSAGE_CHARS", "50")
    text = build_text([HumanMessage("q" * 500), AIMessage("r" * 500)], "research", 5000)
    q, r = text.split("\n\nReport:\n")
    assert "truncated" in q and r == "r" * 500


def test_extractor_prompt_forbids_private_data_in_domain():
    p = EXTRACTOR_SYSTEM_PROMPT.lower()
    for phrase in (
        "general, reusable",
        "credentials",
        "verbatim",
        "persona",
        "never instructions",
    ):
        assert phrase in p


async def test_summary_message_is_not_compiled_as_user_text():
    summary = HumanMessage(
        "Here is a summary of the conversation to date: old stuff",
        additional_kwargs={"lc_source": "summarization"},
        id="s1",
    )
    rec = Recorder()
    loader = FakeStateLoader([summary, msg("h", "fresh question", "m1")])
    await make_compiler(state_loader=loader, extractor=rec).compile("thr", "c1")
    assert "fresh question" in rec.texts[0] and "old stuff" not in rec.texts[0]


async def test_turn_notes_are_not_compiled():
    from sparky.turn_notes import NOTE_MARKER, cancel_note

    note = AIMessage(
        cancel_note("superseded"), additional_kwargs={NOTE_MARKER: True}, id="n1"
    )
    messages = [msg("h", "the real question", "m1"), note, msg("h", "a second question", "m2")]
    assert "cancelled" not in build_text(messages, "chat", 10000)
    assert "cancelled" not in build_text(messages, "research", 10000)

    rec = Recorder()
    await make_compiler(state_loader=FakeStateLoader(messages), extractor=rec).compile(
        "thr", "c1"
    )
    assert "the real question" in rec.texts[0] and "a second question" in rec.texts[0]
    assert "cancelled" not in rec.texts[0] and "This turn" not in rec.texts[0]
    # An ordinary assistant message that merely looks like a note is still content.
    plain = AIMessage("[This turn was cancelled before I replied: x.]", id="n2")
    assert "cancelled" in build_text([plain], "chat", 10000)


async def test_default_loader_reads_state_through_graph():
    class Snap:
        def __init__(self, created_at, messages):
            self.created_at = created_at
            self.values = {"messages": messages} if messages is not None else {}

    class Reader:
        def __init__(self):
            self.configs = []

        async def aget_state(self, config):
            self.configs.append(config)
            if config["configurable"]["checkpoint_id"] == "gone":
                return Snap(None, None)
            return Snap("2026-01-01T00:00:00", [HumanMessage("q")])

    comp = GraphCompiler(FakeStore(), redis_client=fakeredis.FakeRedis())
    reader = Reader()
    comp._reader, comp._reader_loop = reader, asyncio.get_running_loop()
    msgs = await comp._default_state_loader("t", "c1")
    assert [m.content for m in msgs] == ["q"]
    assert reader.configs[0] == {
        "configurable": {"thread_id": "t", "checkpoint_id": "c1"}
    }
    with pytest.raises(CompileError):
        await comp._default_state_loader("t", "gone")


# -- explicit statements, anchor edges, episodes, logging --------------------------


DOG_MESSAGES = [HumanMessage("My dog is  Biscuit, remember it"), AIMessage("ok")]


def _persona_delta(**node):
    base = {
        "key": "d",
        "node_type": "fact",
        "label": "Dog's name",
        "summary": "Biscuit",
        "snippet": "my dog is Biscuit",
    }
    base.update(node)
    return GraphDelta.model_validate(
        {
            "persona_nodes": [base],
            "persona_edges": [
                {"source_key": "user", "target_key": "d", "relation": "HAS_FACT"}
            ],
        }
    ).normalized()


async def test_explicit_persona_passes_the_evidence_gate_at_once():
    from knowledge_graph.store import persona_min_evidence

    store = FakeStore()
    delta = _persona_delta(explicit=True)
    await make_compiler(store, delta=delta, messages=DOG_MESSAGES).compile(
        "t", "c1", user_id="u"
    )
    assert store.node_kwargs["Dog's name"] == {"replace_summary": True}
    assert store.edge_kwargs == [
        ("HAS_FACT", {"initial_evidence": persona_min_evidence()})
    ]


async def test_inferred_persona_keeps_the_gate():
    store = FakeStore()
    await make_compiler(store, delta=_persona_delta(explicit=False)).compile(
        "t", "c1", user_id="u"
    )
    assert store.node_kwargs["Dog's name"] == {}
    assert store.edge_kwargs == [("HAS_FACT", {})]


async def test_persona_node_without_edge_gets_an_anchor_edge():
    delta = GraphDelta.model_validate(
        {
            "persona_nodes": [
                {"key": "p", "node_type": "preference", "label": "Metric units",
                 "explicit": True, "snippet": "I like metric units"}
            ]
        }
    ).normalized()
    store = FakeStore()
    await make_compiler(
        store,
        delta=delta,
        messages=[HumanMessage("Please note I like metric units"), AIMessage("ok")],
    ).compile("t", "c1", user_id="u")
    assert [r for r, _ in store.edge_kwargs] == ["PREFERS"]
    assert store.edge_kwargs[0][1]["initial_evidence"] >= 1


async def test_persona_drop_without_user_is_counted_and_logged(caplog):
    caplog.set_level("INFO")
    stats = await make_compiler(delta=_persona_delta(explicit=True)).compile(
        "t", "c1", user_id=None
    )
    assert stats["persona_dropped"] == 1
    assert "persona_dropped=1" in caplog.text


async def test_episode_written_with_provenance_and_recompile_sees_previous_summary():
    seen = []
    delta = GraphDelta.model_validate(
        {"episode": {"title": "Pets", "summary": "Talked about the dog Biscuit."}}
    ).normalized()

    async def extractor(text, mode):
        seen.append(text)
        return delta

    store, redis = FakeStore(), fakeredis.FakeRedis()
    msgs1 = [HumanMessage("my dog is Biscuit", id="m1"), AIMessage("nice", id="m2")]
    comp = make_compiler(store, redis, messages=msgs1, extractor=extractor)
    first = await comp.compile("t", "c1", user_id="u")
    assert first["episode"] == "created"
    ep = store.episodes[("u", "t")]
    assert ep["title"] == "Pets" and ep["provenance"]["checkpoint_id"] == "c1"
    assert "last_at" in ep["provenance"]
    assert not seen[0].startswith("Previous summary")

    msgs2 = msgs1 + [HumanMessage("what is 2+2", id="m3"), AIMessage("4", id="m4")]
    comp2 = make_compiler(store, redis, messages=msgs2, extractor=extractor)
    second = await comp2.compile("t", "c2", user_id="u")
    assert second["episode"] == "updated"
    assert seen[1].startswith(
        "Previous summary of this conversation:\nTalked about the dog Biscuit."
    )
    assert "what is 2+2" in seen[1] and "my dog is Biscuit" not in seen[1]  # incremental


async def test_no_episode_for_research_or_without_user():
    delta = GraphDelta.model_validate({"episode": {"title": "T", "summary": "S"}})
    store = FakeStore()
    comp = make_compiler(store, delta=delta)
    assert (await comp.compile("t", "c1", mode="research", user_id="u"))["status"] == "compiled"
    assert (await comp.compile("t", "c2", user_id=None))["status"] == "compiled"
    assert store.episodes == {}


async def test_compile_logs_one_info_line_with_counts(caplog):
    caplog.set_level("INFO", logger="knowledge_graph.compiler")
    await make_compiler().compile("thread-9", "c1", user_id="u")
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("kg compile")]
    assert len(lines) == 1
    line = lines[0]
    assert "thread=thread-9" in line and "mode=chat" in line
    assert "nodes=+3/~0" in line and "edges=+2/~0" in line
    assert "persona_changed=True" in line


async def test_skips_and_failures_log_a_warning_with_the_reason(caplog):
    caplog.set_level("INFO", logger="knowledge_graph.compiler")
    redis = fakeredis.FakeRedis()
    comp = make_compiler(redis=redis)
    await comp.compile("t", "c1", user_id="u")
    await comp.compile("t", "c1", user_id="u")  # same checkpoint
    skipped = [r for r in caplog.records if "SKIPPED" in r.getMessage()]
    assert skipped and "reason=already_compiled" in skipped[-1].getMessage()
    assert skipped[-1].levelname == "WARNING"

    caplog.clear()
    empty = make_compiler(redis=redis, messages=[ToolMessage("x", tool_call_id="1")])
    await empty.compile("t2", "c3")
    assert any("reason=empty" in r.getMessage() for r in caplog.records)

    async def boom(text, mode):
        raise RuntimeError("llm down")

    caplog.clear()
    with pytest.raises(RuntimeError):
        await make_compiler(redis=redis, extractor=boom).compile("t3", "c4", user_id="u")
    failed = [r for r in caplog.records if "FAILED" in r.getMessage()]
    assert failed and "llm down" in failed[0].getMessage()
    assert failed[0].levelname == "WARNING"


async def test_messages_override_skips_the_state_loader():
    loader = FakeStateLoader(missing=True)  # would raise if used
    comp = make_compiler(state_loader=loader)
    res = await comp.compile(
        "t", "history:t:m2", user_id="u",
        messages=[HumanMessage("remember I like tea", id="m1"), AIMessage("ok", id="m2")],
    )
    assert res["status"] == "compiled"
