"""Persist operator-reviewed MCP tool pins in the Console catalog.

Revision ID: 0011_console_mcp_reviewed_tool_pins
Revises: 0010_schedule_liveness_and_deadman
Create Date: 2026-12-20 02:57:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0011_console_mcp_reviewed_tool_pins"
down_revision: str | Sequence[str] | None = "0010_schedule_liveness_and_deadman"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _existing_console_mcp_columns() -> set[str]:
    if op.get_context().as_sql:
        return set()
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "console_mcp_servers" not in set(inspector.get_table_names()):
        return set()
    return {str(column["name"]) for column in inspector.get_columns("console_mcp_servers")}


def upgrade() -> None:
    """Add an empty-by-default JSONB pin list without modifying existing registrations."""
    if "pinned_tools_json" not in _existing_console_mcp_columns():
        op.add_column(
            "console_mcp_servers",
            sa.Column(
                "pinned_tools_json",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
        )


def downgrade() -> None:
    """Drop reviewed MCP pins. Existing registrations remain, with pins removed."""
    if op.get_context().as_sql or "pinned_tools_json" in _existing_console_mcp_columns():
        op.drop_column("console_mcp_servers", "pinned_tools_json")
