"""Knowledge graph v2: kg_nodes and kg_edges

Revision ID: 009
Revises: 008
Create Date: 2026-12-04 00:00:00.000000

Creates the two-namespace (domain / persona) knowledge graph tables. These
tables are PostgreSQL-only (pgvector); on other dialects this is a no-op.
"""

import logging
import os

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
revision = "009"
down_revision = "008"
branch_labels = None
depends_on = None

# pgvector HNSW indexes on `vector` support at most 2000 dimensions.
_HNSW_MAX_DIM = 2000


def upgrade() -> None:
    """Create kg_namespace enum, kg_nodes and kg_edges."""
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        logger.info("Skipping knowledge graph v2 tables: PostgreSQL only")
        return

    # NOTE: the embedding dimension is fixed once this migration has run.
    # Changing SPARKY_EMBEDDING_DIM later requires a new migration (ALTER the
    # column type) and re-embedding every row.
    dim = int(os.getenv("SPARKY_EMBEDDING_DIM") or 768)

    op.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))

    op.execute(
        text(
            """
            DO $$
            BEGIN
                CREATE TYPE kg_namespace AS ENUM ('domain', 'persona');
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $$
            """
        )
    )

    op.execute(
        text(
            f"""
            CREATE TABLE IF NOT EXISTS kg_nodes (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                namespace kg_namespace NOT NULL,
                node_type VARCHAR(64) NOT NULL,
                label TEXT NOT NULL,
                summary TEXT,
                embedding vector({dim}),
                provenance JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                user_id VARCHAR(255) NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
    )
    op.execute(
        text("CREATE INDEX IF NOT EXISTS idx_kg_nodes_namespace ON kg_nodes (namespace)")
    )
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_kg_nodes_namespace_user "
            "ON kg_nodes (namespace, user_id)"
        )
    )
    op.execute(
        text("CREATE INDEX IF NOT EXISTS idx_kg_nodes_type ON kg_nodes (node_type)")
    )
    if dim > _HNSW_MAX_DIM:
        logger.warning(
            "Embedding dimension %s exceeds the pgvector HNSW limit of %s; "
            "skipping idx_kg_nodes_embedding. Similarity queries will be "
            "sequential scans.",
            dim,
            _HNSW_MAX_DIM,
        )
    else:
        op.execute(
            text(
                "CREATE INDEX IF NOT EXISTS idx_kg_nodes_embedding ON kg_nodes "
                "USING hnsw (embedding vector_cosine_ops)"
            )
        )

    op.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS kg_edges (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                source_id UUID NOT NULL REFERENCES kg_nodes(id) ON DELETE CASCADE,
                target_id UUID NOT NULL REFERENCES kg_nodes(id) ON DELETE CASCADE,
                namespace kg_namespace NOT NULL,
                relation VARCHAR(64) NOT NULL,
                weight DOUBLE PRECISION NOT NULL DEFAULT 1.0,
                evidence_count INTEGER NOT NULL DEFAULT 1,
                last_reinforced_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                CONSTRAINT uq_kg_edge_unique UNIQUE (source_id, target_id, relation)
            )
            """
        )
    )
    op.execute(
        text("CREATE INDEX IF NOT EXISTS idx_kg_edges_source ON kg_edges (source_id)")
    )
    op.execute(
        text("CREATE INDEX IF NOT EXISTS idx_kg_edges_target ON kg_edges (target_id)")
    )
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_kg_edges_namespace ON kg_edges (namespace)"
        )
    )
    logger.info("Created kg_nodes and kg_edges (embedding dim=%s)", dim)


def downgrade() -> None:
    """Drop kg_edges, kg_nodes and the kg_namespace enum."""
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        logger.info("Skipping knowledge graph v2 downgrade: PostgreSQL only")
        return

    op.execute(text("DROP TABLE IF EXISTS kg_edges"))
    op.execute(text("DROP TABLE IF EXISTS kg_nodes"))
    op.execute(text("DROP TYPE IF EXISTS kg_namespace"))
