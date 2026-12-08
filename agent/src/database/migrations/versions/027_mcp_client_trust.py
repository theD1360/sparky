"""Per-user MCP client trust: which connected apps may teach Sparky

Revision ID: 027
Revises: 026
Create Date: 2026-12-22 00:00:00.000000

One small table, ``mcp_client_trust``, keyed by (user, OAuth client id): ``can_teach`` is the
user's "Sparky learns from this app's chats" switch on the Connected apps page. No row means
false. Revoking an app deletes its row. Not part of ``kg_nodes``, like 019, 020, 024, 025 and
026. PostgreSQL only; a no-op elsewhere.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "027"
down_revision = "026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        logger.info("Skipping MCP client trust table: PostgreSQL only")
        return
    op.execute(
        text(
            "CREATE TABLE IF NOT EXISTS mcp_client_trust ("
            "user_id VARCHAR(255) NOT NULL, "
            "client_id VARCHAR(255) NOT NULL, "
            "can_teach BOOLEAN NOT NULL DEFAULT false, "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "PRIMARY KEY (user_id, client_id))"
        )
    )


def downgrade() -> None:
    op.execute(text("DROP TABLE IF EXISTS mcp_client_trust"))
