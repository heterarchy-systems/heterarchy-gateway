"""Strict schemas for Organization/Team stop controls and CEO Executive Room."""

from typing import Annotated

from pydantic import Field, field_validator

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.common.console_mcp_receipt_schema import (
    MountedMcpReceiptItemSchema,
    RunMcpExecutionReceiptSchema,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleCliProviderEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    CeoChatMessageRoleEnum,
    CeoExecutiveReportKindEnum,
)
from app.shared.types.wire_scalar_types import (
    parse_wire_uuid,
    reject_control_chars,
    require_non_blank_str,
    require_non_nil_uuid,
)


class StopOrganizationTeamRequest(ConsoleInputModel):
    """Request to abort all open DAG runs of one Organization Team and optionally pause schedules."""

    pause_schedules: Annotated[
        bool,
        Field(description="When True, disable enabled schedules bound to this team."),
    ] = False


class StopOrganizationTeamResponse(StrictSchemaModel):
    """Receipt listing aborted DAG runs and paused schedules for one Organization Team."""

    organization_id: Annotated[str, Field(description="Target Native Organization UUID.")]
    team_id: Annotated[str, Field(description="Target Organization Team UUID.")]
    aborted_dag_run_ids: Annotated[
        list[str],
        Field(description="DAG-run UUIDs aborted for this team."),
    ]
    paused_schedule_ids: Annotated[
        list[str],
        Field(description="Schedule identifiers paused for this team."),
    ]


class StopOrganizationRequest(ConsoleInputModel):
    """Request to abort all open DAG runs across an Organization and optionally pause schedules."""

    pause_schedules: Annotated[
        bool,
        Field(description="When True, disable enabled schedules bound to this Organization."),
    ] = True


class StopOrganizationResponse(StrictSchemaModel):
    """Receipt listing aborted DAG runs and paused schedules across an entire Organization."""

    organization_id: Annotated[str, Field(description="Target Native Organization UUID.")]
    aborted_dag_run_ids: Annotated[
        list[str],
        Field(description="DAG-run UUIDs aborted across this Organization."),
    ]
    paused_schedule_ids: Annotated[
        list[str],
        Field(description="Schedule identifiers paused across this Organization."),
    ]


class CeoOrchestratorSummary(StrictSchemaModel):
    """Resolved execution identity of an Organization's CEO Orchestrator profile."""

    profile_id: Annotated[str, Field(description="CEO Orchestrator Agent Profile UUID.")]
    display_name: Annotated[str, Field(description="Human-readable CEO display name.")]
    cli_engine: Annotated[str, Field(description="Resolved CLI engine: claude, agy, or codex.")]
    model_id: Annotated[str, Field(description="Resolved active model identifier.")]
    reasoning_effort: Annotated[str, Field(description="Resolved reasoning effort / effect key.")]
    persona_skill_id: Annotated[
        str | None,
        Field(description="Optional bound Mission Persona skill ID."),
    ]


class CeoExecutiveReportItem(StrictSchemaModel):
    """Aggregated team executive report, CEO arbitration, or settled DAG summary item."""

    report_id: Annotated[str, Field(description="Stable unique report identifier.")]
    kind: Annotated[
        CeoExecutiveReportKindEnum,
        Field(description="Report category: EXECUTIVE_REPORT, CEO_ARBITRATION, or DAG_SUMMARY."),
    ]
    team_id: Annotated[str | None, Field(description="Source team UUID when team-scoped.")]
    team_name: Annotated[str, Field(description="Source team display name.")]
    dag_run_id: Annotated[str | None, Field(description="Linked DAG-run UUID when available.")]
    title: Annotated[str, Field(description="Concise report title.")]
    summary: Annotated[str, Field(description="Executive summary excerpt.")]
    body_markdown: Annotated[str, Field(description="Full Markdown report body.")]
    status: Annotated[str, Field(description="Source run or packet status label.")]
    created_at_ms: Annotated[
        int, Field(description="Unix epoch milliseconds of report creation.", ge=0)
    ]


class CeoChatMessageItem(StrictSchemaModel):
    """Persisted 1:1 Executive Chat message between human owner and CEO Orchestrator."""

    message_id: Annotated[str, Field(description="Unique chat message identifier.")]
    role: Annotated[
        CeoChatMessageRoleEnum,
        Field(description="Message author role: user or assistant."),
    ]
    content: Annotated[str, Field(description="Message body text or Markdown.")]
    author_label: Annotated[str, Field(description="Displayed author label.")]
    model_receipt: Annotated[
        str | None,
        Field(description="Optional engine/model/effect receipt for assistant turns."),
    ]
    mcp_receipt: Annotated[
        RunMcpExecutionReceiptSchema | None,
        Field(
            description="Verified per-run MCP mount and tool-call execution receipt from Runner."
        ),
    ]
    created_at_ms: Annotated[int, Field(description="Unix epoch milliseconds.", ge=0)]


class CeoRoomStreamStartedEvent(StrictSchemaModel):
    """Initial SSE event emitted immediately when CEO 1:1 Executive Chat streaming begins."""

    organization_id: Annotated[str, Field(description="Target Native Organization UUID.")]
    run_id: Annotated[str, Field(description="Runner execution identifier for this turn.")]
    provider: Annotated[ConsoleCliProviderEnum, Field(description="Resolved CEO CLI engine.")]
    model_id: Annotated[str, Field(description="Resolved CEO model identifier.")]
    effect: Annotated[str, Field(description="Resolved CEO reasoning effort key.")]
    workspace_bound: Annotated[
        bool,
        Field(description="True when a local host workspace directory is bound."),
    ]
    mounted_mcp_servers: Annotated[
        list[MountedMcpReceiptItemSchema],
        Field(description="Verified MCP server mount receipts emitted by Runner at turn start."),
    ]


class CeoRoomResponse(StrictSchemaModel):
    """Combined CEO Report Inbox and 1:1 Executive Chat state for one Organization."""

    organization_id: Annotated[str, Field(description="Target Native Organization UUID.")]
    orchestrator: Annotated[
        CeoOrchestratorSummary,
        Field(description="Resolved CEO Orchestrator profile configuration."),
    ]
    reports: Annotated[
        list[CeoExecutiveReportItem],
        Field(description="Ordered list of aggregated executive reports (newest first)."),
    ]
    messages: Annotated[
        list[CeoChatMessageItem],
        Field(description="Chronological 1:1 Executive Chat transcript."),
    ]


class SendCeoChatMessageRequest(ConsoleInputModel):
    """Send one owner message to the Organization's CEO Orchestrator in read-only mode."""

    workspace_id: Annotated[
        str,
        Field(
            description="Canonical workspace UUID owning this Organization.",
            min_length=1,
            max_length=128,
        ),
    ]
    workspace_path: Annotated[
        str | None,
        Field(description="Optional host workspace path override.", max_length=1024),
    ] = None
    content: Annotated[
        str,
        Field(
            description="Owner message text for the CEO Orchestrator.",
            min_length=1,
            max_length=16_000,
        ),
    ]

    @field_validator("workspace_id")
    @classmethod
    def validate_workspace_id(cls, value: str) -> str:
        """Require a canonical non-nil workspace UUID.

        Args:
            value: Raw workspace UUID string.
        Return:
            Canonical lowercase hyphenated UUID string.
        """
        parsed = require_non_nil_uuid(value=parse_wire_uuid(value=value.strip()))
        result = str(parsed)
        return result

    @field_validator("workspace_path")
    @classmethod
    def validate_workspace_path(cls, value: str | None) -> str | None:
        """Trim optional host path and reject control characters.

        Args:
            value: Optional raw workspace host path.
        Return:
            Trimmed host path or None.
        """
        if value is None or not value.strip():
            return None
        result = reject_control_chars(
            value=value.strip(), allow_newlines=False, label="workspace_path"
        )
        return result

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        """Require non-blank message content free of NUL/control characters.

        Args:
            value: Raw owner message text.
        Return:
            Trimmed message text.
        """
        cleaned = require_non_blank_str(value=value.strip(), label="content")
        result = reject_control_chars(value=cleaned, allow_newlines=True, label="content")
        return result


class ClearCeoChatMessagesResponse(StrictSchemaModel):
    """Receipt confirming deletion of persisted 1:1 CEO Executive Chat messages."""

    organization_id: Annotated[str, Field(description="Target Native Organization UUID.")]
    cleared_count: Annotated[int, Field(description="Number of deleted CEO chat messages.", ge=0)]


class DeleteOrganizationResponse(StrictSchemaModel):
    """Receipt confirming authoritative hard-delete of one Organization (preserving profiles)."""

    organization_id: Annotated[str, Field(description="Target Native Organization UUID.")]
    deleted: Annotated[
        bool,
        Field(
            description="True when the Organization existed and was hard-deleted on Orchestration."
        ),
    ]
    deleted_dag_run_ids: Annotated[
        list[str],
        Field(description="Bound DAG-run UUIDs hard-deleted alongside the Organization."),
    ]
    deleted_team_ids: Annotated[
        list[str],
        Field(description="Team UUIDs hard-deleted alongside the Organization."),
    ]
    deleted_schedule_ids: Annotated[
        list[str],
        Field(description="Console schedule IDs hard-deleted alongside the Organization."),
    ]
    deleted_ceo_message_count: Annotated[
        int,
        Field(description="Number of deleted CEO Executive Chat messages.", ge=0),
    ]
