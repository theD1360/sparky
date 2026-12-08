"""Team knowledge: notes a team shares with its members

Revision ID: 031
Revises: 030
Create Date: 2027-01-02 00:00:00.000000

* ``kg_nodes.team_id`` (nullable, FK ``teams`` ON DELETE CASCADE, indexed). A node with a team is a
  TEAM NOTE: namespace ``domain``, ``node_type = 'team_note'``, and ``user_id = 'team:<team_id>'``
  (a fixed owner that is never a real user id). The author lives in ``provenance.author_id``.
  Because no user id ever equals that owner, every existing private-scope predicate
  (``user_id = :user_id``) and every shared-scope predicate (``user_id IS NULL``) leaves team notes
  out by construction; they are read only through the explicit ``team_id IN (members' teams)``
  clause. Deleting a user therefore keeps the notes they wrote.
* CHECKs: a team note is always ``domain`` (persona and self nodes can never carry a team) and
  always owned by ``team:<team_id>``; the ``team:`` owner is only valid with a team.
* Triggers: ``team_id`` never changes after insert, and a ``kg_edges`` row may only connect two
  nodes of the SAME team (or two nodes of none): a team note is never linked to a private or shared
  node or to another team's note.

PostgreSQL only; a no-op elsewhere.
"""

import logging

from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "031"
down_revision = "030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        logger.info("Skipping team knowledge: PostgreSQL only")
        return
    op.execute(
        text("ALTER TABLE kg_nodes ADD COLUMN IF NOT EXISTS team_id VARCHAR REFERENCES teams(id) ON DELETE CASCADE")
    )
    op.execute(text("CREATE INDEX IF NOT EXISTS idx_kg_nodes_team ON kg_nodes (team_id) WHERE team_id IS NOT NULL"))
    op.execute(text("ALTER TABLE kg_nodes DROP CONSTRAINT IF EXISTS ck_kg_nodes_team_domain_only"))
    op.execute(
        text(
            "ALTER TABLE kg_nodes ADD CONSTRAINT ck_kg_nodes_team_domain_only CHECK ("
            "team_id IS NULL OR (namespace = 'domain'::kg_namespace "
            "AND COALESCE(user_id = 'team:' || team_id, false)))"
        )
    )
    op.execute(text("ALTER TABLE kg_nodes DROP CONSTRAINT IF EXISTS ck_kg_nodes_team_owner_needs_team"))
    op.execute(
        text(
            "ALTER TABLE kg_nodes ADD CONSTRAINT ck_kg_nodes_team_owner_needs_team CHECK ("
            "user_id IS NULL OR user_id NOT LIKE 'team:%' OR team_id IS NOT NULL)"
        )
    )
    op.execute(
        text(
            """
            CREATE OR REPLACE FUNCTION kg_nodes_team_immutable() RETURNS trigger AS $$
            BEGIN
                IF NEW.team_id IS DISTINCT FROM OLD.team_id THEN
                    RAISE EXCEPTION 'kg_nodes.team_id cannot change';
                END IF;
                RETURN NEW;
            END $$ LANGUAGE plpgsql
            """
        )
    )
    op.execute(text("DROP TRIGGER IF EXISTS trg_kg_nodes_team_immutable ON kg_nodes"))
    op.execute(
        text(
            "CREATE TRIGGER trg_kg_nodes_team_immutable BEFORE UPDATE OF team_id ON kg_nodes "
            "FOR EACH ROW EXECUTE FUNCTION kg_nodes_team_immutable()"
        )
    )
    op.execute(
        text(
            """
            CREATE OR REPLACE FUNCTION kg_edges_team_guard() RETURNS trigger AS $$
            DECLARE a VARCHAR; b VARCHAR;
            BEGIN
                SELECT team_id INTO a FROM kg_nodes WHERE id = NEW.source_id;
                SELECT team_id INTO b FROM kg_nodes WHERE id = NEW.target_id;
                IF a IS DISTINCT FROM b THEN
                    RAISE EXCEPTION 'a kg_edge may not connect a team note to a node outside its team';
                END IF;
                RETURN NEW;
            END $$ LANGUAGE plpgsql
            """
        )
    )
    op.execute(text("DROP TRIGGER IF EXISTS trg_kg_edges_team_guard ON kg_edges"))
    op.execute(
        text(
            "CREATE TRIGGER trg_kg_edges_team_guard BEFORE INSERT OR UPDATE OF source_id, target_id ON kg_edges "
            "FOR EACH ROW EXECUTE FUNCTION kg_edges_team_guard()"
        )
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(text("DROP TRIGGER IF EXISTS trg_kg_edges_team_guard ON kg_edges"))
    op.execute(text("DROP FUNCTION IF EXISTS kg_edges_team_guard()"))
    op.execute(text("DROP TRIGGER IF EXISTS trg_kg_nodes_team_immutable ON kg_nodes"))
    op.execute(text("DROP FUNCTION IF EXISTS kg_nodes_team_immutable()"))
    op.execute(text("DELETE FROM kg_nodes WHERE team_id IS NOT NULL"))
    op.execute(text("ALTER TABLE kg_nodes DROP CONSTRAINT IF EXISTS ck_kg_nodes_team_owner_needs_team"))
    op.execute(text("ALTER TABLE kg_nodes DROP CONSTRAINT IF EXISTS ck_kg_nodes_team_domain_only"))
    op.execute(text("DROP INDEX IF EXISTS idx_kg_nodes_team"))
    op.execute(text("ALTER TABLE kg_nodes DROP COLUMN IF EXISTS team_id"))
