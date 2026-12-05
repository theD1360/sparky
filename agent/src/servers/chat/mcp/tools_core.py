"""Server-level tools: who am I, is the server healthy."""

from __future__ import annotations

from typing import Any

from . import config, runtime_state
from .tooling import mcp_tool, principal


@mcp_tool(scope="chats:read", read_only=True)
async def whoami() -> dict[str, Any]:
    """Return the Sparky account this connection acts as, its roles and granted scopes."""
    p = principal()
    cm = runtime_state.connection_manager()
    return {
        "user_id": p.user_id,
        "username": p.username,
        "roles": p.roles,
        "scopes": p.scopes,
        "client": {"client_id": p.client_id, "client_name": p.client_name},
        "server_version": runtime_state.server_version(),
        "public_url": config.public_url(),
        "agent_ready": cm is not None and runtime_state.startup_error() is None,
    }


@mcp_tool(scope="config:read", read_only=True)
async def get_status() -> dict[str, Any]:
    """Return server health, how many agent tools are loaded for you, and your running turns."""
    p = principal()
    cm = runtime_state.connection_manager()
    toolchain = getattr(cm, "langchain_toolchains", {}).get(p.user_id) if cm else None
    tools_loaded = len(getattr(toolchain, "_cached_tools", None) or [])
    return {
        "health": "healthy"
        if cm is not None and runtime_state.startup_error() is None
        else "degraded",
        "tools_loaded": tools_loaded,
        "running_turns": len(runtime_state.running_turns(p.user_id)),
    }
