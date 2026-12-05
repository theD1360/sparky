"""delete_persona, backfill and retention against a real Postgres database."""

from __future__ import annotations

import os
import uuid
from unittest.mock import patch

import fakeredis
import pytest
from conftest import emb, unit
from sqlalchemy import text

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"
    ),
]

PROV = {"thread_id": "t", "checkpoint_id": "c", "source_urls": [], "snippet": "s"}


async def _counts(db_manager):
    async with db_manager.get_session() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT namespace::text AS ns, coalesce(user_id,'') AS u, "
                    "count(*) AS n FROM kg_nodes GROUP BY 1, 2"
                )
            )
        ).all()
    return {(r.ns, r.u): r.n for r in rows}


async def _seed(store):
    await store.insert_node("domain", "concept", "D1", "s", unit(0), PROV)
    await store.insert_node("domain", "fact", "D2", "s", unit(1), PROV)
    for user in ("alice", "bob"):
        anchor = await store.get_or_create_user_anchor(user)
        pid = await store.insert_node(
            "persona", "preference", f"{user}-pref", "s", unit(2), PROV, user_id=user
        )
        await store.upsert_edge(anchor, pid, "persona", "PREFERS", {})
    return


async def test_delete_persona_only_removes_that_users_persona(store, db_manager):
    await _seed(store)
    assert await store.delete_persona("alice") == 2  # preference + anchor
    assert await _counts(db_manager) == {
        ("domain", ""): 2,
        ("persona", "bob"): 2,
    }
    async with db_manager.get_session() as s:
        edges = (await s.execute(text("SELECT count(*) FROM kg_edges"))).scalar_one()
    assert edges == 1  # bob's edge survived, alice's went by FK cascade
    assert await store.delete_persona("alice") == 0
    with pytest.raises(ValueError):
        await store.delete_persona("")


async def test_backfill_embeds_legacy_rows_but_not_anchors(store, db_manager):
    from knowledge_graph.backfill import backfill_embeddings

    await store.get_or_create_user_anchor("alice")
    ids = [
        await store.insert_node("domain", "concept", f"L{i}", "legacy", None, PROV)
        for i in range(3)
    ]
    pid = await store.insert_node(
        "persona", "style", "terse", "", None, PROV, user_id="alice"
    )
    assert await store.count_missing_embeddings() == 4

    out = await backfill_embeddings(
        store,
        limit=3,
        embedder=lambda texts: [unit(i) for i, _ in enumerate(texts)],
        embedding_dim=768,
    )
    assert out == {"embedded": 3, "failed": 0, "remaining": 1}
    out = await backfill_embeddings(
        store, embedder=lambda t: [unit(5) for _ in t], embedding_dim=768
    )
    assert out == {"embedded": 1, "failed": 0, "remaining": 0}
    assert (await store.get_node(pid))["has_embedding"]
    for i in ids:
        assert (await store.get_node(i))["has_embedding"]
    async with db_manager.get_session() as s:
        anchors = (
            await s.execute(
                text(
                    "SELECT count(*) FROM kg_nodes WHERE node_type='user' "
                    "AND embedding IS NOT NULL"
                )
            )
        ).scalar_one()
    assert anchors == 0
    # embedded rows are now visible to similarity search
    hits = await store.find_similar("domain", unit(0), threshold=0.9)
    assert hits


@pytest.fixture
async def checkpointer(migrated_db_url, monkeypatch):
    monkeypatch.setenv("SPARKY_DB_URL", migrated_db_url)
    from sparky.checkpointing import close_checkpointer, ensure_checkpointer_ready

    saver = await ensure_checkpointer_ready()
    try:
        yield saver
    finally:
        await close_checkpointer()


async def _make_threads(saver, thread_ids):
    from langgraph.graph import END, START, StateGraph
    from typing_extensions import TypedDict

    class State(TypedDict):
        n: int

    g = StateGraph(State)
    g.add_node("inc", lambda s: {"n": s["n"] + 1})
    g.add_edge(START, "inc")
    g.add_edge("inc", END)
    graph = g.compile(checkpointer=saver)
    for tid in thread_ids:
        await graph.ainvoke({"n": 0}, {"configurable": {"thread_id": tid}})


async def _alive(saver, tid):
    return (await saver.aget_tuple({"configurable": {"thread_id": tid}})) is not None


async def test_purge_chat_removes_chat_and_task_threads_only(checkpointer):
    from knowledge_graph.retention import purge_chat

    uid = uuid.uuid4().hex[:8]
    c1, t1, c2 = f"c1-{uid}", f"c1-{uid}:task:t1", f"c2-{uid}"
    lookalike = f"c1-{uid}0:task:t9"  # different chat sharing a string prefix
    await _make_threads(checkpointer, [c1, t1, c2, lookalike])
    for tid in (c1, t1, c2, lookalike):
        assert await _alive(checkpointer, tid)

    redis = fakeredis.FakeRedis()
    for tid in (c1, t1, c2):
        redis.set(f"sparky:compile:cursor:{tid}", "m")
        redis.set(f"sparky:compile:turns:{tid}", "3")
    with patch("commands.bus_config.get_redis_client", return_value=redis):
        out = await purge_chat(c1)

    assert out["threads_deleted"] == 2 and out["errors"] == 0
    assert out["redis_keys_deleted"] == 4
    assert not await _alive(checkpointer, c1)
    assert not await _alive(checkpointer, t1)
    assert await _alive(checkpointer, c2)
    assert await _alive(checkpointer, lookalike)
    assert redis.exists(f"sparky:compile:cursor:{c2}")
    assert redis.exists(f"sparky:compile:turns:{c2}")
    async with checkpointer.conn.connection() as conn:
        cur = await conn.execute(
            "SELECT count(*) AS n FROM checkpoint_writes WHERE thread_id = ANY(%s)",
            ([c1, t1],),
        )
        assert (await cur.fetchone())["n"] == 0
    await _clean(checkpointer, [c2, lookalike])


async def test_purge_chat_deletes_its_episode_and_idle_marker(checkpointer, store):
    from commands import idle_compile
    from knowledge_graph.retention import purge_chat

    uid = uuid.uuid4().hex[:8]
    gone, kept = f"gone-{uid}", f"kept-{uid}"
    async with store.session() as s:
        await store.lock_scope("persona", "alice", session=s)
        for tid in (gone, kept):
            await store.upsert_episode(
                "alice", tid, "T", "summary", unit(9), {"last_at": "2026-12-03"}, session=s
            )
    redis = fakeredis.FakeRedis()
    idle_compile.mark_active(redis, gone, "alice", "c1")
    idle_compile.mark_active(redis, kept, "alice", "c1")
    with patch("commands.bus_config.get_redis_client", return_value=redis):
        out = await purge_chat(gone)

    assert out["episodes_deleted"] == 1 and out["errors"] == 0
    assert await store.get_episode("alice", gone) is None
    assert await store.get_episode("alice", kept) is not None
    assert redis.zscore(idle_compile.IDLE_ZSET_KEY, gone) is None
    assert redis.zscore(idle_compile.IDLE_ZSET_KEY, kept) is not None


async def _clean(saver, tids):
    for tid in tids:
        await saver.adelete_thread(tid)


async def test_purge_user_deletes_persona_chats_and_cache(
    checkpointer, store, db_manager
):
    from knowledge_graph.retention import purge_user

    await _seed(store)
    uid = uuid.uuid4().hex[:8]
    a, b = f"ua-{uid}", f"ub-{uid}"
    await _make_threads(checkpointer, [a, f"{a}:task:x", b])
    redis = fakeredis.FakeRedis()
    redis.set("sparky:persona:active:alice", "cached")
    redis.set("sparky:persona:active:bob", "cached")
    with (
        patch("commands.bus_config.get_redis_client", return_value=redis),
        patch("database.database.get_database_manager", return_value=db_manager),
    ):
        out = await purge_user("alice", [a, b])
    assert out["chats_purged"] == 2 and out["threads_deleted"] == 3
    assert out["persona_nodes_deleted"] == 2 and out["errors"] == 0
    assert not await _alive(checkpointer, a) and not await _alive(checkpointer, b)
    assert not redis.exists("sparky:persona:active:alice")
    assert redis.exists("sparky:persona:active:bob")
    assert await _counts(db_manager) == {("domain", ""): 2, ("persona", "bob"): 2}
