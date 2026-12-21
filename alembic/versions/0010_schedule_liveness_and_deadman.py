"""Add schedule liveness, circuit breaker, dead-man switch, and safe_mode_tick columns.

Revision ID: 0010_schedule_liveness_and_deadman
Revises: 0009_record_folders_and_schedule_organizer
Create Date: 2026-12-19 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0010_schedule_liveness_and_deadman"
down_revision: str | Sequence[str] | None = "0009_record_folders_and_schedule_organizer"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_columns(*, inspector: sa.Inspector | None, table: str, tables: set[str]) -> set[str]:
    """Return existing column names of a table, or an empty set in offline/missing cases.

    Args:
        inspector: Optional live schema inspector.
        table: Target table name.
        tables: Existing table names.
    Return:
        Set of existing column names.
    """
    if inspector is None or table not in tables:
        return set()
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade() -> None:
    """Add schedule liveness policy/counter columns and occurrence safe_mode_tick."""
    as_sql = op.get_context().as_sql
    bind = None if as_sql else op.get_bind()
    inspector = None if bind is None else sa.inspect(bind)
    tables: set[str] = set(inspector.get_table_names()) if inspector is not None else set()

    schedule_columns = _existing_columns(inspector=inspector, table="schedules", tables=tables)
    if "on_parked" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column("on_parked", sa.String(length=32), nullable=False, server_default="skip"),
        )
    if "last_healthy_at_ms" not in schedule_columns:
        op.add_column("schedules", sa.Column("last_healthy_at_ms", sa.BigInteger(), nullable=True))
    if "deadman_alerted_at_ms" not in schedule_columns:
        op.add_column(
            "schedules", sa.Column("deadman_alerted_at_ms", sa.BigInteger(), nullable=True)
        )
    if "consecutive_failures" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column("consecutive_failures", sa.BigInteger(), nullable=False, server_default="0"),
        )
    if "consecutive_degraded_count" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column(
                "consecutive_degraded_count", sa.BigInteger(), nullable=False, server_default="0"
            ),
        )
    if "max_consecutive_failures" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column(
                "max_consecutive_failures", sa.BigInteger(), nullable=False, server_default="3"
            ),
        )
    if "circuit_open_at_ms" not in schedule_columns:
        op.add_column("schedules", sa.Column("circuit_open_at_ms", sa.BigInteger(), nullable=True))
    if "max_tick_duration_seconds" not in schedule_columns:
        op.add_column(
            "schedules", sa.Column("max_tick_duration_seconds", sa.BigInteger(), nullable=True)
        )
    if "forced_full_audit_every_k" not in schedule_columns:
        op.add_column(
            "schedules", sa.Column("forced_full_audit_every_k", sa.Integer(), nullable=True)
        )
    if "tier0_tick_count" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column("tier0_tick_count", sa.Integer(), nullable=False, server_default="0"),
        )
    if "tier0_scout_miss_count" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column("tier0_scout_miss_count", sa.Integer(), nullable=False, server_default="0"),
        )
    if "tier0_state_json" not in schedule_columns:
        op.add_column("schedules", sa.Column("tier0_state_json", postgresql.JSONB(), nullable=True))

    occurrence_columns = _existing_columns(
        inspector=inspector, table="scheduled_occurrences", tables=tables
    )
    if "safe_mode_tick" not in occurrence_columns:
        op.add_column(
            "scheduled_occurrences",
            sa.Column(
                "safe_mode_tick", sa.Boolean(), nullable=False, server_default=sa.text("false")
            ),
        )


def downgrade() -> None:
    """Drop schedule liveness columns and occurrence safe_mode_tick."""
    op.drop_column("scheduled_occurrences", "safe_mode_tick")
    for column_name in (
        "tier0_state_json",
        "tier0_scout_miss_count",
        "tier0_tick_count",
        "forced_full_audit_every_k",
        "max_tick_duration_seconds",
        "circuit_open_at_ms",
        "max_consecutive_failures",
        "consecutive_degraded_count",
        "consecutive_failures",
        "deadman_alerted_at_ms",
        "last_healthy_at_ms",
        "on_parked",
    ):
        op.drop_column("schedules", column_name)
