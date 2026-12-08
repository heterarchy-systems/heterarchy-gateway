"""Add organization autonomous schedule metadata, approval gate columns, and occurrence summaries.

Revision ID: 0005_org_autonomous_schedules
Revises: 0004_schema_cleanup
Create Date: 2026-12-08 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005_org_autonomous_schedules"
down_revision: str | Sequence[str] | None = "0004_schema_cleanup"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add team binding, differential approval gate, and occurrence result summary columns."""
    as_sql = op.get_context().as_sql
    bind = None if as_sql else op.get_bind()
    inspector = None if bind is None else sa.inspect(bind)
    existing_tables: set[str] = set(inspector.get_table_names()) if inspector is not None else set()

    schedule_columns = (
        {column["name"] for column in inspector.get_columns("schedules")}
        if inspector is not None and "schedules" in existing_tables
        else set()
    )
    if "team_id" not in schedule_columns:
        op.add_column("schedules", sa.Column("team_id", sa.String(length=128), nullable=True))
    if "team_name" not in schedule_columns:
        op.add_column("schedules", sa.Column("team_name", sa.String(length=255), nullable=True))
    if "created_by_kind" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column(
                "created_by_kind",
                sa.String(length=32),
                nullable=False,
                server_default=sa.text("'user'"),
            ),
        )
        op.alter_column("schedules", "created_by_kind", server_default=None)
    if "source_session_id" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column("source_session_id", sa.String(length=160), nullable=True),
        )
    if "approval_state" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column(
                "approval_state",
                sa.String(length=32),
                nullable=False,
                server_default=sa.text("'approved'"),
            ),
        )
        op.alter_column("schedules", "approval_state", server_default=None)
    if "escalation_reason" not in schedule_columns:
        op.add_column("schedules", sa.Column("escalation_reason", sa.Text(), nullable=True))
    if "inject_prior_summary" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column(
                "inject_prior_summary",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("true"),
            ),
        )
        op.alter_column("schedules", "inject_prior_summary", server_default=None)
    if "updated_at_ms" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column(
                "updated_at_ms",
                sa.BigInteger(),
                nullable=False,
                server_default=sa.text("0"),
            ),
        )
        op.execute(
            sa.text("UPDATE schedules SET updated_at_ms = created_at_ms WHERE updated_at_ms = 0")
        )
        op.alter_column("schedules", "updated_at_ms", server_default=None)

    schedule_indexes = (
        {index["name"] for index in inspector.get_indexes("schedules") if index["name"] is not None}
        if inspector is not None and "schedules" in existing_tables
        else set()
    )
    if "ix_schedules_team_id" not in schedule_indexes:
        op.create_index(
            "ix_schedules_team_id",
            "schedules",
            ["team_id"],
            unique=False,
        )

    occurrence_columns = (
        {column["name"] for column in inspector.get_columns("scheduled_occurrences")}
        if inspector is not None and "scheduled_occurrences" in existing_tables
        else set()
    )
    if "result_summary" not in occurrence_columns:
        op.add_column(
            "scheduled_occurrences",
            sa.Column("result_summary", sa.Text(), nullable=True),
        )


def downgrade() -> None:
    """Drop organization autonomous schedule columns and index for 0004 rollback parity."""
    op.drop_column("scheduled_occurrences", "result_summary")
    op.drop_index("ix_schedules_team_id", table_name="schedules")
    op.drop_column("schedules", "updated_at_ms")
    op.drop_column("schedules", "inject_prior_summary")
    op.drop_column("schedules", "escalation_reason")
    op.drop_column("schedules", "approval_state")
    op.drop_column("schedules", "source_session_id")
    op.drop_column("schedules", "created_by_kind")
    op.drop_column("schedules", "team_name")
    op.drop_column("schedules", "team_id")
