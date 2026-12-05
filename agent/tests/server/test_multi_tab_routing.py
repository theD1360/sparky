"""Every chat-scoped frame goes to the socket(s) that have that chat open (multi-tab)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketState

from events import BotEvents
from models import MessageType, WSMessage
from servers.chat import chat_server
from servers.chat.chat_server import ConnectionManager, app
from servers.chat.task_events_subscriber import _forward_envelope


class FakeSocket:
    def __init__(self, fail=False):
        self.sent: list[dict] = []
        self.fail = fail
        self.client_state = WebSocketState.CONNECTED
        self.application_state = WebSocketState.CONNECTED

    async def send_text(self, text):
        if self.fail:
            raise RuntimeError("socket closed")
        self.sent.append(json.loads(text))

    def types(self):
        return [f["type"] for f in self.sent]


class FakeEvents:
    def __init__(self):
        self.handlers = {}

    def subscribe(self, name, cb):
        self.handlers[name] = cb


class FakeBot:
    def __init__(self, **_):
        self.events = FakeEvents()
        self.chat_ready = False
        self.provider = SimpleNamespace(config=SimpleNamespace(model_name="m"))

    async def start_chat(self, **_):
        self.chat_ready = True

    async def aclose(self):
        pass


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.setenv("SPARKY_DB_URL", "postgresql://x/y")
    m = ConnectionManager()
    m.langchain_toolchains["bob"] = object()
    repo = MagicMock(get_chat=AsyncMock(return_value=None))
    db = MagicMock(connect=AsyncMock())
    with (
        patch.object(chat_server, "get_database_manager", return_value=db),
        patch.object(chat_server, "KnowledgeRepository", return_value=repo),
        patch.object(chat_server, "LangChainProvider", MagicMock()),
        patch.object(chat_server, "ProviderConfig", MagicMock()),
        patch.object(chat_server, "AgentOrchestrator", FakeBot),
        patch("services.create_services", return_value=MagicMock()),
        patch("services.model_catalog.resolve_chat_model", return_value="m"),
    ):
        yield m


async def _bot(manager, chat_id):
    bot = await manager.create_bot_for_chat("bob", chat_id)
    return bot.events.handlers


def _tab(manager, chat_id=None, fail=False):
    ws = FakeSocket(fail=fail)
    manager.connect("bob", ws)
    if chat_id:
        manager.bind_chat("bob", ws, chat_id)
    return ws


async def _emit_all(handlers):
    await handlers[BotEvents.TOOL_USE]("search", {"q": 1})
    await handlers[BotEvents.TOOL_RESULT]("search", "done", "ok")
    await handlers[BotEvents.THOUGHT]("hmm")
    await handlers[BotEvents.TOKEN_USAGE]({"input_tokens": 1, "output_tokens": 2})


EXPECTED = ["tool_use", "tool_result", "thought", "token_usage"]


async def test_each_tab_only_gets_its_own_chat_frames(manager):
    a = _tab(manager, "c1")
    b = _tab(manager, "c2")  # opened later: must not steal c1's frames
    h1 = await _bot(manager, "c1")
    h2 = await _bot(manager, "c2")

    await _emit_all(h1)
    assert a.types() == EXPECTED
    assert b.sent == []
    assert {f["chat_id"] for f in a.sent} == {"c1"}

    await _emit_all(h2)
    assert b.types() == EXPECTED
    assert a.types() == EXPECTED


async def test_two_tabs_on_the_same_chat_both_receive(manager):
    a = _tab(manager, "c1")
    b = _tab(manager, "c1")
    other = _tab(manager, "c2")
    await _emit_all(await _bot(manager, "c1"))
    assert a.types() == EXPECTED
    assert b.types() == EXPECTED
    assert other.sent == []


async def test_send_failure_does_not_block_other_tab_or_raise(manager):
    dead = _tab(manager, "c1", fail=True)
    live = _tab(manager, "c1")
    await _emit_all(await _bot(manager, "c1"))  # must not raise
    assert live.types() == EXPECTED
    assert dead not in manager.active_connections["bob"]
    assert live in manager.active_connections["bob"]


async def test_chat_frames_are_dropped_when_no_tab_has_the_chat(manager):
    other = _tab(manager, "c2")
    await _emit_all(await _bot(manager, "c1"))
    assert other.sent == []


def _envelope(chat_id):
    return json.dumps(
        {"user_id": "bob", "chat_id": chat_id, "type": "status",
         "data": {"message": "task update"}}
    )


async def test_task_events_go_to_tabs_on_that_chat(manager):
    a = _tab(manager, "c1")
    b = _tab(manager, "c2")
    c = _tab(manager, "c1")
    await _forward_envelope(manager, _envelope("c1"), MessageType, WSMessage)
    assert a.types() == ["status"] and c.types() == ["status"]
    assert b.sent == []


async def test_task_event_with_no_tab_on_the_chat_falls_back_to_latest_socket(manager):
    a = _tab(manager, "c1")
    b = _tab(manager, "c2")
    await _forward_envelope(manager, _envelope("elsewhere"), MessageType, WSMessage)
    assert a.sent == [] and b.types() == ["status"]


async def test_task_event_survives_a_dead_tab(manager):
    dead = _tab(manager, "c1", fail=True)
    live = _tab(manager, "c1")
    await _forward_envelope(manager, _envelope("c1"), MessageType, WSMessage)
    assert live.types() == ["status"]
    assert dead not in manager.active_connections["bob"]


async def test_task_event_without_a_connected_user_is_dropped(manager):
    await _forward_envelope(manager, _envelope("c1"), MessageType, WSMessage)


def test_closing_the_first_tab_leaves_the_second_registered():
    manager = ConnectionManager()
    a, b = FakeSocket(), FakeSocket()
    manager.connect("bob", a)
    manager.connect("bob", b)
    manager.bind_chat("bob", a, "c1")
    manager.bind_chat("bob", b, "c2")

    assert manager.disconnect("bob", a) is False
    assert manager.active_connections["bob"] == [b]
    assert manager.sockets_for_chat("bob", "c2") == [b]
    assert manager.sockets_for_chat("bob", "c1") == []
    assert manager.is_connected("bob")

    assert manager.disconnect("bob", b) is True  # last socket
    assert not manager.is_connected("bob")
    assert manager.disconnect("bob", b) is True  # idempotent


async def test_closing_the_first_tab_keeps_the_second_receiving(manager):
    a = _tab(manager, "c1")
    b = _tab(manager, "c1")
    handlers = await _bot(manager, "c1")
    manager.disconnect("bob", a)
    await handlers[BotEvents.THOUGHT]("still here")
    assert a.sent == [] and b.types() == ["thought"]


def test_switching_away_clears_the_old_binding():
    manager = ConnectionManager()
    a = FakeSocket()
    manager.connect("bob", a)
    manager.bind_chat("bob", a, "c1")
    manager.bind_chat("bob", a, "c2")
    assert manager.sockets_for_chat("bob", "c1") == []
    manager.bind_chat("bob", a, None)
    assert manager.sockets_for_chat("bob", "c2") == []


def test_binding_an_unregistered_socket_is_ignored():
    manager = ConnectionManager()
    manager.bind_chat("bob", FakeSocket(), "c1")
    assert manager.socket_chats == {}


async def test_user_scoped_progress_reaches_all_tabs(manager):
    a, b = _tab(manager, "c1"), _tab(manager, "c2")
    assert await manager.send_to_user("bob", "{}" ) == 2
    assert len(a.sent) == len(b.sent) == 1


# --- end to end over the real endpoint ---------------------------------------------


def _endpoint_manager():
    manager = ConnectionManager()
    manager.initialize_tools_for_user = AsyncMock(
        return_value=(MagicMock(_cached_tools=[]), None)
    )

    async def fake_create(user_id, chat_id, chat_name=None):
        bot = SimpleNamespace(
            chat_ready=True,
            provider=SimpleNamespace(config=SimpleNamespace(model_name="m")),
            send_message=AsyncMock(return_value=f"reply for {chat_id}"),
        )
        manager.bot_sessions.setdefault(user_id, {})[chat_id] = bot
        return bot

    manager.create_bot_for_chat = fake_create
    return manager


def _open(client, chat_id):
    ctx = client.websocket_connect("/ws/chat")
    ws = ctx.__enter__()
    ws.send_json({"type": "connect", "data": {"user_id": "bob"}})
    assert ws.receive_json()["type"] == "ready"
    ws.send_json({"type": "start_chat", "data": {"chat_id": chat_id}})
    assert ws.receive_json()["type"] == "chat_ready"
    assert ws.receive_json()["data"]["state"] == "idle"  # told nothing is running
    return ctx, ws


def test_reply_goes_to_the_tab_that_asked_not_the_newest_tab():
    manager = _endpoint_manager()
    with patch.object(chat_server, "_connection_manager", manager):
        client = TestClient(app)
        ctx_a, a = _open(client, "c1")
        ctx_b, b = _open(client, "c2")  # newer connection
        try:
            a.send_json({"type": "message", "data": {"text": "hi"}})
            frame = a.receive_json()
            assert frame["type"] == "message"
            assert frame["chat_id"] == "c1"
            assert "c1" in str(frame["data"])
            # Closing the older tab must not unregister the newer one.
            ctx_a.__exit__(None, None, None)
            assert len(manager.active_connections["bob"]) == 1
            b.send_json({"type": "message", "data": {"text": "hello"}})
            frame = b.receive_json()
            assert frame["chat_id"] == "c2"
        finally:
            ctx_b.__exit__(None, None, None)
    assert not manager.is_connected("bob")
