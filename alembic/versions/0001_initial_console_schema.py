"""Initial Console PostgreSQL persistence schema.

Revision ID: 0001_initial_console
Revises: None
Create Date: 2026-11-20 00:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001_initial_console"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
_BIGINT_PK_TYPE = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    """Create all Console ORM tables and indexes."""
    op.create_table(
        "hub_meta",
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_table(
        "skill_packages",
        sa.Column("package_id", sa.String(length=128), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("skill_ids", _JSON_TYPE, nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("package_id"),
    )
    op.create_table(
        "schedules",
        sa.Column("schedule_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=160), nullable=True),
        sa.Column("workspace_name", sa.String(length=255), nullable=False),
        sa.Column("prompt_text", sa.Text(), nullable=False),
        sa.Column("cron_expression", sa.String(length=128), nullable=False),
        sa.Column("frequency_label", sa.String(length=128), nullable=False),
        sa.Column("skill_package_id", sa.String(length=128), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("last_run_at_ms", sa.BigInteger(), nullable=True),
        sa.Column("last_run_status", sa.Text(), nullable=True),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("schedule_id"),
    )
    op.create_index("ix_schedules_created_at_ms", "schedules", ["created_at_ms"], unique=False)

    op.create_table(
        "console_item_metadata",
        sa.Column("item_kind", sa.String(length=32), nullable=False),
        sa.Column("item_id", sa.String(length=200), nullable=False),
        sa.Column("workspace_id", sa.String(length=160), nullable=True),
        sa.Column("custom_title", sa.String(length=255), nullable=True),
        sa.Column("is_favorite", sa.Boolean(), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("item_kind", "item_id"),
    )
    op.create_index(
        "ix_console_item_metadata_updated_at_ms",
        "console_item_metadata",
        ["updated_at_ms"],
        unique=False,
    )

    op.create_table(
        "broker_settings",
        sa.Column("settings_id", sa.Integer(), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("broker_address", sa.String(length=255), nullable=False),
        sa.Column("operations_address", sa.String(length=255), nullable=False),
        sa.Column("cluster_nodes_json", sa.Text(), nullable=False),
        sa.Column("tls_enabled", sa.Boolean(), nullable=False),
        sa.Column("quorum_size", sa.Integer(), nullable=False),
        sa.Column("fencing_epoch", sa.Integer(), nullable=False),
        sa.Column("probed_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("settings_id = 1", name="ck_broker_settings_singleton"),
        sa.PrimaryKeyConstraint("settings_id"),
    )

    op.create_table(
        "chat_messages",
        sa.Column("seq_id", _BIGINT_PK_TYPE, autoincrement=True, nullable=False),
        sa.Column("message_id", sa.String(length=128), nullable=False),
        sa.Column("thread_id", sa.String(length=200), nullable=False),
        sa.Column("workspace_id", sa.String(length=160), nullable=True),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("model_id", sa.String(length=160), nullable=False),
        sa.Column("effect", sa.String(length=32), nullable=False),
        sa.Column("fast_mode", sa.Boolean(), nullable=False),
        sa.Column("attached_skills", _JSON_TYPE, nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("seq_id"),
        sa.UniqueConstraint("message_id", name="uq_chat_messages_message_id"),
    )
    op.create_index(
        "ix_chat_messages_thread_created",
        "chat_messages",
        ["thread_id", "created_at_ms", "seq_id"],
        unique=False,
    )

    op.create_table(
        "org_teams",
        sa.Column("team_id", sa.String(length=128), nullable=False),
        sa.Column("workspace_id", sa.String(length=160), nullable=False),
        sa.Column("doc_json", sa.Text(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("team_id"),
    )
    op.create_index("ix_org_teams_workspace_id", "org_teams", ["workspace_id"], unique=False)
    op.create_index("ix_org_teams_created_at_ms", "org_teams", ["created_at_ms"], unique=False)

    op.create_table(
        "leader_elections",
        sa.Column("election_id", sa.String(length=128), nullable=False),
        sa.Column("workspace_id", sa.String(length=160), nullable=False),
        sa.Column("team_id", sa.String(length=128), nullable=False),
        sa.Column("doc_json", sa.Text(), nullable=False),
        sa.Column("opened_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("election_id"),
    )
    op.create_index(
        "ix_leader_elections_workspace_id",
        "leader_elections",
        ["workspace_id"],
        unique=False,
    )
    op.create_index("ix_leader_elections_team_id", "leader_elections", ["team_id"], unique=False)
    op.create_index(
        "ix_leader_elections_opened_at_ms",
        "leader_elections",
        ["opened_at_ms"],
        unique=False,
    )

    op.create_table(
        "governance_proposals",
        sa.Column("proposal_id", sa.String(length=128), nullable=False),
        sa.Column("workspace_id", sa.String(length=160), nullable=False),
        sa.Column("doc_json", sa.Text(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("proposal_id"),
    )
    op.create_index(
        "ix_governance_proposals_workspace_id",
        "governance_proposals",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "ix_governance_proposals_created_at_ms",
        "governance_proposals",
        ["created_at_ms"],
        unique=False,
    )

    op.create_table(
        "oauth_clients",
        sa.Column("client_id", sa.String(length=128), nullable=False),
        sa.Column("client_name", sa.String(length=255), nullable=False),
        sa.Column("redirect_uris", _JSON_TYPE, nullable=False),
        sa.Column("grant_types", _JSON_TYPE, nullable=False),
        sa.Column("response_types", _JSON_TYPE, nullable=False),
        sa.Column("token_endpoint_auth_method", sa.String(length=64), nullable=False),
        sa.Column("client_secret_sha256", sa.String(length=64), nullable=True),
        sa.Column("client_id_issued_at", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("client_id"),
    )

    op.create_table(
        "oauth_codes",
        sa.Column("code_sha256", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=128), nullable=False),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("code_challenge", sa.String(length=256), nullable=False),
        sa.Column("code_challenge_method", sa.String(length=32), nullable=False),
        sa.Column("expires_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("used", sa.Boolean(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("code_sha256"),
    )
    op.create_index("ix_oauth_codes_client_id", "oauth_codes", ["client_id"], unique=False)
    op.create_index("ix_oauth_codes_expires_at_ms", "oauth_codes", ["expires_at_ms"], unique=False)

    op.create_table(
        "oauth_tokens",
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("token_kind", sa.String(length=32), nullable=False),
        sa.Column("client_id", sa.String(length=128), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("expires_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("revoked", sa.Boolean(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("token_sha256"),
    )
    op.create_index("ix_oauth_tokens_token_kind", "oauth_tokens", ["token_kind"], unique=False)
    op.create_index("ix_oauth_tokens_client_id", "oauth_tokens", ["client_id"], unique=False)
    op.create_index(
        "ix_oauth_tokens_expires_at_ms", "oauth_tokens", ["expires_at_ms"], unique=False
    )


def downgrade() -> None:
    """Drop all Console ORM tables and indexes."""
    op.drop_index("ix_oauth_tokens_expires_at_ms", table_name="oauth_tokens")
    op.drop_index("ix_oauth_tokens_client_id", table_name="oauth_tokens")
    op.drop_index("ix_oauth_tokens_token_kind", table_name="oauth_tokens")
    op.drop_table("oauth_tokens")

    op.drop_index("ix_oauth_codes_expires_at_ms", table_name="oauth_codes")
    op.drop_index("ix_oauth_codes_client_id", table_name="oauth_codes")
    op.drop_table("oauth_codes")

    op.drop_table("oauth_clients")

    op.drop_index("ix_governance_proposals_created_at_ms", table_name="governance_proposals")
    op.drop_index("ix_governance_proposals_workspace_id", table_name="governance_proposals")
    op.drop_table("governance_proposals")

    op.drop_index("ix_leader_elections_opened_at_ms", table_name="leader_elections")
    op.drop_index("ix_leader_elections_team_id", table_name="leader_elections")
    op.drop_index("ix_leader_elections_workspace_id", table_name="leader_elections")
    op.drop_table("leader_elections")

    op.drop_index("ix_org_teams_created_at_ms", table_name="org_teams")
    op.drop_index("ix_org_teams_workspace_id", table_name="org_teams")
    op.drop_table("org_teams")

    op.drop_index("ix_chat_messages_thread_created", table_name="chat_messages")
    op.drop_table("chat_messages")

    op.drop_table("broker_settings")

    op.drop_index("ix_console_item_metadata_updated_at_ms", table_name="console_item_metadata")
    op.drop_table("console_item_metadata")

    op.drop_index("ix_schedules_created_at_ms", table_name="schedules")
    op.drop_table("schedules")

    op.drop_table("skill_packages")
    op.drop_table("hub_meta")
