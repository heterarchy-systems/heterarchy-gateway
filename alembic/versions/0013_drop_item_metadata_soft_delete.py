"""Drop soft-delete is_deleted column from console_item_metadata and purge tombstones.

Revision ID: 0013_drop_item_metadata_soft_delete
Revises: 0012_ceo_message_mcp_receipt
Create Date: 2026-12-21 23:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0013_drop_item_metadata_soft_delete"
down_revision: str | Sequence[str] | None = "0012_ceo_message_mcp_receipt"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_item_metadata_columns() -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "console_item_metadata" not in set(inspector.get_table_names()):
        return set()
    return {str(column["name"]) for column in inspector.get_columns("console_item_metadata")}


def upgrade() -> None:
    """Hard-delete soft-deleted rows and drop console_item_metadata.is_deleted."""
    if op.get_context().as_sql or "is_deleted" in _existing_item_metadata_columns():
        op.execute("DELETE FROM console_item_metadata WHERE is_deleted = true")
        op.drop_column("console_item_metadata", "is_deleted")


def downgrade() -> None:
    """Restore console_item_metadata.is_deleted boolean column."""
    if op.get_context().as_sql or "is_deleted" not in _existing_item_metadata_columns():
        op.add_column(
            "console_item_metadata",
            sa.Column(
                "is_deleted",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )
        op.alter_column("console_item_metadata", "is_deleted", server_default=None)
