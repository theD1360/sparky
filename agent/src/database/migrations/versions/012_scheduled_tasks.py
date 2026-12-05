"""Scheduled tasks and their runs

Revision ID: 012
Revises: 011
Create Date: 2026-12-04 00:00:03.000000

Additive only: scheduled_tasks (one row per user-defined schedule) and
scheduled_task_runs (one row per execution; the audit trail of unattended runs).
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "012"
down_revision = "011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    ts = sa.DateTime(timezone=True)

    op.create_table(
        "scheduled_tasks",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("schedule_kind", sa.String(), nullable=False),  # cron | once | interval
        sa.Column("cron_expr", sa.String(), nullable=True),
        sa.Column("run_at", ts, nullable=True),
        sa.Column("interval_seconds", sa.Integer(), nullable=True),
        sa.Column("timezone", sa.String(), nullable=False, server_default="UTC"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column("chat_mode", sa.String(), nullable=False, server_default="fresh"),
        sa.Column("continue_chat_id", sa.String(), nullable=True),
        sa.Column("next_run_at", ts, nullable=True),
        sa.Column("last_run_at", ts, nullable=True),
        sa.Column("last_status", sa.String(), nullable=True),
        sa.Column(
            "consecutive_failures", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("created_at", ts, nullable=False),
        sa.Column("updated_at", ts, nullable=False),
    )
    op.create_index("ix_scheduled_tasks_user_id", "scheduled_tasks", ["user_id"])
    op.create_index(
        "ix_scheduled_tasks_due",
        "scheduled_tasks",
        ["next_run_at"],
        postgresql_where=sa.text("enabled"),
    )

    op.create_table(
        "scheduled_task_runs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "task_id",
            sa.String(),
            sa.ForeignKey("scheduled_tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("scheduled_for", ts, nullable=True),
        sa.Column("started_at", ts, nullable=True),
        sa.Column("finished_at", ts, nullable=True),
        # queued | running | succeeded | failed | timed_out | skipped
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("chat_id", sa.String(), nullable=True),
        sa.Column("error", sa.String(length=2000), nullable=True),
        # scheduled | manual | mcp | agent
        sa.Column("trigger", sa.String(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("bus_task_id", sa.String(), nullable=True),
        # A queued run is not started before this instant (retry back-off).
        sa.Column("not_before", ts, nullable=True),
        sa.Column("created_at", ts, nullable=False),
    )
    op.create_index(
        "ix_scheduled_task_runs_task_started",
        "scheduled_task_runs",
        ["task_id", sa.text("started_at DESC")],
    )
    op.create_index(
        "ix_scheduled_task_runs_user_created",
        "scheduled_task_runs",
        ["user_id", sa.text("created_at DESC")],
    )


def downgrade() -> None:
    op.drop_table("scheduled_task_runs")
    op.drop_table("scheduled_tasks")
