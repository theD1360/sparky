"""Document chunks: a full-text index for search_documents and a content-hash lookup

Revision ID: 023
Revises: 022
Create Date: 2026-12-14 00:00:00.000000

Uploaded documents are stored as private ``kg_nodes`` rows (``document`` and
``doc_chunk``, see ``knowledge_graph/documents.py``); no schema change is needed for
them. Two partial indexes keep their reads cheap:

* ``idx_kg_doc_chunk_fts``: GIN over ``to_tsvector('english', coalesce(summary, ''))``
  of ``doc_chunk`` rows. ``KGStore.search_doc_chunks`` uses exactly this expression
  and predicate, so the planner can use it;
* ``idx_kg_document_hash``: ``(user_id, provenance->>'doc_hash')`` of ``document`` rows,
  for the "same file already uploaded" check.

PostgreSQL only; a no-op elsewhere.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "023"
down_revision = "022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        logger.info("Skipping document chunk indexes: PostgreSQL only")
        return
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_kg_doc_chunk_fts ON kg_nodes "
            "USING gin (to_tsvector('english', coalesce(summary, ''))) "
            "WHERE node_type = 'doc_chunk'"
        )
    )
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_kg_document_hash ON kg_nodes "
            "(user_id, (provenance->>'doc_hash')) WHERE node_type = 'document'"
        )
    )


def downgrade() -> None:
    op.execute(text("DROP INDEX IF EXISTS idx_kg_document_hash"))
    op.execute(text("DROP INDEX IF EXISTS idx_kg_doc_chunk_fts"))
