"""The blind "outside view": a reviewer's description of the assistant's habits

Revision ID: 019
Revises: 018
Create Date: 2026-12-10 00:00:00.000000

Two small tables, deliberately NOT part of ``kg_nodes``: nothing that reads the
self namespace (prompt block, caps, evidence, merge, links, Brain) can ever see
them.

* ``kg_outside_view_runs``: one row per run of the reviewer for one user (run id,
  date, how many chats it read, which chats, the model label, what was dropped).
* ``kg_outside_view_items``: that run's observations, which are never views.

Only the newest runs of a user are kept (the store prunes after each run).
PostgreSQL only; a no-op on other dialects.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "019"
down_revision = "018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        logger.info("Skipping outside view tables: PostgreSQL only")
        return
    op.execute(
        text(
            "CREATE TABLE IF NOT EXISTS kg_outside_view_runs ("
            "id UUID PRIMARY KEY, "
            "user_id VARCHAR(255) NOT NULL, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "chat_count INTEGER NOT NULL DEFAULT 0, "
            "chat_ids JSONB NOT NULL DEFAULT '[]'::jsonb, "
            "model TEXT NOT NULL DEFAULT '', "
            "dropped JSONB NOT NULL DEFAULT '{}'::jsonb)"
        )
    )
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_kg_outside_view_runs_user "
            "ON kg_outside_view_runs (user_id, created_at DESC)"
        )
    )
    op.execute(
        text(
            "CREATE TABLE IF NOT EXISTS kg_outside_view_items ("
            "id UUID PRIMARY KEY, "
            "run_id UUID NOT NULL REFERENCES kg_outside_view_runs(id) ON DELETE CASCADE, "
            "position INTEGER NOT NULL, "
            "statement TEXT NOT NULL, "
            "kind VARCHAR(16) NOT NULL, "
            "chats JSONB NOT NULL DEFAULT '[]'::jsonb, "
            "quote TEXT NOT NULL DEFAULT '')"
        )
    )
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_kg_outside_view_items_run "
            "ON kg_outside_view_items (run_id, position)"
        )
    )


def downgrade() -> None:
    op.execute(text("DROP TABLE IF EXISTS kg_outside_view_items"))
    op.execute(text("DROP TABLE IF EXISTS kg_outside_view_runs"))
