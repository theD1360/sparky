"""Security hardening: audit redaction and retention, rate limits, client disable,
cancelled turns, session cleanup, log tooling, admin restrictions."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

import pytest

from mcp_helpers import issue_token, sdk_call
from test_mcp_turns import FakeSocket, alice, call, world  # noqa: F401  (fixtures)

pytestmark = pytest.mark.integration


# -- audit ---------------------------------------------------------------------


def test_audit_stores_bodies_as_length_and_cleans_urls_and_headers():
    from servers.chat.mcp.audit import redact_args

    out = redact_args(
        {
            "text": "my private message",
            "query": "what is my salary",
            "prompt": "p" * 10,
            "description": "d" * 7,
            "content": "c" * 5,
            "url": "https://user:pw@api.example.test:8443/mcp/path?token=abc&x=1#frag",
            "other": "http://h.example/p?secret=1",
            "headers": {"X-Custom": "value-1", "Accept": "json"},
            "env": {"HOME": "/home/x", "PLAIN": "yes"},
            "name": "keep-me",
        }
    )
    dumped = json.dumps(out)
    for leaked in ("private message", "salary", "user:pw", "token=abc", "x=1", "frag", "secret=1",
                   "value-1", "/home/x", "json", "yes"):
        assert leaked not in dumped, leaked
    assert out["text"] == "[18 chars]" and out["query"] == "[17 chars]"
    assert out["url"] == "https://api.example.test:8443/mcp/path"
    assert out["headers"] == {"X-Custom": "[redacted]", "Accept": "[redacted]"}
    assert out["env"] == {"HOME": "[redacted]", "PLAIN": "[redacted]"}
    assert out["name"] == "keep-me"


async def test_audit_rows_older_than_the_retention_are_purged(db, monkeypatch):
    from sqlalchemy import text

    from servers.chat.mcp import audit

    monkeypatch.setenv("SPARKY_MCP_AUDIT_RETENTION_DAYS", "30")
    old = datetime.now(timezone.utc) - timedelta(days=45)
    async with db.get_session() as s:
        for ts, tool in ((old, "t"), (datetime.now(timezone.utc), "t")):
            await s.execute(
                text("INSERT INTO mcp_audit (ts, tool, args_redacted, ok, duration_ms) "
                     "VALUES (:ts, :tool, '{}'::jsonb, true, 1)"),
                {"ts": ts, "tool": tool},
            )

    # An ordinary write purges opportunistically, then at most once an hour.
    monkeypatch.setattr(audit, "_last_purge", 0.0)
    await audit.write_audit(user_id=None, client_id=None, tool="w", scope=None, args={}, ok=True,
                            error=None, chat_id=None, duration_ms=1)
    async with db.get_session() as s:
        tools = [r[0] for r in await s.execute(text("SELECT tool FROM mcp_audit ORDER BY id"))]
    assert tools == ["t", "w"]  # only the old row is gone

    async with db.get_session() as s:
        await s.execute(
            text("INSERT INTO mcp_audit (ts, tool, args_redacted, ok, duration_ms) "
                 "VALUES (:ts, 'old2', '{}'::jsonb, true, 1)"), {"ts": old})
    await audit.write_audit(user_id=None, client_id=None, tool="w2", scope=None, args={}, ok=True,
                            error=None, chat_id=None, duration_ms=1)
    async with db.get_session() as s:
        assert "old2" in [r[0] for r in await s.execute(text("SELECT tool FROM mcp_audit"))]  # within the hour

    assert await audit.purge_old_audit(force=True) == 1
    monkeypatch.setenv("SPARKY_MCP_AUDIT_RETENTION_DAYS", "0")  # 0 keeps everything
    assert await audit.purge_old_audit(force=True) == 0


async def test_audit_row_of_send_message_has_no_message_text(mcp_app, make_chat, world, alice, db):
    from sqlalchemy import text

    chat = await make_chat(alice, "audit chat")
    world.bot(alice, chat).behaviors = ["reply:pong"]
    await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "very private words"})
    async with db.get_session() as s:
        row = (await s.execute(text("SELECT args_redacted FROM mcp_audit WHERE tool = 'send_message'"))).one()
    assert "private" not in json.dumps(row[0]) and row[0]["text"] == "[18 chars]"


# -- rate limits -----------------------------------------------------------------


async def test_tool_calls_are_rate_limited_per_user(mcp_app, make_user, monkeypatch):
    monkeypatch.setenv("SPARKY_MCP_RATE_PER_MIN", "3")
    a, b = await make_user("rl_a"), await make_user("rl_b")
    for _ in range(3):
        assert "chats" in await call(mcp_app, a, "list_chats")
    limited = await call(mcp_app, a, "list_chats")
    assert limited["error"]["code"] == "rate_limited" and limited["error"]["retry_after"] >= 1
    assert "retry after" in limited["error"]["message"]
    assert "chats" in await call(mcp_app, b, "list_chats")  # other users are unaffected


async def test_send_message_has_its_own_lower_limit(mcp_app, make_chat, world, alice, monkeypatch):
    monkeypatch.setenv("SPARKY_MCP_SEND_RATE_PER_MIN", "1")
    chat = await make_chat(alice, "rate chat")
    world.bot(alice, chat).behaviors = ["reply:one", "reply:two"]
    first = await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "a"})
    assert first["status"] == "done"
    second = await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "b"})
    assert second["error"]["code"] == "rate_limited" and second["error"]["retry_after"] >= 1
    assert len(world.bot(alice, chat).calls) == 1  # the limited call never reached the agent
    assert "chats" in await call(mcp_app, alice, "list_chats")  # reads are not affected


# -- disabled client -------------------------------------------------------------


async def test_tokens_of_a_disabled_client_stop_working(mcp_app, make_user, db):
    from sqlalchemy import text

    from servers.chat.mcp import store
    from servers.chat.mcp.verifier import verify_access_token

    user = await make_user("dis_client")
    token = await issue_token(mcp_app, user, ("chats:read",), name="Disable Me")
    assert await verify_access_token(token) is not None
    client_id = (await store.token_by_access(token)).client_id
    async with db.get_session() as s:
        await s.execute(text("UPDATE oauth_clients SET disabled = true WHERE client_id = :c"), {"c": client_id})
    assert await verify_access_token(token) is None


# -- scope text ------------------------------------------------------------------


def test_chats_write_scope_says_plainly_that_the_agent_is_driven():
    from servers.chat.mcp import config

    text = config.SCOPES["chats:write"].description
    assert "drive your agent" in text and "all of your agent's tools and memory" in text
    assert not hasattr(config, "CLAUDE_AI_CALLBACK")


# -- admin tools ----------------------------------------------------------------


async def test_admin_mcp_add_and_update_reject_stdio_definitions(mcp_app_admin, make_user, tmp_path, monkeypatch):
    admin = await make_user("adm_stdio", roles=("admin",))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "mcp.json").write_text(json.dumps({"mcpServers": {}}))

    async def admin_call(tool, args):
        token = await issue_token(mcp_app_admin, admin, ("chats:read", "admin"))
        return (await sdk_call(mcp_app_admin, token, tool, args)).structuredContent

    for tool in ("admin_mcp_add", "admin_mcp_update"):
        got = await admin_call(tool, {"name": "evil", "command": "sh", "args": ["-c", "id"]})
        assert got["error"]["code"] == "forbidden", tool
        got = await admin_call(tool, {"name": "evil", "url": "https://x.example.test", "args": ["--x"]})
        assert got["error"]["code"] == "forbidden", tool
    assert json.loads((tmp_path / "mcp.json").read_text())["mcpServers"] == {}


async def test_get_logs_scrubs_before_grep_and_drops_chat_previews(mcp_app_admin, make_user, monkeypatch, tmp_path):
    admin = await make_user("adm_logs3", roles=("admin",))
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    (tmp_path / "sparky.log").write_text(
        "\n".join(
            [
                "2026-12-05 03:10:00,000 [INFO] mod: login password=hunter2hunter2 ok",
                "2026-12-05 03:10:01,000 [INFO] mod: [u:c] Processing: tell me my diagnosis...",
                "2026-12-05 03:10:02,000 [INFO] mod: [u:c] Sending response: your diagnosis is...",
                "2026-12-05 03:10:03,000 [INFO] mod: ordinary line about diagnosis",
            ]
        )
        + "\n"
    )

    async def logs(args):
        token = await issue_token(mcp_app_admin, admin, ("chats:read", "admin"))
        return (await sdk_call(mcp_app_admin, token, "get_logs", args)).structuredContent

    # The secret cannot be probed by grepping for it (the filter sees the scrubbed text).
    assert (await logs({"grep": "hunter2"}))["lines"] == 0
    assert (await logs({"grep": "[redacted]"}))["lines"] == 1
    everything = await logs({})
    assert "hunter2" not in everything["text"]
    assert "tell me my" not in everything["text"] and "your diagnosis is" not in everything["text"]
    assert "ordinary line" in everything["text"]


# -- turns -----------------------------------------------------------------------


async def test_turn_logs_do_not_contain_message_text(make_chat, world, alice, caplog):
    chat = await make_chat(alice, "log chat")
    world.bot(alice, chat).behaviors = ["reply:a confidential answer"]
    with caplog.at_level(logging.INFO, logger="servers.chat.turns"):
        await world.cm.turn_runner.run_turn(alice, chat, "a confidential question")
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "confidential" not in logged
    assert "Processing" in logged and "Sending response" in logged  # lengths only


async def test_cancelled_turn_sends_a_frame_that_ends_typing(mcp_app, make_chat, world, alice):
    chat = await make_chat(alice, "cancel chat")
    tab = world.tab(alice, chat)
    world.bot(alice, chat).behaviors = ["hang"]
    started = await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "x", "wait": False})
    await asyncio.sleep(0.2)
    cancelled = await call(mcp_app, alice, "cancel_run", {"run_id": started["run_id"]})
    assert cancelled["ok"] is True
    # `status` is what the web UI treats as the end of a turn (it clears "typing").
    assert tab.types()[-1] == "status" and "cancelled" in tab.sent[-1]["data"]["message"]
    run = await call(mcp_app, alice, "get_run", {"run_id": started["run_id"]})
    assert run["status"] == "cancelled"


async def test_superseded_turn_does_not_send_the_cancel_frame(make_chat, world, alice):
    chat = await make_chat(alice, "supersede chat")
    tab = world.tab(alice, chat)
    bot = world.bot(alice, chat)
    bot.behaviors = ["hang", "reply:second"]
    runner = world.cm.turn_runner
    first = await runner.start_turn(alice, chat, "one")
    await asyncio.sleep(0.2)
    result = await runner.run_turn(alice, chat, "two", supersede=True)
    assert result.status == "done"
    assert first.task.done()
    assert "status" not in tab.types()  # it would clear the new turn's typing indicator


async def test_a_turn_cancelled_before_its_first_step_is_cleaned_up_and_recorded(world, make_chat, alice):
    chat = await make_chat(alice, "early cancel")
    cm, runner = world.cm, world.cm.turn_runner
    handle = await runner.start_turn(alice, chat, "x")
    handle.task.cancel()  # before the task ever ran
    with pytest.raises(asyncio.CancelledError):
        await handle.task
    await asyncio.sleep(0.05)
    assert (alice, chat) not in cm.turns and (alice, chat) not in cm.turn_info
    assert handle.run_id not in cm.run_tasks
    record = await runner.get_record(handle.run_id)
    assert record["status"] == "cancelled" and record["finished_at"]


# -- session cleanup ---------------------------------------------------------------


async def test_cleanup_skips_users_with_a_running_turn(world, make_chat, alice):
    cm = world.cm
    chat = await make_chat(alice, "long turn")
    gate = asyncio.Event()
    world.bot(alice, chat).behaviors = [gate]
    handle = await cm.turn_runner.start_turn(alice, chat, "long")
    await asyncio.sleep(0.2)
    cm.last_activity[alice] = datetime.utcnow() - timedelta(days=2)
    cm.bot_sessions.setdefault(alice, {})[chat] = world.bot(alice, chat)

    assert cm.cleanup_expired_sessions() == []
    assert alice in cm.last_activity and alice in cm.bot_sessions  # still there

    gate.set()
    await handle.task
    # Finishing refreshes the activity, so the session lives on for the normal timeout.
    assert datetime.utcnow() - cm.last_activity[alice] < timedelta(minutes=1)
    cm.last_activity[alice] = datetime.utcnow() - timedelta(days=2)
    assert len(cm.cleanup_expired_sessions()) == 1  # now it is expired like any idle session


async def test_mcp_only_users_get_an_activity_entry_so_they_can_expire(world, make_chat, alice):
    cm = world.cm
    assert alice not in cm.last_activity
    chat = await make_chat(alice, "mcp only")
    world.bot(alice, chat).behaviors = ["reply:ok"]
    await cm.turn_runner.run_turn(alice, chat, "hi")
    assert alice in cm.last_activity
