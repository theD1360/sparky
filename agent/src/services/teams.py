"""Teams: team permission resolution, escalation rules, invites and server settings.

Team permissions come from the member's team-scope role. A holder of the site permission
``teams.manage`` has every team permission on every team. The escalation rules mirror the site
ones in ``services.permissions``, scoped to one team:

* a team role can only be given by someone who holds every permission it grants in that team;
* a member can only be changed or removed by someone whose team permissions include theirs;
* only an owner (or a ``teams.manage`` holder) can give, change or remove the owner role;
* a team never loses its last owner (409), whether by removal, demotion or leaving.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Set

from fastapi import HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from services import permissions as perm
from services.permissions import (
    ALL_TEAM_PERMISSIONS,
    SCOPE_TEAM,
    TEAM_PERMISSIONS,
    resolve_site_permissions,
)

OWNER_ROLE = "owner"
DEFAULT_MEMBER_ROLE = "member"
INVITE_DEFAULT_DAYS = 7
INVITE_MAX_DAYS = 30
REGISTRATION_KEY = "registration_mode"
TEAM_CREATION_KEY = "team_creation"
REGISTRATION_MODES = ("open", "invite")
TEAM_CREATION_MODES = ("everyone", "admins")

LAST_OWNER_DETAIL = "A team needs at least one owner. Make another member an owner first."


def _err(code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


# -- server settings ---------------------------------------------------------------------------


async def get_setting(db: AsyncSession, key: str, default: Any = None) -> Any:
    import json

    row = (await db.execute(text("SELECT value FROM server_settings WHERE key = :k"), {"k": key})).first()
    if row is None or row[0] is None:
        return default
    value = row[0]
    if isinstance(value, (str, bytes)):
        try:
            return json.loads(value)
        except ValueError:
            return value  # the driver already decoded a JSON string
    return value


async def set_setting(
    db: AsyncSession, key: str, value: Any, updated_by: str = "", *, commit: bool = True
) -> None:
    import json

    await db.execute(
        text(
            "INSERT INTO server_settings (key, value, updated_by, updated_at) "
            "VALUES (:k, CAST(:v AS jsonb), :by, now()) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, "
            "updated_by = EXCLUDED.updated_by, updated_at = now()"
        ),
        {"k": key, "v": json.dumps(value), "by": updated_by},
    )
    if commit:
        await db.commit()


async def registration_mode(db: AsyncSession) -> str:
    value = await get_setting(db, REGISTRATION_KEY, "open")
    return value if value in REGISTRATION_MODES else "open"


async def team_creation_mode(db: AsyncSession) -> str:
    value = await get_setting(db, TEAM_CREATION_KEY, "everyone")
    return value if value in TEAM_CREATION_MODES else "everyone"


# -- roles and membership lookups --------------------------------------------------------------


async def get_team_role(db: AsyncSession, role_id: str):
    """The team-scope role with this id (400 when it does not exist or is a site role)."""
    from database.auth_models import Role

    role = (await db.execute(select(Role).where(Role.id == role_id))).scalar_one_or_none()
    if role is None or role.scope != SCOPE_TEAM:
        raise _err(status.HTTP_400_BAD_REQUEST, "Unknown team role")
    return role


async def find_team_role_named(db: AsyncSession, name: str):
    from database.auth_models import Role

    return (
        await db.execute(
            select(Role).where(Role.scope == SCOPE_TEAM, func.lower(Role.name) == name.lower())
        )
    ).scalar_one_or_none()


def role_permissions(role) -> Set[str]:
    if role is None:
        return set()
    return {p for p in (role.permissions or []) if p in TEAM_PERMISSIONS}


async def get_membership(db: AsyncSession, team_id: str, user_id: str):
    """``(TeamMember, Role)`` or None."""
    from database.auth_models import Role, TeamMember

    row = (
        await db.execute(
            select(TeamMember, Role)
            .join(Role, Role.id == TeamMember.role_id)
            .where(TeamMember.team_id == team_id, TeamMember.user_id == user_id)
        )
    ).first()
    return (row[0], row[1]) if row else None


async def resolve_team_permissions(db: AsyncSession, user_id: str, team_id: str) -> Set[str]:
    """Team permissions of ``user_id`` in ``team_id``: the member's role, or everything for a
    holder of the site permission ``teams.manage``."""
    if "teams.manage" in await resolve_site_permissions(db, user_id):
        return set(ALL_TEAM_PERMISSIONS)
    found = await get_membership(db, team_id, user_id)
    return role_permissions(found[1]) if found else set()


async def _is_owner_or_site_manager(db: AsyncSession, actor_id: str, team_id: str) -> bool:
    if "teams.manage" in await resolve_site_permissions(db, actor_id):
        return True
    found = await get_membership(db, team_id, actor_id)
    return bool(found and found[1].builtin and found[1].name == OWNER_ROLE)


def _is_owner_role(role) -> bool:
    return bool(role is not None and role.builtin and role.name == OWNER_ROLE)


async def ensure_can_give_team_role(db: AsyncSession, actor_id: str, team_id: str, role) -> None:
    """403 unless the actor holds every permission ``role`` grants in the team; only an owner
    (or a ``teams.manage`` holder) can give the owner role."""
    if _is_owner_role(role) and not await _is_owner_or_site_manager(db, actor_id, team_id):
        raise _err(status.HTTP_403_FORBIDDEN, "Only an owner can give or remove the owner role")
    actor = await resolve_team_permissions(db, actor_id, team_id)
    missing = sorted(role_permissions(role) - actor)
    if missing:
        raise _err(
            status.HTTP_403_FORBIDDEN,
            f"You cannot give role '{role.name}': it includes permissions you do not have "
            f"in this team ({', '.join(missing)})",
        )


async def ensure_can_manage_member(db: AsyncSession, actor_id: str, team_id: str, target_role) -> None:
    """403 unless the target member's team permissions are a subset of the actor's; only an
    owner (or ``teams.manage``) can change or remove an owner."""
    if _is_owner_role(target_role) and not await _is_owner_or_site_manager(db, actor_id, team_id):
        raise _err(status.HTTP_403_FORBIDDEN, "Only an owner can change or remove an owner")
    actor = await resolve_team_permissions(db, actor_id, team_id)
    missing = sorted(role_permissions(target_role) - actor)
    if missing:
        raise _err(
            status.HTTP_403_FORBIDDEN,
            "You cannot manage a member who has team permissions you do not have "
            f"({', '.join(missing)})",
        )


async def count_owners(db: AsyncSession, team_id: str) -> int:
    from database.auth_models import Role, TeamMember

    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(TeamMember)
                .join(Role, Role.id == TeamMember.role_id)
                .where(
                    TeamMember.team_id == team_id,
                    Role.builtin.is_(True),
                    Role.name == OWNER_ROLE,
                )
            )
        ).scalar_one()
    )


async def refuse_if_last_owner(db: AsyncSession, team_id: str, member_role) -> None:
    """409 when ``member_role`` is the owner role and the team has no other owner."""
    if _is_owner_role(member_role) and await count_owners(db, team_id) <= 1:
        raise _err(status.HTTP_409_CONFLICT, LAST_OWNER_DETAIL)


async def team_member_ids(db: AsyncSession, team_id: str, with_permission: Optional[str] = None) -> List[str]:
    from database.auth_models import Role, TeamMember

    rows = (
        await db.execute(
            select(TeamMember.user_id, Role.permissions)
            .join(Role, Role.id == TeamMember.role_id)
            .where(TeamMember.team_id == team_id)
        )
    ).all()
    return [
        uid for uid, perms in rows if with_permission is None or with_permission in (perms or [])
    ]


# -- teams -------------------------------------------------------------------------------------


def slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:40]
    return base or "team"


async def unique_slug(db: AsyncSession, name: str) -> str:
    from database.auth_models import Team

    base = slugify(name)
    slug = base
    while (await db.execute(select(Team.id).where(Team.slug == slug))).first() is not None:
        slug = f"{base}-{secrets.token_hex(2)}"
    return slug


# -- invites -----------------------------------------------------------------------------------


def hash_token(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def clamp_expiry_days(days: Optional[int]) -> int:
    if days is None:
        return INVITE_DEFAULT_DAYS
    if days < 1 or days > INVITE_MAX_DAYS:
        raise _err(status.HTTP_400_BAD_REQUEST, f"Expiry must be 1 to {INVITE_MAX_DAYS} days")
    return days


def invite_status(invite, now: Optional[datetime] = None) -> str:
    """``revoked`` | ``expired`` | ``used_up`` | ``active``."""
    now = now or datetime.utcnow()
    if invite.revoked_at is not None:
        return "revoked"
    if invite.expires_at <= now:
        return "expired"
    if invite.max_uses is not None and invite.uses >= invite.max_uses:
        return "used_up"
    return "active"


async def find_invite(db: AsyncSession, token: str, *, lock: bool = False):
    from database.auth_models import Invite

    stmt = select(Invite).where(Invite.token_hash == hash_token(token))
    if lock:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


_STATUS_DETAIL = {
    "revoked": "This invitation was revoked",
    "expired": "This invitation has expired",
    "used_up": "This invitation has already been used the maximum number of times",
}


async def claim_invite(db: AsyncSession, token: str):
    """Atomically consume one use of a valid invite and commit. Returns the invite.

    The row is locked (``SELECT ... FOR UPDATE``) so concurrent claims serialise and
    ``max_uses`` can never be exceeded. 404 for an unknown token, 400 for a dead one.
    """
    invite = await find_invite(db, token, lock=True)
    if invite is None:
        raise _err(status.HTTP_404_NOT_FOUND, "Invitation not found")
    state = invite_status(invite)
    if state != "active":
        await db.rollback()
        raise _err(status.HTTP_400_BAD_REQUEST, _STATUS_DETAIL[state])
    invite.uses = (invite.uses or 0) + 1
    await db.commit()
    return invite


async def release_invite_use(db: AsyncSession, invite_id: str) -> None:
    """Give back a use claimed for a registration that then failed."""
    await db.rollback()
    await db.execute(
        text("UPDATE invites SET uses = GREATEST(uses - 1, 0) WHERE id = :i"), {"i": invite_id}
    )
    await db.commit()


async def add_member(
    db: AsyncSession, team_id: str, user_id: str, role_id: str, audit: Optional[List[Dict[str, Any]]] = None
) -> bool:
    """Add the user to the team; False (nothing changed) when already a member. ``audit`` events
    (``record_audit`` keyword dicts) are committed with the membership."""
    from database.auth_models import TeamMember

    if await get_membership(db, team_id, user_id):
        return False
    db.add(TeamMember(team_id=team_id, user_id=user_id, role_id=role_id))
    if audit:
        from services.audit import record_all

        await record_all(db, audit)
    await db.commit()
    return True


async def invite_member_role_id(db: AsyncSession, invite) -> Optional[str]:
    """The team role an invite grants: its role, or ``member`` when it has none any more."""
    if invite.team_role_id:
        from database.auth_models import Role

        role = (await db.execute(select(Role).where(Role.id == invite.team_role_id))).scalar_one_or_none()
        if role is not None and role.scope == SCOPE_TEAM:
            return role.id
    role = await find_team_role_named(db, DEFAULT_MEMBER_ROLE)
    return role.id if role else None


async def teams_left_ownerless(db: AsyncSession, user_id: str) -> List[str]:
    """Names of teams where ``user_id`` is the only owner and other members remain."""
    from database.auth_models import Team, TeamMember

    out = []
    rows = (
        await db.execute(
            select(Team).join(TeamMember, TeamMember.team_id == Team.id).where(TeamMember.user_id == user_id)
        )
    ).scalars().all()
    for team in rows:
        found = await get_membership(db, team.id, user_id)
        if found and _is_owner_role(found[1]) and await count_owners(db, team.id) <= 1:
            if await _member_total(db, team.id) > 1:
                out.append(team.name)
    return sorted(out)


async def _member_total(db: AsyncSession, team_id: str) -> int:
    from database.auth_models import TeamMember

    return int(
        (await db.execute(select(func.count()).select_from(TeamMember).where(TeamMember.team_id == team_id))).scalar_one()
    )


async def refuse_if_last_team_owner(db: AsyncSession, user_id: str) -> None:
    """409 naming the teams the user solely owns that have other members."""
    names = await teams_left_ownerless(db, user_id)
    if names:
        raise _err(
            status.HTTP_409_CONFLICT,
            f"This user is the last owner of {', '.join(names)}. Transfer ownership first.",
        )


async def delete_solo_teams(db: AsyncSession, user_id: str) -> None:
    """Delete the teams whose only member is ``user_id`` (they would be left empty)."""
    from sqlalchemy import delete

    from database.auth_models import Team, TeamMember

    ids = (
        await db.execute(select(TeamMember.team_id).where(TeamMember.user_id == user_id))
    ).scalars().all()
    solo = [t for t in ids if await _member_total(db, t) == 1]
    if solo:
        from services import team_sync

        for team_id in solo:  # their collections, documents and originals go with them
            await team_sync.delete_team_content(team_id)
        await db.execute(delete(Team).where(Team.id.in_(solo)))
        await db.commit()
