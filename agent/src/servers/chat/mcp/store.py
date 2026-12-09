"""Persistence for the OAuth server (clients, pending requests, codes, tokens).

Secrets (authorization codes, access and refresh tokens) are opaque random strings
and only their SHA-256 hashes are stored.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Optional

from sqlalchemy import delete, func, select, text, update

from database.database import get_database_manager
from database.oauth_models import (
    OAuthClient,
    OAuthCode,
    OAuthPending,
    OAuthToken,
)

from . import config


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def new_secret(prefix: str = "") -> str:
    """43 random url-safe characters (256 bits) after the prefix."""
    return prefix + secrets.token_urlsafe(32)


@asynccontextmanager
async def session() -> AsyncIterator[Any]:
    manager = get_database_manager()
    if not manager.engine:
        await manager.connect()
    async with manager.get_session() as s:
        yield s


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


# --------------------------------------------------------------------- clients


async def save_client(client_id: str, client_info: dict) -> None:
    async with session() as s:
        s.add(OAuthClient(client_id=client_id, client_info=client_info, created_at=utcnow()))


async def load_client(client_id: str) -> Optional[dict]:
    async with session() as s:
        row = await s.get(OAuthClient, client_id)
        if row is None or row.disabled:
            return None
        return dict(row.client_info)


async def count_clients() -> int:
    async with session() as s:
        return int((await s.execute(select(func.count()).select_from(OAuthClient))).scalar_one())


async def purge_unused_clients() -> int:
    """Delete clients that never completed a flow within the retention window."""
    cutoff = utcnow() - timedelta(seconds=config.DCR_UNUSED_CLIENT_TTL_SECONDS)
    async with session() as s:
        used = select(OAuthToken.client_id).distinct()
        result = await s.execute(
            delete(OAuthClient).where(
                OAuthClient.created_at < cutoff,
                OAuthClient.last_used_at.is_(None),
                OAuthClient.client_id.not_in(used),
            )
        )
        return result.rowcount or 0


async def purge_expired() -> None:
    """Drop expired pending requests, spent/expired codes and long-dead tokens."""
    now = utcnow()
    async with session() as s:
        await s.execute(delete(OAuthPending).where(OAuthPending.expires_at < now))
        await s.execute(
            delete(OAuthCode).where(OAuthCode.expires_at < now - timedelta(hours=1))
        )
        await s.execute(
            delete(OAuthToken).where(
                OAuthToken.refresh_expires_at < now - timedelta(days=7)
            )
        )


# --------------------------------------------------------------------- pending


@dataclass
class Pending:
    id: str
    client_id: str
    redirect_uri: str
    redirect_uri_provided_explicitly: bool
    scopes: list[str]
    state: Optional[str]
    code_challenge: str
    resource: Optional[str]
    expires_at: datetime


def _pending(row: OAuthPending) -> Pending:
    return Pending(
        id=row.id,
        client_id=row.client_id,
        redirect_uri=row.redirect_uri,
        redirect_uri_provided_explicitly=row.redirect_uri_provided_explicitly,
        scopes=list(row.scopes or []),
        state=row.state,
        code_challenge=row.code_challenge,
        resource=row.resource,
        expires_at=_aware(row.expires_at),
    )


async def create_pending(
    *,
    client_id: str,
    redirect_uri: str,
    redirect_uri_provided_explicitly: bool,
    scopes: list[str],
    state: Optional[str],
    code_challenge: str,
    resource: Optional[str],
) -> str:
    pending_id = new_secret()
    now = utcnow()
    async with session() as s:
        s.add(
            OAuthPending(
                id=pending_id,
                client_id=client_id,
                redirect_uri=redirect_uri,
                redirect_uri_provided_explicitly=redirect_uri_provided_explicitly,
                scopes=scopes,
                state=state,
                code_challenge=code_challenge,
                resource=resource,
                created_at=now,
                expires_at=now + timedelta(seconds=config.PENDING_TTL_SECONDS),
            )
        )
    return pending_id


async def get_pending(pending_id: str) -> Optional[Pending]:
    async with session() as s:
        row = await s.get(OAuthPending, pending_id)
        if row is None or _aware(row.expires_at) < utcnow():
            return None
        return _pending(row)


async def take_pending(pending_id: str) -> Optional[Pending]:
    """Atomically remove and return an unexpired pending request (single use)."""
    async with session() as s:
        row = (
            await s.execute(
                delete(OAuthPending)
                .where(OAuthPending.id == pending_id)
                .returning(OAuthPending)
            )
        ).scalar_one_or_none()
        if row is None or _aware(row.expires_at) < utcnow():
            return None
        return _pending(row)


# ----------------------------------------------------------------------- codes


@dataclass
class Code:
    code_hash: str
    client_id: str
    user_id: str
    scopes: list[str]
    code_challenge: str
    redirect_uri: str
    redirect_uri_provided_explicitly: bool
    resource: Optional[str]
    expires_at: datetime
    used_at: Optional[datetime]


def _code(row: OAuthCode) -> Code:
    return Code(
        code_hash=row.code_hash,
        client_id=row.client_id,
        user_id=row.user_id,
        scopes=list(row.scopes or []),
        code_challenge=row.code_challenge,
        redirect_uri=row.redirect_uri,
        redirect_uri_provided_explicitly=row.redirect_uri_provided_explicitly,
        resource=row.resource,
        expires_at=_aware(row.expires_at),
        used_at=_aware(row.used_at),
    )


async def create_code(pending: Pending, user_id: str, scopes: list[str]) -> str:
    code = new_secret()
    async with session() as s:
        s.add(
            OAuthCode(
                code_hash=hash_secret(code),
                client_id=pending.client_id,
                user_id=user_id,
                scopes=scopes,
                code_challenge=pending.code_challenge,
                redirect_uri=pending.redirect_uri,
                redirect_uri_provided_explicitly=pending.redirect_uri_provided_explicitly,
                resource=pending.resource,
                expires_at=utcnow() + timedelta(seconds=config.AUTH_CODE_TTL_SECONDS),
            )
        )
    return code


async def load_code(code: str) -> Optional[Code]:
    async with session() as s:
        row = await s.get(OAuthCode, hash_secret(code))
        return _code(row) if row else None


async def claim_code(code_hash: str) -> bool:
    """Mark a code used. False when it was already used (a replay)."""
    async with session() as s:
        result = await s.execute(
            update(OAuthCode)
            .where(OAuthCode.code_hash == code_hash, OAuthCode.used_at.is_(None))
            .values(used_at=utcnow())
        )
        return (result.rowcount or 0) == 1


# ---------------------------------------------------------------------- tokens


@dataclass
class TokenRow:
    id: str
    client_id: str
    user_id: str
    scopes: list[str]
    resource: Optional[str]
    access_expires_at: datetime
    refresh_expires_at: datetime
    family_id: str
    revoked_at: Optional[datetime]
    rotated_at: Optional[datetime]


def _token(row: OAuthToken) -> TokenRow:
    return TokenRow(
        id=row.id,
        client_id=row.client_id,
        user_id=row.user_id,
        scopes=list(row.scopes or []),
        resource=row.resource,
        access_expires_at=_aware(row.access_expires_at),
        refresh_expires_at=_aware(row.refresh_expires_at),
        family_id=row.family_id,
        revoked_at=_aware(row.revoked_at),
        rotated_at=_aware(row.rotated_at),
    )


@dataclass
class IssuedTokens:
    access_token: str
    refresh_token: str
    scopes: list[str]
    expires_in: int


async def issue_tokens(
    *,
    client_id: str,
    user_id: str,
    scopes: list[str],
    resource: Optional[str],
    family_id: Optional[str] = None,
    code_hash: Optional[str] = None,
) -> IssuedTokens:
    access = new_secret(config.ACCESS_TOKEN_PREFIX)
    refresh = new_secret(config.REFRESH_TOKEN_PREFIX)
    now = utcnow()
    async with session() as s:
        s.add(
            OAuthToken(
                id=str(uuid.uuid4()),
                access_hash=hash_secret(access),
                refresh_hash=hash_secret(refresh),
                client_id=client_id,
                user_id=user_id,
                scopes=scopes,
                resource=resource,
                access_expires_at=now + timedelta(seconds=config.ACCESS_TOKEN_TTL_SECONDS),
                refresh_expires_at=now + timedelta(seconds=config.REFRESH_TOKEN_TTL_SECONDS),
                family_id=family_id or str(uuid.uuid4()),
                code_hash=code_hash,
                created_at=now,
            )
        )
        await s.execute(
            update(OAuthClient)
            .where(OAuthClient.client_id == client_id)
            .values(last_used_at=now)
        )
    return IssuedTokens(access, refresh, scopes, config.ACCESS_TOKEN_TTL_SECONDS)


async def token_by_access(token: str) -> Optional[TokenRow]:
    async with session() as s:
        row = (
            await s.execute(
                select(OAuthToken).where(OAuthToken.access_hash == hash_secret(token))
            )
        ).scalar_one_or_none()
        return _token(row) if row else None


async def token_by_refresh(token: str) -> Optional[TokenRow]:
    async with session() as s:
        row = (
            await s.execute(
                select(OAuthToken).where(OAuthToken.refresh_hash == hash_secret(token))
            )
        ).scalar_one_or_none()
        return _token(row) if row else None


async def touch_token(token_id: str) -> None:
    """Record use at most once a minute (no write per request)."""
    now = utcnow()
    async with session() as s:
        await s.execute(
            update(OAuthToken)
            .where(
                OAuthToken.id == token_id,
                (OAuthToken.last_used_at.is_(None))
                | (OAuthToken.last_used_at < now - timedelta(seconds=60)),
            )
            .values(last_used_at=now)
        )


async def mark_rotated(token_id: str) -> bool:
    """Atomically mark a refresh token as spent. False if it already was."""
    async with session() as s:
        result = await s.execute(
            update(OAuthToken)
            .where(
                OAuthToken.id == token_id,
                OAuthToken.rotated_at.is_(None),
                OAuthToken.revoked_at.is_(None),
            )
            .values(rotated_at=utcnow())
        )
        return (result.rowcount or 0) == 1


async def revoke_family(family_id: str) -> int:
    async with session() as s:
        result = await s.execute(
            update(OAuthToken)
            .where(OAuthToken.family_id == family_id, OAuthToken.revoked_at.is_(None))
            .values(revoked_at=utcnow())
        )
        return result.rowcount or 0


async def revoke_by_code(code_hash: str) -> int:
    """A code was replayed: revoke every token family it produced."""
    async with session() as s:
        families = (
            await s.execute(
                select(OAuthToken.family_id).where(OAuthToken.code_hash == code_hash)
            )
        ).scalars().all()
    total = 0
    for family in set(families):
        total += await revoke_family(family)
    return total


async def revoke_user_client(user_id: str, client_id: str) -> int:
    async with session() as s:
        result = await s.execute(
            update(OAuthToken)
            .where(
                OAuthToken.user_id == user_id,
                OAuthToken.client_id == client_id,
                OAuthToken.revoked_at.is_(None),
            )
            .values(revoked_at=utcnow())
        )
        await s.execute(
            text("DELETE FROM mcp_client_trust WHERE user_id = :u AND client_id = :c"),
            {"u": user_id, "c": client_id},
        )
        return result.rowcount or 0


async def get_can_teach(user_id: str, client_id: str) -> bool:
    """Has this user let this app's chats teach Sparky? False when never set."""
    async with session() as s:
        row = (
            await s.execute(
                text(
                    "SELECT can_teach FROM mcp_client_trust "
                    "WHERE user_id = :u AND client_id = :c"
                ),
                {"u": user_id, "c": client_id},
            )
        ).first()
    return bool(row[0]) if row else False


async def set_can_teach(user_id: str, client_id: str, value: bool) -> None:
    async with session() as s:
        await s.execute(
            text(
                "INSERT INTO mcp_client_trust (user_id, client_id, can_teach, updated_at) "
                "VALUES (:u, :c, :v, now()) "
                "ON CONFLICT (user_id, client_id) DO UPDATE "
                "SET can_teach = EXCLUDED.can_teach, updated_at = now()"
            ),
            {"u": user_id, "c": client_id, "v": bool(value)},
        )


async def list_user_apps(user_id: str) -> list[dict]:
    """The caller's live grants: one entry per client with an active token family."""
    now = utcnow()
    async with session() as s:
        active = (
            await s.execute(
                select(OAuthToken).where(
                    OAuthToken.user_id == user_id,
                    OAuthToken.revoked_at.is_(None),
                    OAuthToken.rotated_at.is_(None),
                    OAuthToken.refresh_expires_at > now,
                )
            )
        ).scalars().all()
        if not active:
            return []
        teach = {
            r[0]
            for r in await s.execute(
                text(
                    "SELECT client_id FROM mcp_client_trust "
                    "WHERE user_id = :u AND can_teach"
                ),
                {"u": user_id},
            )
        }
        families = {t.family_id for t in active}
        history = (
            await s.execute(select(OAuthToken).where(OAuthToken.family_id.in_(families)))
        ).scalars().all()
        client_ids = {t.client_id for t in active}
        clients = {
            c.client_id: c
            for c in (
                await s.execute(
                    select(OAuthClient).where(OAuthClient.client_id.in_(client_ids))
                )
            ).scalars()
        }

    apps: dict[str, dict] = {}
    for token in sorted(active, key=lambda t: _aware(t.created_at)):
        client = clients.get(token.client_id)
        info = (client.client_info if client else None) or {}
        entry = apps.setdefault(
            token.client_id,
            {
                "client_id": token.client_id,
                "client_name": info.get("client_name") or "Unnamed app",
                "scopes": [],
                "created_at": None,
                "last_used_at": None,
                "can_teach": token.client_id in teach,
            },
        )
        for scope in token.scopes or []:
            if scope not in entry["scopes"]:
                entry["scopes"].append(scope)
    for row in history:
        entry = apps.get(row.client_id)
        if entry is None:
            continue
        created = _aware(row.created_at)
        used = _aware(row.last_used_at)
        if entry["created_at"] is None or created < entry["created_at"]:
            entry["created_at"] = created
        if used and (entry["last_used_at"] is None or used > entry["last_used_at"]):
            entry["last_used_at"] = used
    result = []
    for entry in apps.values():
        entry["created_at"] = entry["created_at"].isoformat() if entry["created_at"] else None
        entry["last_used_at"] = (
            entry["last_used_at"].isoformat() if entry["last_used_at"] else None
        )
        result.append(entry)
    result.sort(key=lambda e: e["created_at"] or "")
    return result
