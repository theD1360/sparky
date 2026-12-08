"""Teams, members, invites and sign-up settings.

* ``/api/teams``: my teams, create, rename, delete, members, team invites, team roles
* ``/api/admin/teams``, ``/api/admin/invites``, ``/api/admin/settings``: server-wide management
* ``/api/invites/{token}``: public preview and (logged in) accept
"""

import logging
from datetime import datetime, timedelta
from typing import Iterable, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.auth_models import Invite, Role, Team, TeamMember, User
from events.resource_events import emit_resource_event
from middleware.auth_middleware import (
    get_current_active_user,
    get_db,
    require_permission,
    require_team_permission,
)
from services import permissions as perm
from services import team_mcp, team_sync
from services import teams as ts
from services import audit
from services.audit import record_audit
from services.live_permissions import refresh_cached_permissions
from services.permissions import SCOPE_TEAM

logger = logging.getLogger(__name__)

teams_router = APIRouter(prefix="/api/teams", tags=["teams"])
admin_teams_router = APIRouter(prefix="/api/admin", tags=["teams"])
invites_router = APIRouter(prefix="/api/invites", tags=["invites"])

MAX_NAME = 80
MAX_DESCRIPTION = 500
MAX_NOTE = 200
MAX_USES_LIMIT = 10000


def _bad(detail: str, code: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


# -- events and live permissions --------------------------------------------------------------


async def _announce(
    resource: str,
    action: str,
    team_id: Optional[str],
    users: Iterable[str],
    *,
    id: Optional[str] = None,
    admin: bool = True,
) -> None:
    """Tell the affected users (and admins) a team resource changed, and refresh the chat
    server's cached permissions of those users."""
    ids = {u for u in users if u}
    for uid in ids:
        await emit_resource_event(resource, action, id=id or team_id, user_id=uid)
    if admin:
        await emit_resource_event(resource, action, id=id or team_id, scope="admin")
    if resource != "invite":
        await refresh_cached_permissions(ids)


# -- views -------------------------------------------------------------------------------------


async def _member_count(db: AsyncSession, team_id: str) -> int:
    return int(
        (await db.execute(select(func.count()).select_from(TeamMember).where(TeamMember.team_id == team_id))).scalar_one()
    )


async def _team_view(db: AsyncSession, team: Team, user_id: Optional[str] = None) -> dict:
    view = {
        "id": team.id,
        "name": team.name,
        "slug": team.slug,
        "description": team.description or "",
        "created_by": team.created_by,
        "created_at": _iso(team.created_at),
        "updated_at": _iso(team.updated_at),
        "member_count": await _member_count(db, team.id),
    }
    if user_id:
        found = await ts.get_membership(db, team.id, user_id)
        view["my_role"] = {"id": found[1].id, "name": found[1].name} if found else None
        view["my_permissions"] = sorted(await ts.resolve_team_permissions(db, user_id, team.id))
    return view


async def _get_team(db: AsyncSession, team_id: str, *, lock: bool = False) -> Team:
    stmt = select(Team).where(Team.id == team_id)
    if lock:
        stmt = stmt.with_for_update()
    team = (await db.execute(stmt)).scalar_one_or_none()
    if team is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team not found")
    return team


async def _member_views(db: AsyncSession, team_id: str, include_email: bool) -> List[dict]:
    rows = (
        await db.execute(
            select(TeamMember, User, Role)
            .join(User, User.id == TeamMember.user_id)
            .join(Role, Role.id == TeamMember.role_id)
            .where(TeamMember.team_id == team_id)
            .order_by(TeamMember.joined_at, User.username)
        )
    ).all()
    out = []
    for member, user, role in rows:
        item = {
            "user_id": user.id,
            "username": user.username,
            "role_id": role.id,
            "role_name": role.name,
            "joined_at": _iso(member.joined_at),
        }
        if include_email:
            item["email"] = user.email
        out.append(item)
    return out


async def _invite_view(db: AsyncSession, invite: Invite) -> dict:
    team_name = None
    if invite.team_id:
        team_name = (await db.execute(select(Team.name).where(Team.id == invite.team_id))).scalar_one_or_none()
    role_name = None
    if invite.team_role_id:
        role_name = (await db.execute(select(Role.name).where(Role.id == invite.team_role_id))).scalar_one_or_none()
    creator = None
    if invite.created_by:
        creator = (await db.execute(select(User.username).where(User.id == invite.created_by))).scalar_one_or_none()
    return {
        "id": invite.id,
        "team_id": invite.team_id,
        "team_name": team_name,
        "team_role_id": invite.team_role_id,
        "team_role_name": role_name,
        "site_role": invite.site_role,
        "created_by": invite.created_by,
        "created_by_username": creator,
        "created_at": _iso(invite.created_at),
        "expires_at": _iso(invite.expires_at),
        "max_uses": invite.max_uses,
        "uses": invite.uses or 0,
        "revoked_at": _iso(invite.revoked_at),
        "note": invite.note,
        "status": ts.invite_status(invite),
    }


# -- requests ----------------------------------------------------------------------------------


class TeamCreate(BaseModel):
    name: str
    description: str = ""


class TeamUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None


class MemberAdd(BaseModel):
    user: str  # username or email of an existing user
    role_id: Optional[str] = None


class MemberUpdate(BaseModel):
    role_id: str


class InviteCreate(BaseModel):
    team_id: Optional[str] = None  # site invites only
    team_role_id: Optional[str] = None
    site_role: str = "user"  # site invites only; team invites always give 'user'
    expires_in_days: Optional[int] = None
    max_uses: Optional[int] = None
    note: Optional[str] = None


class SettingsUpdate(BaseModel):
    registration_mode: Optional[str] = None
    team_creation: Optional[str] = None
    audit_retention_days: Optional[int] = None


def _clean_name(name: str) -> str:
    name = (name or "").strip()
    if not name or len(name) > MAX_NAME:
        raise _bad(f"Team name must be 1 to {MAX_NAME} characters")
    return name


def _clean_description(text: Optional[str]) -> str:
    text = (text or "").strip()
    if len(text) > MAX_DESCRIPTION:
        raise _bad(f"Description can be at most {MAX_DESCRIPTION} characters")
    return text


# -- my teams ----------------------------------------------------------------------------------


@teams_router.get("/roles")
async def list_team_roles(
    _: User = Depends(get_current_active_user), db: AsyncSession = Depends(get_db)
):
    """Team-scope roles (any logged-in user), for pickers."""
    roles = (
        await db.execute(
            select(Role).where(Role.scope == SCOPE_TEAM).order_by(Role.builtin.desc(), Role.name)
        )
    ).scalars().all()
    return {
        "roles": [
            {
                "id": r.id,
                "name": r.name,
                "description": r.description or "",
                "builtin": bool(r.builtin),
                "permissions": list(r.permissions or []),
            }
            for r in roles
        ]
    }


@teams_router.get("")
async def my_teams(user: User = Depends(get_current_active_user), db: AsyncSession = Depends(get_db)):
    teams = (
        await db.execute(
            select(Team)
            .join(TeamMember, TeamMember.team_id == Team.id)
            .where(TeamMember.user_id == user.id)
            .order_by(Team.name)
        )
    ).scalars().all()
    return {"teams": [await _team_view(db, t, user.id) for t in teams]}


@teams_router.post("", status_code=status.HTTP_201_CREATED)
async def create_team(
    request: TeamCreate,
    http: Request,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    site = await perm.resolve_site_permissions(db, user.id)
    if await ts.team_creation_mode(db) == "admins" and "teams.manage" not in site:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only admins can create teams on this server")
    name = _clean_name(request.name)
    owner = await ts.find_team_role_named(db, ts.OWNER_ROLE)
    if owner is None:
        raise _bad("The owner role is missing", status.HTTP_500_INTERNAL_SERVER_ERROR)
    team = Team(
        name=name,
        slug=await ts.unique_slug(db, name),
        description=_clean_description(request.description),
        created_by=user.id,
    )
    db.add(team)
    await db.flush()
    db.add(TeamMember(team_id=team.id, user_id=user.id, role_id=owner.id))
    await record_audit(
        db, user, "team.create", target_type="team", target_id=team.id, target_name=team.name,
        team_id=team.id, request=http,
    )
    await db.commit()
    await db.refresh(team)
    await _announce("team", "created", team.id, [user.id])
    return await _team_view(db, team, user.id)


@teams_router.get("/{team_id}")
async def get_team(
    team_id: str,
    user: User = Depends(require_team_permission()),
    db: AsyncSession = Depends(get_db),
):
    team = await _get_team(db, team_id)
    return await _team_view(db, team, user.id)


@teams_router.patch("/{team_id}")
async def update_team(
    team_id: str,
    request: TeamUpdate,
    http: Request,
    user: User = Depends(require_team_permission("team.settings.manage")),
    db: AsyncSession = Depends(get_db),
):
    team = await _get_team(db, team_id)
    old_name = team.name
    fields = []
    if request.name is not None:
        team.name = _clean_name(request.name)
        if team.name != old_name:
            fields.append("name")
    if request.description is not None:
        team.description = _clean_description(request.description)
        fields.append("description")
    team.updated_at = datetime.utcnow()
    details = {"fields": fields}
    if "name" in fields:
        details["renamed_from"] = old_name
    await record_audit(
        db, user, "team.rename" if fields == ["name"] else "team.update", target_type="team",
        target_id=team.id, target_name=team.name, team_id=team.id, request=http, details=details,
    )
    await db.commit()
    await db.refresh(team)
    if request.name is not None:  # cached Brain maps show the team name on its notes
        try:
            import asyncio

            from knowledge_graph.brain import invalidate_brain_cache

            await asyncio.to_thread(invalidate_brain_cache)
        except Exception:
            logger.debug("brain cache not invalidated", exc_info=True)
    await _announce("team", "updated", team.id, await ts.team_member_ids(db, team.id))
    return await _team_view(db, team, user.id)


@teams_router.delete("/{team_id}")
async def delete_team(
    team_id: str,
    http: Request,
    actor: User = Depends(require_team_permission("team.delete")),
    db: AsyncSession = Depends(get_db),
):
    team = await _get_team(db, team_id)
    members = await ts.team_member_ids(db, team_id)
    had_servers = await team_mcp.count(team_id) > 0
    # its collections, their documents and originals go with it (the skills and MCP servers are
    # removed by the foreign key cascade)
    removed = await team_sync.delete_team_content(team_id)
    # no team_id: the team is gone, so the event is found in the admin log by its target
    await record_audit(
        db, actor, "team.delete", target_type="team", target_id=team_id, target_name=team.name,
        request=http, details={"members": len(members)},
    )
    await db.delete(team)
    await db.commit()
    await team_sync.membership_changed(team_id, members, reload=had_servers)
    await _announce("team", "deleted", team_id, members)
    logger.info("Team %s deleted with %s", team_id, removed)
    return {"message": "Team deleted successfully", "team_id": team_id}


# -- members -----------------------------------------------------------------------------------


@teams_router.get("/{team_id}/members")
async def list_members(
    team_id: str,
    user: User = Depends(require_team_permission()),
    db: AsyncSession = Depends(get_db),
):
    mine = await ts.resolve_team_permissions(db, user.id, team_id)
    return {"members": await _member_views(db, team_id, include_email="team.members.manage" in mine)}


@teams_router.post("/{team_id}/members", status_code=status.HTTP_201_CREATED)
async def add_member(
    team_id: str,
    request: MemberAdd,
    http: Request,
    actor: User = Depends(require_team_permission("team.members.manage")),
    db: AsyncSession = Depends(get_db),
):
    await _get_team(db, team_id, lock=True)
    needle = (request.user or "").strip().lower()
    target = None
    if needle:
        target = (
            await db.execute(
                select(User).where(or_(func.lower(User.username) == needle, func.lower(User.email) == needle))
            )
        ).scalars().first()
    if target is None or not target.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No user with that username or email")
    if request.role_id:
        role = await ts.get_team_role(db, request.role_id)
    else:
        role = await ts.find_team_role_named(db, ts.DEFAULT_MEMBER_ROLE)
        if role is None:
            raise _bad("Choose a role")
    await ts.ensure_can_give_team_role(db, actor.id, team_id, role)
    added = await ts.add_member(
        db, team_id, target.id, role.id,
        audit=[
            dict(
                actor=actor, action="team.member.add", target_type="user", target_id=target.id,
                target_name=target.username, team_id=team_id, request=http, details={"role": role.name},
            )
        ],
    )
    if not added:
        raise _bad(f"{target.username} is already in this team", status.HTTP_409_CONFLICT)
    await team_sync.membership_changed(team_id, [target.id])
    await _announce("team_member", "created", team_id, await ts.team_member_ids(db, team_id), id=target.id)
    await _announce("team", "updated", team_id, [target.id], admin=False)
    return {"user_id": target.id, "username": target.username, "role_id": role.id, "role_name": role.name}


@teams_router.patch("/{team_id}/members/{user_id}")
async def change_member_role(
    team_id: str,
    user_id: str,
    request: MemberUpdate,
    http: Request,
    actor: User = Depends(require_team_permission("team.members.manage")),
    db: AsyncSession = Depends(get_db),
):
    await _get_team(db, team_id, lock=True)
    found = await ts.get_membership(db, team_id, user_id)
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    member, current = found
    new_role = await ts.get_team_role(db, request.role_id)
    if new_role.id != current.id:
        await ts.ensure_can_manage_member(db, actor.id, team_id, current)
        await ts.ensure_can_give_team_role(db, actor.id, team_id, new_role)
        if current.name == ts.OWNER_ROLE and current.builtin and not (new_role.builtin and new_role.name == ts.OWNER_ROLE):
            await ts.refuse_if_last_owner(db, team_id, current)
        member.role_id = new_role.id
        who = (await db.execute(select(User.username).where(User.id == user_id))).scalar_one_or_none()
        await record_audit(
            db, actor, "team.member.role", target_type="user", target_id=user_id, target_name=who,
            team_id=team_id, request=http, details={"from": current.name, "to": new_role.name},
        )
        await db.commit()
        await _announce("team_member", "updated", team_id, await ts.team_member_ids(db, team_id), id=user_id)
    return {"user_id": user_id, "role_id": new_role.id, "role_name": new_role.name}


@teams_router.delete("/{team_id}/members/{user_id}")
async def remove_member(
    team_id: str,
    user_id: str,
    http: Request,
    actor: User = Depends(require_team_permission()),
    db: AsyncSession = Depends(get_db),
):
    """Remove a member, or leave the team (``user_id`` is yourself)."""
    await _get_team(db, team_id, lock=True)
    found = await ts.get_membership(db, team_id, user_id)
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    member, role = found
    if user_id != actor.id:
        mine = await ts.resolve_team_permissions(db, actor.id, team_id)
        if "team.members.manage" not in mine:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient team permissions. Required: team.members.manage",
            )
        await ts.ensure_can_manage_member(db, actor.id, team_id, role)
    await ts.refuse_if_last_owner(db, team_id, role)
    remaining = [u for u in await ts.team_member_ids(db, team_id)]
    who = (await db.execute(select(User.username).where(User.id == user_id))).scalar_one_or_none()
    await record_audit(
        db, actor, "team.member.leave" if user_id == actor.id else "team.member.remove",
        target_type="user", target_id=user_id, target_name=who, team_id=team_id, request=http,
        details={"role": role.name},
    )
    await db.delete(member)
    await db.commit()
    await team_sync.membership_changed(team_id, [user_id])
    await _announce("team_member", "deleted", team_id, remaining + [user_id], id=user_id)
    await _announce("team", "updated", team_id, [user_id], admin=False)
    return {"message": "Member removed", "team_id": team_id, "user_id": user_id}


# -- team invites ------------------------------------------------------------------------------


@teams_router.get("/{team_id}/invites")
async def list_team_invites(
    team_id: str,
    _: User = Depends(require_team_permission("team.invites.manage")),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(select(Invite).where(Invite.team_id == team_id).order_by(Invite.created_at.desc()))
    ).scalars().all()
    return {"invites": [await _invite_view(db, i) for i in rows]}


async def _create_invite(
    db: AsyncSession,
    actor: User,
    request: InviteCreate,
    team_id: Optional[str],
    site_role: str,
    http: Request,
) -> dict:
    days = ts.clamp_expiry_days(request.expires_in_days)
    if request.max_uses is not None and not 1 <= request.max_uses <= MAX_USES_LIMIT:
        raise _bad(f"Max uses must be 1 to {MAX_USES_LIMIT}")
    note = (request.note or "").strip() or None
    if note and len(note) > MAX_NOTE:
        raise _bad(f"Note can be at most {MAX_NOTE} characters")
    team_role_id = None
    if team_id:
        await _get_team(db, team_id)
        role = (
            await ts.get_team_role(db, request.team_role_id)
            if request.team_role_id
            else await ts.find_team_role_named(db, ts.DEFAULT_MEMBER_ROLE)
        )
        if role is None:
            raise _bad("Choose a team role")
        await ts.ensure_can_give_team_role(db, actor.id, team_id, role)
        team_role_id = role.id
    elif request.team_role_id:
        raise _bad("A team role needs a team")
    token = ts.new_token()
    invite = Invite(
        token_hash=ts.hash_token(token),
        team_id=team_id,
        team_role_id=team_role_id,
        site_role=site_role,
        created_by=actor.id,
        expires_at=datetime.utcnow() + timedelta(days=days),
        max_uses=request.max_uses,
        note=note,
    )
    db.add(invite)
    await db.flush()
    await record_audit(
        db, actor, "invite.create", target_type="invite", target_id=invite.id, target_name=note,
        team_id=team_id, request=http,
        details={"site_role": site_role, "team_role": role.name if team_id else None,
                 "expires_in_days": days, "max_uses": request.max_uses},
    )
    await db.commit()
    await db.refresh(invite)
    view = await _invite_view(db, invite)
    view["token"] = token  # shown once; only its hash is stored
    view["link"] = f"/invite/{token}"
    return view


@teams_router.post("/{team_id}/invites", status_code=status.HTTP_201_CREATED)
async def create_team_invite(
    team_id: str,
    request: InviteCreate,
    http: Request,
    actor: User = Depends(require_team_permission("team.invites.manage")),
    db: AsyncSession = Depends(get_db),
):
    view = await _create_invite(db, actor, request, team_id, "user", http)
    await _announce("invite", "created", team_id, await ts.team_member_ids(db, team_id, "team.invites.manage"), id=view["id"])
    return view


@teams_router.delete("/{team_id}/invites/{invite_id}")
async def revoke_team_invite(
    team_id: str,
    invite_id: str,
    http: Request,
    actor: User = Depends(require_team_permission("team.invites.manage")),
    db: AsyncSession = Depends(get_db),
):
    invite = (
        await db.execute(select(Invite).where(Invite.id == invite_id, Invite.team_id == team_id))
    ).scalar_one_or_none()
    if invite is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    await _revoke(db, invite, actor, http)
    await _announce("invite", "updated", team_id, await ts.team_member_ids(db, team_id, "team.invites.manage"), id=invite_id)
    return {"message": "Invitation revoked", "invite_id": invite_id}


async def _revoke(db: AsyncSession, invite: Invite, actor: User, http: Request) -> None:
    if invite.revoked_at is None:
        invite.revoked_at = datetime.utcnow()
        await record_audit(
            db, actor, "invite.revoke", target_type="invite", target_id=invite.id,
            target_name=invite.note, team_id=invite.team_id, request=http,
        )
        await db.commit()


# -- admin: teams, invites, settings -----------------------------------------------------------


@admin_teams_router.get("/teams")
async def admin_list_teams(
    _: User = Depends(require_permission("teams.manage")), db: AsyncSession = Depends(get_db)
):
    teams = (await db.execute(select(Team).order_by(Team.name))).scalars().all()
    return {"teams": [await _team_view(db, t) for t in teams]}


@admin_teams_router.get("/invites")
async def admin_list_invites(
    _: User = Depends(require_permission("invites.manage")), db: AsyncSession = Depends(get_db)
):
    rows = (await db.execute(select(Invite).order_by(Invite.created_at.desc()))).scalars().all()
    return {"invites": [await _invite_view(db, i) for i in rows]}


@admin_teams_router.post("/invites", status_code=status.HTTP_201_CREATED)
async def admin_create_invite(
    request: InviteCreate,
    http: Request,
    actor: User = Depends(require_permission("invites.manage")),
    db: AsyncSession = Depends(get_db),
):
    role = await perm.find_site_role(db, request.site_role or "user")
    if role is None:
        raise _bad(f"Role '{request.site_role}' does not exist")
    await perm.ensure_can_grant(db, actor.id, [role.name])
    view = await _create_invite(db, actor, request, request.team_id, role.name, http)
    await emit_resource_event("invite", "created", id=view["id"], scope="admin")
    if request.team_id:
        await _announce("invite", "created", request.team_id, await ts.team_member_ids(db, request.team_id, "team.invites.manage"), id=view["id"], admin=False)
    return view


@admin_teams_router.delete("/invites/{invite_id}")
async def admin_revoke_invite(
    invite_id: str,
    http: Request,
    actor: User = Depends(require_permission("invites.manage")),
    db: AsyncSession = Depends(get_db),
):
    invite = (await db.execute(select(Invite).where(Invite.id == invite_id))).scalar_one_or_none()
    if invite is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    await _revoke(db, invite, actor, http)
    await emit_resource_event("invite", "updated", id=invite_id, scope="admin")
    if invite.team_id:
        await _announce("invite", "updated", invite.team_id, await ts.team_member_ids(db, invite.team_id, "team.invites.manage"), id=invite_id, admin=False)
    return {"message": "Invitation revoked", "invite_id": invite_id}


async def _settings_view(db: AsyncSession) -> dict:
    return {
        "registration_mode": await ts.registration_mode(db),
        "team_creation": await ts.team_creation_mode(db),
        "audit_retention_days": await audit.retention_days(db),
    }


@admin_teams_router.get("/settings")
async def get_server_settings(
    _: User = Depends(require_permission("settings.manage")), db: AsyncSession = Depends(get_db)
):
    return await _settings_view(db)


@admin_teams_router.put("/settings")
async def put_server_settings(
    request: SettingsUpdate,
    http: Request,
    actor: User = Depends(require_permission("settings.manage")),
    db: AsyncSession = Depends(get_db),
):
    if request.registration_mode is not None:
        if request.registration_mode not in ts.REGISTRATION_MODES:
            raise _bad("registration_mode must be 'open' or 'invite'")
    if request.team_creation is not None:
        if request.team_creation not in ts.TEAM_CREATION_MODES:
            raise _bad("team_creation must be 'everyone' or 'admins'")
    if request.audit_retention_days is not None and not (
        audit.MIN_RETENTION_DAYS <= request.audit_retention_days <= audit.MAX_RETENTION_DAYS
    ):
        raise _bad(
            f"audit_retention_days must be {audit.MIN_RETENTION_DAYS} to {audit.MAX_RETENTION_DAYS}"
        )
    changed = []
    if request.registration_mode is not None:
        await ts.set_setting(db, ts.REGISTRATION_KEY, request.registration_mode, actor.id, commit=False)
        changed.append(ts.REGISTRATION_KEY)
    if request.team_creation is not None:
        await ts.set_setting(db, ts.TEAM_CREATION_KEY, request.team_creation, actor.id, commit=False)
        changed.append(ts.TEAM_CREATION_KEY)
    if request.audit_retention_days is not None:
        await ts.set_setting(db, audit.RETENTION_KEY, request.audit_retention_days, actor.id, commit=False)
        changed.append(audit.RETENTION_KEY)
    if changed:
        await record_audit(
            db, actor, "settings.update", target_type="settings", request=http,
            details={"keys": changed},
        )
    await db.commit()
    await emit_resource_event("env", "updated", scope="admin")
    return await _settings_view(db)


# -- public invite preview and accept ----------------------------------------------------------


@invites_router.get("/{token}")
async def preview_invite(token: str, db: AsyncSession = Depends(get_db)):
    """Public: whether an invitation is usable, the team it joins and who sent it. Nothing else."""
    invite = await ts.find_invite(db, token)
    if invite is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    team_name = None
    if invite.team_id:
        team_name = (await db.execute(select(Team.name).where(Team.id == invite.team_id))).scalar_one_or_none()
    inviter = None
    if invite.created_by:
        inviter = (await db.execute(select(User.username).where(User.id == invite.created_by))).scalar_one_or_none()
    return {"status": ts.invite_status(invite), "team_name": team_name, "invited_by": inviter}


@invites_router.post("/{token}/accept")
async def accept_invite(
    token: str,
    http: Request,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Join the invite's team with its role. Already a member, or a site-only invite (which is
    for new accounts): nothing changes and no use is consumed."""
    invite = await ts.find_invite(db, token)
    if invite is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found")
    state = ts.invite_status(invite)
    if state != "active":
        raise _bad(ts._STATUS_DETAIL[state])
    if not invite.team_id:
        return {"joined": False, "already_member": False, "team_id": None, "team_name": None}
    team = await _get_team(db, invite.team_id)
    if await ts.get_membership(db, team.id, user.id):
        return {"joined": False, "already_member": True, "team_id": team.id, "team_name": team.name}
    invite = await ts.claim_invite(db, token)
    role_id = await ts.invite_member_role_id(db, invite)
    redeemed = await ts.add_member(
        db, team.id, user.id, role_id,
        audit=[
            dict(
                actor=user, action="invite.redeem", target_type="invite", target_id=invite.id,
                target_name=invite.note, team_id=team.id, request=http,
            ),
            dict(
                actor=user, action="team.member.add", target_type="user", target_id=user.id,
                target_name=user.username, team_id=team.id, request=http, details={"via": "invite"},
            ),
        ],
    ) if role_id is not None else False
    if not redeemed:
        await ts.release_invite_use(db, invite.id)
        return {"joined": False, "already_member": True, "team_id": team.id, "team_name": team.name}
    await team_sync.membership_changed(team.id, [user.id])
    await _announce("team_member", "created", team.id, await ts.team_member_ids(db, team.id), id=user.id)
    await _announce("team", "created", team.id, [user.id], admin=False)
    await _announce("invite", "updated", team.id, await ts.team_member_ids(db, team.id, "team.invites.manage"), id=invite.id)
    return {"joined": True, "already_member": False, "team_id": team.id, "team_name": team.name}
