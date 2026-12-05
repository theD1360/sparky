"""Configuration tools for the connected user: models and personal MCP servers.

Secrets (bearer tokens, header and env values) are masked on every read. Writes call the
same functions as the REST routes (``routes/user.py``), so the same resource events fire.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from services.url_guard import avalidate_outbound_url
from services.user_mcp import mask_definition

from .tooling import ToolError, call_route_logic, mcp_tool, principal


logger = logging.getLogger(__name__)

GENERIC_RELOAD_ERROR = "could not connect to the server"


async def validate_remote_url(url: str) -> None:
    """Refuse URLs an MCP caller could use to reach internal services (SSRF).

    Thin wrapper over the shared guard (``services.url_guard``), which the REST routes and
    the connect step use too.
    """
    try:
        await avalidate_outbound_url(url)
    except ValueError as e:
        raise ToolError("invalid_argument", str(e)) from None


def _server_row(entry: Dict[str, Any], *, system: bool) -> Dict[str, Any]:
    row = mask_definition(entry)
    row["system"] = system
    return row


@mcp_tool(scope="config:read", read_only=True)
async def list_models() -> dict[str, Any]:
    """List the LLM models a chat can use, and the default."""
    from servers.chat.routes.models import get_models_impl

    result = await get_models_impl()
    models = [m.model_dump() if hasattr(m, "model_dump") else m for m in result["models"]]
    return {"models": models, "default": result["default"]}


@mcp_tool(scope="config:read", read_only=True)
async def list_mcp_servers() -> dict[str, Any]:
    """List the MCP servers your agent can use: your own (editable) and the system ones (`system: true`, read-only). Secrets are masked."""
    from servers.chat.routes import user as user_routes

    result = await user_routes.list_user_mcp_servers_impl(principal().user_id)
    servers = [_server_row(s, system=True) for s in result["system"]]
    servers += [_server_row(s, system=False) for s in result["extra"]]
    return {"servers": servers}


def _definition(
    url: Optional[str],
    transport: Optional[str],
    type: Optional[str],
    headers: Optional[Dict[str, str]],
    bearer_token: Optional[str],
    description: Optional[str],
) -> Dict[str, Any]:
    return {
        k: v
        for k, v in {
            "url": url,
            "transport": transport,
            "type": type,
            "headers": headers,
            "bearerToken": bearer_token,
            "description": description,
        }.items()
        if v is not None
    }


@mcp_tool(scope="config:write", open_world=True)
async def add_mcp_server(
    name: str,
    url: str,
    transport: Optional[str] = None,
    type: Optional[str] = None,
    headers: Optional[Dict[str, str]] = None,
    bearer_token: Optional[str] = None,
    description: Optional[str] = None,
) -> dict[str, Any]:
    """Add a personal remote (URL) MCP server to your agent and reload your tools. Stdio servers are not allowed. The reply masks secrets."""
    from servers.chat.routes import user as user_routes

    await validate_remote_url(url)
    definition = {"name": name, **_definition(url, transport, type, headers, bearer_token, description)}
    result = await call_route_logic(
        user_routes.create_user_mcp_server_impl(principal().user_id, definition)
    )
    return _write_result(result)


@mcp_tool(scope="config:write", open_world=True, idempotent=True)
async def update_mcp_server(
    name: str,
    url: str,
    transport: Optional[str] = None,
    type: Optional[str] = None,
    headers: Optional[Dict[str, str]] = None,
    bearer_token: Optional[str] = None,
    description: Optional[str] = None,
) -> dict[str, Any]:
    """Replace the definition of one of your personal MCP servers (pass the full definition; a masked secret such as "***abcd" keeps the stored value) and reload your tools."""
    from servers.chat.routes import user as user_routes

    await validate_remote_url(url)
    definition = _definition(url, transport, type, headers, bearer_token, description)
    result = await call_route_logic(
        user_routes.update_user_mcp_server_impl(principal().user_id, name, definition)
    )
    return _write_result(result)


@mcp_tool(scope="config:write", destructive=True)
async def remove_mcp_server(name: str) -> dict[str, Any]:
    """Remove one of your personal MCP servers and reload your tools."""
    from servers.chat.routes import user as user_routes

    result = await call_route_logic(
        user_routes.delete_user_mcp_server_impl(principal().user_id, name)
    )
    return _write_result(result)


@mcp_tool(scope="config:write", idempotent=True)
async def reload_mcp() -> dict[str, Any]:
    """Reload your agent's tools (system and personal MCP servers)."""
    from servers.chat.routes import user as user_routes

    result = await call_route_logic(user_routes.reload_user_mcp_impl(principal().user_id))
    return {"ok": True, "tools_loaded": result["tools_loaded"]}


def _write_result(result: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "ok": True,
        "tools_loaded": result.get("tools_loaded"),
    }
    if result.get("reload_error"):
        # The detail can leak internal addresses and banners: server log only.
        logger.warning("MCP server reload failed: %s", result["reload_error"])
        out["reload_error"] = GENERIC_RELOAD_ERROR
    else:
        out["reload_error"] = None
    if "server" in result:
        out["server"] = mask_definition(result["server"])
    if "deleted" in result:
        out["deleted"] = result["deleted"]
    return out
