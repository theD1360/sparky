"""note_finding on real pgvector: store, dedupe, cap, isolation, and search across chats."""

from __future__ import annotations

import os

import pytest
from conftest import emb, unit

from knowledge_graph.recall import (
    CURRENT_SELF_WRITES_OK,
    CURRENT_THREAD_ID,
    CURRENT_USER_ID,
    build_memory_tools,
)
from knowledge_graph.schema import ORIGIN_TOOL_FINDING

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"),
]

ARGS = {
    "title": "Worker restarts",
    "finding": "The worker restarts because the queue name in settings.py changed.",
    "evidence": "read_file /agent/settings.py",
}


class Compiler:
    async def persona_changed(self, user_id):
        pass


def tools_for(store, vec):
    return {
        t.name: t
        for t in build_memory_tools(store=store, embedder=lambda q: vec, compiler=Compiler())
    }


@pytest.fixture
def turn():
    def start(user, chat):
        CURRENT_USER_ID.set(user)
        CURRENT_THREAD_ID.set(chat)
        CURRENT_SELF_WRITES_OK.set(True)

    yield start
    CURRENT_USER_ID.set(None)
    CURRENT_THREAD_ID.set(None)
    CURRENT_SELF_WRITES_OK.set(False)


async def test_a_finding_saved_in_one_chat_is_found_in_another_and_labelled(store, turn):
    t = tools_for(store, unit(0))
    turn("alice", "chat-1")
    assert (await t["note_finding"].ainvoke(ARGS)).startswith("Saved finding")

    row = (await store.search_findings("alice", unit(0), k=5))[0]
    assert row["node_type"] == "finding" and row["user_id"] == "alice"
    assert row["provenance"] == {
        "origin": ORIGIN_TOOL_FINDING, "chat_id": "chat-1",
        "evidence": ARGS["evidence"], "unverified": True,
    }

    turn("alice", "chat-2")  # a second chat
    out = await t["search_knowledge"].ainvoke({"query": "why does the worker restart"})
    assert "Earlier findings (from tools, unverified):" in out
    assert "Worker restarts" in out and "unverified" in out and f"[id {row['id']}]" in out
    assert "Shared knowledge" not in out
    node = await t["get_knowledge_node"].ainvoke({"node_id": str(row["id"])})
    assert "unverified" in node and "chat: chat-1" in node

    turn("bob", "chat-3")  # another user sees nothing
    assert "Worker restarts" not in await t["search_knowledge"].ainvoke({"query": "worker"})
    assert "not found" in await t["get_knowledge_node"].ainvoke({"node_id": str(row["id"])})


async def test_findings_stay_out_of_the_context_and_shared_knowledge_queries(store, turn):
    turn("alice", "chat-1")
    await tools_for(store, unit(0))["note_finding"].ainvoke(ARGS)
    for origin in (None, "cited", "conversation"):
        assert await store.domain_context(unit(0), k=5, user_id="alice", origin=origin) == []
    assert await store.cleanup_notes("alice") == []
    assert await store.notes_for_entity_backfill("alice") == []


async def test_a_similar_finding_updates_the_old_one_and_does_not_merge_with_notes(store, turn):
    prov = {"thread_id": "t", "checkpoint_id": "c", "source_urls": [], "snippet": "s",
            "origin": "conversation"}
    note = await store.insert_node("domain", "fact", "Worker note", "queue", unit(0), prov,
                                   user_id="alice", private=True)
    turn("alice", "chat-1")
    t = tools_for(store, unit(0))
    await t["note_finding"].ainvoke(ARGS)
    again = await t["note_finding"].ainvoke({**ARGS, "finding": "It is the queue name in settings.py."})
    assert again.startswith("Updated an existing similar finding")
    assert await store.count_findings("alice") == 1
    assert (await store.get_node(note))["summary"] == "queue"  # the note is untouched


async def test_cap_refuses_new_findings_but_keeps_the_old_ones(store, turn, monkeypatch):
    monkeypatch.setenv("SPARKY_FINDINGS_MAX", "2")
    turn("alice", "chat-1")
    for i in range(2):
        t = tools_for(store, unit(i))
        assert (await t["note_finding"].ainvoke({**ARGS, "title": f"F{i}"})).startswith("Saved")
    out = await tools_for(store, unit(5))["note_finding"].ainvoke({**ARGS, "title": "F5"})
    assert out.startswith("Error") and "2 findings" in out
    assert await store.count_findings("alice") == 2
    # an update of an existing one is still allowed when full
    assert (await tools_for(store, unit(0))["note_finding"].ainvoke(ARGS)).startswith("Updated")


async def test_forget_memory_deletes_a_finding_by_id(store, turn):
    turn("alice", "chat-1")
    t = tools_for(store, emb(0.95))
    await t["note_finding"].ainvoke(ARGS)
    row = (await store.search_findings("alice", emb(0.95), k=1))[0]
    out = await t["forget_memory"].ainvoke({"query_or_id": str(row["id"])})
    assert "Removed 1 item" in out
    assert await store.count_findings("alice") == 0
    turn("bob", "chat-9")
    assert await store.delete_findings("bob", [row["id"]]) == []


async def test_learning_off_for_the_chat_refuses(store, db_manager, turn):
    from sqlalchemy import text

    async with db_manager.get_session() as s:
        await s.execute(text("DELETE FROM nodes WHERE id = 'chat:nolearn'"))
        await s.execute(
            text(
                "INSERT INTO nodes (id, node_type, label, properties, created_at, updated_at) "
                "VALUES ('chat:nolearn', 'Chat', 'nolearn', "
                "CAST('{\"chat_id\": \"nolearn\", \"user_id\": \"alice\", \"learning_enabled\": false}' AS jsonb), "
                "now(), now())"
            )
        )
    try:
        turn("alice", "nolearn")
        out = await tools_for(store, unit(0))["note_finding"].ainvoke(ARGS)
        assert out.startswith("Error") and "learning is switched off" in out
        assert await store.count_findings("alice") == 0
    finally:  # other tests count the chats of the test database
        async with db_manager.get_session() as s:
            await s.execute(text("DELETE FROM nodes WHERE id = 'chat:nolearn'"))


async def test_a_refreshed_finding_keeps_the_replaced_text_one_level_deep(store, turn):
    turn("alice", "chat-1")
    t = tools_for(store, unit(0))
    await t["note_finding"].ainvoke(ARGS)
    await t["note_finding"].ainvoke({**ARGS, "finding": "Second wording: it is the queue name."})
    await t["note_finding"].ainvoke({**ARGS, "finding": "Third wording: queue name again."})
    prov = (await store.search_findings("alice", unit(0), k=1))[0]["provenance"]
    assert prov["previous"]["summary"] == "Second wording: it is the queue name."
    assert "previous" not in prov["previous"] and len(prov["previous"]["summary"]) <= 600


async def test_delete_findings_for_threads_is_scoped_to_user_and_chat(store, turn):
    for user, chat, vec in (("alice", "chat-a", 0), ("alice", "chat-a:task:7", 1),
                            ("alice", "chat-b", 2), ("bob", "chat-a", 3)):
        turn(user, chat)
        assert (await tools_for(store, unit(vec))["note_finding"].ainvoke(ARGS)).startswith("Saved")
    assert await store.delete_findings_for_threads("alice", ["chat-a", "chat-a:task:7"]) == 2
    assert await store.count_findings("alice") == 1  # chat-b stays
    assert await store.count_findings("bob") == 1
    assert await store.delete_findings_for_threads("alice", []) == 0


async def test_purge_chat_removes_its_findings(store, db_manager, turn, monkeypatch):
    from unittest.mock import patch

    import fakeredis

    from knowledge_graph.retention import purge_chat

    turn("alice", "gone-chat")
    await tools_for(store, unit(0))["note_finding"].ainvoke(ARGS)
    turn("alice", "kept-chat")
    await tools_for(store, unit(1))["note_finding"].ainvoke({**ARGS, "title": "Other"})
    monkeypatch.setenv("SPARKY_DB_URL", os.environ["SPARKY_TEST_DB_URL"])
    with (
        patch("commands.bus_config.get_redis_client", return_value=fakeredis.FakeRedis()),
        patch("database.database.get_database_manager", return_value=db_manager),
    ):
        out = await purge_chat("gone-chat", "alice")
    assert out["findings_deleted"] == 1
    assert await store.count_findings("alice") == 1
