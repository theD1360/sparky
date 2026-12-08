"""Configuration for the remote MCP server: URLs, scopes, lifetimes."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterable
from urllib.parse import urlparse

DEFAULT_PUBLIC_URL = "http://localhost:8001"
DEFAULT_UI_URL = "http://localhost:3000"

MCP_PATH = "/mcp"

ACCESS_TOKEN_TTL_SECONDS = 60 * 60
REFRESH_TOKEN_TTL_SECONDS = 30 * 24 * 60 * 60
AUTH_CODE_TTL_SECONDS = 60
PENDING_TTL_SECONDS = 10 * 60

# Dynamic client registration abuse limits.
DCR_RATE_LIMIT = 10  # registrations
DCR_RATE_WINDOW_SECONDS = 60 * 60  # per IP per hour
DCR_MAX_CLIENTS = 500
DCR_UNUSED_CLIENT_TTL_SECONDS = 7 * 24 * 60 * 60

# Presenting a just-rotated refresh token within this window is an error, not a replay.
REFRESH_GRACE_SECONDS = 10


ACCESS_TOKEN_PREFIX = "spk_at_"
REFRESH_TOKEN_PREFIX = "spk_rt_"


@dataclass(frozen=True)
class ScopeInfo:
    name: str
    description: str
    sensitive: bool = False
    default: bool = False
    required: bool = False


SCOPES: dict[str, ScopeInfo] = {
    s.name: s
    for s in (
        ScopeInfo(
            "chats:read",
            "See your chats and their message history",
            default=True,
            required=True,
        ),
        ScopeInfo(
            "chats:write",
            "Create, rename, archive and delete chats, and send messages as you. "
            "Sending messages lets the app drive your agent, which can use all of your "
            "agent's tools and memory",
            default=True,
        ),
        ScopeInfo("config:read", "See which models, tools and MCP servers are configured"),
        ScopeInfo(
            "config:write",
            "Change your MCP servers and other configuration",
            sensitive=True,
        ),
        ScopeInfo("memory", "Search, add and forget what Sparky remembers about you"),
        ScopeInfo("tasks", "See and manage your scheduled tasks"),
        ScopeInfo(
            "admin",
            "Administrator tools: system-wide MCP servers, environment and logs",
            sensitive=True,
        ),
    )
}
ADMIN_SCOPE = "admin"
REQUIRED_SCOPES = [s.name for s in SCOPES.values() if s.required]


def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def mcp_enabled() -> bool:
    return _flag("SPARKY_MCP_ENABLED", True)


def admin_tools_enabled() -> bool:
    return _flag("SPARKY_MCP_ADMIN_TOOLS", False)


def public_url() -> str:
    """Issuer and resource base. Never derived from a request's Host header."""
    return (os.getenv("SPARKY_PUBLIC_URL") or DEFAULT_PUBLIC_URL).strip().rstrip("/")


def resource_url() -> str:
    return public_url() + MCP_PATH


def ui_url() -> str:
    """Origin of the web UI (where the consent page lives)."""
    explicit = (os.getenv("SPARKY_UI_URL") or "").strip().rstrip("/")
    if explicit:
        return explicit
    for origin in (os.getenv("API_CORS_ORIGINS") or "").split(","):
        origin = origin.strip().rstrip("/")
        if origin and origin != "*" and urlparse(origin).scheme in ("http", "https"):
            return origin
    return DEFAULT_UI_URL


def offered_scopes() -> list[str]:
    """Scopes this server offers to clients (``admin`` only when admin tools are on)."""
    return [
        name
        for name in SCOPES
        if name != ADMIN_SCOPE or admin_tools_enabled()
    ]


def allowed_scopes_for_permissions(permissions: Iterable[str]) -> set[str]:
    """Scopes a user with these site permissions can hold (granted scopes are intersected
    with it). The admin scope needs at least one site permission."""
    allowed = set(offered_scopes())
    if not set(permissions):
        allowed.discard(ADMIN_SCOPE)
    return allowed


def allowed_hosts() -> list[str]:
    hosts = {
        urlparse(public_url()).netloc,
        # Loopback on any port (local clients, in-container health checks).
        "localhost:*",
        "127.0.0.1:*",
        "[::1]:*",
        # Compose-network callers.
        "server:*",
    }
    return sorted(h for h in hosts if h)


def allowed_origins() -> list[str]:
    origins = {public_url(), "https://claude.ai", ui_url()}
    # Local MCP clients and inspectors send loopback origins.
    origins.update(
        {
            "http://localhost:*",
            "http://127.0.0.1:*",
            "http://[::1]:*",
        }
    )
    return sorted(origins)
