"""Read-only peeks at the chat server's live state (connection manager)."""

from __future__ import annotations

from typing import Any, Optional


def connection_manager() -> Optional[Any]:
    try:
        from servers.chat import chat_server

        return chat_server._connection_manager
    except Exception:  # pragma: no cover - server module not importable
        return None


def startup_error() -> Optional[str]:
    try:
        from servers.chat import chat_server

        return chat_server._startup_error
    except Exception:  # pragma: no cover
        return None


def server_version() -> str:
    try:
        from servers.chat.chat_server import app

        return str(app.version)
    except Exception:  # pragma: no cover
        return "unknown"


def running_turns(user_id: str) -> set[str]:
    """Chat ids with an agent turn in flight for this user (WebSocket or MCP started)."""
    cm = connection_manager()
    turns = getattr(cm, "turns", None) or {}
    return {
        chat_id
        for (uid, chat_id), task in list(turns.items())
        if uid == user_id and not task.done()
    }


def turn_info(user_id: str, chat_id: str) -> Optional[Any]:
    """Live info (run id, tool steps so far) of the turn running in this chat, if any."""
    cm = connection_manager()
    return (getattr(cm, "turn_info", None) or {}).get((user_id, chat_id))
