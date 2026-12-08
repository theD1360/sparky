"""Bearer-token verification for the /mcp endpoint.

Only opaque Sparky MCP tokens (``spk_at_...``) are accepted. Web UI JWTs, refresh
tokens and anything else are rejected, so a token minted for the web UI can never be
used against MCP (and vice versa).
"""

from __future__ import annotations

import logging
from typing import Optional

from mcp.server.auth.provider import AccessToken

from . import config, store
from .identity import load_user_state

logger = logging.getLogger(__name__)


async def verify_access_token(token: str) -> Optional[AccessToken]:
    if not token or not token.startswith(config.ACCESS_TOKEN_PREFIX):
        return None
    row = await store.token_by_access(token)
    if row is None or row.revoked_at is not None or row.rotated_at is not None:
        return None
    if row.access_expires_at <= store.utcnow():
        return None
    # A disabled (or removed) client's tokens stop working at once.
    if await store.load_client(row.client_id) is None:
        return None
    state = await load_user_state(row.user_id)
    if state is None or not state.is_active:
        return None
    effective = [
        s for s in row.scopes if s in config.allowed_scopes_for_permissions(state.permissions)
    ]
    try:
        await store.touch_token(row.id)
    except Exception:  # pragma: no cover - usage tracking must never block a call
        logger.debug("could not record token use", exc_info=True)
    return AccessToken(
        token=token,
        client_id=row.client_id,
        scopes=effective,
        expires_at=int(row.access_expires_at.timestamp()),
        resource=row.resource,
        subject=row.user_id,
        claims={"roles": state.roles, "iss": config.public_url()},
    )


class SparkyTokenVerifier:
    """``mcp.server.auth.provider.TokenVerifier`` backed by the oauth_tokens table."""

    async def verify_token(self, token: str) -> Optional[AccessToken]:
        return await verify_access_token(token)
