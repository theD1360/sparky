"""Grounding rows: whether the chat was clean through the turn, and partial (resumed) turns

Revision ID: 021
Revises: 020
Create Date: 2026-12-11 01:00:00.000000

``clean_chat``: nothing outside ran in the chat up to and including the turn (the notion
``reflect`` uses, fail-closed); paths of ungrounded identifiers are shown to the model only from
such rows. ``partial``: a resumed approval turn, of which only the later messages were seen; it
is left out of the rates. Both default to FALSE, so a row written before this revision is
neither clean nor counted as complete evidence of anything. PostgreSQL only.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "021"
down_revision = "020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        logger.info("Skipping turn grounding columns: PostgreSQL only")
        return
    for column in ("clean_chat", "partial"):
        op.execute(
            text(f"ALTER TABLE turn_grounding ADD COLUMN IF NOT EXISTS {column} BOOLEAN NOT NULL DEFAULT FALSE")
        )


def downgrade() -> None:
    for column in ("clean_chat", "partial"):
        op.execute(text(f"ALTER TABLE turn_grounding DROP COLUMN IF EXISTS {column}"))
