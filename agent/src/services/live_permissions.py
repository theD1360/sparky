"""Keep the chat server's cached roles and permissions fresh for open WebSocket sessions.

The connection manager records, per connected user, role names, effective site permissions
and team permissions at connect time (so routing a resource event needs no database query).
When a role definition, a user's roles or a team membership changes, call
:func:`refresh_cached_permissions` so open sessions do not keep stale permissions.
"""

from __future__ import annotations

import logging
from typing import Dict, Iterable, Optional, Set

from sqlalchemy import select

logger = logging.getLogger(__name__)


def _connection_manager():
    try:
        from servers.chat.chat_server import _connection_manager as cm

        return cm
    except Exception:
        return None


async def load_user_access(db, user_id: str):
    """``(roles, site_permissions, {team_id: team_permissions})`` for one user."""
    from database.auth_models import Role, TeamMember
    from services.permissions import TEAM_PERMISSIONS, resolve_site_permissions
    from services.user_management_service import UserManagementService

    roles = set(await UserManagementService(db).get_user_roles(user_id))
    site = await resolve_site_permissions(db, user_id)
    rows = (
        await db.execute(
            select(TeamMember.team_id, Role.permissions)
            .join(Role, Role.id == TeamMember.role_id)
            .where(TeamMember.user_id == user_id)
        )
    ).all()
    teams: Dict[str, Set[str]] = {
        tid: {p for p in (perms or []) if p in TEAM_PERMISSIONS} for tid, perms in rows
    }
    return roles, site, teams


async def refresh_cached_permissions(
    user_ids: Optional[Iterable[str]] = None, *, revoke: bool = False
) -> None:
    """Recompute the cached access of the given connected users (None: every connected user).

    ``revoke`` clears it (deleted or deactivated user). Never raises.
    """
    try:
        cm = _connection_manager()
        if cm is None:
            return
        connected = set(cm.active_connections.keys())
        targets = connected if user_ids is None else {u for u in user_ids if u in connected}
        if not targets:
            return
        if revoke:
            for uid in targets:
                cm.user_roles[uid] = set()
                cm.user_permissions[uid] = set()
                cm.user_team_permissions[uid] = {}
            return
        from database.database import get_database_manager

        db_manager = get_database_manager()
        if not db_manager.engine:
            await db_manager.connect()
        async with db_manager.get_session() as db:
            for uid in targets:
                try:
                    roles, site, teams = await load_user_access(db, uid)
                except Exception:
                    logger.warning("Could not refresh cached access of user %s", uid, exc_info=True)
                    continue
                if uid in cm.active_connections:
                    cm.user_roles[uid] = roles
                    cm.user_permissions[uid] = site
                    cm.user_team_permissions[uid] = teams
    except Exception:
        logger.warning("Could not refresh cached permissions", exc_info=True)
