"""Explicit memory, persona retrieval, episodes and history backfill on real pgvector."""

from __future__ import annotations

import os

import fakeredis
import pytest
from conftest import DIM, emb, unit
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import text

from knowledge_graph.backfill import compile_history
from knowledge_graph.compiler import GraphCompiler
from knowledge_graph.recall import CURRENT_USER_ID, build_memory_tools
from knowledge_graph.schema import GraphDelta
from knowledge_graph.store import KGStore, persona_min_evidence

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"
    ),
]

PROV = {"thread_id": "t", "checkpoint_id": "c", "source_urls": [], "snippet": "s"}


def dog_delta(explicit=True, label="Dog's name", summary="The dog is Biscuit."):
    return GraphDelta.model_validate(
        {
            "persona_nodes": [
                {
                    "key": "d",
                    "node_type": "fact",
                    "label": label,
                    "summary": summary,
                    "explicit": explicit,
                    # Explicit items must quote the user's own words.
                    "snippet": "my dog is Biscuit",
                }
            ],
            "episode": {"title": "Pets", "summary": "Talked about the dog Biscuit."},
        }
    ).normalized()


def make(store, redis, delta, vectors, messages=None):
    async def extractor(text_, mode):
        return delta

    async def loader(thread_id, checkpoint_id):
        return messages or [HumanMessage("my dog is Biscuit"), AIMessage("nice")]

    def embedder(texts):
        return [vectors[t.split("\n")[0]] for t in texts]

    return GraphCompiler(
        store,
        redis_client=redis,
        state_loader=loader,
        extractor=extractor,
        embedder=embedder,
        embedding_dim=DIM,
    )


VECTORS = {"Dog's name": unit(3), "Pets": unit(4), "Metric units": unit(5)}


async def test_explicit_statement_is_available_for_the_next_chat(store):
    redis = fakeredis.FakeRedis()
    redis.set("sparky:persona:active:alice", "stale")
    res = await make(store, redis, dog_delta(True), VECTORS).compile(
        "chat-a", "c1", user_id="alice"
    )
    assert res["persona_changed"] and res["episode"] == "created"
    assert not redis.exists("sparky:persona:active:alice")  # cache invalidated

    items = await store.active_persona("alice")
    assert [(i["label"], i["node_type"], i["relation"]) for i in items] == [
        ("Dog's name", "fact", "HAS_FACT")
    ]
    assert items[0]["evidence_count"] == persona_min_evidence()
    assert await store.active_persona("bob") == []


async def test_inferred_trait_still_needs_repeated_evidence(store):
    redis = fakeredis.FakeRedis()
    delta = dog_delta(False, label="Metric units", summary="Seems to like metric.")
    comp = make(store, redis, delta, VECTORS)
    for n in range(1, persona_min_evidence() + 1):
        await comp.compile(f"chat-{n}", f"c{n}", user_id="alice")
        shown = await store.active_persona("alice")
        assert bool(shown) == (n >= persona_min_evidence()), n


async def test_restating_an_explicit_fact_corrects_the_summary(store):
    redis = fakeredis.FakeRedis()
    vectors = {"Dog's name": unit(3), "Pets": unit(4)}
    await make(store, redis, dog_delta(True), vectors).compile("a", "c1", user_id="alice")
    await make(
        store, redis, dog_delta(True, summary="The dog is now called Rex."), vectors
    ).compile("b", "c2", user_id="alice")
    (item,) = await store.active_persona("alice")
    assert item["summary"] == "The dog is now called Rex."


async def test_persona_search_is_semantic_gated_and_never_crosses_users(store):
    comp_vectors = {"Dog's name": emb(0.9), "Pets": unit(4)}
    await make(store, fakeredis.FakeRedis(), dog_delta(True), comp_vectors).compile(
        "a", "c1", user_id="alice"
    )
    # bob has an UNGATED inferred item with the same embedding.
    anchor = await store.get_or_create_user_anchor("bob")
    node = await store.insert_node(
        "persona", "fact", "Bob dog", "Rex", emb(0.9), PROV, user_id="bob"
    )
    await store.upsert_edge(anchor, node, "persona", "HAS_FACT", {})

    q = unit(0)
    hits = await store.persona_search("alice", q, k=5, min_similarity=0.5)
    assert [h["label"] for h in hits] == ["Dog's name"]
    assert hits[0]["similarity"] == pytest.approx(0.9, abs=1e-4)
    assert await store.persona_search("alice", q, min_similarity=0.95) == []
    # bob's single-evidence item is below the gate, and is never alice's anyway
    assert await store.persona_search("bob", q, min_similarity=0.5) == []
    with pytest.raises(ValueError):
        await store.persona_search("", q)


async def test_episode_is_one_per_chat_rolling_and_searchable(store):
    redis = fakeredis.FakeRedis()
    comp = make(store, redis, dog_delta(True), VECTORS)
    await comp.compile("chat-a", "c1", user_id="alice")
    await comp.compile("chat-a", "c2", user_id="alice")  # same chat: updated in place
    await comp.compile("chat-b", "c3", user_id="alice")

    async with store.db_manager.get_session() as s:
        n = (
            await s.execute(
                text("SELECT count(*) FROM kg_nodes WHERE node_type = 'episode'")
            )
        ).scalar_one()
    assert n == 2

    ep = await store.get_episode("alice", "chat-a")
    assert ep["provenance"]["thread_id"] == "chat-a"
    assert ep["provenance"]["started_at"] and ep["provenance"]["last_at"]
    assert ep["provenance"]["checkpoint_id"] == "c2"

    q = unit(4)  # the "Pets" vector
    found = await store.search_episodes("alice", q, k=5, min_similarity=0.9)
    assert {e["provenance"]["thread_id"] for e in found} == {"chat-a", "chat-b"}
    only_b = await store.search_episodes(
        "alice", q, min_similarity=0.9, exclude_thread_id="chat-a"
    )
    assert [e["provenance"]["thread_id"] for e in only_b] == ["chat-b"]
    assert await store.search_episodes("bob", q, min_similarity=0.0) == []
    recent = await store.search_episodes("alice", None, k=1)
    assert recent[0]["provenance"]["thread_id"] in ("chat-a", "chat-b")
    # Episodes never appear in the persona list or persona search.
    assert all(i["node_type"] != "episode" for i in await store.active_persona("alice"))
    assert await store.delete_episodes_for_thread("chat-a") == 1
    assert await store.get_episode("alice", "chat-a") is None
    assert await store.get_episode("alice", "chat-b") is not None


async def test_search_knowledge_tool_end_to_end_for_the_caller_only(store):
    vectors = {"Dog's name": emb(0.9), "Pets": unit(4)}
    await make(store, fakeredis.FakeRedis(), dog_delta(True), vectors).compile(
        "chat-a", "c1", user_id="alice"
    )
    search = {
        t.name: t for t in build_memory_tools(store=store, embedder=lambda q: unit(0))
    }["search_knowledge"]

    token = CURRENT_USER_ID.set("alice")
    try:
        out = await search.ainvoke({"query": "what is my dog called"})
        assert "Dog's name" in out and "Biscuit" in out
        CURRENT_USER_ID.set("bob")
        assert "Biscuit" not in await search.ainvoke({"query": "what is my dog called"})
        CURRENT_USER_ID.set(None)
        assert "Biscuit" not in await search.ainvoke({"query": "what is my dog called"})
    finally:
        CURRENT_USER_ID.reset(token)


async def test_upsert_edge_initial_evidence_only_lifts_never_lowers(store):
    a = await store.insert_node("domain", "concept", "A", "s", unit(0), PROV)
    b = await store.insert_node("domain", "concept", "B", "s", unit(1), PROV)
    first = await store.upsert_edge(a, b, "domain", "RELATES_TO", {}, initial_evidence=3)
    assert first["created"] and first["evidence_count"] == 3 and first["weight"] == 1.5
    again = await store.upsert_edge(a, b, "domain", "RELATES_TO", {})
    assert again["evidence_count"] == 4
    lift = await store.upsert_edge(a, b, "domain", "RELATES_TO", {}, initial_evidence=2)
    assert lift["evidence_count"] == 5  # +1, never lowered to 2


async def test_compile_history_compiles_checkpointless_chats_incrementally(
    store, db_manager
):
    async with db_manager.get_session() as s:
        await s.execute(text("DELETE FROM nodes WHERE id LIKE 'chat:hist-%' OR id LIKE 'msg-hist-%'"))
        for chat, user in (("hist-1", "alice"), ("hist-2", "agent"), ("hist-3", "alice")):
            await s.execute(
                text(
                    "INSERT INTO nodes (id, node_type, label, properties, created_at, updated_at) "
                    "VALUES (:id, 'Chat', :label, CAST(:props AS jsonb), now(), now())"
                ),
                {
                    "id": f"chat:{chat}",
                    "label": chat,
                    "props": f'{{"chat_id": "{chat}", "user_id": "{user}"}}',
                },
            )
        rows = [
            ("msg-hist-1", "hist-1", "user", "my dog is Biscuit", 1),
            ("msg-hist-2", "hist-1", "model", "Nice name!", 2),
            ("msg-hist-3", "hist-1", "user", "(internal)", 3),
        ]
        for mid, chat, role, content, n in rows:
            internal = "true" if content == "(internal)" else "false"
            await s.execute(
                text(
                    "INSERT INTO nodes (id, node_type, label, content, properties, created_at, updated_at) "
                    "VALUES (:id, 'ChatMessage', 'm', :content, CAST(:props AS jsonb), "
                    "now() + make_interval(secs => :n), now())"
                ),
                {
                    "id": mid,
                    "content": content,
                    "n": n,
                    "props": f'{{"role": "{role}", "chat_id": "{chat}", "internal": {internal}, "message_type": "message"}}',
                },
            )
    seen = []

    async def extractor(text_, mode):
        seen.append(text_)
        return dog_delta(True)

    def embedder(texts):
        return [VECTORS[t.split("\n")[0]] for t in texts]

    async def no_checkpoint(*a):
        raise AssertionError("loader unused for history chats")

    comp = GraphCompiler(
        store,
        redis_client=fakeredis.FakeRedis(),
        state_loader=no_checkpoint,
        extractor=extractor,
        embedder=embedder,
        embedding_dim=DIM,
    )

    async def no_reader():
        class R:
            async def aget_state(self, cfg):
                class Snap:
                    created_at = None

                return Snap()

        return R()

    comp._get_reader = no_reader
    try:
        totals = await compile_history(store, comp)
        # hist-1 compiled; hist-2 is the synthetic 'agent' user; hist-3 has no messages
        assert totals["chats"] == 2 and totals["compiled"] == 1 and totals["skipped"] == 1
        assert totals["failed"] == 0 and totals["episodes"] == 1
        assert "my dog is Biscuit" in seen[0] and "(internal)" not in seen[0]
        assert (await store.active_persona("alice"))[0]["label"] == "Dog's name"
        assert await store.get_episode("alice", "hist-1") is not None

        again = await compile_history(store, comp)  # idempotent re-run
        assert again["compiled"] == 0 and len(seen) == 1
        dry = await compile_history(store, comp, dry_run=True)
        assert dry["compiled"] == 0
    finally:
        async with db_manager.get_session() as s:
            await s.execute(
                text("DELETE FROM nodes WHERE id LIKE 'chat:hist-%' OR id LIKE 'msg-hist-%'")
            )


async def test_forget_threads_removes_only_what_those_chats_alone_taught(store):
    redis = fakeredis.FakeRedis()
    vectors = {"Dog's name": unit(3), "Pets": unit(4), "Metric units": unit(5)}
    await make(store, redis, dog_delta(True), vectors).compile("test-a", "c1", user_id="alice")
    metric = dog_delta(True, label="Metric units", summary="Uses metric.")
    await make(store, redis, metric, vectors).compile("real-1", "c2", user_id="alice")
    await make(store, redis, metric, vectors).compile("test-a", "c3", user_id="alice")
    await make(store, redis, dog_delta(True), vectors).compile("test-b", "c4", user_id="bob")

    assert await store.forget_threads("alice", ["test-a"]) >= 2  # dog + episode
    labels = {i["label"] for i in await store.active_persona("alice")}
    assert labels == {"Metric units"}  # also supported by real-1: kept
    assert await store.get_episode("alice", "test-a") is None
    assert await store.get_episode("alice", "real-1") is not None
    assert await store.active_persona("bob")  # other users untouched
    assert await store.forget_threads("alice", []) == 0
    with pytest.raises(ValueError):
        await store.forget_threads("", ["x"])
