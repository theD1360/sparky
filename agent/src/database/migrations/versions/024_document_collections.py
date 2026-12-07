"""Document collections: named folders a user sorts uploaded documents into

Revision ID: 024
Revises: 023
Create Date: 2026-12-15 00:00:00.000000

One small table, deliberately NOT part of ``kg_nodes`` (like 019 and 020): nothing that
reads the knowledge graph can see it. A collection is only a name owned by one user; the
membership of a document is ``provenance.collection_id`` on its ``document`` node (no
value = "Unsorted"), and chunk search joins chunk to document, so no collection id is
copied onto chunks. Names are unique per user, case-insensitively. PostgreSQL only; a
no-op elsewhere.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "024"
down_revision = "023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        logger.info("Skipping document collections table: PostgreSQL only")
        return
    op.execute(
        text(
            "CREATE TABLE IF NOT EXISTS document_collections ("
            "id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
            "user_id VARCHAR(255) NOT NULL, "
            "name TEXT NOT NULL, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
    )
    op.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_document_collections_user_name "
            "ON document_collections (user_id, lower(name))"
        )
    )


def downgrade() -> None:
    op.execute(text("DROP INDEX IF EXISTS uq_document_collections_user_name"))
    op.execute(text("DROP TABLE IF EXISTS document_collections"))
