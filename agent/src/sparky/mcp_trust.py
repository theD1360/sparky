"""Which MCP clients Sparky trusts to teach him.

Chat turns sent through the MCP server are untrusted for learning by default (the
thread is tainted and self writes are refused). ``SPARKY_TRUSTED_MCP_CLIENTS`` is an
opt-in, comma-separated list of OAuth client ids (never names: a name is
self-declared at dynamic client registration) whose turns count like the user's own
live chats. Unset or empty means no client is trusted. Read on every call.
"""

from __future__ import annotations

import os
from typing import Any, Optional

ENV_VAR = "SPARKY_TRUSTED_MCP_CLIENTS"


def trusted_mcp_clients() -> frozenset:
    raw = os.getenv(ENV_VAR, "") or ""
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def is_trusted_mcp_client(client_id: Optional[str]) -> bool:
    return bool(client_id) and client_id in trusted_mcp_clients()


def is_untrusted_mcp_source(source: Any) -> bool:
    """True for an MCP-sourced turn whose client is not on the trusted list. The
    source's own ``trusted`` field is ignored: trust is re-derived from the env."""
    if not isinstance(source, dict) or source.get("kind") != "mcp":
        return False
    client_id = source.get("client_id")
    return not (isinstance(client_id, str) and is_trusted_mcp_client(client_id))
