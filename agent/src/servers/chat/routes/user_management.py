"""User management API endpoints for admin panel."""

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr

from database.auth_models import User
from events.resource_events import emit_resource_event
from middleware.auth_middleware import get_current_active_user, get_db, require_permission
from services.permissions import ensure_can_grant, ensure_can_manage
from services.user_management_service import UserManagementService
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/users", tags=["user-management"])


class CreateUserRequest(BaseModel):
    """Create user request model."""

    username: str
    email: EmailStr
    password: str
    is_active: bool = True
    is_verified: bool = False
    roles: List[str] = ["user"]


class UpdateUserRequest(BaseModel):
    """Update user request model."""

    username: Optional[str] = None
    email: Optional[EmailStr] = None
    password: Optional[str] = None
    is_active: Optional[bool] = None
    is_verified: Optional[bool] = None


class UserResponse(BaseModel):
    """User response model."""

    id: str
    username: str
    email: str
    is_active: bool
    is_verified: bool
    roles: List[str]
    created_at: str
    updated_at: str
    last_login: Optional[str] = None

    @classmethod
    async def from_user(cls, user: User, user_service: UserManagementService) -> "UserResponse":
        """Create UserResponse from User model."""
        roles = await user_service.get_user_roles(user.id)
        return cls(
            id=user.id,
            username=user.username,
            email=user.email,
            is_active=user.is_active,
            is_verified=user.is_verified,
            roles=roles,
            created_at=user.created_at.isoformat() if user.created_at else "",
            updated_at=user.updated_at.isoformat() if user.updated_at else "",
            last_login=user.last_login.isoformat() if user.last_login else None,
        )


LAST_ADMIN_DETAIL = (
    "This would leave the server without an active admin. "
    "Make another user an admin first."
)


async def _refuse_if_last_admin(user_service: UserManagementService, user_id: str) -> None:
    """409 when ``user_id`` is the only active holder of the built-in admin role."""
    if await user_service.is_active_admin(user_id) and not await (
        user_service.count_other_active_admins(user_id)
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=LAST_ADMIN_DETAIL)


async def _canonical_site_roles(db: AsyncSession, names: List[str]) -> List[str]:
    """Existing site role names for ``names`` (400 for one that does not exist)."""
    from services.permissions import find_site_role

    out: List[str] = []
    for name in names:
        role = await find_site_role(db, name)
        if role is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Role '{name}' does not exist",
            )
        if role.name not in out:
            out.append(role.name)
    return out


class AssignRoleRequest(BaseModel):
    """Assign role request model."""

    role: str


@router.get("", response_model=List[UserResponse])
async def list_users(
    limit: int = 100,
    offset: int = 0,
    is_active: Optional[bool] = None,
    current_user: User = Depends(require_permission("users.view")),
    db: AsyncSession = Depends(get_db),
):
    """List all users (admin only).

    Args:
        limit: Maximum number of users to return
        offset: Number of users to skip
        is_active: Filter by active status
        current_user: Current authenticated user
        db: Database session

    Returns:
        List of users
    """
    user_service = UserManagementService(db)
    users = await user_service.list_users(limit=limit, offset=offset, is_active=is_active)
    return [await UserResponse.from_user(user, user_service) for user in users]


@router.get("/{user_id}", response_model=UserResponse)
async def get_user(
    user_id: str,
    current_user: User = Depends(require_permission("users.view")),
    db: AsyncSession = Depends(get_db),
):
    """Get user by ID (admin only).

    Args:
        user_id: User ID
        current_user: Current authenticated user
        db: Database session

    Returns:
        User information

    Raises:
        HTTPException: If user not found
    """
    user_service = UserManagementService(db)
    user = await user_service.get_user_by_id(user_id)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User '{user_id}' not found",
        )

    return await UserResponse.from_user(user, user_service)


@router.post("", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    request: CreateUserRequest,
    http: Request,
    current_user: User = Depends(require_permission("users.manage")),
    db: AsyncSession = Depends(get_db),
):
    """Create a new user (admin only).

    Args:
        request: Create user request
        current_user: Current authenticated user
        db: Database session

    Returns:
        Created user information

    Raises:
        HTTPException: If creation fails
    """
    user_service = UserManagementService(db)
    roles = await _canonical_site_roles(db, request.roles)
    await ensure_can_grant(db, current_user.id, roles)
    user = await user_service.create_user(
        username=request.username,
        email=request.email,
        password=request.password,
        is_active=request.is_active,
        is_verified=request.is_verified,
        roles=roles,
        audit=lambda u: dict(
            actor=current_user, action="user.create", target_type="user", target_id=u.id,
            target_name=u.username, request=http,
            details={"roles": roles, "is_active": request.is_active, "is_verified": request.is_verified},
        ),
    )

    if not user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email already exists",
        )

    await emit_resource_event("user", "created", id=user.id, scope="admin")
    return await UserResponse.from_user(user, user_service)


@router.put("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: str,
    request: UpdateUserRequest,
    http: Request,
    current_user: User = Depends(require_permission("users.manage")),
    db: AsyncSession = Depends(get_db),
):
    """Update user information (admin only).

    Args:
        user_id: User ID
        request: Update user request
        current_user: Current authenticated user
        db: Database session

    Returns:
        Updated user information

    Raises:
        HTTPException: If user not found or update fails
    """
    user_service = UserManagementService(db)
    await ensure_can_manage(db, current_user.id, user_id)
    if request.is_active is False:
        await _refuse_if_last_admin(user_service, user_id)
        from services.teams import refuse_if_last_team_owner

        await refuse_if_last_team_owner(db, user_id)

    # Build update kwargs
    update_kwargs = {}
    if request.username is not None:
        update_kwargs["username"] = request.username
    if request.email is not None:
        update_kwargs["email"] = request.email
    if request.password is not None:
        update_kwargs["password"] = request.password
    if request.is_active is not None:
        update_kwargs["is_active"] = request.is_active
    if request.is_verified is not None:
        update_kwargs["is_verified"] = request.is_verified

    fields = sorted(k for k in update_kwargs if k != "is_active")  # names only, never values

    def _audit(u):
        base = dict(actor=current_user, target_type="user", target_id=user_id, target_name=u.username, request=http)
        events = []
        if fields:
            events.append(dict(base, action="user.update", details={"fields": fields}))
        if "is_active" in update_kwargs and update_kwargs["is_active"] != getattr(u, "audit_was_active", None):
            events.append(
                dict(base, action="user.activate" if update_kwargs["is_active"] else "user.deactivate")
            )
        return events

    user = await user_service.update_user(user_id, audit=_audit, **update_kwargs)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User '{user_id}' not found or update failed",
        )

    if "is_active" in update_kwargs:
        await _refresh_cached_roles(
            user_id, user_service, revoke=not update_kwargs["is_active"]
        )
    await emit_resource_event("user", "updated", id=user_id, scope="admin")
    if "is_active" in update_kwargs or "is_verified" in update_kwargs:
        # The affected user's own account view refreshes too.
        await emit_resource_event("user", "updated", id=user_id, user_id=user_id)
    return await UserResponse.from_user(user, user_service)


async def _refresh_cached_roles(
    user_id: str, user_service: UserManagementService, *, revoke: bool = False
) -> None:
    """Update the chat server's in-process role cache for a connected user.

    Admin-scope resource events are routed from that cache, so a revoked admin must stop
    receiving them immediately and a new admin must start. ``revoke`` clears the roles
    (deleted or deactivated user). Never raises.
    """
    try:
        from servers.chat.chat_server import _connection_manager

        if _connection_manager is None or user_id not in _connection_manager.active_connections:
            return
        if revoke:
            _connection_manager.user_roles[user_id] = set()
        else:
            _connection_manager.user_roles[user_id] = set(
                await user_service.get_user_roles(user_id)
            )
        from services.live_permissions import refresh_cached_permissions

        await refresh_cached_permissions([user_id], revoke=revoke)
    except Exception:
        logger.warning("Could not refresh cached roles of user %s", user_id, exc_info=True)


async def _list_chat_ids(user_id: str) -> List[str]:
    """Ids of every chat (archived included) of the user; [] on any failure."""
    try:
        from database.database import get_database_manager
        from database.repository import KnowledgeRepository

        db_manager = get_database_manager()
        if not db_manager.engine:
            await db_manager.connect()
        chats = await KnowledgeRepository(db_manager).get_user_chats(
            user_id=user_id, include_archived=True
        )
        return [c["chat_id"] for c in chats]
    except Exception:
        logger.warning("Could not list chats of user %s", user_id, exc_info=True)
        return []


async def _cancel_user_turns(user_id: str) -> None:
    """Cancel the running turns of a user about to be deleted; they leave no notes behind."""
    try:
        from servers.chat.routes.user import _get_connection_manager

        cm = await _get_connection_manager()
        if cm is not None:
            await cm.turn_runner.cancel_user_turns(user_id, "chat_deleted")
    except Exception:
        logger.warning("Could not cancel the turns of user %s before deleting them", user_id, exc_info=True)


async def _purge_deleted_user(user_id: str, chat_ids: List[str]) -> None:
    """Best-effort removal of a deleted user's checkpoints and persona."""
    try:
        from knowledge_graph.retention import purge_user

        await purge_user(user_id, chat_ids)
    except Exception:
        logger.warning("Post-delete purge failed for user %s", user_id, exc_info=True)


@router.delete("/{user_id}")
async def delete_user(
    user_id: str,
    current_user: User = Depends(require_permission("users.manage")),
    db: AsyncSession = Depends(get_db),
    http: Request = None,
):
    """Delete a user (admin only).

    Args:
        user_id: User ID
        current_user: Current authenticated user
        db: Database session

    Returns:
        Success message

    Raises:
        HTTPException: If user not found
    """
    user_service = UserManagementService(db)
    await ensure_can_manage(db, current_user.id, user_id)
    await _refuse_if_last_admin(user_service, user_id)
    from services.teams import delete_solo_teams, refuse_if_last_team_owner

    await refuse_if_last_team_owner(db, user_id)
    chat_ids = await _list_chat_ids(user_id)
    await _cancel_user_turns(user_id)
    await delete_solo_teams(db, user_id)
    success = await user_service.delete_user(
        user_id,
        audit=lambda u: dict(
            actor=current_user, action="user.delete", target_type="user", target_id=user_id,
            target_name=u.username, request=http,
        ),
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User '{user_id}' not found",
        )

    await _purge_deleted_user(user_id, chat_ids)
    await _refresh_cached_roles(user_id, user_service, revoke=True)
    await emit_resource_event("user", "deleted", id=user_id, scope="admin")
    return {"message": "User deleted successfully", "user_id": user_id}


@router.post("/{user_id}/roles", status_code=status.HTTP_201_CREATED)
async def assign_role(
    user_id: str,
    request: AssignRoleRequest,
    http: Request,
    current_user: User = Depends(require_permission("users.manage")),
    db: AsyncSession = Depends(get_db),
):
    """Assign a role to a user (admin only).

    Args:
        user_id: User ID
        request: Assign role request
        current_user: Current authenticated user
        db: Database session

    Returns:
        Success message

    Raises:
        HTTPException: If user not found or assignment fails
    """
    user_service = UserManagementService(db)
    (role_name,) = await _canonical_site_roles(db, [request.role])
    await ensure_can_grant(db, current_user.id, [role_name])
    await ensure_can_manage(db, current_user.id, user_id)
    success = await user_service.assign_role(
        user_id,
        role_name,
        audit=lambda u: dict(
            actor=current_user, action="user.roles.add", target_type="user", target_id=user_id,
            target_name=u.username, request=http, details={"role": role_name},
        ),
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User '{user_id}' not found or role assignment failed",
        )

    await _refresh_cached_roles(user_id, user_service)
    await emit_resource_event("user", "updated", id=user_id, scope="admin")
    await emit_resource_event("user", "updated", id=user_id, user_id=user_id)
    return {"message": f"Role '{role_name}' assigned successfully", "user_id": user_id}


class SetRolesRequest(BaseModel):
    """Replace a user's site roles."""

    roles: List[str]


@router.put("/{user_id}/roles")
async def set_roles(
    user_id: str,
    request: SetRolesRequest,
    http: Request,
    current_user: User = Depends(require_permission("users.manage")),
    db: AsyncSession = Depends(get_db),
):
    """Replace the user's site roles with ``roles`` in one transaction.

    Every check (existing roles, the actor's reach for each added and removed role, the last-admin
    guard) runs before anything is written, and the change is committed once.
    """
    from sqlalchemy import delete, select as sa_select

    from database.auth_models import UserRole
    from services.permissions import ADMIN_ROLE

    user_service = UserManagementService(db)
    target = await user_service.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"User '{user_id}' not found")
    target_name = target.username
    wanted = await _canonical_site_roles(db, request.roles)
    current = list(await user_service.get_user_roles(user_id))
    added = [r for r in wanted if r not in current]
    removed = [r for r in current if r not in wanted]
    await ensure_can_manage(db, current_user.id, user_id)
    await ensure_can_grant(db, current_user.id, added + removed)
    if ADMIN_ROLE in removed:
        await _refuse_if_last_admin(user_service, user_id)
    try:
        if removed:
            await db.execute(
                delete(UserRole).where(UserRole.user_id == user_id, UserRole.role.in_(removed))
            )
        for role in added:
            db.add(UserRole(user_id=user_id, role=role))
        if added or removed:
            from services.audit import record_audit

            await record_audit(
                db, current_user, "user.roles.set", target_type="user", target_id=user_id,
                target_name=target_name, request=http,
                details={"roles": wanted, "added": added, "removed": removed},
            )
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    await _refresh_cached_roles(user_id, user_service)
    await emit_resource_event("user", "updated", id=user_id, scope="admin")
    await emit_resource_event("user", "updated", id=user_id, user_id=user_id)
    return {"user_id": user_id, "roles": await user_service.get_user_roles(user_id)}


@router.delete("/{user_id}/roles/{role}")
async def remove_role(
    user_id: str,
    role: str,
    http: Request,
    current_user: User = Depends(require_permission("users.manage")),
    db: AsyncSession = Depends(get_db),
):
    """Remove a role from a user (admin only).

    Args:
        user_id: User ID
        role: Role name
        current_user: Current authenticated user
        db: Database session

    Returns:
        Success message

    Raises:
        HTTPException: If user not found or role removal fails
    """
    user_service = UserManagementService(db)
    from services.permissions import ADMIN_ROLE

    await ensure_can_grant(db, current_user.id, [role])
    await ensure_can_manage(db, current_user.id, user_id)
    if role == ADMIN_ROLE:
        await _refuse_if_last_admin(user_service, user_id)
    success = await user_service.remove_role(
        user_id,
        role,
        audit=lambda u: dict(
            actor=current_user, action="user.roles.remove", target_type="user", target_id=user_id,
            target_name=u.username if u else None, request=http, details={"role": role},
        ),
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User '{user_id}' not found or role '{role}' not assigned",
        )

    await _refresh_cached_roles(user_id, user_service)
    await emit_resource_event("user", "updated", id=user_id, scope="admin")
    await emit_resource_event("user", "updated", id=user_id, user_id=user_id)
    return {"message": f"Role '{role}' removed successfully", "user_id": user_id}

