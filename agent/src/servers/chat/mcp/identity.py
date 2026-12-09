"""Look up the live state of the user behind an MCP token (active flag, roles)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from sqlalchemy import select

from database.auth_models import User
from services.permissions import resolve_site_permissions
from services.user_management_service import UserManagementService

from . import store


@dataclass
class UserState:
    user_id: str
    username: str
    is_active: bool
    roles: List[str] = field(default_factory=list)
    permissions: List[str] = field(default_factory=list)


async def load_user_state(user_id: str) -> Optional[UserState]:
    """Current account state straight from the database (never cached)."""
    async with store.session() as s:
        user = (await s.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if user is None:
            return None
        roles = await UserManagementService(s).get_user_roles(user_id)
        return UserState(
            user_id=user.id,
            username=user.username,
            is_active=bool(user.is_active),
            roles=list(roles),
            permissions=sorted(await resolve_site_permissions(s, user_id)),
        )
