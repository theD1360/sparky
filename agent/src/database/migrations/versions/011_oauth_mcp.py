"""OAuth authorization server tables and MCP audit log

Revision ID: 011
Revises: 010
Create Date: 2026-12-04 00:00:02.000000

Additive only: oauth_clients, oauth_pending, oauth_codes, oauth_tokens, mcp_audit.
Authorization codes and tokens are stored as SHA-256 hashes.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "011"
down_revision = "010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    ts = sa.DateTime(timezone=True)

    op.create_table(
        "oauth_clients",
        sa.Column("client_id", sa.String(), primary_key=True),
        sa.Column("client_info", json_type, nullable=False),
        sa.Column("created_at", ts, nullable=False),
        sa.Column("last_used_at", ts, nullable=True),
        sa.Column("disabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    op.create_table(
        "oauth_pending",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("client_id", sa.String(), nullable=False),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column("redirect_uri_provided_explicitly", sa.Boolean(), nullable=False),
        sa.Column("scopes", json_type, nullable=False),
        sa.Column("state", sa.Text(), nullable=True),
        sa.Column("code_challenge", sa.String(), nullable=False),
        sa.Column("resource", sa.Text(), nullable=True),
        sa.Column("created_at", ts, nullable=False),
        sa.Column("expires_at", ts, nullable=False),
    )
    op.create_index("ix_oauth_pending_client_id", "oauth_pending", ["client_id"])
    op.create_index("ix_oauth_pending_expires_at", "oauth_pending", ["expires_at"])

    op.create_table(
        "oauth_codes",
        sa.Column("code_hash", sa.String(), primary_key=True),
        sa.Column("client_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("scopes", json_type, nullable=False),
        sa.Column("code_challenge", sa.String(), nullable=False),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column("redirect_uri_provided_explicitly", sa.Boolean(), nullable=False),
        sa.Column("resource", sa.Text(), nullable=True),
        sa.Column("expires_at", ts, nullable=False),
        sa.Column("used_at", ts, nullable=True),
    )
    op.create_index("ix_oauth_codes_client_id", "oauth_codes", ["client_id"])

    op.create_table(
        "oauth_tokens",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("access_hash", sa.String(), nullable=False, unique=True),
        sa.Column("refresh_hash", sa.String(), nullable=False, unique=True),
        sa.Column("client_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("scopes", json_type, nullable=False),
        sa.Column("resource", sa.Text(), nullable=True),
        sa.Column("access_expires_at", ts, nullable=False),
        sa.Column("refresh_expires_at", ts, nullable=False),
        sa.Column("family_id", sa.String(), nullable=False),
        sa.Column("code_hash", sa.String(), nullable=True),
        sa.Column("created_at", ts, nullable=False),
        sa.Column("revoked_at", ts, nullable=True),
        sa.Column("rotated_at", ts, nullable=True),
        sa.Column("last_used_at", ts, nullable=True),
    )
    op.create_index("ix_oauth_tokens_family_id", "oauth_tokens", ["family_id"])
    op.create_index("ix_oauth_tokens_code_hash", "oauth_tokens", ["code_hash"])
    op.create_index(
        "idx_oauth_tokens_user_client", "oauth_tokens", ["user_id", "client_id"]
    )

    op.create_table(
        "mcp_audit",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
            primary_key=True,
            autoincrement=True,
        ),
        sa.Column("ts", ts, nullable=False),
        sa.Column("user_id", sa.String(), nullable=True),
        sa.Column("client_id", sa.String(), nullable=True),
        sa.Column("tool", sa.String(), nullable=False),
        sa.Column("scope", sa.String(), nullable=True),
        sa.Column("args_redacted", json_type, nullable=True),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("chat_id", sa.String(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
    )
    op.create_index("ix_mcp_audit_ts", "mcp_audit", ["ts"])
    op.create_index("ix_mcp_audit_user_id", "mcp_audit", ["user_id"])


def downgrade() -> None:
    for table in ("mcp_audit", "oauth_tokens", "oauth_codes", "oauth_pending", "oauth_clients"):
        op.drop_table(table)
