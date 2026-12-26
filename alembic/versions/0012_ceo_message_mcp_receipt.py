"""Persist verified per-turn MCP execution receipts on CEO Executive Chat messages.

Revision ID: 0012_ceo_message_mcp_receipt
Revises: 0011_console_mcp_reviewed_tool_pins
Create Date: 2026-12-21 19:45:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0012_ceo_message_mcp_receipt"
down_revision: str | Sequence[str] | None = "0011_console_mcp_reviewed_tool_pins"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_ceo_message_columns() -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "organization_ceo_messages" not in set(inspector.get_table_names()):
        return set()
    return {str(column["name"]) for column in inspector.get_columns("organization_ceo_messages")}


def upgrade() -> None:
    """Add nullable JSONB mcp_receipt_json column to organization_ceo_messages."""
    if "mcp_receipt_json" not in _existing_ceo_message_columns():
        op.add_column(
            "organization_ceo_messages",
            sa.Column(
                "mcp_receipt_json",
                postgresql.JSONB(),
                nullable=True,
            ),
        )


def downgrade() -> None:
    """Drop nullable mcp_receipt_json column from organization_ceo_messages."""
    if op.get_context().as_sql or "mcp_receipt_json" in _existing_ceo_message_columns():
        op.drop_column("organization_ceo_messages", "mcp_receipt_json")
