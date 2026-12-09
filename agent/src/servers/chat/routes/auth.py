"""Authentication API endpoints."""

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr

from database.auth_models import User
from middleware.auth_middleware import get_current_active_user, get_db
from services.auth_service import (
    create_access_token,
    create_refresh_token,
    decode_token,
    revoke_token,
)
from services.audit import audit_now, record_audit
from services.user_management_service import UserManagementService
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    """Login request model."""

    username: str
    password: str


class RegisterRequest(BaseModel):
    """Registration request model."""

    username: str
    email: EmailStr
    password: str
    invite_token: Optional[str] = None


class TokenResponse(BaseModel):
    """Token response model."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshTokenRequest(BaseModel):
    """Refresh token request model."""

    refresh_token: str


class ChangePasswordRequest(BaseModel):
    """Change password request model."""

    current_password: str
    new_password: str


class ForgotPasswordRequest(BaseModel):
    """Forgot password request model."""

    email: EmailStr


class ResetPasswordRequest(BaseModel):
    """Reset password request model."""

    token: str
    new_password: str


def _iso_utc(value: Optional[datetime]) -> Optional[str]:
    """ISO 8601 with an explicit offset. The users table stores naive UTC timestamps."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


class UserResponse(BaseModel):
    """User response model."""

    id: str
    username: str
    email: str
    is_active: bool
    is_verified: bool
    roles: list[str]
    permissions: list[str] = []  # effective site permissions
    created_at: Optional[str] = None  # ISO 8601, null when unknown
    last_login: Optional[str] = None  # ISO 8601, null if the user never logged in

    @classmethod
    async def from_user(
        cls,
        user: User,
        user_service: UserManagementService,
        permissions: Optional[list[str]] = None,
    ) -> "UserResponse":
        """Create UserResponse from User model."""
        roles = await user_service.get_user_roles(user.id)
        return cls(
            id=user.id,
            username=user.username,
            email=user.email,
            is_active=user.is_active,
            is_verified=user.is_verified,
            roles=roles,
            permissions=sorted(permissions or []),
            created_at=_iso_utc(user.created_at),
            last_login=_iso_utc(user.last_login),
        )


@router.get("/registration")
async def registration_info(db: AsyncSession = Depends(get_db)):
    """Public: how sign-up works here. ``mode`` is ``open`` or ``invite``; ``first_user`` is true
    while no account exists yet (the first account is always allowed and becomes admin)."""
    from services.teams import registration_mode

    users = await UserManagementService(db).list_users(limit=1)
    return {"mode": await registration_mode(db), "first_user": len(users) == 0}


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(
    request: RegisterRequest,
    http: Request,
    db: AsyncSession = Depends(get_db),
):
    """Register a new user.

    The first user becomes admin. In ``invite`` sign-up mode a valid ``invite_token`` is
    required (except for the first user). With a token the user gets the invitation's site role
    and joins its team.

    Raises:
        HTTPException: If registration fails
    """
    from services import teams as ts

    user_service = UserManagementService(db)

    # Check if this is the first user - make them admin
    users = await user_service.list_users(limit=1)
    is_first_user = len(users) == 0

    token = (request.invite_token or "").strip() or None
    invite = None
    if not is_first_user:
        if token is None and await ts.registration_mode(db) == "invite":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Sign-up is by invitation. Ask an admin for an invite link.",
            )
        if token is not None:
            invite = await ts.claim_invite(db, token)  # 404/400 for an unusable invitation

    roles = ["admin"] if is_first_user else ["user"]
    if invite is not None:
        roles = [await _invite_site_role(db, invite)]

    user = await user_service.create_user(
        username=request.username,
        email=request.email,
        password=request.password,
        is_verified=False,  # Email verification required
        roles=roles,  # First user gets admin role
        audit=lambda u: [
            dict(
                actor=u, action="user.register", target_type="user", target_id=u.id,
                target_name=u.username, request=http,
                details={"roles": roles, "invited": invite is not None},
            ),
            *(
                [
                    dict(
                        actor=u, action="invite.redeem", target_type="invite", target_id=invite.id,
                        target_name=invite.note, team_id=invite.team_id, request=http,
                    )
                ]
                if invite is not None
                else []
            ),
        ],
    )

    if not user:
        if invite is not None:
            await ts.release_invite_use(db, invite.id)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email already exists",
        )

    if invite is not None and invite.team_id:
        role_id = await ts.invite_member_role_id(db, invite)
        if role_id and await ts.add_member(
            db, invite.team_id, user.id, role_id,
            audit=[
                dict(
                    actor=user, action="team.member.add", target_type="user", target_id=user.id,
                    target_name=user.username, team_id=invite.team_id, request=http,
                    details={"via": "invite"},
                )
            ],
        ):
            from events.resource_events import emit_resource_event

            for uid in await ts.team_member_ids(db, invite.team_id):
                await emit_resource_event("team_member", "created", id=user.id, user_id=uid)
            await emit_resource_event("team_member", "created", id=user.id, scope="admin")

    return await UserResponse.from_user(user, user_service)


async def _invite_site_role(db: AsyncSession, invite) -> str:
    """The site role an invitation gives, falling back to ``user`` when the role is gone or its
    creator can no longer grant it."""
    from services.permissions import ensure_can_grant, find_site_role

    role = await find_site_role(db, invite.site_role or "user")
    if role is None or not invite.created_by:
        return "user"
    if role.name.lower() != "user":
        try:
            await ensure_can_grant(db, invite.created_by, [role.name])
        except HTTPException:
            return "user"
    return role.name


@router.post("/login", response_model=TokenResponse)
async def login(
    request: LoginRequest,
    http: Request,
    db: AsyncSession = Depends(get_db),
):
    """Login and get JWT tokens.

    Args:
        request: Login request
        db: Database session

    Returns:
        Access and refresh tokens

    Raises:
        HTTPException: If authentication fails
    """
    import time
    start_time = time.time()
    
    user_service = UserManagementService(db)
    
    # Authenticate user (optimized single query)
    auth_start = time.time()
    user = await user_service.authenticate_user(request.username, request.password)
    auth_time = time.time() - auth_start
    
    if not user:
        # its own transaction: the failed attempt must be kept; never the password
        await audit_now(
            None, "auth.login.failed", target_type="user", target_name=request.username[:100],
            request=http, details={"username": request.username[:100]},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Get user roles (optimized query)
    roles_start = time.time()
    roles = await user_service.get_user_roles(user.id)
    roles_time = time.time() - roles_start

    # Create tokens (should be instant)
    token_start = time.time()
    token_data = {
        "sub": user.id,
        "username": user.username,
        "email": user.email,
        "roles": roles,
    }
    access_token = create_access_token(data=token_data)
    refresh_token = create_refresh_token(data={"sub": user.id})
    token_time = time.time() - token_start
    
    total_time = time.time() - start_time
    
    # Log timing for debugging (remove in production if not needed)
    if total_time > 1.0:  # Only log if slow
        import logging
        logger = logging.getLogger(__name__)
        logger.warning(
            f"Slow login detected: total={total_time:.2f}s, "
            f"auth={auth_time:.2f}s, roles={roles_time:.2f}s, token={token_time:.2f}s"
        )

    await record_audit(
        db, user, "auth.login", target_type="user", target_id=user.id, target_name=user.username,
        request=http,
    )
    await db.commit()

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(
    request: RefreshTokenRequest,
    db: AsyncSession = Depends(get_db),
):
    """Refresh access token using refresh token.

    Args:
        request: Refresh token request
        db: Database session

    Returns:
        New access and refresh tokens

    Raises:
        HTTPException: If refresh token is invalid
    """
    payload = decode_token(request.refresh_token)
    if payload is None or payload.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_service = UserManagementService(db)
    user = await user_service.get_user_by_id(user_id)

    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Get user roles
    roles = await user_service.get_user_roles(user.id)

    # Create new tokens
    token_data = {
        "sub": user.id,
        "username": user.username,
        "email": user.email,
        "roles": roles,
    }
    access_token = create_access_token(data=token_data)
    refresh_token = create_refresh_token(data={"sub": user.id})

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
    )


@router.post("/logout")
async def logout(
    http: Request,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Logout and revoke token.

    Args:
        current_user: Current authenticated user (from token)
        db: Database session

    Returns:
        Success message

    Note:
        Token revocation is handled client-side by removing tokens from storage.
        For stateless JWTs, this is typically sufficient. If token revocation
        is needed, the token JTI can be stored in user_sessions table.
    """
    # Token was already validated by get_current_active_user
    # Client will remove tokens from localStorage
    # Optional: Could revoke token here by storing JTI in user_sessions table
    await record_audit(
        db, current_user, "auth.logout", target_type="user", target_id=current_user.id,
        target_name=current_user.username, request=http,
    )
    await db.commit()
    return {"message": "Logged out successfully"}


@router.get("/me", response_model=UserResponse)
async def get_current_user_info(
    request: Request,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Get current user information.

    Args:
        current_user: Current authenticated user
        db: Database session

    Returns:
        Current user information
    """
    from services.permissions import request_permissions

    user_service = UserManagementService(db)
    permissions = await request_permissions(request, db, current_user.id)
    return await UserResponse.from_user(current_user, user_service, permissions)


@router.post("/change-password")
async def change_password(
    request: ChangePasswordRequest,
    http: Request,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    """Change user password.

    Args:
        request: Change password request
        current_user: Current authenticated user
        db: Database session

    Returns:
        Success message

    Raises:
        HTTPException: If current password is incorrect
    """
    user_service = UserManagementService(db)

    # Verify current password
    user = await user_service.authenticate_user(current_user.username, request.current_password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect",
        )

    # Update password
    updated_user = await user_service.update_user(
        current_user.id,
        password=request.new_password,
        audit=[
            dict(
                actor=current_user, action="user.update", target_type="user", target_id=current_user.id,
                target_name=current_user.username, request=http, details={"fields": ["password"], "self": True},
            )
        ],
    )
    if not updated_user:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update password",
        )

    return {"message": "Password changed successfully"}


@router.post("/forgot-password")
async def forgot_password(
    request: ForgotPasswordRequest,
    http: Request,
    db: AsyncSession = Depends(get_db),
):
    """Request password reset.

    Args:
        request: Forgot password request
        db: Database session

    Returns:
        Success message (always returns success for security)

    Note:
        In production, this should send an email with reset link
    """
    user_service = UserManagementService(db)
    user = await user_service.get_user_by_email(request.email)
    # Recorded whether or not the account exists (the response is the same); the address itself
    # is kept only when it matches an account.
    await record_audit(
        db, None, "auth.password_reset.request", target_type="user",
        target_id=user.id if user else None, target_name=user.username if user else None,
        request=http, details={"known_account": user is not None},
    )
    await db.commit()

    # Always return success to prevent email enumeration
    # In production, send reset email if user exists
    return {"message": "If the email exists, a password reset link has been sent"}


@router.post("/reset-password")
async def reset_password(
    request: ResetPasswordRequest,
    http: Request,
    db: AsyncSession = Depends(get_db),
):
    """Reset password using reset token.

    Args:
        request: Reset password request
        db: Database session

    Returns:
        Success message

    Raises:
        HTTPException: If reset token is invalid

    Note:
        Reset token should be a JWT token with reset claim
    """
    # Decode reset token
    payload = decode_token(request.token)
    if payload is None or payload.get("type") != "reset":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid reset token",
        )

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid reset token",
        )

    user_service = UserManagementService(db)
    updated_user = await user_service.update_user(
        user_id,
        password=request.new_password,
        audit=lambda u: [
            dict(
                actor=None, action="auth.password_reset", target_type="user", target_id=u.id,
                target_name=u.username, request=http, details={"fields": ["password"]},
            )
        ],
    )

    if not updated_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to reset password",
        )

    return {"message": "Password reset successfully"}

