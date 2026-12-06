"""Per-turn grounding record: which identifiers a reply cited that no tool retrieved

Revision ID: 020
Revises: 019
Create Date: 2026-12-11 00:00:00.000000

One small table, deliberately NOT part of ``kg_nodes``: nothing that reads the self
namespace (prompt block, caps, evidence, merge, links, Brain map) can see it. The
runtime writes one row per live chat turn (never the agent): how many tool calls the
turn made, how many checkable identifiers (commit hashes, file paths, ids, URLs) the
final reply cited, and how many of them were found in a tool result of that turn, in the
user's message, earlier in the chat, in the per-turn context, or nowhere. ``items`` holds
the identifiers themselves (strict shapes only, never the surrounding sentence).

Only the newest ``SPARKY_GROUNDING_MAX_ROWS`` rows of a user are kept (the store prunes
after each write); a chat's rows go with the chat. PostgreSQL only; a no-op elsewhere.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "020"
down_revision = "019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        logger.info("Skipping turn grounding table: PostgreSQL only")
        return
    op.execute(
        text(
            "CREATE TABLE IF NOT EXISTS turn_grounding ("
            "id UUID PRIMARY KEY, "
            "user_id VARCHAR(255) NOT NULL, "
            "chat_id VARCHAR(255) NOT NULL, "
            "turn_index INTEGER NOT NULL DEFAULT 0, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "turn_kind VARCHAR(64) NOT NULL DEFAULT '', "
            "local_turn BOOLEAN NOT NULL DEFAULT FALSE, "
            "tool_calls INTEGER NOT NULL DEFAULT 0, "
            "identifiers INTEGER NOT NULL DEFAULT 0, "
            "n_tool INTEGER NOT NULL DEFAULT 0, "
            "n_user INTEGER NOT NULL DEFAULT 0, "
            "n_earlier INTEGER NOT NULL DEFAULT 0, "
            "n_prompt INTEGER NOT NULL DEFAULT 0, "
            "n_none INTEGER NOT NULL DEFAULT 0, "
            "items JSONB NOT NULL DEFAULT '[]'::jsonb)"
        )
    )
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_turn_grounding_user "
            "ON turn_grounding (user_id, created_at DESC)"
        )
    )
    op.execute(
        text("CREATE INDEX IF NOT EXISTS idx_turn_grounding_chat ON turn_grounding (chat_id)")
    )


def downgrade() -> None:
    op.execute(text("DROP TABLE IF EXISTS turn_grounding"))
