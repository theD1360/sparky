"""Dispatch bookkeeping for scheduled task runs

Revision ID: 013
Revises: 012
Create Date: 2026-12-04 00:00:04.000000

Additive only: ``scheduled_task_runs.last_dispatched_at`` lets the sweep claim a queued
run before re-dispatching it, so several workers do not re-send the same run every sweep.
"""

import sqlalchemy as sa
from alembic import op

revision = "013"
down_revision = "012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "scheduled_task_runs",
        sa.Column("last_dispatched_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("scheduled_task_runs", "last_dispatched_at")
