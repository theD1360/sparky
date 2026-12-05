"""Durable MCP-taint marker for the self-model and text-author backfill

Revision ID: 015
Revises: 014
Create Date: 2026-12-06 00:00:00.000000

* ``kg_self_tainted_threads``: one row per thread that ever carried an
  MCP-sourced turn. Such threads never contribute self-model evidence. This
  replaces a Redis key with a TTL (fail open once it expired).
* Backfill: self nodes written before text ownership existed have no
  ``provenance.self.text_author_*``. Where every contribution came from ONE user,
  that user wrote the text, so record them as its author (admin flag from the
  current roles). Nodes with several contributors are left without an author:
  the gate treats them as inactive until an admin re-states them.

PostgreSQL only; a no-op on other dialects.
"""

import json
import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "015"
down_revision = "014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        logger.info("Skipping self taint table: PostgreSQL only")
        return
    op.execute(
        text(
            "CREATE TABLE IF NOT EXISTS kg_self_tainted_threads ("
            "thread_id TEXT PRIMARY KEY, "
            "source TEXT NOT NULL DEFAULT 'mcp', "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
    )
    rows = connection.execute(
        text(
            "SELECT id, provenance FROM kg_nodes "
            "WHERE namespace = CAST('self' AS kg_namespace)"
        )
    ).all()
    admins = {
        r[0]
        for r in connection.execute(
            text("SELECT DISTINCT user_id FROM user_roles WHERE role = 'admin'")
        ).all()
    }
    for node_id, prov in rows:
        prov = prov if isinstance(prov, dict) else {}
        section = prov.get("self")
        if not isinstance(section, dict) or section.get("text_author_user_id"):
            continue
        contribs = [c for c in (section.get("contribs") or []) if isinstance(c, dict)]
        users = {c.get("user_id") for c in contribs if c.get("user_id")}
        if len(users) != 1:
            continue
        (author,) = users
        section = {
            **section,
            "text_author_user_id": author,
            "text_author_is_admin": author in admins,
            "text_explicit": any(c.get("explicit") for c in contribs),
        }
        connection.execute(
            text(
                "UPDATE kg_nodes SET provenance = CAST(:p AS jsonb) WHERE id = :id"
            ),
            {"p": json.dumps({**prov, "self": section}), "id": node_id},
        )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        return
    op.execute(text("DROP TABLE IF EXISTS kg_self_tainted_threads"))
