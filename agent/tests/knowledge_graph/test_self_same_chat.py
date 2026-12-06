"""One chat, one thought: the ``reflect`` tool and the background compiler both
record a view from the SAME chat, in different words. Such a pair merges from a
lower cosine (``SELF_SAME_CHAT_MERGE``) than a cross-chat duplicate, takes no new-view
slot and adds no evidence. Real Postgres + pgvector."""

from __future__ import annotations

import os

import fakeredis
import pytest
from conftest import emb, unit
from test_self_model_integration import (  # noqa: F401 - fixtures and helpers shared
    VECTORS,
    _fresh_vectors,
    by_label,
    compile_as,
    make,
    rows,
    self_delta,
    users,
    view,
)

from knowledge_graph import compiler as kc
from knowledge_graph import self_model as sm
from knowledge_graph.recall import (
    CURRENT_REFLECTIONS,
    CURRENT_SELF_WRITES_OK,
    reflect_memory,
    self_handles,
)
from knowledge_graph.schema import GraphDelta

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"
    ),
]

SEEN = "I find the Brain map fascinating"
SAID = "I really find the Brain map fascinating"
SAID_SUMMARY = "I really find the Brain map fascinating"


def vec_for(cosine: float):
    VECTORS[SEEN] = unit(0)
    VECTORS[SAID] = emb(cosine)


async def noticed(store, redis, user="bob", thread="chat-1"):
    """The compiler's sighting of SEEN from ``thread``."""
    return await compile_as(store, redis, user, thread, self_delta(view(SEEN)))


async def reflected(store, redis, user="bob", thread="chat-1", text_=SAID):
    comp = make(store, redis, GraphDelta())
    return await comp.reflect_self(user, "interest", text_, thread_id=thread)


async def views(db_manager, user="bob"):
    return await rows(
        db_manager,
        "SELECT id, label, summary, provenance FROM kg_nodes "
        "WHERE namespace='self' AND user_id = :u ORDER BY created_at",
        u=user,
    )


def test_same_chat_threshold_default_and_clamp(monkeypatch):
    monkeypatch.delenv("SPARKY_SELF_SAME_CHAT_MERGE", raising=False)
    assert sm.self_same_chat_merge() == 0.84
    monkeypatch.setenv("SPARKY_SELF_SAME_CHAT_MERGE", "0.5")
    assert sm.self_same_chat_merge() == 0.80
    monkeypatch.setenv("SPARKY_SELF_SAME_CHAT_MERGE", "0.99")
    assert sm.self_same_chat_merge() == 0.88
    monkeypatch.setenv("SPARKY_SELF_SAME_CHAT_MERGE", "0.86")
    assert sm.self_same_chat_merge() == 0.86
    monkeypatch.setenv("SPARKY_SELF_SAME_CHAT_MERGE", "junk")
    assert sm.self_same_chat_merge() == 0.84


async def test_same_thread_at_086_merges_and_uses_no_daily_slot(store, users, db_manager, monkeypatch):
    vec_for(0.86)
    redis = fakeredis.FakeRedis()
    await noticed(store, redis)
    # the daily budget is spent: a NEW view would be refused, a merge must not be
    monkeypatch.setattr(kc, "MAX_NEW_REFLECTIONS_PER_DAY", 1)
    assert await store.count_recent_reflections("bob") == 1
    saved = await reflected(store, redis)
    assert saved["same_chat"] is True and saved["created"] is False
    assert len(await views(db_manager)) == 1
    assert await store.count_recent_reflections("bob") == 1


async def test_same_thread_merge_also_works_from_the_compiler_side(store, users, db_manager, monkeypatch):
    vec_for(0.86)
    redis = fakeredis.FakeRedis()
    await reflected(store, redis)
    monkeypatch.setattr(kc, "MAX_NEW_REFLECTIONS_PER_DAY", 1)
    stats = await noticed(store, redis)
    assert not stats["drops"].get("reflection_daily_limit")
    assert len(await views(db_manager)) == 1


async def test_same_thread_at_082_inserts(store, users, db_manager):
    vec_for(0.82)
    redis = fakeredis.FakeRedis()
    await noticed(store, redis)
    saved = await reflected(store, redis)
    assert saved["same_chat"] is False and saved["created"] is True
    assert len(await views(db_manager)) == 2


async def test_different_thread_at_086_inserts(store, users, db_manager):
    vec_for(0.86)
    redis = fakeredis.FakeRedis()
    await noticed(store, redis, thread="chat-1")
    saved = await reflected(store, redis, thread="chat-2")
    assert saved["same_chat"] is False and saved["created"] is True
    assert len(await views(db_manager)) == 2


async def test_a_task_thread_counts_as_its_chat(store, users, db_manager):
    vec_for(0.86)
    redis = fakeredis.FakeRedis()
    await noticed(store, redis, thread="chat-1")
    saved = await reflected(store, redis, thread="chat-1:task:7")
    assert saved["same_chat"] is True
    assert len(await views(db_manager)) == 1


async def test_a_different_user_never_matches(store, users, db_manager):
    vec_for(0.86)
    redis = fakeredis.FakeRedis()
    await noticed(store, redis, user="bob", thread="chat-1")
    saved = await reflected(store, redis, user="cy", thread="chat-1")
    assert saved["same_chat"] is False and saved["created"] is True
    assert len(await views(db_manager, "bob")) == 1 and len(await views(db_manager, "cy")) == 1


async def test_a_retired_view_is_not_a_merge_target(store, users, db_manager):
    vec_for(0.86)
    redis = fakeredis.FakeRedis()
    await noticed(store, redis)
    node = await by_label(store, "bob", SEEN)
    assert await store.retire_self_node("bob", node["id"], "changed my mind")
    saved = await reflected(store, redis)
    assert saved["same_chat"] is False and saved["created"] is True
    old, new = await views(db_manager)
    assert sm.is_retired(old["provenance"]) and not sm.is_retired(new["provenance"])


async def test_evidence_count_is_unchanged_by_a_same_chat_merge(store, users):
    vec_for(0.86)
    redis = fakeredis.FakeRedis()
    await noticed(store, redis)
    before = await by_label(store, "bob", SEEN)
    await reflected(store, redis)
    (after,) = await store.list_self("bob")
    assert after["evidence_count"] == before["evidence_count"] == 1
    assert after["active"] == before["active"]


async def test_the_reflect_wording_replaces_noticed_text(store, users, db_manager):
    vec_for(0.86)
    redis = fakeredis.FakeRedis()
    await noticed(store, redis)
    await reflected(store, redis)
    (node,) = await views(db_manager)
    assert node["label"] == SAID and node["summary"] == SAID_SUMMARY  # never concatenated
    assert SEEN not in node["summary"]
    assert any(s.get("source") == "reflect" for s in node["provenance"]["sources"])
    assert node["provenance"]["self"]["previous"]["label"] == SEEN


async def test_a_compiler_sighting_keeps_the_reflect_wording(store, users, db_manager):
    vec_for(0.86)
    redis = fakeredis.FakeRedis()
    await reflected(store, redis)
    await noticed(store, redis)
    (node,) = await views(db_manager)
    assert node["summary"] == SAID_SUMMARY
    assert (await store.list_self("bob"))[0]["evidence_count"] == 1


async def test_reflect_tool_names_the_matched_view_and_takes_no_turn_slot(store, users, db_manager):
    vec_for(0.86)
    redis = fakeredis.FakeRedis()
    await noticed(store, redis)
    comp = make(store, redis, GraphDelta())
    token = CURRENT_REFLECTIONS.set({"new": 1})
    ok = CURRENT_SELF_WRITES_OK.set(True)
    try:
        out = await reflect_memory(
            "interest", SAID, user_id="bob", store=store, compiler=comp, thread_id="chat-1"
        )
        assert CURRENT_REFLECTIONS.get()["new"] == 1  # no per-turn slot taken
    finally:
        CURRENT_SELF_WRITES_OK.reset(ok)
        CURRENT_REFLECTIONS.reset(token)
    (node,) = await views(db_manager)
    assert "already recorded from this chat" in out
    assert self_handles([node["id"]])[node["id"]] in out
    assert len(await views(db_manager)) == 1


async def test_a_clean_sighting_replaces_text_first_seen_only_in_an_unclean_task_thread(
    store, users, db_manager
):
    from test_self_model_integration import unclean_thread

    vec_for(0.86)
    redis = fakeredis.FakeRedis()
    await compile_as(
        store, redis, "bob", "chat-1:task:7", self_delta(view(SEEN)), messages=unclean_thread()
    )
    assert (await store.list_self("bob"))[0]["active"] is False
    await compile_as(store, redis, "bob", "chat-1", self_delta(view(SAID)))
    (node,) = await views(db_manager)
    assert node["summary"].startswith(SAID) and SEEN not in node["summary"]  # outside wording never goes live
    assert (await store.list_self("bob"))[0]["active"] is True
