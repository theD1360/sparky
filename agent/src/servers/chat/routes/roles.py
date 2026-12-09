"""Roles and permissions admin API (/api/admin/permissions, /api/admin/roles)."""

import logging
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from database.auth_models import Role, User, UserRole
from events.resource_events import emit_resource_event
from middleware.auth_middleware import get_db, require_any_permission, require_permission
from services import permissions as perm
from services.audit import record_audit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["roles"])

MAX_NAME_LENGTH = 64


class RoleCreate(BaseModel):
    name: str
    description: str = ""
    scope: str = perm.SCOPE_SITE
    permissions: List[str] = []


class RoleUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    permissions: Optional[List[str]] = None


async def _announce() -> None:
    """Role changes alter what users can do: refresh admin user views and the chat server's
    cached permissions of every connected user."""
    from services.live_permissions import refresh_cached_permissions

    await refresh_cached_permissions(None)
    await emit_resource_event("user", "updated", scope="admin")
    await emit_resource_event("team", "updated", scope="all")


def _bad(detail: str, code: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def _clean_name(name: str) -> str:
    name = (name or "").strip()
    if not name or len(name) > MAX_NAME_LENGTH:
        raise _bad(f"Role name must be 1 to {MAX_NAME_LENGTH} characters")
    return name


def _checked_permissions(scope: str, permissions: List[str]) -> List[str]:
    try:
        return perm.validate_permissions(scope, permissions)
    except ValueError as exc:
        raise _bad(str(exc))


async def _members(db: AsyncSession, role: Role) -> int:
    if role.scope != perm.SCOPE_SITE:
        from database.auth_models import TeamMember

        return int(
            (
                await db.execute(
                    select(func.count()).select_from(TeamMember).where(TeamMember.role_id == role.id)
                )
            ).scalar_one()
        )
    stmt = select(func.count()).select_from(UserRole).where(UserRole.role == role.name)
    return int((await db.execute(stmt)).scalar_one())


async def _view(db: AsyncSession, role: Role) -> dict:
    stored = list(role.permissions or [])
    if role.builtin and role.scope == perm.SCOPE_SITE and role.name == perm.ADMIN_ROLE:
        stored = list(perm.ALL_SITE_PERMISSIONS)  # implicit: never less than everything
    return {
        "id": role.id,
        "name": role.name,
        "description": role.description or "",
        "scope": role.scope,
        "builtin": bool(role.builtin),
        "permissions": stored,
        "user_count": await _members(db, role),
        "created_at": role.created_at.isoformat() if role.created_at else None,
        "updated_at": role.updated_at.isoformat() if role.updated_at else None,
    }


async def _get_role(db: AsyncSession, role_id: str) -> Role:
    role = (await db.execute(select(Role).where(Role.id == role_id))).scalar_one_or_none()
    if role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found")
    return role


async def _name_taken(db: AsyncSession, scope: str, name: str, except_id: Optional[str] = None) -> bool:
    stmt = select(Role.id).where(Role.scope == scope, func.lower(Role.name) == name.lower())
    if except_id:
        stmt = stmt.where(Role.id != except_id)
    return (await db.execute(stmt)).first() is not None


@router.get("/permissions")
async def list_permissions(_: User = Depends(require_permission("roles.manage"))):
    """The permission catalog: name, scope and description of every permission."""
    return {"permissions": perm.catalog()}


@router.get("/roles")
async def list_roles(
    scope: Optional[str] = None,
    _: User = Depends(require_any_permission("roles.manage", "users.view")),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Role).order_by(Role.scope, Role.builtin.desc(), Role.name)
    if scope:
        stmt = stmt.where(Role.scope == scope)
    roles = (await db.execute(stmt)).scalars().all()
    return {"roles": [await _view(db, r) for r in roles]}


@router.post("/roles", status_code=status.HTTP_201_CREATED)
async def create_role(
    request: RoleCreate,
    http: Request,
    actor: User = Depends(require_permission("roles.manage")),
    db: AsyncSession = Depends(get_db),
):
    if request.scope not in (perm.SCOPE_SITE, perm.SCOPE_TEAM):
        raise _bad("Scope must be 'site' or 'team'")
    name = _clean_name(request.name)
    permissions = _checked_permissions(request.scope, request.permissions)
    await perm.ensure_can_set_permissions(db, actor.id, request.scope, permissions)
    if await _name_taken(db, request.scope, name):
        raise _bad(f"A {request.scope} role named '{name}' already exists", status.HTTP_409_CONFLICT)
    role = Role(
        name=name,
        description=(request.description or "").strip(),
        scope=request.scope,
        builtin=False,
        permissions=permissions,
    )
    db.add(role)
    await db.flush()
    await record_audit(
        db, actor, "role.create", target_type="role", target_id=role.id, target_name=role.name,
        request=http, details={"scope": role.scope, "permissions": permissions},
    )
    await db.commit()
    await db.refresh(role)
    await _announce()
    return await _view(db, role)


@router.patch("/roles/{role_id}")
async def update_role(
    role_id: str,
    request: RoleUpdate,
    http: Request,
    actor: User = Depends(require_permission("roles.manage")),
    db: AsyncSession = Depends(get_db),
):
    role = await _get_role(db, role_id)
    old_name = role.name
    old_permissions = list(role.permissions or [])
    old_description = role.description
    if request.name is not None and request.name.strip() != role.name:
        if role.builtin:
            raise _bad("Built-in roles cannot be renamed")
        name = _clean_name(request.name)
        if await _name_taken(db, role.scope, name, except_id=role.id):
            raise _bad(f"A {role.scope} role named '{name}' already exists", status.HTTP_409_CONFLICT)
        role.name = name
    if request.description is not None:
        role.description = request.description.strip()
    if request.permissions is not None:
        permissions = _checked_permissions(role.scope, request.permissions)
        if role.builtin and role.scope == perm.SCOPE_SITE and role.name == perm.ADMIN_ROLE:
            if set(permissions) != set(perm.ALL_SITE_PERMISSIONS):
                raise _bad("The built-in admin role always has every site permission")
        await perm.ensure_can_set_permissions(db, actor.id, role.scope, permissions, role.permissions or [])
        role.permissions = permissions
    role.updated_at = datetime.utcnow()
    if role.name != old_name and role.scope == perm.SCOPE_SITE:
        await db.execute(update(UserRole).where(UserRole.role == old_name).values(role=role.name))
    new_permissions = list(role.permissions or [])
    details = {"scope": role.scope}
    if role.name != old_name:
        details["renamed_from"] = old_name
    if role.description != old_description:
        details["description_changed"] = True
    if set(new_permissions) != set(old_permissions):
        details["permissions_added"] = sorted(set(new_permissions) - set(old_permissions))
        details["permissions_removed"] = sorted(set(old_permissions) - set(new_permissions))
    await record_audit(
        db, actor, "role.update", target_type="role", target_id=role.id, target_name=role.name,
        request=http, details=details,
    )
    await db.commit()
    await db.refresh(role)
    await _announce()
    return await _view(db, role)


@router.delete("/roles/{role_id}")
async def delete_role(
    role_id: str,
    http: Request,
    actor: User = Depends(require_permission("roles.manage")),
    db: AsyncSession = Depends(get_db),
):
    role = await _get_role(db, role_id)
    if role.builtin:
        raise _bad("Built-in roles cannot be deleted", status.HTTP_409_CONFLICT)
    count = await _members(db, role)
    if count:
        raise _bad(
            f"Role '{role.name}' is held by {count} user(s). Remove it from them first.",
            status.HTTP_409_CONFLICT,
        )
    await record_audit(
        db, actor, "role.delete", target_type="role", target_id=role.id, target_name=role.name,
        request=http, details={"scope": role.scope},
    )
    await db.delete(role)
    await db.commit()
    await _announce()
    return {"message": "Role deleted successfully", "role_id": role_id}
