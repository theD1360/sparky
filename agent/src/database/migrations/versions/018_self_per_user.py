"""Make the self-model per user

Revision ID: 018
Revises: 017
Create Date: 2026-12-09 00:00:00.000000

Self nodes (``kg_nodes.namespace = 'self'``) used to be global (``user_id`` NULL,
one Sparky for everybody). They now belong to one user. Each existing node is
assigned to

1. ``provenance.self.text_author_user_id`` (the user whose wording the node
   carries), else
2. the first user that contributed evidence, else
3. the only user, when exactly one user exists,

and deleted when none of that applies (nobody to own it). The provenance is
converted to the per-user shape: contributions of other users are dropped
(their threads are not the owner's), the contribution ``user_id`` goes away,
``reflected`` is added (False: nothing existing was authored as a reflection) and
the admin-author keys (``text_author_*``) are removed. A partial index serves the
per-user self queries. PostgreSQL only; a no-op on other dialects.
"""

import json
import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "018"
down_revision = "017"
branch_labels = None
depends_on = None

_OLD_KEYS = ("text_author_user_id", "text_author_is_admin", "text_explicit")


def upgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        logger.info("Skipping per-user self-model: PostgreSQL only")
        return
    users = [r[0] for r in connection.execute(text("SELECT id FROM users")).all()]
    users = [str(u) for u in users]
    rows = connection.execute(
        text(
            "SELECT id, provenance FROM kg_nodes "
            "WHERE namespace = CAST('self' AS kg_namespace) AND user_id IS NULL"
        )
    ).all()
    assigned = deleted = 0
    for node_id, prov in rows:
        prov = prov if isinstance(prov, dict) else {}
        section = prov.get("self") if isinstance(prov.get("self"), dict) else {}
        contribs = [c for c in (section.get("contribs") or []) if isinstance(c, dict)]
        owner = section.get("text_author_user_id")
        if not owner:
            owner = next((c.get("user_id") for c in contribs if c.get("user_id")), None)
        if not owner and len(users) == 1:
            owner = users[0]
        if not owner:
            connection.execute(text("DELETE FROM kg_nodes WHERE id = :id"), {"id": node_id})
            deleted += 1
            continue
        owner = str(owner)
        mine = [
            {
                "thread_id": c.get("thread_id"),
                "explicit": bool(c.get("explicit")),
                "reflected": False,
            }
            for c in contribs
            if str(c.get("user_id") or owner) == owner
        ]
        new_section = {k: v for k, v in section.items() if k not in _OLD_KEYS}
        new_section["contribs"] = mine
        new_section.setdefault("verified", False)
        connection.execute(
            text(
                "UPDATE kg_nodes SET user_id = :owner, "
                "provenance = CAST(:p AS jsonb) WHERE id = :id"
            ),
            {"owner": owner, "p": json.dumps({**prov, "self": new_section}), "id": node_id},
        )
        assigned += 1
    logger.info("self-model per user: %d node(s) assigned, %d deleted", assigned, deleted)
    op.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_kg_self_user ON kg_nodes (user_id) "
            "WHERE namespace = CAST('self' AS kg_namespace)"
        )
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        return
    op.execute(text("DROP INDEX IF EXISTS idx_kg_self_user"))
    # Global again; the wording-author keys cannot be recovered, so the old gate
    # leaves such nodes inactive until an admin restates them.
    op.execute(
        text(
            "UPDATE kg_nodes SET user_id = NULL "
            "WHERE namespace = CAST('self' AS kg_namespace)"
        )
    )
