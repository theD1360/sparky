"""Team membership and permission checks for routes and tools that are not under
``/api/teams/{team_id}`` (documents, skills, MCP servers shared with a team).

Always computed from the CURRENT database rows, never from a cache, so a removed member or a
changed role takes effect with the next request. Holders of the site permission
``teams.manage`` hold every team permission everywhere (see ``services.teams``).
"""

from __future__ import annotations

from typing import Optional, Set

from fastapi import HTTPException, status


async def _session():
    from database.database import get_database_manager

    manager = get_database_manager()
    if not manager.engine:
        await manager.connect()
    return manager.get_session()


async def team_permissions(user_id: str, team_id: str) -> Set[str]:
    from services.teams import resolve_team_permissions

    async with await _session() as db:
        return await resolve_team_permissions(db, user_id, team_id)


async def is_member(user_id: str, team_id: str) -> bool:
    from services.teams import get_membership

    async with await _session() as db:
        return await get_membership(db, team_id, user_id) is not None


async def has_team_permission(user_id: str, team_id: str, permission: str) -> bool:
    return permission in await team_permissions(user_id, team_id)


async def require_team_permission_for(
    user_id: str, team_id: str, permission: str, what: str = "do that"
) -> None:
    """403 unless the user holds ``permission`` in the team."""
    if not await has_team_permission(user_id, team_id, permission):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You need the team permission {permission} to {what}",
        )


async def team_name(team_id: str) -> Optional[str]:
    from sqlalchemy import select

    from database.auth_models import Team

    async with await _session() as db:
        return (await db.execute(select(Team.name).where(Team.id == team_id))).scalar_one_or_none()
