"""Helpers for per-user MCP extra server preferences."""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from badmcp.config import MCPConfig


def system_server_names() -> set[str]:
    """Names of servers defined in the shared mcp.json catalog."""
    config = MCPConfig()
    return {s["name"] for s in config.list_server_definitions(mask_secrets=False)}


def list_system_servers_readonly() -> List[Dict[str, Any]]:
    """System servers for UI display (no secrets; not user-editable)."""
    config = MCPConfig()
    out: List[Dict[str, Any]] = []
    for entry in config.list_server_definitions(mask_secrets=True):
        out.append(
            {
                "name": entry.get("name"),
                "description": entry.get("description") or "",
                "disabled": bool(entry.get("disabled", False)),
                "transport": "stdio" if entry.get("command") else "remote",
                "url": entry.get("url"),
                "readonly": True,
            }
        )
    return out


def mask_value(value: Any) -> Any:
    """``***`` + last 4 characters (``****`` when short); ``${VAR}`` placeholders stay."""
    if not isinstance(value, str) or not value or value.startswith(("${", "***")):
        return value  # empty, a ${VAR} placeholder, or already masked
    return "***" + value[-4:] if len(value) > 8 else "****"


def mask_definition(entry: Dict[str, Any]) -> Dict[str, Any]:
    """A copy of one MCP server definition with every secret masked.

    Masks ``bearerToken`` and the values of ``headers`` and ``env`` (names stay).
    """
    item = copy.deepcopy(entry)
    token = item.get("bearerToken")
    if isinstance(token, str) and token and not token.startswith(("${", "***")):
        item["bearerToken"] = "***" + token[-4:] if len(token) > 4 else "****"
    for field in ("headers", "env"):
        mapping = item.get(field)
        if isinstance(mapping, dict):
            item[field] = {k: mask_value(v) for k, v in mapping.items()}
    return item


def mask_extra_servers(extras: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Return a copy of extras with bearer tokens and header values masked."""
    masked: List[Dict[str, Any]] = []
    for entry in extras:
        if not isinstance(entry, dict):
            continue
        masked.append(mask_definition(entry))
    return masked


def url_origin(url: Any) -> Optional[tuple]:
    """``(scheme, host, port)`` of a URL (default ports filled in), or None."""
    try:
        parsed = urlparse(str(url or ""))
        host = (parsed.hostname or "").lower()
        if not parsed.scheme or not host:
            return None
        port = parsed.port or {"http": 80, "https": 443}.get(parsed.scheme.lower())
        return (parsed.scheme.lower(), host, port)
    except ValueError:
        return None


def _is_masked(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("***")


def normalize_remote_definition(
    definition: Dict[str, Any], *, existing: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Validate and clean a user remote MCP definition."""
    clean = {
        k: v
        for k, v in definition.items()
        if k != "name" and v is not None and v not in ("", [], {})
    }
    if clean.get("command") or clean.get("args"):
        raise ValueError("User MCP servers cannot use stdio (command/args)")
    if not clean.get("url"):
        raise ValueError("User MCP servers require a url")

    # A stored secret must never follow the user to a different server: when the origin
    # (scheme + host + port) changes, masked placeholders are refused.
    if existing is not None and url_origin(clean["url"]) != url_origin(existing.get("url")):
        header_values = (clean.get("headers") or {}).values() if isinstance(
            clean.get("headers"), dict
        ) else []
        if _is_masked(clean.get("bearerToken")) or any(_is_masked(v) for v in header_values):
            raise ValueError(
                "The url points to a different server, so stored secrets are not reused: "
                "supply the bearer token and header values in full instead of a masked value"
            )

    token = clean.get("bearerToken")
    if isinstance(token, str) and token.startswith("***") and existing:
        if existing.get("bearerToken"):
            clean["bearerToken"] = existing["bearerToken"]
        else:
            clean.pop("bearerToken", None)

    # A masked header value sent back unchanged keeps the stored one.
    headers = clean.get("headers")
    if isinstance(headers, dict) and existing:
        old = existing.get("headers") or {}
        clean["headers"] = {
            k: old[k] if isinstance(v, str) and v.startswith("***") and k in old else v
            for k, v in headers.items()
        }

    # Drop stdio-only fields if present
    clean.pop("command", None)
    clean.pop("args", None)
    clean.pop("env", None)
    return clean


def extras_list_to_map(extras: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Convert preference list to name → definition map."""
    out: Dict[str, Dict[str, Any]] = {}
    for entry in extras or []:
        if not isinstance(entry, dict):
            continue
        name = (entry.get("name") or "").strip()
        if not name:
            continue
        out[name] = {k: v for k, v in entry.items() if k != "name"}
    return out


def map_to_extras_list(servers: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Convert name → definition map back to preference list."""
    return [{"name": name, **cfg} for name, cfg in servers.items()]
