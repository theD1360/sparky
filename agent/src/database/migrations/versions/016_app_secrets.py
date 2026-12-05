"""Generated application secrets (JWT signing key)

Revision ID: 016
Revises: 015
Create Date: 2026-12-07 00:00:00.000000

``app_secrets``: name -> value. Holds the JWT signing secret generated when
``JWT_SECRET_KEY`` is not configured, so the server and every worker share it
across restarts. The service also creates this table on demand
(``services.secret_store``) because it is needed before migrations can run.
"""

from alembic import op
from sqlalchemy import text

revision = "016"
down_revision = "015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        text(
            "CREATE TABLE IF NOT EXISTS app_secrets ("
            "name TEXT PRIMARY KEY, "
            "value TEXT NOT NULL, "
            "created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
    )


def downgrade() -> None:
    op.execute(text("DROP TABLE IF EXISTS app_secrets"))
