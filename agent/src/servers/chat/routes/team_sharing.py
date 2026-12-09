"""What a team shares with its members: documents, skills and MCP servers.

Reading (any member; holders of ``teams.manage`` too):

* ``GET /api/teams/{id}/sharing``: ``{collections, documents, skills, mcp_servers}`` counts (what
  deleting the team would remove).
* ``GET /api/teams/{id}/collections``: the team's document collections (``id``, ``name``,
  ``documents``, ``team_id``, ``team_name``). Documents themselves, their search, citation and
  download live under ``/api/documents`` and include a team's documents for its members;
  collections are created, renamed and deleted there too (``POST /api/documents/collections``
  with ``team_id``).
* ``GET /api/teams/{id}/skills``, ``GET /api/teams/{id}/skills/{name}`` (+ ``skill_md``,
  ``file_list``), ``GET /api/teams/{id}/skills/{name}/files/{path}``.
* ``GET /api/teams/{id}/mcp/servers``: the team's MCP servers with every secret masked.

Managing (``team.skills.manage`` / ``team.mcp.manage`` in that team; 403 for other members):

* skills: ``POST /skills/import`` (preview, nothing saved), ``POST /skills`` (saved DISABLED),
  ``PUT /skills/{name}``, ``PATCH /skills/{name}`` ``{enabled?, allow_unattended?}``,
  ``DELETE /skills/{name}``. Same bodies as ``/api/skills``.
* MCP servers: ``POST /mcp/servers`` ``{name, url, headers?, bearerToken?, description?, ...}``,
  ``PUT /mcp/servers/{name}``, ``DELETE /mcp/servers/{name}``. Remote servers only, through the
  outbound URL guard. Secrets are WRITE-ONLY: responses show ``***`` for the token and for each
  header value and ``has_bearer_token``; sending ``***`` back on an update keeps the stored value,
  ``""`` removes it. Members' toolchains are rebuilt after a change.

Every change tells the team's members (resource events ``team_collection`` / ``team_skill`` /
``team_mcp_server``).
"""

from __future__ import annotations

import logging
import posixpath
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from database.auth_models import User
from middleware.auth_middleware import require_team_permission
from services import team_mcp, team_sync
from services.audit import audit_now
from services.team_events import TEAM_MCP_SERVER, TEAM_SKILL, announce_team_resource, member_ids
from services.url_guard import avalidate_outbound_url
from sparky.skills import spec
from sparky.skills.service import OverrideRefused, SkillNameTaken, get_service
from sparky.skills.store import iso
from servers.chat.routes.skills import EditBody

logger = logging.getLogger(__name__)

team_sharing_router = APIRouter(prefix="/api/teams", tags=["team-sharing"])

_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".gif": "image/gif", ".webp": "image/webp"}

READ = require_team_permission()
MANAGE_SKILLS = require_team_permission("team.skills.manage")
MANAGE_MCP = require_team_permission("team.mcp.manage")


async def _audit(user, action: str, team_id: str, target_type: str, name: str, http, details=None) -> None:
    await audit_now(
        user, action, target_type=target_type, target_id=name, target_name=name, team_id=team_id,
        request=http, details=details,
    )


async def _svc():
    from servers.chat.routes import skills as skills_routes

    return await skills_routes._service()


def _item(entry: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(entry)
    out["updated_at"] = iso(out.get("updated_at"))
    return out


def _name(name: str) -> str:
    try:
        return spec.validate_name(name)
    except spec.SkillError:
        raise HTTPException(status_code=404, detail="Skill not found") from None


# -- overview and documents ---------------------------------------------------------------------


@team_sharing_router.get("/{team_id}/sharing")
async def sharing_summary(team_id: str, _: User = Depends(READ)) -> Dict[str, int]:
    from database.database import get_database_manager
    from knowledge_graph.store import KGStore

    stats = await KGStore(get_database_manager()).team_document_stats(team_id)
    svc = await _svc()
    return {
        **stats,
        "skills": await svc._teams().count(team_id),
        "mcp_servers": await team_mcp.count(team_id),
    }


@team_sharing_router.get("/{team_id}/collections")
async def team_collections(team_id: str, _: User = Depends(READ)):
    from database.database import get_database_manager
    from knowledge_graph.store import KGStore

    from servers.chat.routes.documents import _collection_item

    rows = await KGStore(get_database_manager()).list_team_collections(team_id)
    return [_collection_item(r) for r in rows]


# -- skills -------------------------------------------------------------------------------------


@team_sharing_router.get("/{team_id}/skills")
async def list_team_skills(team_id: str, _: User = Depends(READ)) -> list:
    return [_item(e) for e in await (await _svc()).team_list(team_id)]


@team_sharing_router.get("/{team_id}/skills/{name}")
async def get_team_skill(team_id: str, name: str, _: User = Depends(READ)) -> Dict[str, Any]:
    found = await (await _svc()).team_get(team_id, _name(name))
    if found is None:
        raise HTTPException(status_code=404, detail="Skill not found")
    return _item(found)


@team_sharing_router.get("/{team_id}/skills/{name}/files/{path:path}")
async def get_team_skill_file(team_id: str, name: str, path: str, _: User = Depends(READ)) -> Response:
    content = await (await _svc()).team_read_file(team_id, _name(name), path)
    if content is None:
        raise HTTPException(status_code=404, detail="File not found")
    media = _IMAGE_TYPES.get(posixpath.splitext(path)[1].lower(), "text/plain; charset=utf-8")
    return Response(content=content, media_type=media,
                    headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})


@team_sharing_router.post("/{team_id}/skills/import")
async def import_team_skill_preview(
    team_id: str, request: Request, _: User = Depends(MANAGE_SKILLS)
):
    from servers.chat.routes import skills as sr

    try:
        pkg = await sr.package_from_request(request)
    except sr.SkillChoice as exc:
        return sr.choice_response(exc)
    svc = await _svc()
    existing = await svc._teams().get_skill(team_id, pkg.name)
    return {
        "name": pkg.name, "description": pkg.description, "skill_md": pkg.skill_md,
        "files": pkg.file_list(), "warnings": pkg.warnings, "source": pkg.source,
        "source_ref": pkg.source_ref, "total_bytes": pkg.total_bytes,
        "replaces": await svc.clash(pkg.name), "exists": existing is not None,
        "pinned_url": pkg.pinned_url,
    }


@team_sharing_router.post("/{team_id}/skills", status_code=201)
async def create_team_skill(team_id: str, request: Request, user: User = Depends(MANAGE_SKILLS)):
    from servers.chat.routes import skills as sr

    try:
        pkg = await sr.package_from_request(request)
    except sr.SkillChoice as exc:
        return sr.choice_response(exc)
    svc = await _svc()
    try:
        await svc.team_create(team_id, pkg, str(user.id))
    except SkillNameTaken:
        raise HTTPException(status_code=409, detail=f"The team already has a skill named '{pkg.name}'") from None
    except OverrideRefused:
        raise HTTPException(
            status_code=409, detail=f"'{pkg.name}' is a built-in or server skill and cannot be replaced here"
        ) from None
    await _audit(user, "team.skill.create", team_id, "skill", pkg.name, request)
    await announce_team_resource(TEAM_SKILL, "created", team_id, id=pkg.name)
    return _item(await svc.team_get(team_id, pkg.name) or {"name": pkg.name})


@team_sharing_router.put("/{team_id}/skills/{name}")
async def edit_team_skill(
    team_id: str, name: str, body: EditBody, http: Request, user: User = Depends(MANAGE_SKILLS)
):
    from servers.chat.routes import skills as sr

    _name(name)
    svc = await _svc()
    current = await svc._teams().list_files(team_id, name)
    if current is None:
        raise HTTPException(status_code=404, detail="Skill not found")
    update = bool(body.url.strip())
    try:
        if update:
            pkg = await sr.package_from_url_body(body, name)
        else:
            files: Dict[str, bytes] = {}
            for f in current:
                content = await svc._teams().get_file(team_id, name, f["path"])
                if content is not None:
                    files[f["path"]] = content
            pkg = sr.apply_edit(name, files, body)
    except sr.SkillChoice as exc:
        return sr.choice_response(exc)
    except spec.SkillError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if not await svc.team_replace(team_id, name, pkg, update_source=update):
        raise HTTPException(status_code=404, detail="Skill not found")
    await _audit(user, "team.skill.update", team_id, "skill", name, http)
    await announce_team_resource(TEAM_SKILL, "updated", team_id, id=name)
    return _item(await svc.team_get(team_id, name) or {"name": name})


class FlagsBody(BaseModel):
    enabled: Optional[bool] = None
    allow_unattended: Optional[bool] = None


@team_sharing_router.patch("/{team_id}/skills/{name}")
async def patch_team_skill(
    team_id: str, name: str, body: FlagsBody, http: Request, user: User = Depends(MANAGE_SKILLS)
) -> Dict[str, Any]:
    svc = await _svc()
    if not await svc.team_set_flags(
        team_id, _name(name), enabled=body.enabled, allow_unattended=body.allow_unattended
    ):
        raise HTTPException(status_code=404, detail="Skill not found")
    flags = {k: v for k, v in (("enabled", body.enabled), ("allow_unattended", body.allow_unattended)) if v is not None}
    await _audit(
        user, "team.skill.enable" if body.enabled else "team.skill.disable" if body.enabled is False
        else "team.skill.update", team_id, "skill", name, http, {"fields": sorted(flags), **flags},
    )
    await announce_team_resource(TEAM_SKILL, "updated", team_id, id=name)
    return _item(await svc.team_get(team_id, name) or {"name": name})


@team_sharing_router.delete("/{team_id}/skills/{name}")
async def delete_team_skill(
    team_id: str, name: str, http: Request, user: User = Depends(MANAGE_SKILLS)
) -> Dict[str, Any]:
    if not await (await _svc()).team_delete(team_id, _name(name)):
        raise HTTPException(status_code=404, detail="Skill not found")
    await _audit(user, "team.skill.delete", team_id, "skill", name, http)
    await announce_team_resource(TEAM_SKILL, "deleted", team_id, id=name)
    return {"deleted": True, "name": name}


# -- MCP servers --------------------------------------------------------------------------------


class McpServerBody(BaseModel):
    name: Optional[str] = None
    url: Optional[str] = None
    type: Optional[str] = None
    transport: Optional[str] = None
    description: Optional[str] = None
    headers: Optional[Dict[str, str]] = None
    bearerToken: Optional[str] = None
    disabled: Optional[bool] = None


def _server_view(name: str, definition: Dict[str, Any]) -> Dict[str, Any]:
    return {"name": name, **team_mcp.mask_definition(definition), "team_readonly": False}


@team_sharing_router.get("/{team_id}/mcp/servers")
async def list_team_mcp_servers(team_id: str, _: User = Depends(READ)) -> Dict[str, Any]:
    rows = await team_mcp.list_raw(team_id)
    return {"servers": [_server_view(r["name"], r["definition"]) for r in rows]}


async def _after_mcp_change(team_id: str, action: str, name: str) -> None:
    await announce_team_resource(TEAM_MCP_SERVER, action, team_id, id=name)
    team_sync.reload_tools(await member_ids(team_id))


@team_sharing_router.post("/{team_id}/mcp/servers", status_code=201)
async def create_team_mcp_server(
    team_id: str, body: McpServerBody, http: Request, user: User = Depends(MANAGE_MCP)
) -> Dict[str, Any]:
    name = (body.name or "").strip()
    if not team_mcp.valid_name(name):
        raise HTTPException(
            status_code=400,
            detail="Name the server with letters, digits, '-' or '_' (up to 48 characters)",
        )
    try:
        definition = team_mcp.prepare_definition(body.model_dump(exclude_none=True))
        definition["url"] = await avalidate_outbound_url(definition["url"])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    try:
        await team_mcp.save(team_id, name, definition, str(user.id), create=True)
    except team_mcp.TeamServerNameTaken:
        raise HTTPException(status_code=409, detail=f"The team already has a server named '{name}'") from None
    await _audit(user, "team.mcp.create", team_id, "mcp_server", name, http, {"fields": sorted(definition)})
    await _after_mcp_change(team_id, "created", name)
    return _server_view(name, definition)


@team_sharing_router.put("/{team_id}/mcp/servers/{name}")
async def update_team_mcp_server(
    team_id: str, name: str, body: McpServerBody, http: Request, user: User = Depends(MANAGE_MCP)
) -> Dict[str, Any]:
    existing = await team_mcp.get_raw(team_id, name)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Server '{name}' not found")
    try:
        definition = team_mcp.prepare_definition(
            body.model_dump(exclude_none=True), existing=existing["definition"]
        )
        definition["url"] = await avalidate_outbound_url(definition["url"])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    try:
        await team_mcp.save(team_id, name, definition, "", create=False)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Server '{name}' not found") from None
    changed = sorted(k for k in set(existing["definition"]) | set(definition) if existing["definition"].get(k) != definition.get(k))
    await _audit(user, "team.mcp.update", team_id, "mcp_server", name, http, {"fields": changed})
    await _after_mcp_change(team_id, "updated", name)
    return _server_view(name, definition)


@team_sharing_router.delete("/{team_id}/mcp/servers/{name}")
async def delete_team_mcp_server(
    team_id: str, name: str, http: Request, user: User = Depends(MANAGE_MCP)
) -> Dict[str, Any]:
    if not await team_mcp.delete(team_id, name):
        raise HTTPException(status_code=404, detail=f"Server '{name}' not found")
    await _audit(user, "team.mcp.delete", team_id, "mcp_server", name, http)
    await _after_mcp_change(team_id, "deleted", name)
    return {"deleted": True, "name": name}

