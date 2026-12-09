"""Past chats on real Postgres + pgvector: indexing (idempotent, incremental), who is left
out (delegate chats, learning off, tool rows), scoping (other users, the current chat), the
delete cascade, read_chat resolution and that no general memory path returns a passage."""

from __future__ import annotations

import json
import os

import pytest
from conftest import emb, unit
from sqlalchemy import text

from knowledge_graph import chat_index as C
from knowledge_graph.recall import CURRENT_THREAD_ID, CURRENT_USER_ID, build_memory_tools, search_memory

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"),
]

ALICE, BOB = "alice", "bob"


def embed(texts):
    """'certificate' passages are unit(5), everything else unit(6)."""
    return [unit(5) if "certificate" in t.lower() else unit(6) for t in texts]


async def make_chat(db_manager, chat_id, owner, name, props=None):
    async with db_manager.get_session() as s:
        await s.execute(
            text(
                "INSERT INTO nodes (id, node_type, label, properties, created_at, updated_at) "
                "VALUES (:id, 'Chat', :n, CAST(:p AS json), now(), now())"
            ),
            {"id": f"chat:{chat_id}", "n": name,
             "p": json.dumps({"user_id": owner, "chat_id": chat_id, "chat_name": name, **(props or {})})},
        )


async def add_message(db_manager, chat_id, n, content, role="user", **props):
    mid = f"msg:{chat_id}:{n}"
    p = {"role": role, "message_type": "message", **props}
    async with db_manager.get_session() as s:
        await s.execute(
            text(
                "INSERT INTO nodes (id, node_type, label, content, properties, created_at, updated_at) "
                "VALUES (:id, 'ChatMessage', 'm', :c, CAST(:p AS json), "
                "now() + make_interval(secs => :n), now())"
            ),
            {"id": mid, "c": content, "n": n, "p": json.dumps(p)},
        )
        await s.execute(
            text("INSERT INTO edges (source_id, target_id, edge_type, created_at) VALUES (:c, :m, 'CONTAINS', now())"),
            {"c": f"chat:{chat_id}", "m": mid},
        )


async def talk(db_manager, chat_id, start, pairs):
    n = start
    for u, a in pairs:
        await add_message(db_manager, chat_id, n, u, "user")
        await add_message(db_manager, chat_id, n + 1, a, "model")
        n += 2
    return n


@pytest.fixture
async def world(db_manager):
    yield db_manager
    async with db_manager.get_session() as s:
        await s.execute(text("DELETE FROM nodes WHERE id LIKE 'chat:%' OR id LIKE 'msg:%'"))


async def passages(store, user, chat=None):
    async with store.session() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT provenance FROM kg_nodes WHERE node_type = 'chat_chunk' AND user_id = :u "
                    "AND (CAST(:c AS text) IS NULL OR provenance->>'chat_id' = :c) "
                    "ORDER BY (provenance->>'turn_start')::int, (provenance->>'part')::int"
                ),
                {"u": user, "c": chat},
            )
        ).all()
    return [r[0] for r in rows]


async def test_indexing_pairs_turns_skips_tool_rows_and_is_incremental(store, world):
    await make_chat(world, "c1", ALICE, "Gateway certs")
    n = await talk(world, "c1", 1, [("rotate the certificate?", "use certbot"), ("and staging?", "same")])
    await add_message(world, "c1", n, "tool says certificate", "model", message_type="tool_result")
    await add_message(world, "c1", n + 1, "internal certificate nudge", "user", internal=True)
    r = await C.index_chat(store, "c1", embed)
    assert r["status"] == "indexed" and r["passages"] == 2
    rows = await passages(store, ALICE)
    assert [(p["turn_start"], p["turn_end"], p["chat_id"], p["chat_title"]) for p in rows] == [
        (1, 1, "c1", "Gateway certs"), (2, 2, "c1", "Gateway certs"),
    ]
    assert all(p["origin"] == "chat" and p["at"] for p in rows)
    again = await C.index_chat(store, "c1", embed)
    assert len(await passages(store, ALICE)) == 2  # idempotent: the last turn is replaced, not doubled
    assert again["passages"] == 1
    await talk(world, "c1", n + 2, [("and prod?", "also certbot")])
    assert (await C.index_chat(store, "c1", embed))["passages"] == 2  # turn 2 again + the new turn 3
    assert [p["turn_start"] for p in await passages(store, ALICE)] == [1, 2, 3]
    forced = await C.index_chat(store, "c1", embed, force=True)
    assert forced["passages"] == 3 and len(await passages(store, ALICE)) == 3
    dry = await C.index_chat(store, "c1", embed, force=True, dry_run=True)
    assert dry["status"] == "dry_run" and len(await passages(store, ALICE)) == 3


async def test_delegate_chats_learning_off_and_foreign_chats_are_not_indexed(store, world):
    await make_chat(world, "d1", ALICE, "Delegate", {"delegate": {"name": None, "via": "opening"}})
    await make_chat(world, "l1", ALICE, "Private", {"learning_enabled": False})
    await make_chat(world, "b1", BOB, "Bob's")
    for cid in ("d1", "l1", "b1"):
        await talk(world, cid, 1, [("certificate question", "answer")])
    assert (await C.index_chat(store, "d1", embed))["status"] == "skipped"
    assert (await C.index_chat(store, "l1", embed))["status"] == "skipped"
    assert (await C.index_chat(store, "b1", embed, user_id=ALICE))["status"] == "skipped"
    assert (await C.index_chat(store, "nope", embed))["status"] == "missing"
    assert (await C.index_chat(store, "c1:task:9", embed))["status"] == "missing"
    assert await passages(store, ALICE) == [] and await passages(store, BOB) == []
    # turning learning off later removes what was indexed
    await C.index_chat(store, "b1", embed)
    assert len(await passages(store, BOB)) == 1
    async with world.get_session() as s:
        await s.execute(text(
            "UPDATE nodes SET properties = CAST(CAST(properties AS jsonb) || '{\"learning_enabled\": false}' AS json) "
            "WHERE id = 'chat:b1'"))
    assert (await C.index_chat(store, "b1", embed))["removed"] == 1
    assert await passages(store, BOB) == []


async def test_search_is_scoped_to_the_user_a_chat_and_excludes_the_current_chat(store, world):
    await make_chat(world, "c1", ALICE, "Gateway certs")
    await make_chat(world, "c2", ALICE, "Other")
    await make_chat(world, "b1", BOB, "Bob certs")
    await talk(world, "c1", 1, [("rotate the certificate?", "use certbot INC-777")])
    await talk(world, "c2", 1, [("what about the certificate on prod?", "renew it")])
    await talk(world, "b1", 1, [("rotate the certificate?", "bob secret")])
    for cid in ("c1", "c2", "b1"):
        await C.index_chat(store, cid, embed)

    hits = await store.search_chat_chunks(ALICE, unit(5), "certificate", k=10, mode="hybrid")
    assert {h["provenance"]["chat_id"] for h in hits} == {"c1", "c2"}
    assert "bob secret" not in json.dumps([h["summary"] for h in hits])
    assert {h["provenance"]["chat_id"] for h in await store.search_chat_chunks(
        BOB, unit(5), "certificate", k=10)} == {"b1"}
    only = await store.search_chat_chunks(ALICE, unit(5), "certificate", k=10, chat_id="c2")
    assert {h["provenance"]["chat_id"] for h in only} == {"c2"}
    rest = await store.search_chat_chunks(ALICE, unit(5), "certificate", k=10, exclude_chat_id="c1:task:3")
    assert {h["provenance"]["chat_id"] for h in rest} == {"c2"}
    # an exact term is found by full text below the vector floor (cosine 0.4 < 0.6)
    await C.index_chat(store, "c1", lambda ts: [emb(0.4) for _ in ts], force=True)
    assert await store.search_chat_chunks(ALICE, unit(0), "INC-777", k=5, mode="vector", min_similarity=0.6) == []
    exact = await store.search_chat_chunks(ALICE, unit(0), "INC-777", k=5, mode="hybrid", min_similarity=0.6)
    assert [h["provenance"]["chat_id"] for h in exact] == ["c1"]
    assert await store.search_chat_chunks(ALICE, unit(5), "x", k=5, chat_id="b1") == []  # not alice's chat


async def test_tools_cite_and_exclude_the_current_chat(store, world):
    await make_chat(world, "c1", ALICE, "Gateway certs")
    await make_chat(world, "cur", ALICE, "Today")
    await talk(world, "c1", 1, [("rotate the certificate?", "use certbot")])
    await talk(world, "cur", 1, [("certificate again", "we are here now")])
    for cid in ("c1", "cur"):
        await C.index_chat(store, cid, embed)
    tools = {t.name: t for t in build_memory_tools(store=store, embedder=lambda q: unit(5))}
    a, b = CURRENT_USER_ID.set(ALICE), CURRENT_THREAD_ID.set("cur")
    try:
        out = await tools["search_chats"].ainvoke({"query": "certificate"})
        assert C.CHAT_LABEL in out and "[Gateway certs §1 · " in out and "chat c1" in out
        assert "we are here now" not in out
        read = await tools["read_chat"].ainvoke({"chat": "gateway"})
        assert "use certbot" in read and "Turns 1-1 of 1" in read
        assert "current chat" in await tools["read_chat"].ainvoke({"chat": "cur"})
        # a rename shows up in citations without re-indexing
        async with world.get_session() as s:
            await s.execute(text(
                "UPDATE nodes SET properties = CAST(CAST(properties AS jsonb) || '{\"chat_name\": \"Renamed\"}' AS json) "
                "WHERE id = 'chat:c1'"))
        assert "[Renamed §1" in await tools["search_chats"].ainvoke({"query": "certificate"})
    finally:
        CURRENT_USER_ID.reset(a)
        CURRENT_THREAD_ID.reset(b)


async def test_read_chat_resolves_ids_titles_and_episodes_for_the_owner_only(store, world):
    await make_chat(world, "c1", ALICE, "Gateway certs")
    await make_chat(world, "c2", ALICE, "Gateway migration")
    await make_chat(world, "b1", BOB, "Bob gateway")
    await make_chat(world, "d1", ALICE, "Gateway delegate", {"delegate": {"name": None}})
    for cid in ("c1", "c2", "b1", "d1"):
        await talk(world, cid, 1, [("hello", "hi " + cid)])
    ep_id, _ = None, None
    async with store.session() as s:
        await store.lock_scope("persona", ALICE, session=s)
        ep_id, _ = await store.upsert_episode(
            ALICE, "c2", "Migration", "summary", unit(3), {"last_at": "2026-12-01T00:00:00"}, session=s
        )

    async def read(ref, user=ALICE):
        return await C.read_chat(ref, user_id=user, store=store, current_chat_id="cur")

    assert "hi c1" in await read("c1") and "hi c1" in await read("certs")
    assert "hi c2" in await read(str(ep_id))
    several = await read("gateway")
    assert "Several chats match" in several and "c1" in several and "c2" in several
    assert "b1" not in several and "d1" not in several
    assert "No chat of yours" in await read("b1")  # bob's chat, asked by alice
    assert "No chat of yours" in await read(str(ep_id), user=BOB)
    assert "hi b1" in await read("b1", user=BOB)


async def test_deleting_a_chat_removes_its_passages_and_only_its_own(store, world, db_manager, monkeypatch):
    from knowledge_graph import retention

    await make_chat(world, "c1", ALICE, "One")
    await make_chat(world, "c2", ALICE, "Two")
    for cid in ("c1", "c2"):
        await talk(world, cid, 1, [("certificate?", "yes")])
        await C.index_chat(store, cid, embed)
    monkeypatch.setattr(retention, "_postgres_configured", lambda: True)
    monkeypatch.setattr("database.database.get_database_manager", lambda *a, **k: db_manager)

    async def no_redis(keys):
        return 0

    async def no_event(*a, **k):
        pass

    monkeypatch.setattr(retention, "_delete_redis_keys", no_redis)
    monkeypatch.setattr("events.resource_events.emit_resource_event", no_event)
    result = await retention.purge_chat("c1", ALICE)
    assert result["chat_passages_deleted"] == 1
    assert await passages(store, ALICE, "c1") == [] and len(await passages(store, ALICE, "c2")) == 1
    result = await retention.purge_user(ALICE, [])
    assert result["chat_passages_deleted"] == 1 and await passages(store, ALICE) == []


async def test_no_general_memory_path_returns_a_chat_passage(store, world):
    from knowledge_graph import brain
    from knowledge_graph.recall import get_memory_node

    await make_chat(world, "c1", ALICE, "Gateway certs")
    await talk(world, "c1", 1, [("rotate the certificate?", "use certbot INC-777")])
    await C.index_chat(store, "c1", embed)
    chunk_id = (await store.search_chat_chunks(ALICE, unit(5), "certificate", k=1))[0]["id"]
    for user in (ALICE, BOB, None):
        ctx = await store.domain_context(unit(5), k=10, user_id=user, min_similarity=0.0)
        assert not [n for n in ctx if n["node_type"] == "chat_chunk"]
        out = await search_memory("certbot INC-777", user_id=user, store=store, embedder=lambda q: unit(5))
        assert "use certbot" not in out and C.CHAT_LABEL not in out
    for user in (ALICE, BOB):
        assert (await get_memory_node(str(chunk_id), user_id=user, store=store)).startswith("Error:")
    scope = brain._scope_predicate(("domain", "persona"))
    async with store.session() as s:
        n = (await s.execute(text(f"SELECT count(*) FROM kg_nodes WHERE {scope}"), {"user_id": ALICE})).scalar()
    assert n == 0


async def test_reindex_all_backfills_one_user_and_reports_failures(store, world):
    await make_chat(world, "c1", ALICE, "One")
    await make_chat(world, "b1", BOB, "Bob")
    await make_chat(world, "d1", ALICE, "Delegate", {"delegate": {"name": None}})
    for cid in ("c1", "b1", "d1"):
        await talk(world, cid, 1, [("certificate?", "yes"), ("more?", "sure")])
    seen = []
    results = await C.reindex_all(store, embed_batch=embed, user_id=ALICE, on_result=seen.append)
    assert {r["chat_id"]: r["status"] for r in results} == {"c1": "indexed", "d1": "skipped"}
    assert len(await passages(store, ALICE)) == 2 and await passages(store, BOB) == []
    dry = await C.reindex_all(store, embed_batch=embed, chat_id="b1", dry_run=True)
    assert [(r["status"], r["passages"]) for r in dry] == [("dry_run", 2)] and await passages(store, BOB) == []

    def broken(texts):
        raise RuntimeError("no embedder")

    failed = await C.reindex_all(store, embed_batch=broken, chat_id="b1")
    assert failed[0]["status"] == "failed"


# -- the compiler indexes a chat after it compiled it ------------------------------------


def _compiler(store, embedder):
    import fakeredis
    from conftest import DIM
    from langchain_core.messages import AIMessage, HumanMessage

    from knowledge_graph.compiler import GraphCompiler
    from knowledge_graph.schema import GraphDelta

    async def loader(thread_id, checkpoint_id):
        return [HumanMessage("rotate the certificate?", id="m1"), AIMessage("use certbot", id="m2")]

    async def extractor(text_, mode, speaker=None, delegate=False):
        return GraphDelta.model_validate({"episode": {"title": "Certs", "summary": "Rotated a certificate."}})

    async def no_gap(a, b):
        return None

    return GraphCompiler(
        store, redis_client=fakeredis.FakeRedis(), state_loader=loader, extractor=extractor,
        gap_hypothesizer=no_gap, embedder=embedder, embedding_dim=DIM,
    )


async def test_compiling_a_chat_indexes_it_and_an_index_failure_never_breaks_the_compile(store, world):
    await make_chat(world, "c1", ALICE, "Gateway certs")
    await talk(world, "c1", 1, [("rotate the certificate?", "use certbot")])
    result = await _compiler(store, embed).compile("c1", "ck1", mode="chat", user_id=ALICE)
    assert result["status"] == "compiled"
    assert [p["turn_start"] for p in await passages(store, ALICE, "c1")] == [1]

    await make_chat(world, "c2", ALICE, "Second")
    await talk(world, "c2", 1, [("rotate the certificate?", "use certbot")])
    calls = []

    def flaky(texts):
        calls.append(len(texts))
        if len(calls) > 1:  # the compile's own embedding works, the index's does not
            raise RuntimeError("embedder down")
        return embed(texts)

    result = await _compiler(store, flaky).compile("c2", "ck2", mode="chat", user_id=ALICE)
    assert result["status"] == "compiled" and await passages(store, ALICE, "c2") == []
