"""Durable schedule configuration, executor receipts, and terminal chat receipts.
Revision ID: 0002_scheduled_occurrences
Revises: 0001_initial_console
Create Date: 2026-11-30 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002_scheduled_occurrences"
down_revision: str | Sequence[str] | None = "0001_initial_console"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    """Create immutable schedule intents, occurrence journal, and chat source receipts."""
    op.create_table(
        "schedule_configs",
        sa.Column("schedule_id", sa.String(length=128), nullable=False),
        sa.Column("trigger_json", sa.Text(), nullable=False),
        sa.Column("action_json", sa.Text(), nullable=False),
        sa.Column("skill_ids_json", _JSON_TYPE, nullable=False),
        sa.Column("package_skill_ids_json", _JSON_TYPE, nullable=False),
        sa.Column("next_run_at_ms", sa.BigInteger(), nullable=True),
        sa.Column("admission_revision", sa.BigInteger(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("schedule_id"),
    )
    op.create_index(
        "ix_schedule_configs_next_run_at_ms",
        "schedule_configs",
        ["next_run_at_ms"],
        unique=False,
    )
    op.create_table(
        "scheduled_occurrences",
        sa.Column("occurrence_id", sa.String(length=128), nullable=False),
        sa.Column("schedule_id", sa.String(length=128), nullable=False),
        sa.Column("trigger_key", sa.String(length=180), nullable=False),
        sa.Column("action_json", sa.Text(), nullable=False),
        sa.Column("workspace_id", sa.String(length=160), nullable=True),
        sa.Column("workspace_name", sa.String(length=255), nullable=False),
        sa.Column("prompt_text", sa.Text(), nullable=False),
        sa.Column("skill_ids_json", _JSON_TYPE, nullable=False),
        sa.Column("execution_kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("due_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("executor_id", sa.String(length=64), nullable=True),
        sa.Column("claim_token", sa.String(length=64), nullable=True),
        sa.Column("dispatch_started_at_ms", sa.BigInteger(), nullable=True),
        sa.Column("execution_id", sa.String(length=255), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("occurrence_id"),
        sa.UniqueConstraint(
            "schedule_id",
            "trigger_key",
            name="uq_schedule_occurrence_trigger",
        ),
    )
    op.create_index(
        "ix_schedule_occurrences_status_due",
        "scheduled_occurrences",
        ["status", "due_at_ms"],
        unique=False,
    )
    op.create_index(
        "ix_schedule_occurrences_schedule_created",
        "scheduled_occurrences",
        ["schedule_id", "created_at_ms"],
        unique=False,
    )
    op.create_table(
        "console_chat_turn_receipts",
        sa.Column("turn_id", sa.String(length=128), nullable=False),
        sa.Column("thread_id", sa.String(length=200), nullable=False),
        sa.Column("workspace_id", sa.String(length=160), nullable=True),
        sa.Column("execution_status", sa.String(length=32), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("turn_id"),
    )
    op.create_index(
        "ix_console_chat_turn_receipts_thread_id",
        "console_chat_turn_receipts",
        ["thread_id"],
        unique=False,
    )


def downgrade() -> None:
    """Remove schedule and chat receipt tables in dependency-free reverse order."""
    op.drop_index(
        "ix_console_chat_turn_receipts_thread_id",
        table_name="console_chat_turn_receipts",
    )
    op.drop_table("console_chat_turn_receipts")
    op.drop_index(
        "ix_schedule_occurrences_schedule_created",
        table_name="scheduled_occurrences",
    )
    op.drop_index(
        "ix_schedule_occurrences_status_due",
        table_name="scheduled_occurrences",
    )
    op.drop_table("scheduled_occurrences")
    op.drop_index(
        "ix_schedule_configs_next_run_at_ms",
        table_name="schedule_configs",
    )
    op.drop_table("schedule_configs")
