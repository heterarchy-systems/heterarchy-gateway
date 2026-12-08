"""Add the optional native Organization identity to schedule team targets.

Revision ID: 0006_schedule_native_org
Revises: 0005_org_autonomous_schedules
Create Date: 2026-12-09 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0006_schedule_native_org"
down_revision: str | Sequence[str] | None = "0005_org_autonomous_schedules"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add nullable schedules.organization_id; existing rows keep NULL (legacy or no team)."""
    as_sql = op.get_context().as_sql
    bind = None if as_sql else op.get_bind()
    inspector = None if bind is None else sa.inspect(bind)
    existing_tables: set[str] = set(inspector.get_table_names()) if inspector is not None else set()
    schedule_columns = (
        {column["name"] for column in inspector.get_columns("schedules")}
        if inspector is not None and "schedules" in existing_tables
        else set()
    )
    if "organization_id" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column("organization_id", sa.String(length=128), nullable=True),
        )


def downgrade() -> None:
    """Drop schedules.organization_id for 0005 rollback parity."""
    op.drop_column("schedules", "organization_id")
