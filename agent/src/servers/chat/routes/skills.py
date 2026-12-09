"""Agent Skills, per user (see ``sparky.skills``).

``GET /api/skills``: the caller's view of every skill, a bare array of ``name``,
``description``, ``source`` (``built-in`` | ``server`` | ``team`` | ``user``; a team skill also has
``team_id``, ``team_name`` and ``conflict_with``, the team whose skill of the same name wins when two
of the caller's teams have one), ``enabled``, ``files``,
``bytes``, ``overridden_by`` (the higher source that replaces it for the caller, or null),
``in_prompt`` (Sparky sees it in its skill list), ``refused`` (an admin does not let this
user skill replace a built-in or server one) and, for the caller's own skills, ``origin``,
``source_ref``, ``allow_unattended``, ``version`` and ``updated_at``.
``GET /api/skills/{source}/{name}[?team_id=]``: that entry plus ``skill_md`` (the file's text) and
``file_list`` (``path``, ``size``). ``GET /api/skills/{source}/{name}/files/{path}``: one
file (text is served as ``text/plain``). An unknown skill, source or path, and any other
user's skill, is a 404.
``POST /api/skills/import``: a preview, nothing is saved. Multipart ``file`` (a ``.zip`` or
``.skill`` archive with one skill, or a ``SKILL.md``; at most 10 MB), JSON ``{url, path?}`` (a
GitHub repository, ``tree`` or ``blob`` link, or a direct ``.zip`` / ``.skill`` link, fetched
through the outbound URL guard: see ``sparky.skills.remote``; ``path`` picks the folder when the
URL holds several skills, which is a 422 ``{detail, candidates}``) or JSON ``{name,
description, body, files?}`` (the editor). Returns ``name``, ``description``, ``skill_md``,
``files`` (``path``, ``size``), ``warnings``, ``source``, ``source_ref``, ``total_bytes``,
``replaces`` (a built-in or server skill of the same name the new one would replace for the
caller), ``exists`` (the caller already has a skill of this name) and ``pinned_url`` (for a URL
import, a URL that fetches exactly this version again; save with ``{url: pinned_url,
expect_ref: source_ref}``). 422 with the reason when
the skill is invalid (bad frontmatter or name, too many or too large files, a symlink, an
unsafe path), 413 over the upload cap.
``POST /api/skills``: save a reviewed skill, DISABLED. The same body as the import (send the
file again, or the editor JSON); it is validated again. 201 with the listing entry; 409 when
the caller already has the name, or an admin refuses a replacement.
``PUT /api/skills/user/{name}``: edit one of the caller's skills (a new version). JSON
``{skill_md}`` (the whole file) or ``{description, body}``, and optionally ``files`` (path to
text, or null to delete a supporting file). The name cannot change. JSON ``{url, expect_ref?}``
instead updates a skill imported from a URL: the new version replaces the old, ``source_ref``
changes and the skill is switched OFF until it is reviewed.
``PATCH /api/skills/{source}/{name}``: ``{enabled?, allow_unattended?}`` for the caller (turning
a built-in or server skill off is a preference of the caller only; ``allow_unattended`` is for
the caller's own skills). 409 past ``SPARKY_SKILLS_MAX`` enabled skills.
``DELETE /api/skills/user/{name}``: delete one of the caller's skills.

Skills an admin turned off for everyone are not listed and cannot be switched on. Changes apply from the caller's next message in every chat (the agent re-reads skills each
turn). Nobody gets another user's skills; every query carries the caller's id.
"""

from __future__ import annotations

import logging
import posixpath
from typing import Any, Dict, Optional

from database.auth_models import User
from database.database import get_database_manager
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from middleware.auth_middleware import get_current_active_user
from pydantic import BaseModel
from sparky.skills import remote, spec
from sparky.skills.service import (
    SOURCES,
    USER,
    OverrideRefused,
    SkillNameTaken,
    SkillsLimitReached,
    get_service,
)
from sparky.skills.store import iso

logger = logging.getLogger(__name__)

MULTIPART_OVERHEAD = 64 * 1024


class _SizeGuardRoute(APIRoute):
    """Refuse an oversized upload from its ``Content-Length`` before the body is parsed."""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            if request.method in ("POST", "PUT"):
                try:
                    declared = int(request.headers.get("content-length") or 0)
                except ValueError:
                    declared = 0
                if declared > spec.MAX_UPLOAD_BYTES + MULTIPART_OVERHEAD:
                    raise HTTPException(status_code=413, detail="The upload is larger than 10 MB")
            return await original(request)

        return handler


router = APIRouter(prefix="/api/skills", tags=["skills"], route_class=_SizeGuardRoute)

_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


class EditorBody(BaseModel):
    name: str = ""
    description: str = ""
    body: str = ""
    files: Optional[Dict[str, str]] = None
    # An import from a URL: ``url`` (GitHub or a direct .zip/.skill), ``path`` picks the skill
    # folder when the archive has several, ``expect_ref`` (the ``source_ref`` the user reviewed)
    # makes a save fail when what the URL serves has changed since.
    url: str = ""
    path: str = ""
    expect_ref: str = ""


class SkillChoice(Exception):
    """The URL holds several skills; ``candidates`` are the folders to choose from."""

    def __init__(self, candidates: list, total: Optional[int] = None) -> None:
        super().__init__("several skills")
        self.candidates = candidates
        self.total = total if total is not None else len(candidates)


def choice_response(exc: SkillChoice) -> JSONResponse:
    shown = ", ".join(c or "(repository root)" for c in exc.candidates[:12])
    note = (
        f" Showing {len(exc.candidates)} of {exc.total}; link a folder to narrow it."
        if exc.total > len(exc.candidates)
        else " Choose one."
    )
    return JSONResponse(
        status_code=422,
        content={
            "detail": f"This contains more than one skill ({shown}).{note}",
            "candidates": exc.candidates,
            "total": exc.total,
        },
    )


class EditBody(BaseModel):
    skill_md: Optional[str] = None
    description: Optional[str] = None
    body: Optional[str] = None
    files: Optional[Dict[str, Optional[str]]] = None
    # Update from the URL the skill came from (see EditorBody); the skill is switched off again.
    url: str = ""
    path: str = ""
    expect_ref: str = ""


class FlagsBody(BaseModel):
    enabled: Optional[bool] = None
    allow_unattended: Optional[bool] = None


async def _service():
    manager = get_database_manager()
    if not manager.engine:
        await manager.connect()
    return get_service()


def _uid(user: User) -> str:
    return str(user.id)


def _item(entry: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(entry)
    out["updated_at"] = iso(out.get("updated_at"))
    return out


def _check_source(source: str) -> str:
    if source not in SOURCES:
        raise HTTPException(status_code=404, detail="Skill not found")
    return source


def _check_name(name: str) -> str:
    try:
        return spec.validate_name(name)
    except spec.SkillError:
        raise HTTPException(status_code=404, detail="Skill not found") from None


async def package_from_request(request: Request) -> spec.SkillPackage:
    """The validated package a request describes: an uploaded file, a URL or the editor's JSON.
    Raises ``SkillChoice`` when a URL holds several skills."""
    ctype = (request.headers.get("content-type") or "").lower()
    try:
        if ctype.startswith("multipart/form-data"):
            form = await request.form()
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                raise spec.SkillError("Choose a file to upload")
            data = await upload.read(spec.MAX_UPLOAD_BYTES + 1)
            if len(data) > spec.MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="The upload is larger than 10 MB")
            return spec.package_from_upload(getattr(upload, "filename", "") or "", data)
        body = EditorBody.model_validate(await request.json())
        if body.url.strip():
            try:
                pkg = await remote.import_from_url(body.url, path=body.path or None)
            except spec.MultipleSkills as exc:
                raise SkillChoice(exc.candidates, exc.total) from None
            if body.expect_ref and pkg.source_ref.rsplit("@", 1)[-1] != body.expect_ref.rsplit("@", 1)[-1]:
                raise spec.SkillError("What the URL serves has changed since you reviewed it; review it again")
            return pkg
        return spec.package_from_editor(body.name, body.description, body.body, files=body.files)
    except spec.SkillError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(status_code=422, detail="Send a file or the skill's fields") from None


# -- reading -----------------------------------------------------------------------------


@router.get("")
async def list_skills(current_user: User = Depends(get_current_active_user)) -> list:
    svc = await _service()
    return [_item(e) for e in await svc.list_for_user(_uid(current_user))]


@router.get("/{source}/{name}")
async def get_skill(
    source: str,
    name: str,
    team_id: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
) -> Dict[str, Any]:
    _check_source(source), _check_name(name)
    svc = await _service()
    found = await svc.get(_uid(current_user), source, name, team_id=team_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Skill not found")
    return _item(found)


@router.get("/{source}/{name}/files/{path:path}")
async def get_skill_file(
    source: str,
    name: str,
    path: str,
    team_id: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
) -> Response:
    _check_source(source), _check_name(name)
    svc = await _service()
    content = await svc.read_file(_uid(current_user), source, name, path, team_id=team_id)
    if content is None:
        raise HTTPException(status_code=404, detail="File not found")
    media = _IMAGE_TYPES.get(posixpath.splitext(path)[1].lower(), "text/plain; charset=utf-8")
    return Response(
        content=content,
        media_type=media,
        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"},
    )


# -- adding ------------------------------------------------------------------------------


@router.post("/import")
async def import_preview(request: Request, current_user: User = Depends(get_current_active_user)):
    try:
        pkg = await package_from_request(request)
    except SkillChoice as exc:
        return choice_response(exc)
    svc = await _service()
    uid = _uid(current_user)
    existing = await svc.store.get_skill(uid, pkg.name)
    replaces = await svc.clash(pkg.name)
    return {
        "name": pkg.name,
        "description": pkg.description,
        "skill_md": pkg.skill_md,
        "files": pkg.file_list(),
        "warnings": pkg.warnings,
        "source": pkg.source,
        "source_ref": pkg.source_ref,
        "total_bytes": pkg.total_bytes,
        "replaces": replaces,
        "exists": existing is not None,
        "pinned_url": pkg.pinned_url,
    }


@router.post("", status_code=201)
async def save_skill(request: Request, current_user: User = Depends(get_current_active_user)):
    try:
        pkg = await package_from_request(request)
    except SkillChoice as exc:
        return choice_response(exc)
    svc = await _service()
    uid = _uid(current_user)
    try:
        await svc.create(uid, pkg)
    except SkillNameTaken:
        raise HTTPException(status_code=409, detail=f"You already have a skill named '{pkg.name}'") from None
    except OverrideRefused:
        raise HTTPException(
            status_code=409,
            detail=f"'{pkg.name}' is a built-in or server skill and cannot be replaced here",
        ) from None
    found = await svc.get(uid, USER, pkg.name)
    return _item(found or {"name": pkg.name})


# -- changing ----------------------------------------------------------------------------


def apply_edit(name: str, files: Dict[str, bytes], body: "EditBody") -> spec.SkillPackage:
    """The package that results from applying an edit to a skill's files (``files`` is changed)."""
    if body.skill_md is not None:
        files[spec.SKILL_FILE] = body.skill_md.encode("utf-8")
    elif body.description is not None or body.body is not None:
        old = spec.split_frontmatter(files[spec.SKILL_FILE].decode("utf-8", errors="replace"))
        description = body.description if body.description is not None else str(old[0].get("description", ""))
        text = body.body if body.body is not None else old[1]
        files[spec.SKILL_FILE] = spec.package_from_editor(name, description, text).files[spec.SKILL_FILE]
    for path, content in (body.files or {}).items():
        path = spec.clean_path(path)
        if path == spec.SKILL_FILE:
            raise spec.SkillError("Edit SKILL.md through skill_md, or description and body")
        if content is None:
            files.pop(path, None)
        else:
            files[path] = content.encode("utf-8")
    pkg = spec.finish_package(files, source="upload")
    if pkg.name != name:
        raise spec.SkillError("The name cannot change; save a new skill instead")
    return pkg


async def package_from_url_body(body: "EditBody", name: str) -> spec.SkillPackage:
    """The package an update from a URL describes (``SkillChoice`` when it holds several)."""
    try:
        pkg = await remote.import_from_url(body.url, path=body.path or None)
    except spec.MultipleSkills as exc:
        raise SkillChoice(exc.candidates, exc.total) from None
    if body.expect_ref and pkg.source_ref.rsplit("@", 1)[-1] != body.expect_ref.rsplit("@", 1)[-1]:
        raise spec.SkillError("What the URL serves has changed since you reviewed it; review it again")
    if pkg.name != name:
        raise spec.SkillError(f"The skill at that URL is named '{pkg.name}', not '{name}'")
    return pkg


@router.put("/user/{name}")
async def edit_skill(name: str, body: EditBody, current_user: User = Depends(get_current_active_user)):
    """Edit one of the caller's skills; with ``url`` it is updated from where it came from (the
    skill is switched off again until it is reviewed)."""
    _check_name(name)
    svc = await _service()
    uid = _uid(current_user)
    current = await svc.store.list_files(uid, name)
    if current is None:
        raise HTTPException(status_code=404, detail="Skill not found")
    update = bool(body.url.strip())
    try:
        if update:
            pkg = await package_from_url_body(body, name)
        else:
            files: Dict[str, bytes] = {}
            for f in current:
                content = await svc.store.get_file(uid, name, f["path"])
                if content is not None:
                    files[f["path"]] = content
            pkg = apply_edit(name, files, body)
    except SkillChoice as exc:
        return choice_response(exc)
    except spec.SkillError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if not await svc.replace(uid, name, pkg, update_source=update):
        raise HTTPException(status_code=404, detail="Skill not found")
    found = await svc.get(uid, USER, name)
    return _item(found or {"name": name})


@router.patch("/{source}/{name}")
async def patch_skill(
    source: str,
    name: str,
    body: FlagsBody,
    current_user: User = Depends(get_current_active_user),
) -> Dict[str, Any]:
    _check_source(source), _check_name(name)
    svc = await _service()
    uid = _uid(current_user)
    if source == "team":
        raise HTTPException(
            status_code=422,
            detail="A team skill is switched on or off by the team (Settings, Teams, Skills)",
        )
    if body.allow_unattended is not None and source != USER:
        raise HTTPException(status_code=422, detail="Only your own skills have this setting")
    try:
        if body.enabled is not None:
            if not await svc.set_enabled(uid, source, name, body.enabled):
                raise HTTPException(status_code=404, detail="Skill not found")
        if body.allow_unattended is not None:
            if not await svc.set_unattended(uid, name, body.allow_unattended):
                raise HTTPException(status_code=404, detail="Skill not found")
    except SkillsLimitReached as exc:
        raise HTTPException(
            status_code=409, detail=f"You can have at most {exc.args[0]} skills enabled"
        ) from None
    found = await svc.get(uid, source, name)
    if found is None:
        raise HTTPException(status_code=404, detail="Skill not found")
    return _item(found)


@router.delete("/user/{name}")
async def delete_skill(
    name: str, current_user: User = Depends(get_current_active_user)
) -> Dict[str, Any]:
    _check_name(name)
    svc = await _service()
    if not await svc.delete(_uid(current_user), name):
        raise HTTPException(status_code=404, detail="Skill not found")
    return {"deleted": True, "name": name}
