"""Migrate legacy Concept/Memory knowledge into kg_nodes/kg_edges

Revision ID: 010
Revises: 009
Create Date: 2026-12-04 00:00:01.000000

One-way data move (PostgreSQL only). Legacy Concept and Memory rows become
domain-namespace kg_nodes with a NULL embedding (re-embedded later); the legacy
row's `properties` JSON is kept in provenance as `legacy_properties`. Edges
between migrated nodes are copied. The legacy rows are then removed from `nodes`.

What is lost BY DESIGN:
  * Edges between surviving operational nodes (Chat, Task, Workflow, ...) and
    migrated or deleted concept/memory nodes are dropped.
  * Legacy embeddings are dropped; migrated rows are re-embedded later.
  * Deleted without migration: `memory:core:*`, `concept:self`, the structural
    concepts (STRUCTURAL_CONCEPT_IDS), per-chat/per-session memories
    (`memory:chat:<id>:<key>` and `memory:episode:*`, which may hold one user's
    conversation content and must not enter the shared domain namespace), and
    all Ontology, Relation, MemoryCategory, Session and ToolCall rows.
    (`memory:chat:lessons`, a general note, IS migrated.)

This migration must ship together with the code changes that stop reading and
writing those legacy rows; otherwise the old code will recreate or miss them.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

# revision identifiers, used by Alembic.
revision = "010"
down_revision = "009"
branch_labels = None
depends_on = None

_LEGACY_DELETE_TYPES = (
    "Concept",
    "Memory",
    "Ontology",
    "Relation",
    "MemoryCategory",
    "Session",
    "ToolCall",
)

# Scaffolding concepts seeded by earlier migrations or created by the old
# in-loop indexing. They organised the legacy graph and are not learned
# knowledge, so they are deleted rather than migrated.
STRUCTURAL_CONCEPT_IDS = (
    "concept:self",
    "concept:tasks",
    "concept:conversation",
    "concept:session",
    "concept:learning",
    "concept:planning",
    "concept:goals",
    "concept:capabilities",
)


def upgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        logger.info("Skipping legacy knowledge migration: PostgreSQL only")
        return

    # Robust idempotency + fast lookups for the NOT EXISTS / JOIN probes below.
    connection.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_kg_nodes_legacy_node_id "
            "ON kg_nodes ((provenance->>'legacy_node_id')) "
            "WHERE provenance ? 'legacy_node_id'"
        )
    )

    concepts = connection.execute(
        text(
            """
            INSERT INTO kg_nodes
                (namespace, node_type, label, summary, embedding, provenance,
                 created_at, updated_at)
            SELECT 'domain', 'concept', n.label, n.content, NULL,
                   jsonb_build_object('legacy_node_id', n.id, 'migrated', true)
                   || CASE WHEN n.properties IS NULL THEN '{}'::jsonb
                           ELSE jsonb_build_object(
                               'legacy_properties', n.properties::jsonb)
                      END,
                   n.created_at, n.updated_at
            FROM nodes n
            WHERE n.node_type = 'Concept'
              AND NOT (n.id = ANY(:structural_concepts))
              AND NOT EXISTS (
                  SELECT 1 FROM kg_nodes k
                  WHERE k.provenance->>'legacy_node_id' = n.id
              )
            """
        ),
        {"structural_concepts": list(STRUCTURAL_CONCEPT_IDS)},
    ).rowcount
    facts = connection.execute(
        text(
            """
            INSERT INTO kg_nodes
                (namespace, node_type, label, summary, embedding, provenance,
                 created_at, updated_at)
            SELECT 'domain', 'fact', n.label, n.content, NULL,
                   jsonb_build_object('legacy_node_id', n.id, 'migrated', true)
                   || CASE WHEN n.properties IS NULL THEN '{}'::jsonb
                           ELSE jsonb_build_object(
                               'legacy_properties', n.properties::jsonb)
                      END,
                   n.created_at, n.updated_at
            FROM nodes n
            WHERE n.node_type = 'Memory'
              AND n.id NOT LIKE 'memory:core:%'
              AND n.id NOT LIKE 'memory:episode:%'
              -- per-chat keys only: memory:chat:<id>:<more>; keep memory:chat:lessons
              AND n.id NOT LIKE 'memory:chat:%:%'
              AND NOT EXISTS (
                  SELECT 1 FROM kg_nodes k
                  WHERE k.provenance->>'legacy_node_id' = n.id
              )
            """
        )
    ).rowcount
    logger.info("Migrated %s concept nodes and %s fact nodes", concepts, facts)

    edges = connection.execute(
        text(
            """
            INSERT INTO kg_edges
                (source_id, target_id, namespace, relation, weight,
                 evidence_count, provenance, created_at)
            SELECT ks.id, kt.id, 'domain', e.edge_type, 1.0, 1,
                   jsonb_build_object('legacy_edge_id', e.id, 'migrated', true),
                   e.created_at
            FROM edges e
            JOIN kg_nodes ks ON ks.provenance->>'legacy_node_id' = e.source_id
            JOIN kg_nodes kt ON kt.provenance->>'legacy_node_id' = e.target_id
            ON CONFLICT (source_id, target_id, relation) DO NOTHING
            """
        )
    ).rowcount
    logger.info("Migrated %s edges", edges)

    # Remove legacy rows. edges.source_id/target_id FKs are ON DELETE CASCADE
    # (migration 001), but delete dependent edges explicitly to be safe.
    types_sql = ", ".join(f"'{t}'" for t in _LEGACY_DELETE_TYPES)
    connection.execute(
        text(
            f"""
            DELETE FROM edges
            WHERE source_id IN (SELECT id FROM nodes WHERE node_type IN ({types_sql}))
               OR target_id IN (SELECT id FROM nodes WHERE node_type IN ({types_sql}))
            """
        )
    )
    deleted = connection.execute(
        text(f"DELETE FROM nodes WHERE node_type IN ({types_sql})")
    ).rowcount
    logger.info("Deleted %s legacy rows from nodes", deleted)


def downgrade() -> None:
    logger.warning(
        "Legacy knowledge migration (010) is a one-way data move; "
        "downgrade does nothing and legacy nodes are not restored."
    )
