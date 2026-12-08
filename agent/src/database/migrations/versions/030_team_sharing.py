"""Team sharing: team document collections, team skills, team MCP servers

Revision ID: 030
Revises: 029
Create Date: 2026-12-26 00:00:00.000000

* ``document_collections.team_id`` (nullable, FK ``teams`` ON DELETE CASCADE): a collection with a
  team belongs to that team; every member reads its documents, and ``team.documents.write``
  changes them. ``user_id`` stays as the creator. Names are unique per user among the personal
  collections and per team among a team's collections (two partial unique indexes replace 024's).
* ``team_skills`` / ``team_skill_files``: the team twin of ``user_skills`` (025); every query of
  ``sparky.skills.team_store`` carries the team id.
* ``team_mcp_servers``: one remote MCP server definition (``definition`` JSONB, secrets included,
  never returned by the API) per team and name.

Like 019/020/024/025, none of this is part of ``kg_nodes``. PostgreSQL only; a no-op elsewhere.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "030"
down_revision = "029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        logger.info("Skipping team sharing tables: PostgreSQL only")
        return
    op.execute(
        text(
            "ALTER TABLE document_collections "
            "ADD COLUMN IF NOT EXISTS team_id VARCHAR REFERENCES teams(id) ON DELETE CASCADE"
        )
    )
    op.execute(text("DROP INDEX IF EXISTS uq_document_collections_user_name"))
    op.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_document_collections_user_name "
            "ON document_collections (user_id, lower(name)) WHERE team_id IS NULL"
        )
    )
    op.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_document_collections_team_name "
            "ON document_collections (team_id, lower(name)) WHERE team_id IS NOT NULL"
        )
    )
    op.execute(
        text(
            "CREATE TABLE IF NOT EXISTS team_skills ("
            "id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
            "team_id VARCHAR NOT NULL REFERENCES teams(id) ON DELETE CASCADE, "
            "name VARCHAR(64) NOT NULL, "
            "description TEXT NOT NULL, "
            "enabled BOOLEAN NOT NULL DEFAULT false, "
            "source VARCHAR(16) NOT NULL DEFAULT 'upload', "
            "source_ref TEXT NOT NULL DEFAULT '', "
            "allow_unattended BOOLEAN NOT NULL DEFAULT false, "
            "created_by VARCHAR(255), "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "version INTEGER NOT NULL DEFAULT 1, "
            "CONSTRAINT uq_team_skills_team_name UNIQUE (team_id, name))"
        )
    )
    op.execute(
        text(
            "CREATE TABLE IF NOT EXISTS team_skill_files ("
            "skill_id UUID NOT NULL REFERENCES team_skills(id) ON DELETE CASCADE, "
            "path TEXT NOT NULL, "
            "content BYTEA NOT NULL, "
            "size INTEGER NOT NULL, "
            "sha256 CHAR(64) NOT NULL, "
            "PRIMARY KEY (skill_id, path))"
        )
    )
    op.execute(
        text(
            "CREATE TABLE IF NOT EXISTS team_mcp_servers ("
            "id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
            "team_id VARCHAR NOT NULL REFERENCES teams(id) ON DELETE CASCADE, "
            "name VARCHAR(64) NOT NULL, "
            "definition JSONB NOT NULL DEFAULT '{}'::jsonb, "
            "created_by VARCHAR(255), "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "CONSTRAINT uq_team_mcp_servers_team_name UNIQUE (team_id, name))"
        )
    )


def downgrade() -> None:
    op.execute(text("DROP TABLE IF EXISTS team_mcp_servers"))
    op.execute(text("DROP TABLE IF EXISTS team_skill_files"))
    op.execute(text("DROP TABLE IF EXISTS team_skills"))
    op.execute(text("DROP INDEX IF EXISTS uq_document_collections_team_name"))
    op.execute(text("DROP INDEX IF EXISTS uq_document_collections_user_name"))
    op.execute(text("DELETE FROM document_collections WHERE team_id IS NOT NULL"))
    op.execute(text("ALTER TABLE document_collections DROP COLUMN IF EXISTS team_id"))
    op.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_document_collections_user_name "
            "ON document_collections (user_id, lower(name))"
        )
    )
