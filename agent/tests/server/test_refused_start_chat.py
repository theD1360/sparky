"""A refused start_chat leaves no bot registered, closes it, and sends a generic error."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from servers.chat import chat_server
from servers.chat.chat_server import ConnectionManager, app

SECRET = "belongs to alice"


def _refusing_bot():
    return SimpleNamespace(
        chat_ready=False,
        start_chat=AsyncMock(side_effect=PermissionError(SECRET)),
        aclose=AsyncMock(),
    )


async def test_create_bot_for_chat_drops_and_closes_refused_bot():
    manager = ConnectionManager()
    bot = _refusing_bot()
    manager.bot_sessions["bob"] = {"c1": bot}
    with pytest.raises(PermissionError):
        await manager.create_bot_for_chat("bob", "c1")
    assert "c1" not in manager.bot_sessions["bob"]
    bot.aclose.assert_awaited_once()


async def test_switch_chat_drops_bot_and_restores_current_chat():
    manager = ConnectionManager()
    bot = _refusing_bot()
    manager.bot_sessions["bob"] = {"c1": bot}
    manager.current_chat["bob"] = "mine"
    with pytest.raises(PermissionError):
        await manager.switch_chat("bob", "c1")
    assert "c1" not in manager.bot_sessions["bob"]
    assert manager.current_chat["bob"] == "mine"
    bot.aclose.assert_awaited_once()


async def test_switch_chat_without_previous_chat_clears_current_chat():
    manager = ConnectionManager()
    manager.bot_sessions["bob"] = {"c1": _refusing_bot()}
    with pytest.raises(PermissionError):
        await manager.switch_chat("bob", "c1")
    assert "bob" not in manager.current_chat


@pytest.mark.parametrize("frame_type", ["start_chat", "switch_chat"])
def test_websocket_error_frame_is_generic_and_no_chat_ready(frame_type):
    manager = ConnectionManager()
    bot = _refusing_bot()
    manager.bot_sessions["bob"] = {"c1": bot}
    manager.initialize_tools_for_user = AsyncMock(
        return_value=(MagicMock(_cached_tools=[]), None)
    )
    with patch.object(chat_server, "_connection_manager", manager):
        client = TestClient(app)
        with client.websocket_connect("/ws/chat") as ws:
            ws.send_json({"type": "connect", "data": {"user_id": "bob"}})
            assert ws.receive_json()["type"] == "ready"
            ws.send_json({"type": frame_type, "data": {"chat_id": "c1"}})
            frame = ws.receive_json()
    assert frame["type"] == "error"
    assert "Chat not found or not accessible" in str(frame["data"])
    assert "alice" not in str(frame)
    assert "c1" not in manager.bot_sessions["bob"]
    assert "bob" not in manager.current_chat
    bot.aclose.assert_awaited_once()


@pytest.mark.parametrize("frame_type", ["start_chat", "switch_chat"])
@pytest.mark.parametrize("exc", [PermissionError(SECRET), RuntimeError("boom")])
def test_websocket_error_frame_carries_requested_chat_id(frame_type, exc):
    manager = ConnectionManager()
    manager.current_chat["bob"] = "previous"
    manager.initialize_tools_for_user = AsyncMock(
        return_value=(MagicMock(_cached_tools=[]), None)
    )
    failing = AsyncMock(side_effect=exc)
    manager.create_bot_for_chat = failing
    manager.switch_chat = failing
    with patch.object(chat_server, "_connection_manager", manager):
        client = TestClient(app)
        with client.websocket_connect("/ws/chat") as ws:
            ws.send_json({"type": "connect", "data": {"user_id": "bob"}})
            assert ws.receive_json()["type"] == "ready"
            ws.send_json({"type": frame_type, "data": {"chat_id": "requested"}})
            frame = ws.receive_json()
    assert frame["type"] == "error"
    assert frame["chat_id"] == "requested"
