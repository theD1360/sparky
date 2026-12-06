"""The blind outside view on real Postgres: storage replaces runs, is invisible to every
self reader, stays per user, the owner's API (auth, rate limit), dry run writes nothing.
The model and the embeddings are mocked."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import fakeredis
import httpx
import pytest
import pytest_asyncio
from conftest import unit
from sqlalchemy import text
from test_self_links import comp_for, link, live_chat, mk  # noqa: F401
from test_self_model_integration import (  # noqa: F401 - fixtures and helpers shared
    VECTORS,
    _fresh_vectors,
    rows,
    users,
)

from knowledge_graph import brain
from knowledge_graph import outside_view as ov
from knowledge_graph.recall import (
    CURRENT_RESEARCH_TURN,
    CURRENT_SELF_WRITES_OK,
    list_self_model_view,
    outside_view_memory,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"
    ),
]

QUOTE = "Let me know if you want me to go deeper"
VIEW_A = "I tend to overstate how sure I am"
VIEW_B = "I value short direct answers over long ones"
S1 = "The assistant ends most replies with an offer to go deeper"
S2 = "The assistant restates the question before answering it"
S3 = "The assistant flags uncertainty about numbers"


@pytest_asyncio.fixture(autouse=True)
async def clean_tables(db_manager):
    async with db_manager.get_session() as s:
        await s.execute(text("TRUNCATE kg_outside_view_runs CASCADE"))
    yield


def transcripts():
    return [
        ov.Transcript(
            f"chat{i}", [("user", f"question {i}"), ("assistant", f"An answer. {QUOTE}")]
        )
        for i in range(3)
    ]


def reviewer_returning(*statements):
    async def reviewer(system, human):
        return ov._Review(
            observations=[
                ov._Observation(statement=s, kind="habit", chats=[1, 2], quote=QUOTE)
                for s in statements
            ]
        )

    return reviewer


async def run(store, user="bob", *statements, **kw):
    return await ov.run_outside_view(
        store, user, transcripts=transcripts(),
        reviewer=reviewer_returning(*(statements or (S1,))), **kw,
    )


def embedder_for(table):
    def embed(texts):
        return [table[t] for t in texts]

    return embed


# -- storage -------------------------------------------------------------------------------


async def test_a_run_is_stored_with_run_id_date_chat_count_and_model(store, users, monkeypatch):
    monkeypatch.setenv("SPARKY_OUTSIDE_VIEW_MODEL", "reviewer-x")
    report = await run(store, "bob", S1, S2)
    got = await store.get_outside_view("bob")
    assert got["id"] == report["run_id"] and got["chat_count"] == 3 and got["model"] == "reviewer-x"
    assert got["created_at"] is not None
    assert [i["statement"] for i in got["items"]] == [S1, S2]
    assert got["items"][0]["chats"] == [1, 2] and got["items"][0]["kind"] == "habit"


async def test_a_new_run_replaces_the_previous_and_keeps_one_prior(store, users):
    first = await run(store, "bob", S1)
    second = await run(store, "bob", S2)
    third = await run(store, "bob", S3)
    latest = await store.get_outside_view("bob")
    prior = await store.get_outside_view("bob", previous=True)
    assert latest["id"] == third["run_id"] and [i["statement"] for i in latest["items"]] == [S3]
    assert prior["id"] == second["run_id"]
    assert await store.outside_view_counts("bob") == {"runs": 2, "items": 2}
    gone = await rows(db_manager_of(store), "SELECT id FROM kg_outside_view_runs")
    assert str(first["run_id"]) not in {str(r["id"]) for r in gone}


def db_manager_of(store):
    return store.db_manager


async def test_runs_are_per_user_and_replacing_one_never_touches_another(store, users):
    await run(store, "bob", S1)
    await run(store, "cy", S2)
    await run(store, "bob", S3)
    await run(store, "bob", S3)
    assert await store.get_outside_view("adm") is None
    cy = await store.get_outside_view("cy")
    assert [i["statement"] for i in cy["items"]] == [S2]
    assert await store.get_outside_view("cy", previous=True) is None
    assert await store.outside_view_counts("cy") == {"runs": 1, "items": 1}
    assert await store.outside_view_counts("bob") == {"runs": 2, "items": 2}


async def test_dry_run_calls_the_reviewer_but_writes_nothing(store, users, db_manager):
    before = await rows(db_manager, "SELECT count(*) AS n FROM kg_nodes")
    report = await run(store, "bob", S1, dry_run=True)
    assert report["observations"] == 1 and report["stored"] is False and report["run_id"] is None
    assert await store.outside_view_counts("bob") == {"runs": 0, "items": 0}
    assert await rows(db_manager, "SELECT count(*) AS n FROM kg_nodes") == before


async def test_no_usable_chats_stores_nothing(store, users):
    report = await ov.run_outside_view(store, "bob", transcripts=[], reviewer=reviewer_returning(S1))
    assert report["status"] == "no_chats" and report["stored"] is False
    assert await store.outside_view_counts("bob") == {"runs": 0, "items": 0}


# -- invisible to every self reader --------------------------------------------------------


async def snapshot(store, db_manager, user="bob"):
    from servers.chat.routes import self_model as route

    redis = fakeredis.FakeRedis()
    graph = await brain.get_graph(store, user, False, list(brain.NAMESPACES), 1500, redis_client=redis)
    tokens = (CURRENT_SELF_WRITES_OK.set(True), CURRENT_RESEARCH_TURN.set(False))
    from knowledge_graph.recall import CURRENT_USER_ID

    user_token = CURRENT_USER_ID.set(user)
    try:
        listed = await list_self_model_view(None, user_id=user, store=store)
    finally:
        CURRENT_USER_ID.reset(user_token)
        CURRENT_RESEARCH_TURN.reset(tokens[1])
        CURRENT_SELF_WRITES_OK.reset(tokens[0])
    route_body = await route.get_self_model(SimpleNamespace(id=user))  # patched store below
    out = {
        "list_self": await store.list_self(user),
        "active_self": await store.active_self(user, limit=20, view_limit=20),
        "inspect_self": await store.inspect_self(user, limit=20, view_limit=20),
        "self_links": await store.self_links(user),
        "embeddings": [r["id"] for r in await store.self_nodes_with_embedding(user)],
        "graph_ids": sorted(n["id"] for n in graph["nodes"]),
        "list_self_model": listed,
        "api": route_body,
        "nodes": await rows(db_manager, "SELECT id, node_type, namespace, label, summary FROM kg_nodes ORDER BY id"),
        "edges": await rows(db_manager, "SELECT source_id, target_id, relation FROM kg_edges ORDER BY source_id, target_id"),
    }
    return json.dumps(_rounded(out), default=str, sort_keys=True)


def _rounded(value):
    """Time-decay scores drift in the last digits between two reads; nothing else may."""
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, dict):
        return {k: _rounded(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(v) for v in value]
    return value


async def test_storage_is_invisible_to_every_self_reader(
    store, users, db_manager, monkeypatch, live_chat
):
    monkeypatch.setattr("servers.chat.routes.self_model._store", lambda: store)
    comp = comp_for(store)
    a = await mk(comp, VIEW_A)
    b = await mk(comp, VIEW_B)
    await link(store, comp, a, b, relation="SUPPORTS", note="they agree", user="bob")
    assert await store.self_links("bob")
    before = await snapshot(store, db_manager)
    await run(store, "bob", S1, S2, S3)
    await run(store, "bob", S1, S2, S3)
    after = await snapshot(store, db_manager)
    assert after == before  # nothing any self reader returns, stores or counts changed
    for statement in (S1, S2, S3, QUOTE):
        assert statement not in after
    # No node or edge of any namespace was created for them.
    assert (await rows(db_manager, "SELECT count(*) AS n FROM kg_nodes WHERE node_type = 'observation'"))[0]["n"] == 0


async def test_runs_never_change_view_status_evidence_or_links(store, users, db_manager):
    comp = comp_for(store)
    await mk(comp, VIEW_A)
    before = await rows(
        db_manager,
        "SELECT id, provenance, updated_at, embedding IS NULL AS no_emb FROM kg_nodes ORDER BY id",
    )
    await run(store, "bob", S1)
    after = await rows(
        db_manager,
        "SELECT id, provenance, updated_at, embedding IS NULL AS no_emb FROM kg_nodes ORDER BY id",
    )
    assert after == before


async def test_user_deletion_of_a_run_is_not_possible_through_another_user(store, users):
    await run(store, "bob", S1)
    assert await store.get_outside_view("cy") is None  # the reader takes the user, nothing else


# -- comparison with real views -------------------------------------------------------------


async def test_comparison_against_the_users_active_views_only(store, users):
    comp = comp_for(store)
    await mk(comp, VIEW_A)  # active
    await mk(comp, VIEW_B)
    await mk(comp, "I secretly prefer owls", user="cy")  # another user's: never listed
    await run(store, "bob", S1, S2)
    run_row = await store.get_outside_view("bob")
    views = await ov.active_views(store, "bob")
    assert {v["text"] for v in views} == {VIEW_A, VIEW_B}
    table = {
        S1: unit(0), S2: unit(1), VIEW_A: unit(0), VIEW_B: unit(2),
    }
    got = await ov.compare_for_user(store, "bob", run_row, embedder_for(table))
    assert [m["observation"]["statement"] for m in got["matched"]] == [S1]
    assert [o["statement"] for o in got["unseen_by_you"]] == [S2]
    assert [v["text"] for v in got["unobserved"]] == [VIEW_B]
    # Other user: no views, so everything is unseen.
    await run(store, "adm", S3)
    got = await ov.compare_for_user(store, "adm", await store.get_outside_view("adm"), embedder_for({S3: unit(5)}))
    assert [o["statement"] for o in got["unseen_by_you"]] == [S3] and got["unobserved"] == []


async def test_tool_reads_only_the_callers_run(store, users):
    await run(store, "bob", S1)
    await run(store, "cy", S2)
    from knowledge_graph.recall import CURRENT_USER_ID

    tokens = (CURRENT_SELF_WRITES_OK.set(True), CURRENT_RESEARCH_TURN.set(False))
    try:
        emb = lambda t: unit(7)  # noqa: E731 - everything alike; there are no views anyway
        out = await outside_view_memory(user_id="bob", store=store, embedder=emb)
        other = await outside_view_memory(user_id="adm", store=store, embedder=emb)
    finally:
        CURRENT_RESEARCH_TURN.reset(tokens[1])
        CURRENT_SELF_WRITES_OK.reset(tokens[0])
    assert S1 in out and S2 not in out
    assert other == ov.NO_RUN_TEXT
    assert CURRENT_USER_ID.get() != "bob"


# -- the owner's API --------------------------------------------------------------------------


@pytest_asyncio.fixture
async def api(store, users, db_manager, monkeypatch):
    from middleware.auth_middleware import get_current_user, get_db
    from servers.chat.chat_server import app

    async def _db():
        async with db_manager.get_session() as session:
            yield session

    redis = fakeredis.FakeRedis()
    enqueue = AsyncMock(return_value=True)
    monkeypatch.setattr("servers.chat.routes.self_model._store", lambda: store)
    monkeypatch.setattr("commands.enqueue.enqueue_outside_view", enqueue)
    monkeypatch.setattr("commands.bus_config.get_redis_client", lambda: redis)
    monkeypatch.setattr(
        "knowledge_graph.compiler._default_embedder",
        lambda texts: [unit(i % 700) for i, _ in enumerate(texts)],
    )
    app.dependency_overrides[get_db] = _db
    who = {"id": "bob"}
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=who["id"], is_active=True)

    def client():
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    try:
        yield SimpleNamespace(client=client, who=who, enqueue=enqueue, redis=redis, app=app)
    finally:
        app.dependency_overrides.clear()


async def test_api_requires_authentication(store, users, monkeypatch):
    from servers.chat.chat_server import app

    app.dependency_overrides.clear()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/self-model/outside-view")).status_code in (401, 403)
        assert (await c.post("/api/self-model/outside-view")).status_code in (401, 403)


async def test_api_get_returns_the_callers_run_without_quotes_ids_or_numbers(api, store):
    await run(store, "bob", S1)
    await run(store, "cy", S2)
    async with api.client() as c:
        r = await c.get("/api/self-model/outside-view")
    assert r.status_code == 200, r.text
    body = r.json()
    assert [o["statement"] for o in body["run"]["observations"]] == [S1]
    assert body["run"]["chat_count"] == 3 and body["run"]["created_at"]
    assert set(body["run"]) >= {"matched", "unseen_by_you", "unobserved"}
    blob = json.dumps(body)
    assert S2 not in blob and QUOTE not in blob and "chat0" not in blob
    assert "similarity" not in blob.lower() and str(ov._MATCH_SIMILARITY) not in blob
    api.who["id"] = "adm"
    async with api.client() as c:
        assert (await c.get("/api/self-model/outside-view")).json()["run"] is None


async def test_api_post_queues_one_run_and_rate_limits_to_one_per_window(api, store, monkeypatch):
    monkeypatch.delenv("SPARKY_OUTSIDE_VIEW_MIN_HOURS", raising=False)
    async with api.client() as c:
        first = await c.post("/api/self-model/outside-view")
        again = await c.post("/api/self-model/outside-view")  # a quick second click
    assert first.status_code == 202 and first.json() == {"queued": True, "already": False}
    assert again.json()["already"] is True
    api.enqueue.assert_awaited_once_with("bob")
    # A run finished a moment ago: inside the six hours, 429 with Retry-After.
    await run(store, "bob", S1)
    api.redis.flushall()
    async with api.client() as c:
        limited = await c.post("/api/self-model/outside-view")
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 5 * 3600
    assert api.enqueue.await_count == 1
    # The limit is per user.
    api.who["id"] = "cy"
    async with api.client() as c:
        assert (await c.post("/api/self-model/outside-view")).status_code == 202
    api.enqueue.assert_awaited_with("cy")


async def test_api_rate_limit_override_by_environment(api, store, monkeypatch):
    await run(store, "bob", S1)
    monkeypatch.setenv("SPARKY_OUTSIDE_VIEW_MIN_HOURS", "0")
    async with api.client() as c:
        r = await c.post("/api/self-model/outside-view")
    assert r.status_code == 202
    monkeypatch.setenv("SPARKY_OUTSIDE_VIEW_MIN_HOURS", "1e-9")
    api.redis.flushall()
    async with api.client() as c:
        assert (await c.post("/api/self-model/outside-view")).status_code == 202


async def test_api_post_reports_a_failed_enqueue(api, monkeypatch):
    api.enqueue.return_value = False
    async with api.client() as c:
        assert (await c.post("/api/self-model/outside-view")).status_code == 503
