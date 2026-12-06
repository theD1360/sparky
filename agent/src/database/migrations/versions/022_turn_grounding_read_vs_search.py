"""Grounding rows: split the tool count into read / search only / other, and flag delegate chats

Revision ID: 022
Revises: 021
Create Date: 2026-12-12 00:00:00.000000

``n_tool`` stays the total of identifiers found in a tool result, so old rows and old readers keep
working. ``n_tool_read``, ``n_tool_search`` and ``n_tool_other`` split it (read: a reading tool
returned the content; search: only seen in search or listing output; other: any other tool). They
are NULL on rows written before this revision, which reads as "not recorded before this version"
(a 0 would claim that none of them were read). ``delegate_chat`` marks rows of a delegate chat
(the sticky flag on the chat node), so interview chats can be told from ordinary work; it
defaults to FALSE. PostgreSQL only; a no-op elsewhere.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "022"
down_revision = "021"
branch_labels = None
depends_on = None

_SPLIT = ("n_tool_read", "n_tool_search", "n_tool_other")


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        logger.info("Skipping turn grounding split columns: PostgreSQL only")
        return
    for column in _SPLIT:
        op.execute(text(f"ALTER TABLE turn_grounding ADD COLUMN IF NOT EXISTS {column} INTEGER"))
    op.execute(
        text("ALTER TABLE turn_grounding ADD COLUMN IF NOT EXISTS delegate_chat BOOLEAN NOT NULL DEFAULT FALSE")
    )


def downgrade() -> None:
    for column in _SPLIT + ("delegate_chat",):
        op.execute(text(f"ALTER TABLE turn_grounding DROP COLUMN IF EXISTS {column}"))
