"""Console projects table and item metadata hierarchy/mode columns.

Revision ID: 0003_console_projects_meta
Revises: 0002_scheduled_occurrences
Create Date: 2026-12-04 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003_console_projects_meta"
down_revision: str | Sequence[str] | None = "0002_scheduled_occurrences"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create console_projects and add parent_item_id/execution_mode metadata columns."""
    as_sql = op.get_context().as_sql
    inspector = None if as_sql else sa.inspect(op.get_bind())
    existing_tables: set[str] = set(inspector.get_table_names()) if inspector is not None else set()

    if "console_projects" not in existing_tables:
        op.create_table(
            "console_projects",
            sa.Column("project_id", sa.String(length=128), nullable=False),
            sa.Column("display_name", sa.String(length=255), nullable=False),
            sa.Column("host_path", sa.String(length=1024), nullable=False),
            sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
            sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
            sa.PrimaryKeyConstraint("project_id"),
            sa.UniqueConstraint("host_path", name="console_projects_host_path_key"),
        )
    project_indexes = (
        {
            index["name"]
            for index in inspector.get_indexes("console_projects")
            if index["name"] is not None
        }
        if inspector is not None and "console_projects" in existing_tables
        else set()
    )
    if "ix_console_projects_created_at_ms" not in project_indexes:
        op.create_index(
            "ix_console_projects_created_at_ms",
            "console_projects",
            ["created_at_ms"],
            unique=False,
        )
    if "ix_console_projects_updated_at_ms" not in project_indexes:
        op.create_index(
            "ix_console_projects_updated_at_ms",
            "console_projects",
            ["updated_at_ms"],
            unique=False,
        )

    existing_meta_columns = (
        {column["name"] for column in inspector.get_columns("console_item_metadata")}
        if inspector is not None and "console_item_metadata" in existing_tables
        else set()
    )
    if "parent_item_id" not in existing_meta_columns:
        op.add_column(
            "console_item_metadata",
            sa.Column("parent_item_id", sa.String(length=200), nullable=True),
        )
    if "execution_mode" not in existing_meta_columns:
        op.add_column(
            "console_item_metadata",
            sa.Column("execution_mode", sa.String(length=32), nullable=True),
        )


def downgrade() -> None:
    """Drop added item metadata columns and console_projects table."""
    op.drop_column("console_item_metadata", "execution_mode")
    op.drop_column("console_item_metadata", "parent_item_id")
    op.drop_index("ix_console_projects_updated_at_ms", table_name="console_projects")
    op.drop_index("ix_console_projects_created_at_ms", table_name="console_projects")
    op.drop_table("console_projects")
