"""Drop the broker_settings table.

Revision ID: 0014_drop_broker_settings
Revises: 0013_drop_item_metadata_soft_delete
Create Date: 2026-12-28 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0014_drop_broker_settings"
down_revision: str | Sequence[str] | None = "0013_drop_item_metadata_soft_delete"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop broker_settings; the startup convergence may have dropped it already."""
    op.execute(sa.text("DROP TABLE IF EXISTS broker_settings"))


def downgrade() -> None:
    """Restore an empty broker_settings table."""
    op.create_table(
        "broker_settings",
        sa.Column("settings_id", sa.Integer(), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("broker_address", sa.String(length=255), nullable=False),
        sa.Column("operations_address", sa.String(length=255), nullable=False),
        sa.Column("cluster_nodes_json", sa.Text(), nullable=False),
        sa.Column("quorum_size", sa.Integer(), nullable=False),
        sa.Column("fencing_epoch", sa.Integer(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("settings_id = 1", name="ck_broker_settings_singleton"),
        sa.PrimaryKeyConstraint("settings_id"),
        if_not_exists=True,
    )
