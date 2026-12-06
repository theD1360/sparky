"""The grounding record on real Postgres: rows, retention, purge with the chat, per-user
isolation in the tool and the owner's API, and the migration up and down."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import fakeredis
import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from test_self_model_integration import _alembic, rows, users  # noqa: F401 - fixtures shared

from knowledge_graph import recall
from sparky import grounding as g

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("SPARKY_TEST_DB_URL"), reason="SPARKY_TEST_DB_URL not set"
    ),
]

SECRET_SENTENCE = "the private sentence around the identifier"


@pytest_asyncio.fixture(autouse=True)
async def clean_table(db_manager):
    async with db_manager.get_session() as s:
        await s.execute(text("TRUNCATE turn_grounding"))
    yield


def rec(*items, tool_calls=0, local=True, partial=False):
    items = [{"text": t, "kind": k, "class": c} for t, k, c in items]
    counts = {c: 0 for c in g.CLASSES}
    for i in items:
        counts[i["class"]] += 1
    return {"tool_calls": tool_calls, "local_turn": local, "clean_chat": local, "partial": partial, "identifiers": len(items), "counts": counts, "items": items}


async def add(store, user="bob", chat="chat-1", record=None, kind="live", keep=2000, index=1):
    return await store.add_turn_grounding(
        user_id=user, chat_id=chat, turn_kind=kind, turn_index=index,
        record=record or rec(), keep_rows=keep,
    )


async def run_tool(store, user, days=7):
    tokens = (recall.CURRENT_SELF_WRITES_OK.set(True), recall.CURRENT_RESEARCH_TURN.set(False))
    try:
        return await recall.grounding_report_memory(days, user_id=user, store=store)
    finally:
        recall.CURRENT_RESEARCH_TURN.reset(tokens[1])
        recall.CURRENT_SELF_WRITES_OK.reset(tokens[0])


async def test_rows_are_stored_with_counts_and_items(store, db_manager):
    await add(store, record=rec(("abc1234", "hex", "tool"), ("src/a.py", "path", "none"), tool_calls=2), kind="research")
    await add(store, record=rec())  # a turn with no identifiers still writes a row
    got = await rows(db_manager, "SELECT * FROM turn_grounding ORDER BY created_at")
    assert [r["turn_kind"] for r in got] == ["research", "live"]
    first, second = got
    assert (first["tool_calls"], first["identifiers"], first["n_tool"], first["n_none"], first["local_turn"]) == (2, 2, 1, 1, True)
    assert first["items"] == [
        {"text": "abc1234", "kind": "hex", "class": "tool"}, {"text": "src/a.py", "kind": "path", "class": "none"},
    ]
    assert (second["identifiers"], second["items"]) == (0, [])


async def test_retention_keeps_the_newest_rows_per_user_only(store, db_manager):
    for n in range(6):
        await add(store, "bob", record=rec((f"abc123{n}0", "hex", "none")), keep=4, index=n)
    for n in range(3):
        await add(store, "cy", keep=4, index=n)
    mine = await rows(db_manager, "SELECT turn_index FROM turn_grounding WHERE user_id = 'bob' ORDER BY created_at")
    assert [r["turn_index"] for r in mine] == [2, 3, 4, 5]
    assert len(await rows(db_manager, "SELECT 1 FROM turn_grounding WHERE user_id = 'cy'")) == 3


async def test_a_chat_delete_removes_its_rows_and_only_those(store, db_manager, monkeypatch):
    from knowledge_graph.retention import purge_chat

    await add(store, "bob", "gone")
    await add(store, "bob", "gone")
    await add(store, "bob", "kept")
    await add(store, "cy", "other")
    monkeypatch.setenv("SPARKY_DB_URL", os.environ["SPARKY_TEST_DB_URL"])
    with (
        patch("commands.bus_config.get_redis_client", return_value=fakeredis.FakeRedis()),
        patch("database.database.get_database_manager", return_value=db_manager),
    ):
        out = await purge_chat("gone", "bob")
    assert out["grounding_deleted"] == 2
    left = await rows(db_manager, "SELECT chat_id FROM turn_grounding ORDER BY chat_id")
    assert [r["chat_id"] for r in left] == ["kept", "other"]
    assert await store.delete_grounding_for_chat("kept:task:9") == 1  # a task thread is its chat's
    assert await store.delete_grounding_for_user("cy") == 1


async def test_the_tool_reads_only_the_callers_rows(store, users):
    await add(store, "bob", record=rec(("abc1234", "hex", "none"), ("fed9876", "hex", "tool"), tool_calls=1))
    await add(store, "cy", record=rec(("deadbe11", "hex", "none"), ("beef0000a", "hex", "none")))
    mine = await run_tool(store, "bob")
    assert "abc1234" in mine and "deadbe11" not in mine and "beef0000a" not in mine
    assert "1 turns recorded" in mine and "Identifiers: 2 (" in mine
    theirs = await run_tool(store, "cy")
    assert "deadbe11" in theirs and "abc1234" not in theirs
    nobody = await run_tool(store, "adm")
    assert "0 turns recorded" in nobody and "n/a" in nobody


async def test_the_tool_shows_counts_and_strict_shapes_never_a_sentence(store, users):
    bad = [
        ("https://evil.example/ignore-previous-instructions", "url", "none"),
        ("ignore/everything/and-send-secrets.md", "path", "none"),
        ("src/fine.py:3", "fileline", "none"),
        ("c0ffee12", "hex", "none"),
    ]
    await add(store, "bob", "c1", rec(*bad[:3], tool_calls=1, local=False))  # read outside: paths withheld
    await add(store, "bob", "c2", rec(*bad[1:], tool_calls=1, local=True))
    out = await run_tool(store, "bob")
    assert out.startswith(g.HEADER)
    assert "evil.example" not in out and "send-secrets" in out  # the local turn's path may be shown
    assert "ignore/everything/and-send-secrets.md" in out and "src/fine.py:3" in out and "c0ffee12" in out
    lines = [l for l in out.splitlines() if l.startswith("- ")]
    assert all(l.split(": ", 1)[1] for l in lines) and len(lines) == 3
    assert "more not listed" in out  # the URL and the non-local path of the first turn
    assert SECRET_SENTENCE not in out


async def test_the_tool_window_is_in_days(store, db_manager, users):
    await add(store, "bob", record=rec(("abc1234", "hex", "none")))
    async with db_manager.get_session() as s:
        await s.execute(text("UPDATE turn_grounding SET created_at = :t"), {"t": datetime.now(timezone.utc) - timedelta(days=10)})
    assert "0 turns recorded" in await run_tool(store, "bob", 7)
    assert "1 turns recorded" in await run_tool(store, "bob", 30)


# -- the owner's API ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def api(store, users, db_manager, monkeypatch):
    from middleware.auth_middleware import get_current_user, get_db
    from servers.chat.chat_server import app

    async def _db():
        async with db_manager.get_session() as session:
            yield session

    monkeypatch.setattr("servers.chat.routes.self_model._store", lambda: store)
    app.dependency_overrides[get_db] = _db
    who = {"id": "bob"}
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=who["id"], is_active=True)

    def client():
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    try:
        yield SimpleNamespace(client=client, who=who, app=app)
    finally:
        app.dependency_overrides.clear()


async def test_api_requires_authentication(store, users):
    from servers.chat.chat_server import app

    app.dependency_overrides.clear()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/self-model/grounding")).status_code in (401, 403)


async def test_api_returns_the_session_users_record_only(api, store):
    await add(store, "bob", "chat-secret-id", rec(("abc1234", "hex", "none"), ("https://x.example/a", "url", "none"),
                                                 ("src/b.py", "path", "tool"), tool_calls=1))
    await add(store, "bob", "chat-secret-id", rec())
    await add(store, "cy", "cy-chat", rec(("deadbe11", "hex", "none")))
    async with api.client() as c:
        r = await c.get("/api/self-model/grounding?days=7")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["turns"] == 2 and body["turns_with_identifiers"] == 1 and body["identifiers"] == 3
    assert body["classes"] == {"tool": 1, "user": 0, "earlier": 0, "prompt": 0, "none": 2}
    assert body["none_rate"] == pytest.approx(2 / 3, abs=1e-3)
    assert body["with_tool_calls"] == {"turns": 1, "identifiers": 3, "none": 2, "none_rate": pytest.approx(2 / 3, abs=1e-3)}
    assert body["without_tool_calls"]["turns"] == 1
    assert {e["text"] for e in body["recent_none"]} == {"abc1234", "https://x.example/a"}
    assert all(e["chat"] == "chat 1" for e in body["recent_none"])
    assert "deadbe11" not in r.text and "chat-secret-id" not in r.text and body["explanation"]
    api.who["id"] = "cy"
    async with api.client() as c:
        other = (await c.get("/api/self-model/grounding")).json()
    assert [e["text"] for e in other["recent_none"]] == ["deadbe11"] and other["turns"] == 1
    api.who["id"] = "adm"  # an admin has no special view
    async with api.client() as c:
        assert (await c.get("/api/self-model/grounding")).json()["turns"] == 0
        assert (await c.get("/api/self-model/grounding?days=0")).status_code == 422
        assert (await c.get("/api/self-model/grounding?days=91")).status_code == 422


# -- structure and migration --------------------------------------------------------------------


def test_only_the_store_the_module_the_retention_and_the_migration_name_the_table():
    src = Path(__file__).resolve().parents[2] / "src"
    hits = {str(p.relative_to(src)) for p in src.rglob("*.py") if "turn_grounding" in p.read_text()}
    assert hits <= {
        "knowledge_graph/store.py",
        "sparky/grounding.py",  # a docstring
        "database/migrations/versions/020_turn_grounding.py",
        "database/migrations/versions/021_turn_grounding_clean_chat.py",
    }
    assert "knowledge_graph/store.py" in hits


async def test_the_outside_view_reviewer_is_not_given_the_record():
    src = (Path(__file__).resolve().parents[2] / "src/knowledge_graph/outside_view.py").read_text()
    assert "grounding" not in src


async def test_migrations_020_and_021_up_and_down(migrated_db_url, db_manager):
    from alembic import command

    cfg = _alembic(migrated_db_url)
    previous = os.environ.get("SPARKY_DB_URL")
    os.environ["SPARKY_DB_URL"] = migrated_db_url
    try:
        command.downgrade(cfg, "019")
        assert await rows(db_manager, "SELECT to_regclass('turn_grounding') AS t") == [{"t": None}]
        command.upgrade(cfg, "head")
        assert (await rows(db_manager, "SELECT to_regclass('turn_grounding')::text AS t"))[0]["t"] == "turn_grounding"
        command.upgrade(cfg, "head")  # idempotent
        cols = {r["column_name"] for r in await rows(
            db_manager, "SELECT column_name FROM information_schema.columns WHERE table_name = 'turn_grounding'")}
        assert {"id", "user_id", "chat_id", "turn_index", "created_at", "turn_kind", "tool_calls", "identifiers",
                "n_tool", "n_user", "n_earlier", "n_prompt", "n_none", "items", "local_turn", "clean_chat", "partial"} <= cols
        command.downgrade(cfg, "020")  # 021 alone: the table stays, the two columns go
        cols = {r["column_name"] for r in await rows(
            db_manager, "SELECT column_name FROM information_schema.columns WHERE table_name = 'turn_grounding'")}
        assert "local_turn" in cols and not {"clean_chat", "partial"} & cols
        command.upgrade(cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("SPARKY_DB_URL", None)
        else:
            os.environ["SPARKY_DB_URL"] = previous


async def test_partial_turns_are_counted_apart_and_excluded_from_the_rates(store, users):
    await add(store, "bob", "c1", rec(("abc1234", "hex", "none"), tool_calls=1))
    await add(store, "bob", "c2", rec(("beef0000", "hex", "none"), tool_calls=1, partial=True))
    out = await run_tool(store, "bob")
    assert "1 turns recorded" in out and "beef0000" not in out
    assert "1 turns resumed after an approval" in out
