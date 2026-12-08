"""OAuth 2.1 authorization server for the MCP endpoint (DCR + PKCE + refresh rotation).

Implements ``mcp.server.auth.provider.OAuthAuthorizationServerProvider``. The user
authenticates with the existing Sparky web login; consent is given on the React
consent page, which calls the HTTP API in ``routes/oauth_apps.py``. That API uses the
helpers at the bottom of this module (``describe_pending``, ``approve_pending``,
``deny_pending``).
"""

from __future__ import annotations

import logging
import random
import re
from typing import Optional
from urllib.parse import urlparse

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl

from . import config, store
from .identity import load_user_state
from .verifier import verify_access_token

logger = logging.getLogger(__name__)

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def redirect_uri_allowed(uri: str) -> bool:
    """https anywhere, plain http only on loopback (RFC 8252), no fragments or userinfo."""
    try:
        parsed = urlparse(str(uri))
        host = parsed.hostname
    except ValueError:
        return False
    if not host or parsed.fragment or parsed.username or parsed.password:
        return False
    if parsed.scheme == "https":
        return True
    return parsed.scheme == "http" and host in _LOOPBACK_HOSTS


def redirect_host(uri: str) -> str:
    parsed = urlparse(uri)
    host = parsed.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    return f"{host}:{parsed.port}" if parsed.port else host


def _clean_name(name: Optional[str]) -> Optional[str]:
    if name is None:
        return None
    name = _CONTROL_CHARS.sub("", name).strip()
    return name[:100] or None


class SparkyAuthorizationCode(AuthorizationCode):
    pass


class OAuthProvider:
    """OAuthAuthorizationServerProvider backed by Postgres (see ``store``)."""

    # ---- clients --------------------------------------------------------

    async def get_client(self, client_id: str) -> Optional[OAuthClientInformationFull]:
        info = await store.load_client(client_id)
        return OAuthClientInformationFull.model_validate(info) if info else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        for uri in client_info.redirect_uris or []:
            if not redirect_uri_allowed(str(uri)):
                raise RegistrationError(
                    "invalid_redirect_uri",
                    "redirect_uris must be https URLs or http loopback "
                    "(localhost, 127.0.0.1, [::1]) URLs without fragments",
                )
        client_info.client_name = _clean_name(client_info.client_name)
        if await store.count_clients() >= config.DCR_MAX_CLIENTS:
            await store.purge_unused_clients()
            if await store.count_clients() >= config.DCR_MAX_CLIENTS:
                raise RegistrationError(
                    "invalid_client_metadata", "too many registered clients"
                )
        await store.save_client(
            client_info.client_id, client_info.model_dump(mode="json", exclude_none=True)
        )

    # ---- authorization --------------------------------------------------

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        expected = config.resource_url()
        if params.resource and params.resource.rstrip("/") != expected:
            raise AuthorizeError(
                "invalid_request", f"resource must be {expected} (RFC 8707)"
            )
        offered = config.offered_scopes()
        if params.scopes:
            requested = list(dict.fromkeys(params.scopes))
        elif client.scope:
            requested = client.scope.split()
        else:
            requested = [n for n in offered if config.SCOPES[n].default]
        unknown = [s for s in requested if s not in offered]
        if unknown:
            raise AuthorizeError("invalid_scope", f"unsupported scope: {unknown[0]}")
        for required in config.REQUIRED_SCOPES:
            if required not in requested:
                requested.insert(0, required)
        if random.random() < 0.05:
            try:
                await store.purge_expired()
            except Exception:  # pragma: no cover
                logger.debug("oauth housekeeping failed", exc_info=True)
        pending_id = await store.create_pending(
            client_id=client.client_id,
            redirect_uri=str(params.redirect_uri),
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            scopes=requested,
            state=params.state,
            code_challenge=params.code_challenge,
            resource=expected,
        )
        return f"{config.ui_url()}/oauth/consent?req={pending_id}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> Optional[SparkyAuthorizationCode]:
        row = await store.load_code(authorization_code)
        if row is None or row.client_id != client.client_id:
            return None
        if row.used_at is not None:
            # Replay of a spent code: whatever it produced must stop working.
            revoked = await store.revoke_by_code(row.code_hash)
            logger.warning(
                "oauth: authorization code replayed for client %s; revoked %d token(s)",
                client.client_id,
                revoked,
            )
            return None
        return SparkyAuthorizationCode(
            code=authorization_code,
            scopes=row.scopes,
            expires_at=row.expires_at.timestamp(),
            client_id=row.client_id,
            code_challenge=row.code_challenge,
            redirect_uri=AnyUrl(row.redirect_uri),
            redirect_uri_provided_explicitly=row.redirect_uri_provided_explicitly,
            resource=row.resource,
            subject=row.user_id,
        )

    async def exchange_authorization_code(
        self,
        client: OAuthClientInformationFull,
        authorization_code: SparkyAuthorizationCode,
    ) -> OAuthToken:
        code_hash = store.hash_secret(authorization_code.code)
        if not await store.claim_code(code_hash):
            await store.revoke_by_code(code_hash)
            raise TokenError("invalid_grant", "authorization code already used")
        state = await load_user_state(authorization_code.subject or "")
        if state is None or not state.is_active:
            raise TokenError("invalid_grant", "user is not active")
        scopes = [
            s
            for s in authorization_code.scopes
            if s in config.allowed_scopes_for_permissions(state.permissions)
        ]
        issued = await store.issue_tokens(
            client_id=client.client_id,
            user_id=state.user_id,
            scopes=scopes,
            resource=authorization_code.resource or config.resource_url(),
            code_hash=code_hash,
        )
        await _notify_apps_changed(state.user_id, client.client_id, "created")
        return _oauth_token(issued)

    # ---- refresh --------------------------------------------------------

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> Optional[RefreshToken]:
        row = await store.token_by_refresh(refresh_token)
        if row is None or row.client_id != client.client_id:
            return None
        if row.revoked_at is not None:
            return None
        if row.rotated_at is not None:
            if (store.utcnow() - row.rotated_at).total_seconds() < config.REFRESH_GRACE_SECONDS:
                # Just rotated: a client retrying after a lost response, not a replay.
                # Refuse without revoking the family.
                return None
            # A spent refresh token came back: the family is compromised.
            await store.revoke_family(row.family_id)
            logger.warning(
                "oauth: refresh token reuse for client %s; family revoked",
                client.client_id,
            )
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=row.client_id,
            scopes=row.scopes,
            expires_at=int(row.refresh_expires_at.timestamp()),
            resource=row.resource,
            subject=row.user_id,
        )

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        row = await store.token_by_refresh(refresh_token.token)
        if row is None or row.client_id != client.client_id:
            raise TokenError("invalid_grant", "refresh token does not exist")
        if not await store.mark_rotated(row.id):
            await store.revoke_family(row.family_id)
            raise TokenError("invalid_grant", "refresh token already used")
        state = await load_user_state(row.user_id)
        if state is None or not state.is_active:
            await store.revoke_family(row.family_id)
            raise TokenError("invalid_grant", "user is not active")
        allowed = config.allowed_scopes_for_permissions(state.permissions)
        granted = [s for s in scopes if s in row.scopes and s in allowed]
        issued = await store.issue_tokens(
            client_id=client.client_id,
            user_id=state.user_id,
            scopes=granted,
            resource=row.resource,
            family_id=row.family_id,
        )
        return _oauth_token(issued)

    # ---- access tokens --------------------------------------------------

    async def load_access_token(self, token: str) -> Optional[AccessToken]:
        return await verify_access_token(token)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        row = await store.token_by_access(token.token) or await store.token_by_refresh(
            token.token
        )
        if row is not None:
            await store.revoke_family(row.family_id)
            await _notify_apps_changed(row.user_id, row.client_id)


def _oauth_token(issued: store.IssuedTokens) -> OAuthToken:
    return OAuthToken(
        access_token=issued.access_token,
        token_type="Bearer",
        expires_in=issued.expires_in,
        scope=" ".join(issued.scopes),
        refresh_token=issued.refresh_token,
    )


async def _notify_apps_changed(user_id: str, client_id: str, action: str = "deleted") -> None:
    from events.resource_events import emit_resource_event

    await emit_resource_event("oauth_app", action, id=client_id, user_id=user_id)


# ------------------------------------------------------- consent (HTTP API) --


class ConsentError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


async def describe_pending(pending_id: str, permissions: list[str]) -> dict:
    pending = await store.get_pending(pending_id)
    if pending is None:
        raise ConsentError(404, "Authorization request not found or expired")
    client = await store.load_client(pending.client_id)
    allowed = config.allowed_scopes_for_permissions(permissions)
    scopes = []
    for name in pending.scopes:
        info = config.SCOPES.get(name)
        if info is None:
            continue
        scopes.append(
            {
                "name": info.name,
                "description": info.description,
                "sensitive": info.sensitive,
                "default": info.default,
                "required": info.required,
                "allowed": name in allowed,
            }
        )
    return {
        "id": pending.id,
        "client_name": (client or {}).get("client_name") or "Unnamed app",
        "client_id": pending.client_id,
        "redirect_host": redirect_host(pending.redirect_uri),
        "scopes": scopes,
        "expires_at": pending.expires_at.isoformat(),
    }


async def approve_pending(
    pending_id: str, user_id: str, permissions: list[str], scopes: list[str]
) -> str:
    pending = await store.get_pending(pending_id)
    if pending is None:
        raise ConsentError(404, "Authorization request not found or expired")
    allowed = config.allowed_scopes_for_permissions(permissions)
    chosen = list(dict.fromkeys(scopes))
    for name in chosen:
        if name not in pending.scopes:
            raise ConsentError(400, f"Scope {name!r} was not requested")
        if name not in allowed:
            raise ConsentError(400, f"Scope {name!r} is not available for your account")
    for name in config.REQUIRED_SCOPES:
        if name not in chosen:
            raise ConsentError(400, f"Scope {name!r} is required")
    taken = await store.take_pending(pending_id)
    if taken is None:
        raise ConsentError(404, "Authorization request not found or expired")
    code = await store.create_code(taken, user_id, chosen)
    return construct_redirect_uri(taken.redirect_uri, code=code, state=taken.state)


async def deny_pending(pending_id: str) -> str:
    taken = await store.take_pending(pending_id)
    if taken is None:
        raise ConsentError(404, "Authorization request not found or expired")
    return construct_redirect_uri(
        taken.redirect_uri,
        error="access_denied",
        error_description="The user denied the request",
        state=taken.state,
    )
