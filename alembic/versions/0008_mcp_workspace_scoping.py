"""Add global vs workspace scope columns to console_mcp_servers.

Revision ID: 0008_mcp_workspace_scoping
Revises: 0007_wave2_memory_and_mcp_registry
Create Date: 2026-12-14 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0008_mcp_workspace_scoping"
down_revision: str | Sequence[str] | None = "0007_wave2_memory_and_mcp_registry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add scope and workspace_ids_json to console_mcp_servers idempotently."""
    as_sql = op.get_context().as_sql
    bind = None if as_sql else op.get_bind()
    inspector = None if bind is None else sa.inspect(bind)
    existing_tables: set[str] = set(inspector.get_table_names()) if inspector is not None else set()
    mcp_columns = (
        {column["name"] for column in inspector.get_columns("console_mcp_servers")}
        if inspector is not None and "console_mcp_servers" in existing_tables
        else set()
    )
    if "scope" not in mcp_columns:
        op.add_column(
            "console_mcp_servers",
            sa.Column(
                "scope",
                sa.String(length=16),
                nullable=False,
                server_default=sa.text("'global'"),
            ),
        )
    if "workspace_ids_json" not in mcp_columns:
        op.add_column(
            "console_mcp_servers",
            sa.Column(
                "workspace_ids_json",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
        )


def downgrade() -> None:
    """Drop scope and workspace_ids_json from console_mcp_servers for 0007 parity."""
    op.drop_column("console_mcp_servers", "workspace_ids_json")
    op.drop_column("console_mcp_servers", "scope")
