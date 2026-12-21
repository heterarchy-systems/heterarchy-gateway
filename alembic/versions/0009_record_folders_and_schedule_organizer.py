"""Add record folders, item folder assignment, and schedule organizer columns.

Revision ID: 0009_record_folders_and_schedule_organizer
Revises: 0008_mcp_workspace_scoping
Create Date: 2026-12-17 15:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0009_record_folders_and_schedule_organizer"
down_revision: str | Sequence[str] | None = "0008_mcp_workspace_scoping"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEDULE_ORGANIZER_COLUMNS: tuple[tuple[str, int], ...] = (
    ("organizer_profile_id", 128),
    ("organizer_name", 255),
    ("organizer_role", 128),
)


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


def _existing_indexes(*, inspector: sa.Inspector | None, table: str, tables: set[str]) -> set[str]:
    """Return existing index names of a table, or an empty set in offline/missing cases.

    Args:
        inspector: Optional live schema inspector.
        table: Target table name.
        tables: Existing table names.
    Return:
        Set of existing index names.
    """
    if inspector is None or table not in tables:
        return set()
    return {index["name"] for index in inspector.get_indexes(table) if index["name"] is not None}


def upgrade() -> None:
    """Create folders, presets, CEO messages, and folder/organizer columns idempotently."""
    as_sql = op.get_context().as_sql
    bind = None if as_sql else op.get_bind()
    inspector = None if bind is None else sa.inspect(bind)
    tables: set[str] = set(inspector.get_table_names()) if inspector is not None else set()
    if "team_presets" not in tables:
        op.create_table(
            "team_presets",
            sa.Column("preset_id", sa.String(length=128), primary_key=True),
            sa.Column("display_name", sa.String(length=255), nullable=False),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("members_json", postgresql.JSONB(), nullable=False),
            sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        )
        op.create_index("ix_team_presets_updated_at_ms", "team_presets", ["updated_at_ms"])
    if "organization_presets" not in tables:
        op.create_table(
            "organization_presets",
            sa.Column("preset_id", sa.String(length=128), primary_key=True),
            sa.Column("display_name", sa.String(length=255), nullable=False),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("organization_purpose", sa.Text(), nullable=False),
            sa.Column("orchestrator_json", postgresql.JSONB(), nullable=False),
            sa.Column("teams_json", postgresql.JSONB(), nullable=False),
            sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        )
        op.create_index(
            "ix_organization_presets_updated_at_ms",
            "organization_presets",
            ["updated_at_ms"],
        )
    if "organization_ceo_messages" not in tables:
        op.create_table(
            "organization_ceo_messages",
            sa.Column("message_id", sa.String(length=128), primary_key=True),
            sa.Column("organization_id", sa.String(length=128), nullable=False),
            sa.Column("role", sa.String(length=16), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("author_label", sa.String(length=128), nullable=False),
            sa.Column("model_receipt", sa.String(length=255), nullable=True),
            sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        )
        op.create_index(
            "ix_org_ceo_messages_org_created",
            "organization_ceo_messages",
            ["organization_id", "created_at_ms"],
        )
        op.create_index(
            "ix_organization_ceo_messages_organization_id",
            "organization_ceo_messages",
            ["organization_id"],
        )
        op.create_index(
            "ix_organization_ceo_messages_created_at_ms",
            "organization_ceo_messages",
            ["created_at_ms"],
        )
    if "console_item_folders" not in tables:
        op.create_table(
            "console_item_folders",
            sa.Column("folder_id", sa.String(length=64), primary_key=True),
            sa.Column("item_kind", sa.String(length=32), nullable=False),
            sa.Column("workspace_id", sa.String(length=160), nullable=True),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
            sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        )
        op.create_index(
            "ix_console_item_folders_kind_workspace",
            "console_item_folders",
            ["item_kind", "workspace_id"],
        )
    meta_columns = _existing_columns(
        inspector=inspector, table="console_item_metadata", tables=tables
    )
    if "folder_id" not in meta_columns:
        op.add_column(
            "console_item_metadata", sa.Column("folder_id", sa.String(length=64), nullable=True)
        )
    meta_indexes = _existing_indexes(
        inspector=inspector, table="console_item_metadata", tables=tables
    )
    if "ix_console_item_metadata_folder_id" not in meta_indexes:
        op.create_index(
            "ix_console_item_metadata_folder_id", "console_item_metadata", ["folder_id"]
        )
    schedule_columns = _existing_columns(inspector=inspector, table="schedules", tables=tables)
    for column_name, length in _SCHEDULE_ORGANIZER_COLUMNS:
        if column_name not in schedule_columns:
            op.add_column(
                "schedules", sa.Column(column_name, sa.String(length=length), nullable=True)
            )


def downgrade() -> None:
    """Drop presets, CEO messages, record folders, folder assignment, and organizer columns."""
    as_sql = op.get_context().as_sql
    bind = None if as_sql else op.get_bind()
    inspector = None if bind is None else sa.inspect(bind)
    tables: set[str] = set(inspector.get_table_names()) if inspector is not None else set()
    for column_name, _length in _SCHEDULE_ORGANIZER_COLUMNS:
        op.drop_column("schedules", column_name)
    meta_indexes = _existing_indexes(
        inspector=inspector, table="console_item_metadata", tables=tables
    )
    if inspector is None or "ix_console_item_metadata_folder_id" in meta_indexes:
        op.drop_index("ix_console_item_metadata_folder_id", table_name="console_item_metadata")
    op.drop_column("console_item_metadata", "folder_id")
    op.drop_index("ix_console_item_folders_kind_workspace", table_name="console_item_folders")
    op.drop_table("console_item_folders")
    if inspector is None or "organization_ceo_messages" in tables:
        op.drop_index(
            "ix_organization_ceo_messages_created_at_ms",
            table_name="organization_ceo_messages",
        )
        op.drop_index(
            "ix_organization_ceo_messages_organization_id",
            table_name="organization_ceo_messages",
        )
        op.drop_index("ix_org_ceo_messages_org_created", table_name="organization_ceo_messages")
        op.drop_table("organization_ceo_messages")
    if inspector is None or "organization_presets" in tables:
        op.drop_index("ix_organization_presets_updated_at_ms", table_name="organization_presets")
        op.drop_table("organization_presets")
    if inspector is None or "team_presets" in tables:
        op.drop_index("ix_team_presets_updated_at_ms", table_name="team_presets")
        op.drop_table("team_presets")
