"""Retire the unused DAG memory inbox when it holds no history or dependencies."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.console.database.console_db_engine import DROP_EMPTY_DAG_MEMORY_ADMISSIONS

revision: str = "0015_drop_empty_dag_memory"
down_revision: str | Sequence[str] | None = "0014_drop_broker_settings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Preserve historical admissions and any references to them."""
    op.execute(DROP_EMPTY_DAG_MEMORY_ADMISSIONS)


def downgrade() -> None:
    """Restore the table and indexes from revision 0007 unless they were retained."""
    if not op.get_context().as_sql and sa.inspect(op.get_bind()).has_table("dag_memory_admissions"):
        return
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
