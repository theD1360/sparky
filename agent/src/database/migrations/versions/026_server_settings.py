"""Server settings: small key/value settings an admin sets for everyone

Revision ID: 026
Revises: 025
Create Date: 2026-12-21 00:00:00.000000

One tiny table, ``server_settings`` (``key`` -> ``value`` JSON), for choices an admin makes for the
whole server that must survive a restart and be seen by every process (the chat server and the
workers). The first user is ``skills.disabled``: the built-in and server skills an admin switched
off for everyone (a list of ``"built-in/<name>"`` / ``"server/<name>"``). Not part of ``kg_nodes``,
like 019, 020, 024 and 025. PostgreSQL only; a no-op elsewhere.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "026"
down_revision = "025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        logger.info("Skipping server settings table: PostgreSQL only")
        return
    op.execute(
        text(
            "CREATE TABLE IF NOT EXISTS server_settings ("
            "key VARCHAR(100) PRIMARY KEY, "
            "value JSONB NOT NULL DEFAULT 'null'::jsonb, "
            "updated_by VARCHAR(255) NOT NULL DEFAULT '', "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
    )


def downgrade() -> None:
    op.execute(text("DROP TABLE IF EXISTS server_settings"))
