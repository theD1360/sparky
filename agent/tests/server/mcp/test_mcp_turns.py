"""send_message / get_run / cancel_run with a fake bot, live frames, attribution."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from starlette.websockets import WebSocketState

from mcp_helpers import bearer, issue_token, sdk_call
from servers.chat import chat_server
from servers.chat.chat_server import ConnectionManager
from servers.chat.turns import RunStore
from sparky.agent_runtime import NO_APPROVER_MESSAGE

pytestmark = pytest.mark.integration


class FakeSocket:
    def __init__(self):
        self.sent: list[dict] = []
        self.client_state = WebSocketState.CONNECTED
        self.application_state = WebSocketState.CONNECTED

    async def send_text(self, text):
        self.sent.append(json.loads(text))

    def types(self):
        return [f["type"] for f in self.sent]


class FakeBot:
    """Persists the user message (with source) like the orchestrator, then 'thinks'."""

    def __init__(self, repo, user_id, chat_id):
        self.repo, self.user_id, self.chat_id = repo, user_id, chat_id
        self.chat_ready = True
        self.provider = SimpleNamespace(generate_content=AsyncMock(return_value="Pong Title"))
        self.calls: list[dict] = []
        self.behaviors: list = []  # per call: "reply:<text>" | "hang" | "fail" | Event

    async def send_message(self, text, file_id=None, source=None):
        from services.chat_service import ChatService
        from services.message_service import MessageService

        self.calls.append({"text": text, "source": source})
        node_id = await MessageService(self.repo).save_message(
            content=text, role="user", source=source
        )
        await ChatService(self.repo).link_message(self.chat_id, node_id)
        behavior = self.behaviors.pop(0) if self.behaviors else "reply:pong"
        if behavior == "hang":
            await asyncio.Event().wait()
        if behavior == "fail":
            raise RuntimeError("model exploded")
        if behavior == "pause":
            self.pending_interrupt = {
                "actions": [{"name": "execute", "args": {"command": "rm -rf /tmp/x"}, "description": "Run"}]
            }
            return ""
        if isinstance(behavior, asyncio.Event):
            await behavior.wait()
            return "released"
        return behavior.split(":", 1)[1]


    pending_interrupt = None

    async def resume_approval(self, decisions, source=None, anchor=None):
        self.resumed = getattr(self, "resumed", []) + [decisions]
        self.pending_interrupt = None
        return "I could not run it"


class World:
    def __init__(self, cm, db, events):
        self.cm, self.db, self.events = cm, db, events
        self.bots: dict[str, FakeBot] = {}

    def bot(self, user_id, chat_id) -> FakeBot:
        from database.repository import KnowledgeRepository

        key = f"{user_id}:{chat_id}"
        if key not in self.bots:
            self.bots[key] = FakeBot(KnowledgeRepository(self.db), user_id, chat_id)
        return self.bots[key]

    def tab(self, user_id, chat_id=None) -> FakeSocket:
        ws = FakeSocket()
        self.cm.connect(user_id, ws)
        if chat_id:
            self.cm.bind_chat(user_id, ws, chat_id)
        return ws


@pytest_asyncio.fixture
async def world(db, monkeypatch):
    cm = ConnectionManager()
    cm.turn_runner.store = RunStore(use_redis=False)
    monkeypatch.setattr(chat_server, "_connection_manager", cm)
    events: list[tuple] = []

    async def record(resource, action, **kw):
        events.append((resource, action, kw.get("id"), kw.get("user_id")))

    for target in (
        "servers.chat.turns",
        "servers.chat.routes.user",
        "services.chat_service",
    ):
        monkeypatch.setattr(f"{target}.emit_resource_event", record)
    w = World(cm, db, events)

    async def create_bot(user_id, chat_id, chat_name=None, must_exist=False):
        cm.bot_sessions.setdefault(user_id, {})[chat_id] = w.bot(user_id, chat_id)
        return w.bot(user_id, chat_id)

    monkeypatch.setattr(cm, "_create_bot_for_chat_unlocked", create_bot)
    cm.langchain_toolchains.clear()
    yield w
    for task in list(cm.turns.values()):
        task.cancel()
    await asyncio.sleep(0)


@pytest_asyncio.fixture
async def alice(mcp_app, make_user, world):
    user_id = await make_user("alice_turns")
    world.cm.langchain_toolchains[user_id] = object()
    return user_id


async def call(mcp_app, user_id, tool, args=None, scopes=("chats:read", "chats:write", "config:read")):
    token = await issue_token(mcp_app, user_id, scopes)
    return (await sdk_call(mcp_app, token, tool, args)).structuredContent


async def test_send_message_returns_the_reply_and_streams_frames(mcp_app, make_user, make_chat, world, alice):
    bob = await make_user("bob_turns")
    chat = await make_chat(alice, "My chat")
    other_chat = await make_chat(alice, "Other chat")
    tab = world.tab(alice, chat)
    other_tab = world.tab(alice, other_chat)
    bobs_tab = world.tab(bob, chat)  # same chat id, different user: must see nothing
    world.bot(alice, chat).behaviors = ["reply:pong"]

    got = await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "Reply with pong"})

    assert got["status"] == "done" and got["reply"] == "pong" and got["chat_id"] == chat
    assert got["untrusted_content"] is True and got["run_id"]
    [recorded] = world.bot(alice, chat).calls
    src = recorded["source"]
    assert recorded["text"] == "Reply with pong"
    assert src["kind"] == "mcp" and src["client"] == "Test App" and src["client_id"]
    assert src["trusted"] is False  # SPARKY_TRUSTED_MCP_CLIENTS unset
    # The open tab sees the incoming message first, then the reply.
    assert tab.types() == ["user_message", "message"]
    first = tab.sent[0]
    assert first["chat_id"] == chat and first["user_id"] == alice
    assert first["data"] == {"text": "Reply with pong", "source": src}
    assert tab.sent[1]["data"] == {"text": "pong"}
    assert other_tab.sent == [] and bobs_tab.sent == []
    assert ("chat_list", "updated", None, alice) in world.events
    assert alice not in world.cm.turns  # registry cleaned up
    assert world.cm.turns == {}


async def test_source_is_saved_and_returned_by_history_and_rest(mcp_app, make_chat, world, alice):
    chat = await make_chat(alice, "Hist")
    await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "from mcp"})

    hist = await call(mcp_app, alice, "get_chat_history", {"chat_id": chat})
    user_msg = next(m for m in hist["messages"] if m["role"] == "user")
    src = user_msg["source"]
    assert src["kind"] == "mcp" and src["client"] == "Test App"
    assert src["client_id"] and src["trusted"] is False

    from fastapi import FastAPI
    import httpx
    from servers.chat.routes import chats_router
    from mcp_helpers import web_jwt

    app = FastAPI()
    app.include_router(chats_router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        resp = await c.get(f"/api/chats/{chat}/messages", headers=bearer(web_jwt(alice)))
    assert resp.status_code == 200, resp.text
    assert resp.json()["messages"][0]["source"] == src


async def test_trusted_is_computed_server_side_from_the_env(mcp_app, make_chat, world, alice, monkeypatch):
    chat = await make_chat(alice, "Trust")
    await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "one"})
    client_id = world.bot(alice, chat).calls[0]["source"]["client_id"]

    monkeypatch.setenv("SPARKY_TRUSTED_MCP_CLIENTS", f"other-client, {client_id}")
    # a client-supplied "trusted" argument is not an input at all
    await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "two"})
    assert world.bot(alice, chat).calls[1]["source"]["trusted"] is True

    monkeypatch.setenv("SPARKY_TRUSTED_MCP_CLIENTS", "other-client")
    await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "three"})
    assert world.bot(alice, chat).calls[2]["source"]["trusted"] is False


async def test_new_chat_is_created_named_and_listed(mcp_app, world, alice):
    got = await call(mcp_app, alice, "send_message", {"new": True, "text": "Reply with pong"})
    assert got["status"] == "done" and got["reply"] == "pong"
    chat_id = got["chat_id"]
    assert ("chat", "created", chat_id, alice) in world.events
    chats = (await call(mcp_app, alice, "list_chats"))["chats"]
    assert [c["id"] for c in chats] == [chat_id]
    # first message names the chat (the fake provider answers "Pong Title")
    assert chats[0]["name"] == "Pong Title"
    assert ("chat", "updated", chat_id, alice) in world.events


async def test_arguments_are_validated(mcp_app, make_chat, world, alice):
    chat = await make_chat(alice, "c")
    assert (await call(mcp_app, alice, "send_message", {"text": "x"}))["error"]["code"] == "invalid_argument"
    both = await call(mcp_app, alice, "send_message", {"text": "x", "chat_id": chat, "new": True})
    assert both["error"]["code"] == "invalid_argument"
    blank = await call(mcp_app, alice, "send_message", {"text": "  ", "chat_id": chat})
    assert blank["error"]["code"] == "invalid_argument"


async def test_busy_then_interrupt_then_done(mcp_app, make_chat, world, alice):
    chat = await make_chat(alice, "busy")
    bot = world.bot(alice, chat)
    gate = asyncio.Event()
    bot.behaviors = [gate]

    first = await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "slow", "wait": False})
    assert first["status"] == "running"
    run1 = first["run_id"]

    listed = await call(mcp_app, alice, "list_chats")
    assert listed["chats"][0]["running"] is True
    status = await call(mcp_app, alice, "get_status")
    assert status["running_turns"] == 1

    busy = await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "second"})
    assert busy["error"]["code"] == "chat_busy" and busy["error"]["run_id"] == run1

    bot.behaviors = ["reply:interrupted ok"]
    second = await call(
        mcp_app, alice, "send_message", {"chat_id": chat, "text": "second", "interrupt": True}
    )
    assert second["status"] == "done" and second["reply"] == "interrupted ok"
    cancelled = await call(mcp_app, alice, "get_run", {"run_id": run1})
    assert cancelled["status"] == "cancelled"


async def test_timeout_then_get_run(mcp_app, make_chat, world, alice):
    chat = await make_chat(alice, "slow")
    gate = asyncio.Event()
    world.bot(alice, chat).behaviors = [gate]

    got = await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "slow", "timeout": 1})
    assert got["status"] == "running"
    run_id = got["run_id"]
    assert "reply" not in got

    still = await call(mcp_app, alice, "get_run", {"run_id": run_id})
    assert still["status"] == "running"
    gate.set()
    done = await call(mcp_app, alice, "get_run", {"run_id": run_id, "wait_seconds": 5})
    assert done["status"] == "done" and done["reply"] == "released"
    assert done["untrusted_content"] is True


async def test_turn_survives_the_caller_cancelling_its_wait(world, make_chat, alice):
    chat = await make_chat(alice, "disconnect")
    gate = asyncio.Event()
    world.bot(alice, chat).behaviors = [gate]
    handle = await world.cm.turn_runner.start_turn(alice, chat, "hello", source={"kind": "mcp", "client": "x"})
    from servers.chat.mcp.tools_turns import _wait

    waiter = asyncio.create_task(_wait(handle.task, 30, None, chat))
    await asyncio.sleep(0.05)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert not handle.task.done() and world.cm.turns[(alice, chat)] is handle.task
    gate.set()
    result = await handle.task
    assert result.status == "done" and result.reply == "released"


async def test_cancel_run(mcp_app, make_chat, world, alice):
    chat = await make_chat(alice, "cancel")
    world.bot(alice, chat).behaviors = ["hang"]
    started = await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "x", "wait": False})
    res = await call(mcp_app, alice, "cancel_run", {"run_id": started["run_id"]})
    assert res == {"ok": True, "run_id": started["run_id"], "status": "cancelled"}
    assert (await call(mcp_app, alice, "get_run", {"run_id": started["run_id"]}))["status"] == "cancelled"
    again = await call(mcp_app, alice, "cancel_run", {"run_id": started["run_id"]})
    assert again["ok"] is False and again["status"] == "cancelled"
    assert world.cm.turns == {}


async def test_failed_turn_returns_error_and_sends_error_frame(mcp_app, make_chat, world, alice):
    chat = await make_chat(alice, "boom")
    tab = world.tab(alice, chat)
    world.bot(alice, chat).behaviors = ["fail"]
    got = await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "x"})
    assert got["error"]["code"] == "turn_failed" and "model exploded" not in got["error"]["message"]
    assert got["error"]["run_id"]
    assert tab.types() == ["user_message", "error"]
    run = await call(mcp_app, alice, "get_run", {"run_id": got["error"]["run_id"]})
    assert run["status"] == "error" and "model exploded" not in run["error"]
    # The tabs (web UI) still see the detail in the error frame.
    assert "model exploded" in tab.sent[-1]["data"]["message"]


async def test_empty_reply_gets_the_fallback_text(mcp_app, make_chat, world, alice):
    chat = await make_chat(alice, "empty")
    world.bot(alice, chat).behaviors = ["reply:   "]
    got = await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "x"})
    assert "didn't produce a text reply" in got["reply"]


async def test_other_users_chats_and_runs_are_not_found(mcp_app, make_user, make_chat, world, alice):
    bob = await make_user("bob_turns2")
    bobs_chat = await make_chat(bob, "private")
    nope = await call(mcp_app, alice, "send_message", {"chat_id": bobs_chat, "text": "hi"})
    assert nope["error"]["code"] == "not_found"
    assert world.bots == {}

    chat = await make_chat(alice, "mine")
    done = await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "hi"})
    stolen = await call(mcp_app, bob, "get_run", {"run_id": done["run_id"]})
    assert stolen["error"]["code"] == "not_found"
    assert (await call(mcp_app, bob, "cancel_run", {"run_id": done["run_id"]}))["error"]["code"] == "not_found"
    assert (await call(mcp_app, alice, "get_run", {"run_id": "nope"}))["error"]["code"] == "not_found"


async def test_send_message_needs_chats_write(mcp_app, make_chat, world, alice):
    chat = await make_chat(alice, "ro")
    got = await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "hi"}, scopes=("chats:read",))
    assert got["error"]["code"] == "forbidden"
    assert world.bots == {}


async def test_websocket_turns_use_the_runner_and_are_visible_to_mcp(mcp_app, make_chat, world, alice):
    """A turn started the way the WebSocket handler starts it (deliver callback, no source)
    goes through the runner: registered for list_chats.running, no user_message frame."""
    chat = await make_chat(alice, "ws")
    tab = world.tab(alice, chat)
    gate = asyncio.Event()
    bot = world.bot(alice, chat)
    bot.behaviors = [gate]
    delivered: list[dict] = []

    async def deliver(text, chat_id):
        delivered.append(json.loads(text))
        await world.cm.send_to_sockets(alice, [tab], text)

    turn = asyncio.create_task(
        world.cm.turn_runner.run_turn(alice, chat, "typed in the tab", deliver=deliver, supersede=True)
    )
    await asyncio.sleep(0.1)
    listed = await call(mcp_app, alice, "list_chats")
    assert listed["chats"][0]["running"] is True
    gate.set()
    result = await turn
    assert result.status == "done"
    assert bot.calls == [{"text": "typed in the tab", "source": None}]
    assert [f["type"] for f in delivered] == ["message"]
    assert tab.types() == ["message"]  # the sending tab never gets a user_message echo


class ScriptedSocket(FakeSocket):
    """A socket whose client sends a fixed script, then waits for ``done`` and leaves."""

    def __init__(self, script, done: asyncio.Event):
        super().__init__()
        self.script, self.done = list(script), done

    async def accept(self):
        pass

    async def close(self, *a, **k):
        pass

    async def receive_text(self):
        from starlette.websockets import WebSocketDisconnect

        if self.script:
            return self.script.pop(0)
        await asyncio.wait_for(self.done.wait(), 10)
        raise WebSocketDisconnect()


async def test_websocket_handler_runs_messages_through_the_runner(make_chat, world, alice, monkeypatch):
    """A chat message typed in a tab is run by the shared TurnRunner (same path as MCP)."""
    chat = await make_chat(alice, "WS chat")
    cm = world.cm
    world.bot(alice, chat).behaviors = ["reply:from the runner"]
    monkeypatch.setattr(
        cm, "initialize_tools_for_user",
        AsyncMock(return_value=(SimpleNamespace(_cached_tools=[]), None)),
    )
    monkeypatch.setattr(cm, "create_bot_for_chat", AsyncMock(return_value=world.bot(alice, chat)))

    done = asyncio.Event()
    started: list[tuple] = []
    real_start_turn = cm.turn_runner.start_turn

    async def spy(*args, **kwargs):
        started.append((args, kwargs))
        handle = await real_start_turn(*args, **kwargs)  # detached: the socket does not wait
        handle.task.add_done_callback(lambda _t: done.set())
        return handle

    monkeypatch.setattr(cm.turn_runner, "start_turn", spy)

    ws = ScriptedSocket(
        [
            json.dumps({"type": "connect", "data": {"user_id": alice}}),  # legacy connect path
            json.dumps({"type": "start_chat", "data": {"chat_id": chat}}),
            json.dumps({"type": "message", "data": {"text": "hello from the tab"}}),
        ],
        done,
    )
    await chat_server.websocket_endpoint(ws, token=None)

    assert len(started) == 1, ws.sent
    assert started[0][0][:3] == (alice, chat, "hello from the tab")
    assert started[0][1]["supersede"] is True
    assert world.bot(alice, chat).calls[0]["text"] == "hello from the tab"
    assert "message" in ws.types()
    assert [f["data"]["text"] for f in ws.sent if f["type"] == "message"] == ["from the runner"]


async def test_send_message_to_an_ownerless_chat_is_not_found(mcp_app, world, alice, db):
    from database.repository import KnowledgeRepository

    chat_id = "legacy-ownerless-send"
    await KnowledgeRepository(db).add_node(
        node_id=f"chat:{chat_id}", node_type="Chat", label="Old", properties={}, embed=False
    )
    try:
        got = await call(mcp_app, alice, "send_message", {"chat_id": chat_id, "text": "hi"})
        assert got["error"]["code"] == "not_found"
        assert world.cm.turns == {}
    finally:
        from sqlalchemy import text

        async with db.get_session() as s:
            await s.execute(text("DELETE FROM nodes WHERE id = :i"), {"i": f"chat:{chat_id}"})


async def test_shell_approval_is_auto_rejected_for_mcp_turns_and_get_run_shows_it(
    mcp_app, make_chat, world, alice
):
    chat = await make_chat(alice, "approvals")
    tab = world.tab(alice, chat)
    bot = world.bot(alice, chat)
    bot.behaviors = ["pause"]

    got = await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "delete x"})

    assert got["status"] == "done" and got["reply"] == "I could not run it"
    assert bot.resumed == [
        [{"type": "reject", "message": NO_APPROVER_MESSAGE}]
    ]
    assert got["approvals"][0]["decision"] == "rejected"
    assert got["approvals"][0]["command"] == "rm -rf /tmp/x"
    assert "approval_request" not in tab.types()  # the web UI is not asked either
    run = await call(mcp_app, alice, "get_run", {"run_id": got["run_id"]})
    assert run["approvals"] == got["approvals"]
    assert "need approval in the web UI" in run["approvals"][0]["reason"]


async def test_trusted_follows_the_users_per_app_setting_on_the_next_turn(
    mcp_app, make_chat, world, alice, monkeypatch
):
    from servers.chat.mcp import store

    monkeypatch.delenv("SPARKY_TRUSTED_MCP_CLIENTS", raising=False)
    chat = await make_chat(alice, "Trust2")
    await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "one"})
    client_id = world.bot(alice, chat).calls[0]["source"]["client_id"]
    assert world.bot(alice, chat).calls[0]["source"]["trusted"] is False

    await store.set_can_teach(alice, client_id, True)
    await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "two"})
    assert world.bot(alice, chat).calls[1]["source"]["trusted"] is True

    await store.set_can_teach(alice, client_id, False)
    await call(mcp_app, alice, "send_message", {"chat_id": chat, "text": "three"})
    assert world.bot(alice, chat).calls[2]["source"]["trusted"] is False
