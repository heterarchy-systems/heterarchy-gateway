"""Drop zombie/mock tables, dissolve hub_meta scope KVs, merge schedule configs, slim broker_settings.

Revision ID: 0004_schema_cleanup
Revises: 0003_console_projects_meta
Create Date: 2026-12-06 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.console.database.console_hub_meta_migration import promote_legacy_hub_meta_rows_sync

revision: str = "0004_schema_cleanup"
down_revision: str | Sequence[str] | None = "0003_console_projects_meta"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON_TYPE = postgresql.JSONB()


def upgrade() -> None:
    """Consolidate Console PostgreSQL schema and remove dead/mock tables and columns."""
    as_sql = op.get_context().as_sql
    bind = None if as_sql else op.get_bind()
    inspector = None if bind is None else sa.inspect(bind)
    existing_tables: set[str] = set(inspector.get_table_names()) if inspector is not None else set()

    # 1. Drop dead zombie oauth_codes table and fake-seeded mock governance tables.
    op.execute(sa.text("DROP TABLE IF EXISTS oauth_codes"))
    op.execute(sa.text("DROP TABLE IF EXISTS governance_proposals"))
    op.execute(sa.text("DROP TABLE IF EXISTS leader_elections"))
    op.execute(sa.text("DROP TABLE IF EXISTS org_teams"))

    # 2. Add adopted_workspace_id column + index to console_projects.
    project_columns = (
        {column["name"] for column in inspector.get_columns("console_projects")}
        if inspector is not None and "console_projects" in existing_tables
        else set()
    )
    if "adopted_workspace_id" not in project_columns:
        op.add_column(
            "console_projects",
            sa.Column("adopted_workspace_id", sa.String(length=128), nullable=True),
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
    if "ix_console_projects_adopted_workspace_id" not in project_indexes:
        op.create_index(
            "ix_console_projects_adopted_workspace_id",
            "console_projects",
            ["adopted_workspace_id"],
            unique=False,
        )

    # 3. Create indexed console_scope_intents table.
    if "console_scope_intents" not in existing_tables:
        op.create_table(
            "console_scope_intents",
            sa.Column("project_id", sa.String(length=128), nullable=False),
            sa.Column("attempt_id", sa.String(length=64), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
            sa.Column("payload_json", sa.Text(), nullable=False),
            sa.PrimaryKeyConstraint("project_id", "attempt_id"),
        )
    intent_indexes = (
        {
            index["name"]
            for index in inspector.get_indexes("console_scope_intents")
            if index["name"] is not None
        }
        if inspector is not None and "console_scope_intents" in existing_tables
        else set()
    )
    if "ix_console_scope_intents_updated_at_ms" not in intent_indexes:
        op.create_index(
            "ix_console_scope_intents_updated_at_ms",
            "console_scope_intents",
            ["updated_at_ms"],
            unique=False,
        )
    if "ix_console_scope_intents_status_updated" not in intent_indexes:
        op.create_index(
            "ix_console_scope_intents_status_updated",
            "console_scope_intents",
            ["status", "updated_at_ms"],
            unique=False,
        )
    if "ix_console_scope_intents_project_updated" not in intent_indexes:
        op.create_index(
            "ix_console_scope_intents_project_updated",
            "console_scope_intents",
            ["project_id", "updated_at_ms"],
            unique=False,
        )

    # 4. Migrate hub_meta scope_alias:* / scope_intent:* rows and delete obsolete KV keys.
    if bind is not None and "hub_meta" in existing_tables:
        promote_legacy_hub_meta_rows_sync(connection=bind)
    elif as_sql:
        op.execute(sa.text("DELETE FROM hub_meta WHERE key LIKE 'scope_alias:%'"))
        op.execute(sa.text("DELETE FROM hub_meta WHERE key LIKE 'scope_intent:%'"))
        op.execute(sa.text("DELETE FROM hub_meta WHERE key LIKE 'governance_seeded_v1:%'"))

    # 5. Merge schedule_configs columns into schedules and drop schedule_configs.
    schedule_columns = (
        {column["name"] for column in inspector.get_columns("schedules")}
        if inspector is not None and "schedules" in existing_tables
        else set()
    )
    if "trigger_json" not in schedule_columns:
        op.add_column("schedules", sa.Column("trigger_json", sa.Text(), nullable=True))
    if "action_json" not in schedule_columns:
        op.add_column("schedules", sa.Column("action_json", sa.Text(), nullable=True))
    if "skill_ids_json" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column(
                "skill_ids_json",
                _JSON_TYPE,
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
        )
        op.alter_column("schedules", "skill_ids_json", server_default=None)
    if "package_skill_ids_json" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column(
                "package_skill_ids_json",
                _JSON_TYPE,
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
        )
        op.alter_column("schedules", "package_skill_ids_json", server_default=None)
    if "next_run_at_ms" not in schedule_columns:
        op.add_column("schedules", sa.Column("next_run_at_ms", sa.BigInteger(), nullable=True))
    if "admission_revision" not in schedule_columns:
        op.add_column(
            "schedules",
            sa.Column(
                "admission_revision",
                sa.BigInteger(),
                nullable=False,
                server_default=sa.text("0"),
            ),
        )
        op.alter_column("schedules", "admission_revision", server_default=None)

    schedule_indexes = (
        {index["name"] for index in inspector.get_indexes("schedules") if index["name"] is not None}
        if inspector is not None and "schedules" in existing_tables
        else set()
    )
    if "ix_schedules_next_run_at_ms" not in schedule_indexes:
        op.create_index(
            "ix_schedules_next_run_at_ms",
            "schedules",
            ["next_run_at_ms"],
            unique=False,
        )

    if as_sql or "schedule_configs" in existing_tables:
        op.execute(
            sa.text(
                """
                UPDATE schedules AS s
                SET trigger_json = c.trigger_json,
                    action_json = c.action_json,
                    skill_ids_json = c.skill_ids_json,
                    package_skill_ids_json = c.package_skill_ids_json,
                    next_run_at_ms = c.next_run_at_ms,
                    admission_revision = c.admission_revision
                FROM schedule_configs AS c
                WHERE s.schedule_id = c.schedule_id
                """
            )
        )
        op.execute(sa.text("DROP TABLE IF EXISTS schedule_configs"))

    # 6. Drop dead columns from broker_settings.
    broker_columns = (
        {column["name"] for column in inspector.get_columns("broker_settings")}
        if inspector is not None and "broker_settings" in existing_tables
        else set()
    )
    if as_sql or "tls_enabled" in broker_columns:
        op.execute(sa.text("ALTER TABLE broker_settings DROP COLUMN IF EXISTS tls_enabled"))
    if as_sql or "probed_at_ms" in broker_columns:
        op.execute(sa.text("ALTER TABLE broker_settings DROP COLUMN IF EXISTS probed_at_ms"))


def downgrade() -> None:
    """Restore pre-0004 tables and columns for clean rollback parity."""
    # 1. Restore broker_settings columns.
    op.add_column(
        "broker_settings",
        sa.Column(
            "tls_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.alter_column("broker_settings", "tls_enabled", server_default=None)
    op.add_column(
        "broker_settings",
        sa.Column(
            "probed_at_ms",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.alter_column("broker_settings", "probed_at_ms", server_default=None)

    # 2. Restore schedule_configs and split merged columns out of schedules.
    op.create_table(
        "schedule_configs",
        sa.Column("schedule_id", sa.String(length=128), nullable=False),
        sa.Column("trigger_json", sa.Text(), nullable=False),
        sa.Column("action_json", sa.Text(), nullable=False),
        sa.Column("skill_ids_json", _JSON_TYPE, nullable=False),
        sa.Column("package_skill_ids_json", _JSON_TYPE, nullable=False),
        sa.Column("next_run_at_ms", sa.BigInteger(), nullable=True),
        sa.Column("admission_revision", sa.BigInteger(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("schedule_id"),
    )
    op.create_index(
        "ix_schedule_configs_next_run_at_ms",
        "schedule_configs",
        ["next_run_at_ms"],
        unique=False,
    )
    op.execute(
        sa.text(
            """
            INSERT INTO schedule_configs (
                schedule_id,
                trigger_json,
                action_json,
                skill_ids_json,
                package_skill_ids_json,
                next_run_at_ms,
                admission_revision,
                created_at_ms
            )
            SELECT
                schedule_id,
                trigger_json,
                action_json,
                skill_ids_json,
                package_skill_ids_json,
                next_run_at_ms,
                admission_revision,
                created_at_ms
            FROM schedules
            WHERE trigger_json IS NOT NULL AND action_json IS NOT NULL
            """
        )
    )
    op.drop_index("ix_schedules_next_run_at_ms", table_name="schedules")
    op.drop_column("schedules", "admission_revision")
    op.drop_column("schedules", "next_run_at_ms")
    op.drop_column("schedules", "package_skill_ids_json")
    op.drop_column("schedules", "skill_ids_json")
    op.drop_column("schedules", "action_json")
    op.drop_column("schedules", "trigger_json")

    # 3. Copy console_scope_intents back into hub_meta and drop console_scope_intents.
    op.execute(
        sa.text(
            """
            INSERT INTO hub_meta (key, value)
            SELECT 'scope_intent:' || project_id || ':' || attempt_id, payload_json
            FROM console_scope_intents
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
            """
        )
    )
    op.drop_index("ix_console_scope_intents_project_updated", table_name="console_scope_intents")
    op.drop_index("ix_console_scope_intents_status_updated", table_name="console_scope_intents")
    op.drop_index("ix_console_scope_intents_updated_at_ms", table_name="console_scope_intents")
    op.drop_table("console_scope_intents")

    # 4. Drop adopted_workspace_id from console_projects.
    op.drop_index("ix_console_projects_adopted_workspace_id", table_name="console_projects")
    op.drop_column("console_projects", "adopted_workspace_id")

    # 5. Restore dropped mock governance tables and zombie oauth_codes table for 0001 downgrade parity.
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
        "ix_leader_elections_workspace_id", "leader_elections", ["workspace_id"], unique=False
    )
    op.create_index("ix_leader_elections_team_id", "leader_elections", ["team_id"], unique=False)
    op.create_index(
        "ix_leader_elections_opened_at_ms", "leader_elections", ["opened_at_ms"], unique=False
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
