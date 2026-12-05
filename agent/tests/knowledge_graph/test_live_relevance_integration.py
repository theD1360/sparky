"""Edge relevance, episodes in the brain map, chat learning flag (real Postgres)."""

from __future__ import annotations

import math
import os
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import fakeredis
import httpx
import pytest
import pytest_asyncio
from conftest import emb, unit
from sqlalchemy import text
from test_brain_integration import (  # noqa: F401  (fixtures)
    A, ADM, ALL, B, add_edge, add_node, ids_of, fake_redis, users, world,
)
from test_retention_integration import checkpointer  # noqa: F401  (fixture)

from knowledge_graph import brain
from knowledge_graph import relevance as rel

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"
    ),
]


async def set_age(store, edge_id_pair, days):
    a, b = edge_id_pair
    async with store.session() as s:
        await s.execute(
            text(
                "UPDATE kg_edges SET last_reinforced_at = now() - make_interval(days => :d) "
                "WHERE source_id = :a AND target_id = :b"
            ),
            {"d": days, "a": uuid.UUID(a), "b": uuid.UUID(b)},
        )


async def sql_relevance(store, a, b):
    async with store.session() as s:
        row = (
            await s.execute(
                text(
                    f"SELECT {rel.relevance_sql('e', 'x', 'y')} AS r, "
                    f"{rel.similarity_sql('x', 'y')} AS s, e.weight AS w, "
                    "e.last_reinforced_at AS lr, CAST(x.embedding AS text) AS xe, "
                    "CAST(y.embedding AS text) AS ye "
                    "FROM kg_edges e JOIN kg_nodes x ON x.id = e.source_id "
                    "JOIN kg_nodes y ON y.id = e.target_id "
                    "WHERE e.source_id = :a AND e.target_id = :b"
                ),
                {"a": uuid.UUID(a), "b": uuid.UUID(b)},
            )
        ).mappings().one()
    return dict(row)


def vec(txt):
    return None if txt is None else [float(x) for x in txt.strip("[]").split(",")]


@pytest.mark.parametrize("evidence,days,ea,eb", [
    (1, 0, unit(0), emb(0.8)),
    (5, 10, unit(0), emb(0.3)),
    (9, 400, unit(0), unit(0)),
    (3, 3, unit(0), None),
    (3, 3, None, None),
    (2, 1, unit(0), unit(1)),  # orthogonal: similarity 0
    (3, 3, [0.0] * 768, unit(0)),  # zero vector: pgvector gives NaN -> neutral
])
async def test_sql_and_python_relevance_agree(store, evidence, days, ea, eb):
    a = await add_node(store, "domain", "concept", "A", ea)
    b = await add_node(store, "domain", "concept", "B", eb)
    await add_edge(store, a, b, "domain", evidence=evidence)
    await set_age(store, (a, b), days)
    row = await sql_relevance(store, a, b)
    py, sim = rel.edge_relevance(
        row["w"], row["lr"], vec(row["xe"]), vec(row["ye"]),
        datetime.now(timezone.utc),
    )
    assert float(row["r"]) == pytest.approx(py, abs=2e-4)
    assert not math.isnan(float(row["r"])) and not math.isnan(py)
    if ea is None or eb is None or ea == [0.0] * 768:
        assert row["s"] is None and sim is None
    else:
        assert float(row["s"]) == pytest.approx(sim, abs=1e-6)


# -- graph / detail payloads --------------------------------------------------------------


async def test_graph_links_carry_relevance_and_null_similarity(store, world):
    body = await brain.build_graph(store, B, False, ALL, 1500)
    edge = next(
        l for l in body["links"]
        if l["kind"] == "edge" and {l["source"], l["target"]} == {world.d1, world.d2}
    )
    assert edge["similarity"] == pytest.approx(0.8, abs=1e-3)
    assert edge["relevance"] == pytest.approx(0.8 * math.log1p(1.0) / math.log1p(5.0), abs=1e-3)
    sim_link = next(l for l in body["links"] if l["kind"] == "similar")
    # a computed link carries relevance from the similarity alone, on the edge scale
    # (cosine x a once-seen edge's strength), no longer the raw cosine
    assert sim_link["relevance"] == sim_link["weight"]
    assert sim_link["relevance"] == pytest.approx(
        sim_link["similarity"] * math.log1p(1.0) / math.log1p(5.0), abs=1e-3
    )
    assert sim_link["relevance"] < sim_link["similarity"]
    # B's anchor has no embedding -> neutral similarity, flagged null
    anchor_edge = next(
        l for l in body["links"]
        if {l["source"], l["target"]} == {world.b_anchor, world.b_goal}
    )
    assert anchor_edge["similarity"] is None
    assert anchor_edge["relevance"] == pytest.approx(0.5 * math.log1p(1.5) / math.log1p(5.0), abs=1e-3)


async def test_node_detail_neighbours_ordered_by_relevance(store, users):
    hub = await add_node(store, "domain", "concept", "Hub", unit(0))
    weak_far = await add_node(store, "domain", "concept", "WeakFar", unit(3))
    strong_near = await add_node(store, "domain", "concept", "StrongNear", emb(0.95))
    mid = await add_node(store, "domain", "concept", "Mid", emb(0.6))
    await add_edge(store, hub, weak_far, "domain", evidence=17)  # heavy weight, orthogonal
    await add_edge(store, hub, strong_near, "domain", evidence=3)
    await add_edge(store, hub, mid, "domain", evidence=3)
    body = await brain.get_node_detail(store, A, False, hub)
    edges = [n for n in body["neighbors"] if n["kind"] == "edge"]
    assert [n["label"] for n in edges] == ["StrongNear", "Mid", "WeakFar"]
    rels = [n["relevance"] for n in edges]
    assert rels == sorted(rels, reverse=True) and all("similarity" in n for n in edges)
    assert edges[-1]["relevance"] == 0.0 and edges[-1]["similarity"] == 0.0


# -- store.domain_context neighbours --------------------------------------------------------


async def test_domain_context_orders_by_relevance_and_applies_floor(store, monkeypatch):
    monkeypatch.delenv("SPARKY_KG_MIN_EDGE_RELEVANCE", raising=False)  # default 0.05
    hub = await add_node(store, "domain", "concept", "Hub", unit(0))
    heavy_unrelated = await add_node(store, "domain", "concept", "HeavyUnrelated", unit(7))
    light_related = await add_node(store, "domain", "concept", "LightRelated", emb(0.9))
    no_emb = await add_node(store, "domain", "concept", "NoEmbedding", None)
    barely = await add_node(store, "domain", "concept", "Barely", emb(0.05))
    await add_edge(store, hub, heavy_unrelated, "domain", evidence=17)  # was first by weight
    await add_edge(store, hub, light_related, "domain", evidence=1)
    await add_edge(store, hub, no_emb, "domain", evidence=5)
    await add_edge(store, hub, barely, "domain", evidence=1)
    ctx = await store.domain_context(unit(0), k=1)
    labels = [n["label"] for n in ctx[0]["neighbors"]]
    # LightRelated .9*.387=.35, NoEmbedding .5*.61=.31; Barely .05*.387=.02 and
    # HeavyUnrelated (cosine 0) fall under the floor
    assert labels == ["LightRelated", "NoEmbedding"]
    assert all(0.05 <= n["relevance"] <= 1 for n in ctx[0]["neighbors"])
    monkeypatch.setenv("SPARKY_KG_MIN_EDGE_RELEVANCE", "0")
    ctx = await store.domain_context(unit(0), k=1)
    assert [n["label"] for n in ctx[0]["neighbors"]][:2] == ["LightRelated", "NoEmbedding"]
    assert len(ctx[0]["neighbors"]) == 4


@pytest.mark.parametrize("days", [0, 60])
async def test_once_seen_edge_at_cosine_point_six_survives_the_default_floor(store, monkeypatch, days):
    monkeypatch.delenv("SPARKY_KG_MIN_EDGE_RELEVANCE", raising=False)
    hub = await add_node(store, "domain", "concept", "Hub", unit(0))
    other = await add_node(store, "domain", "concept", "Related", emb(0.6))
    await add_edge(store, hub, other, "domain", evidence=1)  # weight 1.0
    await set_age(store, (hub, other), days)
    ctx = await store.domain_context(unit(0), k=1)
    assert [n["label"] for n in ctx[0]["neighbors"]] == ["Related"]


async def test_domain_context_floor_keeps_private_neighbour_rules(store, monkeypatch):
    monkeypatch.setenv("SPARKY_KG_MIN_EDGE_RELEVANCE", "0")
    hub = await add_node(store, "domain", "concept", "Hub", unit(0),
                         prov={"source_urls": ["https://x.example"]})
    mine = str(await store.insert_node(
        "domain", "concept", "Private", "s", emb(0.9),
        {"origin": "conversation", "sources": []}, user_id=A, private=True))
    await add_edge(store, hub, mine, "domain", evidence=5)
    ctx = await store.domain_context(unit(0), k=1, user_id=A, origin="cited")
    assert ctx[0]["neighbors"] == []  # shared hit never exposes a private neighbour


# -- episodes in the map ------------------------------------------------------------------------


async def _episode(store, user, thread, vec_):
    async with store.session() as s:
        await store.lock_scope("persona", user, session=s)
        eid, _ = await store.upsert_episode(
            user, thread, "Chat title", "We talked about tea.", vec_,
            {"last_at": "2026-12-03"}, session=s,
        )
    return str(eid)


async def test_episodes_only_when_requested_and_only_own(store, world):
    mine = await _episode(store, A, "t1", unit(11))
    theirs = await _episode(store, B, "t2", unit(12))
    default = await brain.build_graph(store, A, False, ALL, 1500)
    assert mine not in ids_of(default)
    with_eps = await brain.build_graph(store, A, False, ALL, 1500, include_episodes=True)
    assert mine in ids_of(with_eps) and theirs not in ids_of(with_eps)
    ep = next(n for n in with_eps["nodes"] if n["id"] == mine)
    assert ep["namespace"] == "persona" and ep["type"] == "episode"
    assert with_eps["stats"]["by_type"]["episode"] == 1
    # node detail
    assert await brain.get_node_detail(store, A, False, mine) is None
    detail = await brain.get_node_detail(store, A, False, mine, include_episodes=True)
    assert detail["node"]["type"] == "episode" and detail["can_forget"] is False
    assert await brain.get_node_detail(store, A, False, theirs, include_episodes=True) is None


async def test_cache_key_separates_episode_graphs(store, world, fake_redis):
    await _episode(store, A, "t1", unit(11))
    plain = await brain.get_graph(store, A, False, ALL, 1500, redis_client=fake_redis)
    eps = await brain.get_graph(store, A, False, ALL, 1500, redis_client=fake_redis,
                                include_episodes=True)
    assert eps["stats"]["nodes"] == plain["stats"]["nodes"] + 1


@pytest_asyncio.fixture
async def api(store, world, monkeypatch):
    from middleware.auth_middleware import get_current_user, get_db
    from servers.chat.chat_server import app

    async def _db():
        yield object()

    async def _admin(user, db):
        return False

    monkeypatch.setattr("servers.chat.routes.brain._store", lambda: store)
    monkeypatch.setattr("servers.chat.routes.brain._is_admin", _admin)
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=A, is_active=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c
    app.dependency_overrides.clear()


async def test_http_include_episodes_param(api, store):
    eid = await _episode(store, A, "t1", unit(11))
    off = (await api.get("/api/brain/graph")).json()
    on = (await api.get("/api/brain/graph?include_episodes=true")).json()
    assert eid not in ids_of(off) and eid in ids_of(on)
    assert (await api.get(f"/api/brain/node/{eid}")).status_code == 404
    r = await api.get(f"/api/brain/node/{eid}?include_episodes=true")
    assert r.status_code == 200 and r.json()["node"]["type"] == "episode"


# -- learning flag ---------------------------------------------------------------------------------


async def _chat(db_manager, chat_id, owner):
    async with db_manager.get_session() as s:
        await s.execute(
            text(
                "INSERT INTO nodes (id, node_type, label, properties, created_at, updated_at) "
                "VALUES (:id, 'Chat', 'c', CAST(:p AS json), now(), now()) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"id": f"chat:{chat_id}", "p": f'{{"user_id": "{owner}", "chat_id": "{chat_id}"}}'},
        )


async def _drop_chats(db_manager, *ids):
    async with db_manager.get_session() as s:
        for i in ids:
            await s.execute(text("DELETE FROM nodes WHERE id = :i"), {"i": f"chat:{i}"})


async def test_learning_flag_store_default_and_task_threads(store, db_manager):
    cid = f"c-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, cid, A)
    try:
        assert await store.chat_learning_enabled(cid) is True
        assert await store.chat_learning_enabled("no-such-chat") is True
        from database.repository import KnowledgeRepository

        repo = KnowledgeRepository(db_manager)
        await repo.set_chat_learning(cid, False)
        assert await store.chat_learning_enabled(cid) is False
        assert await store.chat_learning_enabled(f"{cid}:task:t1") is False
        await repo.set_chat_learning(cid, True)
        assert await store.chat_learning_enabled(cid) is True
    finally:
        await _drop_chats(db_manager, cid)


async def test_learning_route_is_owner_only_and_emits(db_manager, monkeypatch, published_resource_events):
    from database.repository import KnowledgeRepository
    from middleware.auth_middleware import get_current_user
    from servers.chat.chat_server import app
    from servers.chat.routes import user as user_routes

    cid = f"c-{uuid.uuid4().hex[:8]}"
    await _chat(db_manager, cid, A)
    repo = KnowledgeRepository(db_manager)
    monkeypatch.setattr(user_routes, "_ensure_db", AsyncMock(return_value=repo))
    who = {"id": A}
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=who["id"], is_active=True)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            url = f"/api/user/{A}/chats/{cid}/learning"
            r = await c.patch(url, json={"enabled": False})
            assert r.status_code == 200 and r.json() == {"chat_id": cid, "learning_enabled": False}
            assert [(e.resource, e.action, e.id, e.user_id) for e in published_resource_events] == [
                ("chat", "updated", cid, A)
            ]
            node = await repo.get_chat(cid)
            assert node.properties["learning_enabled"] is False
            assert node.properties["user_id"] == A  # other metadata kept
            # someone else's chat id: 404 (and nothing changed / emitted)
            published_resource_events.clear()
            who["id"] = B
            r = await c.patch(f"/api/user/{B}/chats/{cid}/learning", json={"enabled": True})
            assert r.status_code == 404 and published_resource_events == []
            assert (await repo.get_chat(cid)).properties["learning_enabled"] is False
            # path user that is not the caller
            r = await c.patch(url, json={"enabled": True})
            assert r.status_code == 403
            assert (await c.patch(url.replace(cid, "nope"), json={"enabled": True})).status_code in (403, 404)
            who["id"] = A
            assert (await c.patch(url, json={})).status_code == 422
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        await _drop_chats(db_manager, cid)


async def test_chat_list_reports_learning_enabled(db_manager):
    from database.repository import KnowledgeRepository

    repo = KnowledgeRepository(db_manager)
    user = f"lu-{uuid.uuid4().hex[:6]}"
    cid = f"c-{uuid.uuid4().hex[:8]}"
    async with db_manager.get_session() as s:
        await s.execute(
            text("INSERT INTO nodes (id, node_type, label, properties, created_at, updated_at) "
                 "VALUES (:id, 'User', 'u', '{}', now(), now())"),
            {"id": f"user:{user}"},
        )
    try:
        await repo.create_chat(cid, "Hello", user)
        rows = await repo.get_user_chats(user)
        assert rows[0]["learning_enabled"] is True
        await repo.set_chat_learning(cid, False)
        assert (await repo.get_user_chats(user))[0]["learning_enabled"] is False
    finally:
        await _drop_chats(db_manager, cid)
        async with db_manager.get_session() as s:
            await s.execute(text("DELETE FROM nodes WHERE id = :i"), {"i": f"user:{user}"})


# -- events from deletions ---------------------------------------------------------------------------


async def test_purge_chat_emits_one_user_event_when_it_removed_an_episode(
    checkpointer, store, published_resource_events  # noqa: F811
):
    from knowledge_graph.retention import purge_chat

    thread = f"gone-{uuid.uuid4().hex[:8]}"
    await _episode(store, "alice", thread, unit(9))
    with patch("commands.bus_config.get_redis_client", return_value=fakeredis.FakeRedis()):
        await purge_chat(thread, "alice")
    assert [(e.resource, e.action, e.scope, e.user_id) for e in published_resource_events] == [
        ("knowledge", "deleted", "user", "alice")
    ]
    published_resource_events.clear()
    with patch("commands.bus_config.get_redis_client", return_value=fakeredis.FakeRedis()):
        await purge_chat(thread, "alice")  # nothing left: nothing to announce
    assert published_resource_events == []
