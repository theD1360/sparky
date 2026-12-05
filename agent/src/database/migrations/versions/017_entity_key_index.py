"""Index for entity key lookup

Revision ID: 017
Revises: 016
Create Date: 2026-12-08 00:00:00.000000

Entities (``kg_nodes.node_type = 'entity'``) are found by the normalised name in
``provenance.entity.key``. A partial index keeps that lookup cheap without
touching the other node types. PostgreSQL only.
"""

from alembic import op
from sqlalchemy import text

revision = "017"
down_revision = "016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_kg_entity_key ON kg_nodes "
            "(user_id, (provenance->'entity'->>'key')) WHERE node_type = 'entity'"
        )
    )


def downgrade() -> None:
    op.execute(text("DROP INDEX IF EXISTS idx_kg_entity_key"))
