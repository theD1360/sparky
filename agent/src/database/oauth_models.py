"""SQLAlchemy models for the MCP OAuth authorization server and the MCP audit log.

Tokens and authorization codes are opaque random strings; only their SHA-256
hashes are stored here.
"""

# Import Base - handle both package import and migrations/env.py importlib loading.
from datetime import datetime, timezone

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# env.py loads this file via module_from_spec without registering it in
# sys.modules, so look at our own globals() for the injected Base first.
if "Base" in globals():
    pass  # injected by migrations/env.py
else:
    try:
        from .models import Base
    except (ImportError, ValueError, SystemError):
        import importlib.util
        from pathlib import Path

        _models_path = Path(__file__).parent / "models.py"
        _spec = importlib.util.spec_from_file_location("models", _models_path)
        _models_module = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_models_module)
        Base = _models_module.Base

_JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
_TS = sa.DateTime(timezone=True)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class OAuthClient(Base):
    """A dynamically registered OAuth client (RFC 7591)."""

    __tablename__ = "oauth_clients"

    client_id = sa.Column(sa.String, primary_key=True)
    client_info = sa.Column(_JSON, nullable=False)
    created_at = sa.Column(_TS, nullable=False, default=_utcnow)
    last_used_at = sa.Column(_TS, nullable=True)
    disabled = sa.Column(sa.Boolean, nullable=False, default=False)


class OAuthPending(Base):
    """An /authorize request waiting for the user's consent."""

    __tablename__ = "oauth_pending"

    id = sa.Column(sa.String, primary_key=True)
    client_id = sa.Column(sa.String, nullable=False, index=True)
    redirect_uri = sa.Column(sa.Text, nullable=False)
    redirect_uri_provided_explicitly = sa.Column(sa.Boolean, nullable=False)
    scopes = sa.Column(_JSON, nullable=False)
    state = sa.Column(sa.Text, nullable=True)
    code_challenge = sa.Column(sa.String, nullable=False)
    resource = sa.Column(sa.Text, nullable=True)
    created_at = sa.Column(_TS, nullable=False, default=_utcnow)
    expires_at = sa.Column(_TS, nullable=False, index=True)


class OAuthCode(Base):
    """A single-use authorization code (hash only)."""

    __tablename__ = "oauth_codes"

    code_hash = sa.Column(sa.String, primary_key=True)
    client_id = sa.Column(sa.String, nullable=False, index=True)
    user_id = sa.Column(sa.String, nullable=False)
    scopes = sa.Column(_JSON, nullable=False)
    code_challenge = sa.Column(sa.String, nullable=False)
    redirect_uri = sa.Column(sa.Text, nullable=False)
    redirect_uri_provided_explicitly = sa.Column(sa.Boolean, nullable=False)
    resource = sa.Column(sa.Text, nullable=True)
    expires_at = sa.Column(_TS, nullable=False)
    used_at = sa.Column(_TS, nullable=True)


class OAuthToken(Base):
    """An access/refresh token pair (hashes only), part of a rotation family."""

    __tablename__ = "oauth_tokens"

    id = sa.Column(sa.String, primary_key=True)
    access_hash = sa.Column(sa.String, nullable=False, unique=True)
    refresh_hash = sa.Column(sa.String, nullable=False, unique=True)
    client_id = sa.Column(sa.String, nullable=False)
    user_id = sa.Column(sa.String, nullable=False)
    scopes = sa.Column(_JSON, nullable=False)
    resource = sa.Column(sa.Text, nullable=True)
    access_expires_at = sa.Column(_TS, nullable=False)
    refresh_expires_at = sa.Column(_TS, nullable=False)
    family_id = sa.Column(sa.String, nullable=False, index=True)
    code_hash = sa.Column(sa.String, nullable=True, index=True)
    created_at = sa.Column(_TS, nullable=False, default=_utcnow)
    revoked_at = sa.Column(_TS, nullable=True)
    rotated_at = sa.Column(_TS, nullable=True)
    last_used_at = sa.Column(_TS, nullable=True)

    __table_args__ = (sa.Index("idx_oauth_tokens_user_client", "user_id", "client_id"),)


class McpAudit(Base):
    """One row per MCP tool call (redacted arguments, never message bodies)."""

    __tablename__ = "mcp_audit"

    id = sa.Column(sa.BigInteger().with_variant(sa.Integer, "sqlite"), primary_key=True, autoincrement=True)
    ts = sa.Column(_TS, nullable=False, default=_utcnow, index=True)
    user_id = sa.Column(sa.String, nullable=True, index=True)
    client_id = sa.Column(sa.String, nullable=True)
    tool = sa.Column(sa.String, nullable=False)
    scope = sa.Column(sa.String, nullable=True)
    args_redacted = sa.Column(_JSON, nullable=True)
    ok = sa.Column(sa.Boolean, nullable=False)
    error = sa.Column(sa.Text, nullable=True)
    chat_id = sa.Column(sa.String, nullable=True)
    duration_ms = sa.Column(sa.Integer, nullable=True)
