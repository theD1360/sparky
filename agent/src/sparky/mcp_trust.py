"""Which MCP clients Sparky trusts to teach him.

Chat turns sent through the MCP server are untrusted for learning by default (the
thread is tainted and self writes are refused). ``SPARKY_TRUSTED_MCP_CLIENTS`` is an
opt-in, comma-separated list of OAuth client ids (never names: a name is
self-declared at dynamic client registration) whose turns count like the user's own
live chats. Unset or empty means no client is trusted. Read on every call. This env
list is an admin override; the normal way is the per-user, per-app "learning" switch on
the Connected apps page (table ``mcp_client_trust``), see ``mcp_client_can_teach``.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

logger = logging.getLogger(__name__)

ENV_VAR = "SPARKY_TRUSTED_MCP_CLIENTS"


def trusted_mcp_clients() -> frozenset:
    raw = os.getenv(ENV_VAR, "") or ""
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def is_trusted_mcp_client(client_id: Optional[str]) -> bool:
    return bool(client_id) and client_id in trusted_mcp_clients()


async def mcp_client_can_teach(user_id: Optional[str], client_id: Optional[str]) -> bool:
    """May this client's turns for this user teach Sparky? True when the client id is on
    the env list or the user switched learning on for the app. Fails closed (False,
    logged) on any database error."""
    if not client_id:
        return False
    if is_trusted_mcp_client(client_id):
        return True
    if not user_id:
        return False
    try:
        from servers.chat.mcp import store

        return bool(await store.get_can_teach(user_id, client_id))
    except Exception:
        logger.warning("Could not read MCP client trust; treating as untrusted", exc_info=True)
        return False


def is_mcp_source(source: Any) -> bool:
    return isinstance(source, dict) and source.get("kind") == "mcp"


def is_untrusted_mcp_source(source: Any, trusted: Optional[bool] = None) -> bool:
    """True for an MCP-sourced turn whose client is not trusted. The source's own
    ``trusted`` field is ignored. ``trusted`` is the per-turn decision resolved by
    ``mcp_client_can_teach``; None (not resolved) falls back to the env list only."""
    if not is_mcp_source(source):
        return False
    if trusted is not None:
        return not trusted
    client_id = source.get("client_id")
    return not (isinstance(client_id, str) and is_trusted_mcp_client(client_id))
