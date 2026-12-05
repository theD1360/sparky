"""Add the 'self' namespace to the knowledge graph

Revision ID: 014
Revises: 013
Create Date: 2026-12-05 00:00:00.000000

Adds ``self`` to the ``kg_namespace`` enum: Sparky's own evidence-gated
self-model (global nodes, ``user_id`` NULL). PostgreSQL only; a no-op on other
dialects. ``ALTER TYPE ... ADD VALUE`` cannot run inside a transaction block on
older PostgreSQL versions, so it runs in Alembic's ``autocommit_block``.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "014"
down_revision = "013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        logger.info("Skipping self namespace enum value: PostgreSQL only")
        return
    with op.get_context().autocommit_block():
        op.execute(text("ALTER TYPE kg_namespace ADD VALUE IF NOT EXISTS 'self'"))


def downgrade() -> None:
    # PostgreSQL cannot drop an enum value; the unused value is harmless.
    pass
