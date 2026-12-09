"""Permission catalog and effective-permission resolution.

Roles are data (the ``roles`` table); permissions are code: the catalog below is the
only list of things a role can grant. Site permissions are enforced now; team
permissions are defined for the teams phase.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Set

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

SCOPE_SITE = "site"
SCOPE_TEAM = "team"

SITE_PERMISSIONS: Dict[str, str] = {
    "users.view": "See the list of users and their details",
    "users.manage": "Create, edit, deactivate and delete users, and assign roles to them",
    "roles.manage": "Create, edit and delete roles",
    "teams.manage": "Manage every team on the server",
    "invites.manage": "Create and revoke invitations to the server",
    "mcp.manage": "Add, edit, remove and reload the server-wide MCP servers",
    "skills.manage": "Manage server-wide skills",
    "settings.manage": "Change environment variables and server settings",
    "system.view": "See system information, logs and the tool cache",
    "audit.view": "See the audit log",
}

TEAM_PERMISSIONS: Dict[str, str] = {
    "team.members.manage": "Add, remove and change the roles of team members",
    "team.invites.manage": "Invite people to the team and revoke invitations",
    "team.documents.write": "Add and change the team's documents",
    "team.skills.manage": "Manage the team's skills",
    "team.mcp.manage": "Manage the team's MCP servers",
    "team.knowledge.write": "Add to and change the team's knowledge",
    "team.settings.manage": "Change the team's settings",
    "team.delete": "Delete the team",
}

ALL_SITE_PERMISSIONS: List[str] = list(SITE_PERMISSIONS)
ALL_TEAM_PERMISSIONS: List[str] = list(TEAM_PERMISSIONS)

ADMIN_ROLE = "admin"

# (scope, name, description, permissions) seeded by migration 028.
BUILTIN_ROLES = [
    (SCOPE_SITE, "admin", "Full access to everything on the server", ALL_SITE_PERMISSIONS),
    (SCOPE_SITE, "user", "A regular user with no administrative access", []),
    (SCOPE_TEAM, "owner", "Full control of the team", ALL_TEAM_PERMISSIONS),
    (
        SCOPE_TEAM,
        "admin",
        "Manages the team, except deleting it",
        [p for p in ALL_TEAM_PERMISSIONS if p != "team.delete"],
    ),
    (SCOPE_TEAM, "member", "Can add documents to the team", ["team.documents.write"]),
]


def catalog() -> List[dict]:
    """Every permission with its scope and description."""
    return [
        {"name": n, "scope": SCOPE_SITE, "description": d} for n, d in SITE_PERMISSIONS.items()
    ] + [{"name": n, "scope": SCOPE_TEAM, "description": d} for n, d in TEAM_PERMISSIONS.items()]


def permissions_for_scope(scope: str) -> Dict[str, str]:
    return SITE_PERMISSIONS if scope == SCOPE_SITE else TEAM_PERMISSIONS


def validate_permissions(scope: str, permissions: Iterable[str]) -> List[str]:
    """Return the de-duplicated list, or raise ValueError naming the bad permission."""
    valid = permissions_for_scope(scope)
    out: List[str] = []
    for perm in permissions:
        if perm not in valid:
            other = SITE_PERMISSIONS if scope == SCOPE_TEAM else TEAM_PERMISSIONS
            if perm in other:
                raise ValueError(f"Permission '{perm}' is not a {scope} permission")
            raise ValueError(f"Unknown permission '{perm}'")
        if perm not in out:
            out.append(perm)
    return out


async def resolve_site_permissions(db: AsyncSession, user_id: str) -> Set[str]:
    """Effective site permissions: the union over the user's site roles.

    The built-in ``admin`` role always grants every site permission, whatever is stored.
    """
    from database.auth_models import Role, UserRole

    held = (
        (await db.execute(select(UserRole.role).where(UserRole.user_id == user_id)))
        .scalars()
        .all()
    )
    if ADMIN_ROLE in held:
        return set(ALL_SITE_PERMISSIONS)
    if not held:
        return set()
    rows = (
        await db.execute(
            select(Role.permissions).where(Role.scope == SCOPE_SITE, Role.name.in_(held))
        )
    ).scalars()
    granted: Set[str] = set()
    for perms in rows:
        granted.update(p for p in (perms or []) if p in SITE_PERMISSIONS)
    return granted


async def request_permissions(request, db: AsyncSession, user_id: str) -> Set[str]:
    """Resolve once per request; cached on ``request.state``."""
    cached = getattr(request.state, "site_permissions", None)
    if cached is None or getattr(request.state, "site_permissions_user", None) != user_id:
        cached = await resolve_site_permissions(db, user_id)
        request.state.site_permissions = cached
        request.state.site_permissions_user = user_id
    return cached


async def find_site_role(db: AsyncSession, name: str):
    """The site role called ``name`` (case-insensitive), or None."""
    from database.auth_models import Role

    return (
        await db.execute(
            select(Role).where(
                Role.scope == SCOPE_SITE, func.lower(Role.name) == (name or "").strip().lower()
            )
        )
    ).scalar_one_or_none()


# -- "you can't grant or touch what you don't have" ------------------------------------------
#
# Shared by the admin routes: an actor may only grant roles, write role permissions and manage
# users within their own reach. The built-in admin role is held, never delegated: only a holder
# can grant it or manage a holder. Team-scope roles are exempt for now: team permissions are not
# site permissions, and their checks come with teams.


def _forbidden(detail: str):
    from fastapi import HTTPException

    return HTTPException(status_code=403, detail=detail)


async def _held_roles(db: AsyncSession, user_id: str) -> Set[str]:
    from database.auth_models import UserRole

    rows = (await db.execute(select(UserRole.role).where(UserRole.user_id == user_id))).scalars()
    return set(rows)


async def ensure_can_grant(db: AsyncSession, actor_id: str, role_names: Iterable[str]) -> None:
    """403 unless the actor holds every permission the site roles grant (and the admin role,
    for the built-in admin role). Also used before removing a role from someone."""
    actor_perms = await resolve_site_permissions(db, actor_id)
    actor_is_admin = ADMIN_ROLE in await _held_roles(db, actor_id)
    for name in role_names:
        role = await find_site_role(db, name)
        if role is None:
            continue  # callers reject unknown roles themselves
        if role.builtin and role.name == ADMIN_ROLE:
            if not actor_is_admin:
                raise _forbidden("Only an admin can grant or remove the admin role")
            continue
        missing = sorted(p for p in (role.permissions or []) if p in SITE_PERMISSIONS and p not in actor_perms)
        if missing:
            raise _forbidden(
                f"You cannot grant or remove role '{role.name}': it includes permissions you do not have ({', '.join(missing)})"
            )


async def ensure_can_manage(db: AsyncSession, actor_id: str, target_id: str) -> None:
    """403 unless the actor holds every site permission the target holds; only an admin may
    manage an admin. Managing yourself passes (nothing is escalated)."""
    if actor_id == target_id:
        return
    actor_perms = await resolve_site_permissions(db, actor_id)
    target_perms = await resolve_site_permissions(db, target_id)
    target_admin = ADMIN_ROLE in await _held_roles(db, target_id)
    if target_admin and ADMIN_ROLE not in await _held_roles(db, actor_id):
        raise _forbidden("Only an admin can manage an admin")
    missing = sorted(target_perms - actor_perms)
    if missing:
        raise _forbidden(
            f"You cannot manage a user who has permissions you do not have ({', '.join(missing)})"
        )


async def ensure_can_set_permissions(
    db: AsyncSession, actor_id: str, scope: str, new: Iterable[str], existing: Iterable[str] = ()
) -> None:
    """403 when a site role would gain a permission the actor lacks (keeping existing ones is fine)."""
    if scope != SCOPE_SITE:
        return
    actor_perms = await resolve_site_permissions(db, actor_id)
    added = sorted(set(new) - set(existing) - actor_perms)
    if added:
        raise _forbidden(f"You cannot give a role permissions you do not have ({', '.join(added)})")
