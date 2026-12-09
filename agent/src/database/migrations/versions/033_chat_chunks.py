"""Chat passages: indexes for search_chats

Revision ID: 033
Revises: 032
Create Date: 2026-12-08 00:00:00.000000

Passages of a user's own chats are private ``kg_nodes`` rows of node type ``chat_chunk``
(see ``knowledge_graph/chat_index.py``); no schema change is needed for them. Two partial
indexes keep their reads cheap:

* ``idx_kg_chat_chunk_fts``: GIN over ``to_tsvector('english', coalesce(summary, ''))`` of
  ``chat_chunk`` rows. ``KGStore.search_chat_chunks`` uses exactly this expression;
* ``idx_kg_chat_chunk_chat``: ``(user_id, provenance->>'chat_id')``, for replacing or
  deleting one chat's passages.

PostgreSQL only; a no-op elsewhere.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "033"
down_revision = "032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        logger.info("Skipping chat chunk indexes: PostgreSQL only")
        return
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_kg_chat_chunk_fts ON kg_nodes "
            "USING gin (to_tsvector('english', coalesce(summary, ''))) "
            "WHERE node_type = 'chat_chunk'"
        )
    )
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_kg_chat_chunk_chat ON kg_nodes "
            "(user_id, (provenance->>'chat_id')) WHERE node_type = 'chat_chunk'"
        )
    )


def downgrade() -> None:
    op.execute(text("DROP INDEX IF EXISTS idx_kg_chat_chunk_chat"))
    op.execute(text("DROP INDEX IF EXISTS idx_kg_chat_chunk_fts"))
