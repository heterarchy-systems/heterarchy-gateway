"""SQLAlchemy ORM models for Console Hub metadata, skill packages, schedules, and Broker."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.console.database.console_orm_base import JSON_COLUMN_TYPE, ConsoleOrmBase
from app.shared.types.base_types import JsonObject


class HubMetaORM(ConsoleOrmBase):
    """Key-value markers and CLI binary registrations for the Console Hub."""

    __tablename__ = "hub_meta"

    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)


class SkillPackageORM(ConsoleOrmBase):
    """Named Skill Package macro bundle persisted in PostgreSQL."""

    __tablename__ = "skill_packages"

    package_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    skill_ids: Mapped[list[str]] = mapped_column(JSON_COLUMN_TYPE, nullable=False)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)


class TeamPresetORM(ConsoleOrmBase):
    """Declarative Team Profile Preset persisted in PostgreSQL for 1-click team setup."""

    __tablename__ = "team_presets"

    preset_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    members_json: Mapped[list[JsonObject]] = mapped_column(JSON_COLUMN_TYPE, nullable=False)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)


class OrganizationPresetORM(ConsoleOrmBase):
    """Declarative Organization Blueprint Preset (CEO + Teams) persisted in PostgreSQL."""

    __tablename__ = "organization_presets"

    preset_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    organization_purpose: Mapped[str] = mapped_column(Text, nullable=False)
    orchestrator_json: Mapped[JsonObject] = mapped_column(JSON_COLUMN_TYPE, nullable=False)
    teams_json: Mapped[list[JsonObject]] = mapped_column(JSON_COLUMN_TYPE, nullable=False)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)


class OrganizationCeoMessageORM(ConsoleOrmBase):
    """Persistent 1:1 Executive Chat message between human owner and Organization CEO."""

    __tablename__ = "organization_ceo_messages"
    __table_args__ = (Index("ix_org_ceo_messages_org_created", "organization_id", "created_at_ms"),)

    message_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    organization_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    author_label: Mapped[str] = mapped_column(String(128), nullable=False)
    model_receipt: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mcp_receipt_json: Mapped[JsonObject | None] = mapped_column(JSON_COLUMN_TYPE, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)


class ScheduleORM(ConsoleOrmBase):
    """Recurring or one-shot workspace automation schedule with inline intent configuration."""

    __tablename__ = "schedules"

    schedule_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    workspace_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    workspace_name: Mapped[str] = mapped_column(String(255), nullable=False)
    prompt_text: Mapped[str] = mapped_column(Text, nullable=False)
    cron_expression: Mapped[str] = mapped_column(String(128), nullable=False)
    frequency_label: Mapped[str] = mapped_column(String(128), nullable=False)
    skill_package_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    last_run_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_run_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    team_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    team_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    organization_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    organizer_profile_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    organizer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    organizer_role: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_by_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    source_session_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    approval_state: Mapped[str] = mapped_column(String(32), nullable=False)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    inject_prior_summary: Mapped[bool] = mapped_column(Boolean, nullable=False)
    trigger_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    action_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    skill_ids_json: Mapped[list[str]] = mapped_column(JSON_COLUMN_TYPE, nullable=False)
    package_skill_ids_json: Mapped[list[str]] = mapped_column(JSON_COLUMN_TYPE, nullable=False)
    next_run_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    admission_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    on_parked: Mapped[str] = mapped_column(String(32), nullable=False, default="skip")
    last_healthy_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True, default=None)
    deadman_alerted_at_ms: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, default=None
    )
    consecutive_failures: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    consecutive_degraded_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    max_consecutive_failures: Mapped[int] = mapped_column(BigInteger, nullable=False, default=3)
    circuit_open_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True, default=None)
    max_tick_duration_seconds: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, default=None
    )
    forced_full_audit_every_k: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=None
    )
    tier0_tick_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tier0_scout_miss_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tier0_state_json: Mapped[JsonObject | None] = mapped_column(
        JSON_COLUMN_TYPE, nullable=True, default=None
    )


class ScheduledOccurrenceORM(ConsoleOrmBase):
    """Durable immutable action snapshot and local executor receipt for one schedule tick."""

    __tablename__ = "scheduled_occurrences"
    __table_args__ = (
        UniqueConstraint("schedule_id", "trigger_key", name="uq_schedule_occurrence_trigger"),
        Index("ix_schedule_occurrences_status_due", "status", "due_at_ms"),
        Index("ix_schedule_occurrences_schedule_created", "schedule_id", "created_at_ms"),
    )

    occurrence_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    schedule_id: Mapped[str] = mapped_column(String(128), nullable=False)
    trigger_key: Mapped[str] = mapped_column(String(180), nullable=False)
    action_json: Mapped[str] = mapped_column(Text, nullable=False)
    workspace_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    workspace_name: Mapped[str] = mapped_column(String(255), nullable=False)
    prompt_text: Mapped[str] = mapped_column(Text, nullable=False)
    skill_ids_json: Mapped[list[str]] = mapped_column(JSON_COLUMN_TYPE, nullable=False)
    execution_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    due_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    executor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dispatch_started_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    execution_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    safe_mode_tick: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class ConsoleItemMetaORM(ConsoleOrmBase):
    """User rename, favorite pin, folder assignment, and parent/mode state for console items."""

    __tablename__ = "console_item_metadata"

    item_kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    item_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    workspace_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    custom_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_favorite: Mapped[bool] = mapped_column(Boolean, nullable=False)
    parent_item_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    execution_mode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    folder_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)


class ConsoleItemFolderORM(ConsoleOrmBase):
    """User-defined folder grouping DAG run records or Discussion records in the sidebar."""

    __tablename__ = "console_item_folders"
    __table_args__ = (Index("ix_console_item_folders_kind_workspace", "item_kind", "workspace_id"),)

    folder_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    item_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    workspace_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)


class BrokerSettingsORM(ConsoleOrmBase):
    """Singleton row storing Console Broker topology settings."""

    __tablename__ = "broker_settings"
    __table_args__ = (CheckConstraint("settings_id = 1", name="ck_broker_settings_singleton"),)

    settings_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    broker_address: Mapped[str] = mapped_column(String(255), nullable=False)
    operations_address: Mapped[str] = mapped_column(String(255), nullable=False)
    cluster_nodes_json: Mapped[str] = mapped_column(Text, nullable=False)
    quorum_size: Mapped[int] = mapped_column(Integer, nullable=False)
    fencing_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)


class ConsoleProjectORM(ConsoleOrmBase):
    """User-registered local project folder persisted for the Console sidebar and Discussion Room."""

    __tablename__ = "console_projects"

    project_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    host_path: Mapped[str] = mapped_column(String(1024), nullable=False, unique=True)
    adopted_workspace_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)


class ConsoleScopeIntentORM(ConsoleOrmBase):
    """Durable scope provisioning intent record for one Console project attempt."""

    __tablename__ = "console_scope_intents"
    __table_args__ = (
        Index("ix_console_scope_intents_status_updated", "status", "updated_at_ms"),
        Index("ix_console_scope_intents_project_updated", "project_id", "updated_at_ms"),
    )

    project_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    attempt_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
