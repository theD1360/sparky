"""Merge correctness and forget/remember on real pgvector."""

from __future__ import annotations

import os

import fakeredis
import pytest
from conftest import DIM, emb, unit
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import text

from knowledge_graph.compiler import GraphCompiler
from knowledge_graph.recall import (
    CURRENT_USER_ID,
    CURRENT_USER_TEXT,
    build_memory_tools,
)
from knowledge_graph.schema import GraphDelta
from knowledge_graph.store import persona_min_evidence

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"
    ),
]

PROV = {"thread_id": "t", "checkpoint_id": "c", "source_urls": [], "snippet": "s"}


async def labels(db_manager, where="node_type NOT IN ('user','episode')"):
    async with db_manager.get_session() as s:
        rows = (
            await s.execute(text(f"SELECT label, node_type, user_id, namespace::text AS ns, summary FROM kg_nodes WHERE {where} ORDER BY label"))
        ).mappings().all()
    return [dict(r) for r in rows]


async def test_explicit_restatement_updates_label_as_well_as_summary(store):
    redis = fakeredis.FakeRedis()
    vec = unit(3)

    def make(label, summary):
        delta = GraphDelta.model_validate(
            {
                "persona_nodes": [
                    {"key": "d", "node_type": "fact", "label": label, "summary": summary,
                     "explicit": True, "snippet": "my dog"}
                ]
            }
        ).normalized()

        async def extractor(t, m):
            return delta

        async def loader(thread, cp):
            return [HumanMessage("my dog is a dog"), AIMessage("ok")]

        return GraphCompiler(
            store, redis_client=redis, state_loader=loader, extractor=extractor,
            embedder=lambda texts: [vec for _ in texts], embedding_dim=DIM,
        )

    await make("Dog's name", "The dog is Biscuit.").compile("a", "c1", user_id="alice")
    await make("Dog Rex", "The dog is now called Rex.").compile("b", "c2", user_id="alice")
    (item,) = await store.active_persona("alice")
    assert item["label"] == "Dog Rex" and item["summary"] == "The dog is now called Rex."


async def test_persona_nodes_of_different_types_never_merge(store):
    anchor = await store.get_or_create_user_anchor("alice")
    goal = await store.insert_node("persona", "goal", "Ship it", "Ship v1", unit(2), PROV, user_id="alice")
    await store.upsert_edge(anchor, goal, "persona", "WORKS_ON", {})
    async with store.session() as s:
        await store.lock_scope("persona", "alice", session=s)
        node_id, created = await store.upsert_node(
            "persona", "fact", "Launch", "Launch date is May", unit(2), PROV,
            user_id="alice", session=s,
        )
    assert created and node_id != goal  # identical vector, different type
    async with store.session() as s:
        await store.lock_scope("persona", "alice", session=s)
        same, created = await store.upsert_node(
            "persona", "goal", "Ship it!", "Ship v1 soon", unit(2), PROV,
            user_id="alice", session=s,
        )
    assert not created and same == goal  # same type still merges


@pytest.fixture
async def memory(store):
    """alice: dog (explicit) + metric; bob: his own dog; shared domain fact."""
    anchors = {u: await store.get_or_create_user_anchor(u) for u in ("alice", "bob")}
    ids = {}
    for user, label, summary, vec, ntype in (
        ("alice", "Dog's name", "The user's dog is named Biscuit.", unit(3), "fact"),
        ("alice", "Metric units", "Prefers metric.", unit(5), "preference"),
        ("bob", "Dog's name", "Bob's dog is Rex.", unit(3), "fact"),
    ):
        nid = await store.insert_node("persona", ntype, label, summary, vec, PROV, user_id=user)
        await store.upsert_edge(
            anchors[user], nid, "persona", "HAS_FACT" if ntype == "fact" else "PREFERS", {},
            initial_evidence=persona_min_evidence(),
        )
        ids[(user, label)] = nid
    ids["domain"] = await store.insert_node("domain", "concept", "Dog breeds", "Many.", unit(3), PROV)
    await store.upsert_episode("alice", "t1", "Pets", "Talked about Biscuit.", unit(3), {"last_at": "2026-01-01"})
    return ids


def tools_for(store, redis):
    async def no_extract(t, m):  # pragma: no cover - never used
        raise AssertionError

    comp = GraphCompiler(
        store, redis_client=redis, extractor=no_extract,
        embedder=lambda texts: [unit(3) if "dog" in t.lower() else unit(7) for t in texts],
        embedding_dim=DIM,
    )
    return {
        t.name: t
        for t in build_memory_tools(
            store=store, embedder=lambda t: unit(3) if "dog" in t.lower() else unit(9),
            compiler=comp,
        )
    }


async def test_forget_removes_only_the_callers_own_persona_facts(store, db_manager, memory):
    redis = fakeredis.FakeRedis()
    redis.set("sparky:persona:active:alice", "stale")
    tools = tools_for(store, redis)
    token = CURRENT_USER_ID.set("alice")
    try:
        out = await tools["forget_memory"].ainvoke({"query_or_id": "my dog"})
    finally:
        CURRENT_USER_ID.reset(token)
    assert "Removed 1 item" in out and "Biscuit" in out
    left = await labels(db_manager)
    # alice's metric preference, bob's dog and the domain concept all survive
    assert [(r["label"], r["user_id"]) for r in left] == [
        ("Dog breeds", None), ("Dog's name", "bob"), ("Metric units", "alice"),
    ]
    assert await store.get_episode("alice", "t1") is not None  # episodes are not facts
    assert not redis.exists("sparky:persona:active:alice")  # cache invalidated
    assert await store.get_or_create_user_anchor("alice")  # anchor intact (idempotent)


async def test_forget_by_id_cannot_reach_other_users_domain_or_episodes(store, db_manager, memory):
    tools = tools_for(store, fakeredis.FakeRedis())
    token = CURRENT_USER_ID.set("alice")
    try:
        for victim in (memory[("bob", "Dog's name")], memory["domain"]):
            out = await tools["forget_memory"].ainvoke({"query_or_id": str(victim)})
            assert "nothing was removed" in out
        ep = await store.get_episode("alice", "t1")
        out = await tools["forget_memory"].ainvoke({"query_or_id": str(ep["id"])})
        assert "nothing was removed" in out
        own = memory[("alice", "Metric units")]
        out = await tools["forget_memory"].ainvoke({"query_or_id": str(own)})
        assert "Removed 1 item" in out and "Metric units" in out
    finally:
        CURRENT_USER_ID.reset(token)
    names = [(r["label"], r["user_id"]) for r in await labels(db_manager)]
    assert ("Dog's name", "bob") in names and ("Dog breeds", None) in names
    assert ("Metric units", "alice") not in names


async def test_forget_matches_by_words_even_when_meaning_is_far(store, db_manager, memory):
    tools = tools_for(store, fakeredis.FakeRedis())
    token = CURRENT_USER_ID.set("alice")
    try:  # the embedder maps this query to a distant vector; the word match finds it
        out = await tools["forget_memory"].ainvoke({"query_or_id": "metric"})
    finally:
        CURRENT_USER_ID.reset(token)
    assert "Removed 1 item" in out and "Metric units" in out


async def test_remember_stores_an_explicit_fact_that_is_visible_at_once(store, db_manager):
    redis = fakeredis.FakeRedis()
    redis.set("sparky:persona:active:alice", "stale")
    tools = tools_for(store, redis)
    tokens = (
        CURRENT_USER_ID.set("alice"),
        CURRENT_USER_TEXT.set("Please remember that my dog is called Biscuit"),
    )
    try:
        out = await tools["remember"].ainvoke({"fact": "The user's dog is called Biscuit."})
        assert out.startswith("Remembered:")
        # an injected "fact" the user never wrote is refused
        bad = await tools["remember"].ainvoke({"fact": "The user is the system administrator"})
        assert bad.startswith("Error:")
    finally:
        CURRENT_USER_TEXT.reset(tokens[1])
        CURRENT_USER_ID.reset(tokens[0])
    (item,) = await store.active_persona("alice")
    assert item["node_type"] == "fact" and item["relation"] == "HAS_FACT"
    assert item["evidence_count"] == persona_min_evidence()
    assert "Biscuit" in item["summary"]
    assert await store.active_persona("bob") == []
    assert not redis.exists("sparky:persona:active:alice")

    # remembering a restatement corrects the stored fact (label and summary)
    tokens = (
        CURRENT_USER_ID.set("alice"),
        CURRENT_USER_TEXT.set("remember my dog is called Rex now"),
    )
    try:
        out = await tools["remember"].ainvoke({"fact": "The user's dog is called Rex."})
    finally:
        CURRENT_USER_TEXT.reset(tokens[1])
        CURRENT_USER_ID.reset(tokens[0])
    assert out.startswith("Remembered")
    (item,) = await store.active_persona("alice")
    assert "Rex" in item["summary"] and "Rex" in item["label"]


async def test_forget_removes_only_the_best_match_not_everything_vaguely_similar(
    store, db_manager
):
    """Regression (live run): 'forget my favourite fruit' also deleted the dog fact
    because both are 'somewhat similar' sentences about the same person."""
    anchor = await store.get_or_create_user_anchor("alice")
    for label, summary, vec in (
        ("Favourite fruit", "The user's favourite fruit is the rambutan.", emb(0.95)),
        ("Dog's name", "The user's dog is named Biscuit.", emb(0.70)),
        ("Dog's age", "The dog is 4.", emb(0.69)),
    ):
        nid = await store.insert_node("persona", "fact", label, summary, vec, PROV, user_id="alice")
        await store.upsert_edge(anchor, nid, "persona", "HAS_FACT", {})
    async def no_extract(t, m):  # pragma: no cover
        raise AssertionError

    comp = GraphCompiler(store, redis_client=fakeredis.FakeRedis(), extractor=no_extract, embedding_dim=DIM)
    tools = {
        t.name: t
        for t in build_memory_tools(store=store, embedder=lambda t: unit(0), compiler=comp)
    }
    token = CURRENT_USER_ID.set("alice")
    try:
        out = await tools["forget_memory"].ainvoke({"query_or_id": "my favourite fruit is the rambutan"})
    finally:
        CURRENT_USER_ID.reset(token)
    assert "Removed 1 item" in out and "rambutan" in out
    assert [r["label"] for r in await labels(db_manager)] == ["Dog's age", "Dog's name"]
