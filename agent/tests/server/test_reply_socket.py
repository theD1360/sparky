"""Replies to start_chat/switch_chat go back on the socket that asked."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from starlette.websockets import WebSocketState

from servers.chat import chat_server
from servers.chat.chat_server import ConnectionManager, _reply_socket


def _socket(connected=True):
    state = WebSocketState.CONNECTED if connected else WebSocketState.DISCONNECTED
    return SimpleNamespace(client_state=state, application_state=state)


def test_requester_gets_the_reply_even_when_another_socket_is_registered():
    manager = ConnectionManager()
    requester, other = _socket(), _socket()
    manager.connect("bob", other)
    with patch.object(chat_server, "_connection_manager", manager):
        assert _reply_socket("bob", requester) is requester


def test_socket_with_that_chat_open_is_used_when_the_requester_has_gone():
    manager = ConnectionManager()
    gone, on_chat, elsewhere = _socket(connected=False), _socket(), _socket()
    manager.connect("bob", on_chat)
    manager.connect("bob", elsewhere)
    manager.bind_chat("bob", on_chat, "c1")
    manager.bind_chat("bob", elsewhere, "c2")
    with patch.object(chat_server, "_connection_manager", manager):
        assert _reply_socket("bob", gone, "c1") is on_chat


def test_unrelated_socket_is_never_used_for_a_reply():
    manager = ConnectionManager()
    gone, newest = _socket(connected=False), _socket()
    manager.connect("bob", newest)
    manager.bind_chat("bob", newest, "c2")
    with patch.object(chat_server, "_connection_manager", manager):
        assert _reply_socket("bob", gone, "c1") is gone


def test_falls_back_to_the_requester_when_nothing_is_registered():
    manager = ConnectionManager()
    gone = _socket(connected=False)
    with patch.object(chat_server, "_connection_manager", manager):
        assert _reply_socket("bob", gone) is gone
