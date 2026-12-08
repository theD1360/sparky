"""Resource events for team-shared content (collections, skills, MCP servers).

Follows the scoping of the team events in ``servers.chat.routes.teams``: one user-scoped event
per current member (so each member's open tabs refetch) and one admin-scoped event. Events carry
no content, only what changed. Never raises.
"""

from __future__ import annotations

import logging
from typing import Iterable, Optional

from events.resource_events import emit_resource_event

logger = logging.getLogger(__name__)

TEAM_COLLECTION = "team_collection"
TEAM_SKILL = "team_skill"
TEAM_MCP_SERVER = "team_mcp_server"
TEAM_KNOWLEDGE = "team_knowledge"


async def member_ids(team_id: str) -> list:
    from services import team_access
    from services.teams import team_member_ids

    async with await team_access._session() as db:
        return list(await team_member_ids(db, team_id))


async def announce_team_resource(
    resource: str,
    action: str,
    team_id: str,
    *,
    id: Optional[str] = None,
    extra_users: Iterable[str] = (),
) -> None:
    """Tell every member of ``team_id`` (plus ``extra_users``, e.g. someone just removed) and
    the admins that a team resource changed."""
    try:
        users = {u for u in [*await member_ids(team_id), *extra_users] if u}
        for uid in users:
            await emit_resource_event(resource, action, id=id or team_id, user_id=uid)
        await emit_resource_event(resource, action, id=id or team_id, scope="admin")
    except Exception:
        logger.warning("Could not announce %s/%s for team %s", resource, action, team_id, exc_info=True)
