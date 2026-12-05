"""Resource events from the non-route sources: chat creation, auto-naming, turns, compiler."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from knowledge_graph.compiler import GraphCompiler
from servers.chat import chat_server
from servers.chat.chat_server import ConnectionManager, app
from services.chat_service import ChatService


def seen(published):
    return [(e.resource, e.action, e.id, e.scope, e.user_id) for e in published]


# --- chat creation -------------------------------------------------------------------


def _chat_service(*, existing=None, created=True):
    repo = MagicMock()
    repo.get_chat = AsyncMock(return_value=existing)
    repo.create_chat = AsyncMock(return_value=MagicMock() if created else None)
    return ChatService(repo)


async def test_create_chat_emits_chat_created(published_resource_events):
    await _chat_service().get_or_create_chat("c1", "Chat c1", "alice")
    assert seen(published_resource_events) == [("chat", "created", "c1", "user", "alice")]


async def test_reusing_a_chat_does_not_emit(published_resource_events):
    existing = MagicMock(properties={"user_id": "alice"})
    await _chat_service(existing=existing).get_or_create_chat("c1", "n", "alice")
    assert published_resource_events == []


async def test_failed_creation_does_not_emit(published_resource_events):
    await _chat_service(created=False).get_or_create_chat("c1", "n", "alice")
    assert published_resource_events == []


async def test_worker_chat_of_a_synthetic_user_is_not_announced(published_resource_events):
    await _chat_service().get_or_create_chat("c1", "n", "agent")
    assert published_resource_events == []


# --- auto-naming and per-turn chat_list (real /ws/chat endpoint) -----------------------------


def _endpoint_manager(bot):
    manager = ConnectionManager()
    manager.initialize_tools_for_user = AsyncMock(
        return_value=(MagicMock(_cached_tools=[]), None)
    )

    async def fake_create(user_id, chat_id, chat_name=None):
        manager.bot_sessions.setdefault(user_id, {})[chat_id] = bot
        return bot

    manager.create_bot_for_chat = fake_create
    return manager


def _run_one_turn(repo, bot):
    manager = _endpoint_manager(bot)
    db = MagicMock(engine=object())
    with (
        patch.object(chat_server, "_connection_manager", manager),
        patch("database.database.get_database_manager", return_value=db),
        patch("database.repository.KnowledgeRepository", return_value=repo),
    ):
        client = TestClient(app)
        with client.websocket_connect("/ws/chat") as ws:
            ws.send_json({"type": "connect", "data": {"user_id": "bob"}})
            assert ws.receive_json()["type"] == "ready"
            ws.send_json({"type": "start_chat", "data": {"chat_id": "c1"}})
            assert ws.receive_json()["type"] == "chat_ready"
            assert ws.receive_json()["data"]["state"] == "idle"  # told nothing is running
            ws.send_json({"type": "message", "data": {"text": "plan my trip"}})
            return ws.receive_json()


def _bot():
    return SimpleNamespace(
        chat_ready=True,
        provider=SimpleNamespace(
            config=SimpleNamespace(model_name="m"),
            generate_content=AsyncMock(return_value="Trip planning"),
        ),
        send_message=AsyncMock(return_value="sure"),
    )


def test_auto_naming_emits_chat_updated_then_the_turn_emits_chat_list(published_resource_events):
    node = SimpleNamespace(properties={"chat_name": "Chat c1"}, label="Chat c1")
    repo = MagicMock(get_chat=AsyncMock(return_value=node), update_chat_name=AsyncMock())
    frame = _run_one_turn(repo, _bot())
    assert frame["type"] == "message"
    repo.update_chat_name.assert_awaited_once_with("c1", "Trip planning")
    assert seen(published_resource_events) == [
        ("chat", "updated", "c1", "user", "bob"),
        ("chat_list", "updated", None, "user", "bob"),
    ]


def test_no_chat_updated_when_the_chat_already_has_a_name(published_resource_events):
    node = SimpleNamespace(properties={"chat_name": "My plan"}, label="My plan")
    repo = MagicMock(get_chat=AsyncMock(return_value=node), update_chat_name=AsyncMock())
    _run_one_turn(repo, _bot())
    repo.update_chat_name.assert_not_awaited()
    assert seen(published_resource_events) == [("chat_list", "updated", None, "user", "bob")]


def test_name_write_failure_emits_nothing_but_a_failed_turn_still_refreshes_the_list(published_resource_events):
    node = SimpleNamespace(properties={"chat_name": "Chat c1"}, label="Chat c1")
    repo = MagicMock(
        get_chat=AsyncMock(return_value=node),
        update_chat_name=AsyncMock(side_effect=RuntimeError("db down")),
    )
    bot = _bot()
    bot.send_message = AsyncMock(side_effect=RuntimeError("llm down"))
    frame = _run_one_turn(repo, bot)
    assert frame["type"] == "error"
    assert seen(published_resource_events) == [("chat_list", "updated", None, "user", "bob")]


# --- graph compiler ---------------------------------------------------------------------


async def _compile(result, user_id, published):
    redis = MagicMock()
    comp = GraphCompiler(store=MagicMock(), redis_client=redis)
    comp._claim = AsyncMock(return_value=None)
    comp._mark_done = AsyncMock()
    comp._compile = AsyncMock(return_value=result)
    await comp.compile("t", "cp", "chat", user_id)
    return seen(published)


async def test_persona_change_emits_knowledge_updated(published_resource_events):
    out = await _compile({"status": "compiled", "persona_changed": True}, "alice", published_resource_events)
    assert out == [("knowledge", "updated", None, "user", "alice")]


async def test_domain_only_compile_emits_nothing(published_resource_events):
    out = await _compile({"status": "compiled", "persona_changed": False}, "alice", published_resource_events)
    assert out == []


async def test_compile_without_user_emits_nothing(published_resource_events):
    out = await _compile({"status": "compiled", "persona_changed": True}, None, published_resource_events)
    assert out == []
