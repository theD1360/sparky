"""Team MCP servers: remote servers a team shares with all its members (table
``team_mcp_servers``, migration 030).

* Stored like a user's own (``services.user_mcp``): a remote definition (url, headers, bearer
  token), never stdio. The same outbound URL guard applies when saving AND again right before
  every connection (``sparky.initialization``).
* Loaded into the toolchain of EVERY CURRENT member, under the namespaced name
  ``team:<team slug>:<name>``: a personal server cannot be named like that (and one that is
  ignored at load), so a team's tools can never collide with, replace or be replaced by a
  personal or system server. All of them are "user-added" (untrusted) servers.
* Secrets (bearer token, header values) are write-only: after saving, no API response contains
  them, for anybody, managers included. They are shown as ``***`` (and ``has_bearer_token``);
  an update that sends ``***`` back keeps the stored value, ``""`` removes it.
* Every query carries the team id.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from services.user_mcp import normalize_remote_definition

TEAM_PREFIX = "team:"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
MASK = "***"


class TeamServerNameTaken(Exception):
    pass


def valid_name(name: str) -> bool:
    return bool(NAME_RE.match(name or ""))


def toolchain_name(team_slug: str, name: str) -> str:
    """The server name in a member's toolchain."""
    return f"{TEAM_PREFIX}{team_slug}:{name}"


def is_team_server(name: str) -> bool:
    return str(name or "").startswith(TEAM_PREFIX)


def mask_definition(definition: Dict[str, Any]) -> Dict[str, Any]:
    """The definition as any API returns it: no secret, not even a suffix of one."""
    out = {k: v for k, v in (definition or {}).items() if k not in ("bearerToken", "headers", "env")}
    if definition.get("bearerToken"):
        out["bearerToken"] = MASK
    out["has_bearer_token"] = bool(definition.get("bearerToken"))
    headers = definition.get("headers")
    if isinstance(headers, dict) and headers:
        out["headers"] = {k: MASK for k in headers}
    return out


def _definition(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, (str, bytes)):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return dict(raw) if isinstance(raw, dict) else {}


def _db():
    from database.database import get_database_manager

    return get_database_manager()


async def _manager():
    m = _db()
    if not m.engine:
        await m.connect()
    return m


async def list_raw(team_id: str) -> List[Dict[str, Any]]:
    """``[{name, definition, created_by, created_at, updated_at}]`` WITH secrets: for the
    toolchain loader and for update merging only; never serialise this to a client."""
    m = await _manager()
    async with m.get_session() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT name, definition, created_by, created_at, updated_at "
                    "FROM team_mcp_servers WHERE team_id = :t ORDER BY name"
                ),
                {"t": team_id},
            )
        ).mappings().all()
    return [{**dict(r), "definition": _definition(r["definition"])} for r in rows]


async def get_raw(team_id: str, name: str) -> Optional[Dict[str, Any]]:
    for r in await list_raw(team_id):
        if r["name"] == name:
            return r
    return None


async def count(team_id: str) -> int:
    m = await _manager()
    async with m.get_session() as s:
        return int(
            (
                await s.execute(
                    text("SELECT count(*) FROM team_mcp_servers WHERE team_id = :t"), {"t": team_id}
                )
            ).scalar()
            or 0
        )


async def save(team_id: str, name: str, definition: Dict[str, Any], by: str, *, create: bool) -> None:
    """Insert (``create``) or replace one server of the team. ``TeamServerNameTaken`` on a
    duplicate name when creating; ``KeyError`` when updating a server that is not there."""
    m = await _manager()
    async with m.get_session() as s:
        if create:
            done = (
                await s.execute(
                    text(
                        "INSERT INTO team_mcp_servers (team_id, name, definition, created_by) "
                        "VALUES (:t, :n, CAST(:d AS jsonb), :by) "
                        "ON CONFLICT (team_id, name) DO NOTHING"
                    ),
                    {"t": team_id, "n": name, "d": json.dumps(definition), "by": by},
                )
            ).rowcount
            if not done:
                raise TeamServerNameTaken(name)
        else:
            done = (
                await s.execute(
                    text(
                        "UPDATE team_mcp_servers SET definition = CAST(:d AS jsonb), updated_at = now() "
                        "WHERE team_id = :t AND name = :n"
                    ),
                    {"t": team_id, "n": name, "d": json.dumps(definition)},
                )
            ).rowcount
            if not done:
                raise KeyError(name)


async def delete(team_id: str, name: str) -> bool:
    m = await _manager()
    async with m.get_session() as s:
        return bool(
            (
                await s.execute(
                    text("DELETE FROM team_mcp_servers WHERE team_id = :t AND name = :n"),
                    {"t": team_id, "n": name},
                )
            ).rowcount
        )


def prepare_definition(
    definition_in: Dict[str, Any], existing: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Validate a submitted definition (``ValueError`` with the reason); masked secrets keep the
    stored ones, exactly like a personal server."""
    return normalize_remote_definition(
        {k: v for k, v in definition_in.items() if k not in ("name", "has_bearer_token") and v is not None},
        existing=existing,
    )


async def servers_for_user(user_id: str) -> Dict[str, Dict[str, Any]]:
    """``{toolchain name: definition}`` (secrets included) of every server of every team the
    user belongs to RIGHT NOW (ordered by team name, so the result is deterministic)."""
    m = await _manager()
    async with m.get_session() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT t.slug, t.name AS team_name, s.name, s.definition "
                    "FROM team_mcp_servers s "
                    "JOIN teams t ON t.id = s.team_id "
                    "JOIN team_members tm ON tm.team_id = s.team_id "
                    "WHERE tm.user_id = :u ORDER BY lower(t.name), s.name"
                ),
                {"u": user_id},
            )
        ).mappings().all()
    return {toolchain_name(r["slug"], r["name"]): _definition(r["definition"]) for r in rows}


async def listing_for_user(user_id: str) -> List[Dict[str, Any]]:
    """The servers shared with the user, masked, each with its team (for Settings -> Tools)."""
    m = await _manager()
    async with m.get_session() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT t.id AS team_id, t.slug, t.name AS team_name, s.name, s.definition "
                    "FROM team_mcp_servers s "
                    "JOIN teams t ON t.id = s.team_id "
                    "JOIN team_members tm ON tm.team_id = s.team_id "
                    "WHERE tm.user_id = :u ORDER BY lower(t.name), s.name"
                ),
                {"u": user_id},
            )
        ).mappings().all()
    return [
        {
            **mask_definition(_definition(r["definition"])),
            "name": toolchain_name(r["slug"], r["name"]),
            "display_name": r["name"],
            "team_id": r["team_id"],
            "team_name": r["team_name"],
            "readonly": True,
        }
        for r in rows
    ]
