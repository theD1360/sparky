"""User skills: per-user Agent Skills (instructions plus files) stored in the database

Revision ID: 025
Revises: 024
Create Date: 2026-12-20 00:00:00.000000

Two small tables, deliberately NOT part of ``kg_nodes`` (like 019, 020 and 024): nothing that
reads the knowledge graph can see them, so skill text is never learned or searched as a
fact. ``user_skills`` is one row per skill of one user (unique per user and name); a skill
starts DISABLED until the user has reviewed it. ``user_skill_files`` holds the files of a
skill (``SKILL.md`` and its supporting files) as bytes, with their size and SHA-256; they are
removed with the skill. PostgreSQL only; a no-op elsewhere.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "025"
down_revision = "024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        logger.info("Skipping user skills tables: PostgreSQL only")
        return
    op.execute(
        text(
            "CREATE TABLE IF NOT EXISTS user_skills ("
            "id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
            "user_id VARCHAR(255) NOT NULL, "
            "name VARCHAR(64) NOT NULL, "
            "description TEXT NOT NULL, "
            "enabled BOOLEAN NOT NULL DEFAULT false, "
            "source VARCHAR(16) NOT NULL DEFAULT 'upload', "
            "source_ref TEXT NOT NULL DEFAULT '', "
            "allow_unattended BOOLEAN NOT NULL DEFAULT false, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "version INTEGER NOT NULL DEFAULT 1, "
            "CONSTRAINT uq_user_skills_user_name UNIQUE (user_id, name))"
        )
    )
    op.execute(
        text(
            "CREATE TABLE IF NOT EXISTS user_skill_files ("
            "skill_id UUID NOT NULL REFERENCES user_skills(id) ON DELETE CASCADE, "
            "path TEXT NOT NULL, "
            "content BYTEA NOT NULL, "
            "size INTEGER NOT NULL, "
            "sha256 CHAR(64) NOT NULL, "
            "PRIMARY KEY (skill_id, path))"
        )
    )


def downgrade() -> None:
    op.execute(text("DROP TABLE IF EXISTS user_skill_files"))
    op.execute(text("DROP TABLE IF EXISTS user_skills"))
