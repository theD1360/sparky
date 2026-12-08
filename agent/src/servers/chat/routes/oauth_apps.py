"""Consent and "Connected apps" API for the MCP OAuth server.

All routes are authenticated with the Sparky web JWT (the same Bearer token the rest
of the UI uses) and are scoped to the calling user. See agent/docs/core/mcp_server.md.
"""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException
from middleware.auth_middleware import get_current_user, get_db
from pydantic import BaseModel
from services.permissions import resolve_site_permissions
from services.user_management_service import UserManagementService
from sqlalchemy.ext.asyncio import AsyncSession

from events.resource_events import emit_resource_event
from servers.chat.mcp import oauth_provider, store

router = APIRouter(prefix="/api/oauth", tags=["oauth"])


class ConsentScope(BaseModel):
    name: str
    description: str
    sensitive: bool
    default: bool
    required: bool = False
    allowed: bool


class PendingResponse(BaseModel):
    id: str
    client_name: str
    client_id: str
    redirect_host: str
    scopes: List[ConsentScope]
    expires_at: str


class ApproveRequest(BaseModel):
    scopes: List[str]


class RedirectResponse(BaseModel):
    redirect_url: str


class ConnectedApp(BaseModel):
    client_id: str
    client_name: str
    scopes: List[str]
    created_at: str | None
    last_used_at: str | None
    can_teach: bool = False


class AppUpdate(BaseModel):
    can_teach: bool


class ConnectedAppsResponse(BaseModel):
    apps: List[ConnectedApp]


def _raise(exc: oauth_provider.ConsentError):
    raise HTTPException(status_code=exc.status, detail=exc.message)


async def _permissions(db: AsyncSession, user_id: str) -> list[str]:
    return sorted(await resolve_site_permissions(db, user_id))


@router.get("/pending/{pending_id}", response_model=PendingResponse)
async def get_pending(
    pending_id: str,
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Describe an authorization request so the consent page can show it."""
    try:
        return await oauth_provider.describe_pending(
            pending_id, await _permissions(db, current_user.id)
        )
    except oauth_provider.ConsentError as exc:
        _raise(exc)


@router.post("/pending/{pending_id}/approve", response_model=RedirectResponse)
async def approve_pending(
    pending_id: str,
    body: ApproveRequest,
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Grant the chosen scopes; returns the redirect back to the client (code + state)."""
    try:
        url = await oauth_provider.approve_pending(
            pending_id, current_user.id, await _permissions(db, current_user.id), body.scopes
        )
    except oauth_provider.ConsentError as exc:
        _raise(exc)
    return RedirectResponse(redirect_url=url)


@router.post("/pending/{pending_id}/deny", response_model=RedirectResponse)
async def deny_pending(
    pending_id: str,
    current_user=Depends(get_current_user),
):
    """Refuse the request; returns the redirect back to the client (access_denied)."""
    try:
        url = await oauth_provider.deny_pending(pending_id)
    except oauth_provider.ConsentError as exc:
        _raise(exc)
    return RedirectResponse(redirect_url=url)


@router.get("/apps", response_model=ConnectedAppsResponse)
async def list_apps(current_user=Depends(get_current_user)):
    """The calling user's connected apps."""
    return {"apps": await store.list_user_apps(current_user.id)}


@router.patch("/apps/{client_id}", response_model=ConnectedApp)
async def update_app(
    client_id: str, body: AppUpdate, current_user=Depends(get_current_user)
):
    """Let (or stop letting) chats sent by this app teach Sparky. 404 unless the caller
    has a live grant for the app."""
    if not any(a["client_id"] == client_id for a in await store.list_user_apps(current_user.id)):
        raise HTTPException(status_code=404, detail="App not found")
    await store.set_can_teach(current_user.id, client_id, body.can_teach)
    app = next(
        a for a in await store.list_user_apps(current_user.id) if a["client_id"] == client_id
    )
    await emit_resource_event(
        "oauth_app", "updated", id=client_id, user_id=current_user.id
    )
    return app


@router.delete("/apps/{client_id}")
async def revoke_app(client_id: str, current_user=Depends(get_current_user)):
    """Revoke every token the calling user granted to this app."""
    revoked = await store.revoke_user_client(current_user.id, client_id)
    if revoked:
        await emit_resource_event(
            "oauth_app", "deleted", id=client_id, user_id=current_user.id
        )
    return {"ok": True}
