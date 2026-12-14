"""Create Wave 2 G5 dag_memory_admissions and R2 console_mcp_servers tables.

Revision ID: 0007_wave2_memory_and_mcp_registry
Revises: 0006_schedule_native_org
Create Date: 2026-12-14 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0007_wave2_memory_and_mcp_registry"
down_revision: str | Sequence[str] | None = "0006_schedule_native_org"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSONB_TYPE = postgresql.JSONB()


def _existing_table_names() -> set[str]:
    """Return existing database table names when running online Alembic migrations."""
    as_sql = op.get_context().as_sql
    bind = None if as_sql else op.get_bind()
    inspector = None if bind is None else sa.inspect(bind)
    return set(inspector.get_table_names()) if inspector is not None else set()


def upgrade() -> None:
    """Create dag_memory_admissions and console_mcp_servers tables idempotently."""
    existing_tables = _existing_table_names()
    if "dag_memory_admissions" not in existing_tables:
        op.create_table(
            "dag_memory_admissions",
            sa.Column("dag_run_id", sa.String(length=128), nullable=False),
            sa.Column("candidate_slug", sa.String(length=128), nullable=False),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column("disposition", sa.String(length=64), nullable=False),
            sa.Column("idempotency_key", sa.String(length=255), nullable=False),
            sa.Column("content_fingerprint_sha256", sa.String(length=64), nullable=False),
            sa.Column("deferred_decision_id", sa.String(length=128), nullable=True),
            sa.Column("deferred_status", sa.String(length=32), nullable=True),
            sa.Column("rationale", sa.Text(), nullable=False),
            sa.Column("provenance_json", sa.Text(), nullable=False),
            sa.Column("candidate_json", sa.Text(), nullable=False),
            sa.Column("alexandria_receipt_json", sa.Text(), nullable=True),
            sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
            sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
            sa.PrimaryKeyConstraint("dag_run_id", "candidate_slug"),
        )
        op.create_index(
            "ix_dag_memory_admissions_decision_id",
            "dag_memory_admissions",
            ["deferred_decision_id"],
            unique=True,
        )
        op.create_index(
            "ix_dag_memory_admissions_deferred_status",
            "dag_memory_admissions",
            ["disposition", "deferred_status"],
            unique=False,
        )
        op.create_index(
            "ix_dag_memory_admissions_workspace",
            "dag_memory_admissions",
            ["workspace_id", "updated_at_ms"],
            unique=False,
        )

    if "console_mcp_servers" not in existing_tables:
        op.create_table(
            "console_mcp_servers",
            sa.Column("server_id", sa.String(length=64), nullable=False),
            sa.Column("display_name", sa.String(length=160), nullable=False),
            sa.Column("transport", sa.String(length=32), nullable=False),
            sa.Column("command", sa.String(length=512), nullable=True),
            sa.Column("args_json", _JSONB_TYPE, nullable=False),
            sa.Column("url", sa.String(length=1024), nullable=True),
            sa.Column("env_keys_json", _JSONB_TYPE, nullable=False),
            sa.Column("access_class", sa.String(length=32), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
            sa.PrimaryKeyConstraint("server_id"),
        )
        op.create_index(
            "ix_console_mcp_servers_updated_at_ms",
            "console_mcp_servers",
            ["updated_at_ms"],
            unique=False,
        )


def downgrade() -> None:
    """Drop console_mcp_servers and dag_memory_admissions for 0006 rollback parity."""
    op.drop_index("ix_console_mcp_servers_updated_at_ms", table_name="console_mcp_servers")
    op.drop_table("console_mcp_servers")
    op.drop_index("ix_dag_memory_admissions_workspace", table_name="dag_memory_admissions")
    op.drop_index("ix_dag_memory_admissions_deferred_status", table_name="dag_memory_admissions")
    op.drop_index("ix_dag_memory_admissions_decision_id", table_name="dag_memory_admissions")
    op.drop_table("dag_memory_admissions")
