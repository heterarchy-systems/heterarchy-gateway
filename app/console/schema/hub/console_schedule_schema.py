"""Strict schedule triggers, actions, and occurrence receipts for the Console Hub."""

from functools import partial
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BeforeValidator, Field, JsonValue, field_validator, model_validator

from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.discussion.console_discussion_schema import CreateDiscussionRequest
from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.orchestration.schema.swarm.orchestration_swarm_run_schema import (
    SwarmRunModeRequestSchema,
)
from app.orchestration.schema.types.swarm_types import NonNilCanonicalSwarmUUID
from app.shared.base_schema import StrictSchemaModel
from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleCliProviderEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleBudgetEnum,
    ScheduleComposerApprovalModeEnum,
    ScheduleComposerRoleEnum,
    ScheduleExecutionKindEnum,
    ScheduleOccurrenceStatusEnum,
    ScheduleReportStatusEnum,
    ScheduleSlotSelectionModeEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum


def _validate_timezone(value: str) -> str:
    """Require a real IANA timezone identifier."""
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValueError("timezone must be a valid IANA timezone") from error
    return value


type WireScheduleComposerRole = Annotated[
    ScheduleComposerRoleEnum, BeforeValidator(partial(parse_wire_enum, ScheduleComposerRoleEnum))
]
type WireScheduleSlotSelectionMode = Annotated[
    ScheduleSlotSelectionModeEnum,
    BeforeValidator(partial(parse_wire_enum, ScheduleSlotSelectionModeEnum)),
]
type WireScheduleApprovalMode = Annotated[
    ScheduleComposerApprovalModeEnum,
    BeforeValidator(partial(parse_wire_enum, ScheduleComposerApprovalModeEnum)),
]
type WireScheduleCliProvider = Annotated[
    ConsoleCliProviderEnum, BeforeValidator(partial(parse_wire_enum, ConsoleCliProviderEnum))
]


class ScheduleOnceTrigger(StrictSchemaModel):
    """One future trigger at an absolute instant, displayed in an IANA timezone."""

    kind: Annotated[Literal["once"], Field(description="One-shot trigger kind.")]
    run_at_ms: Annotated[int, Field(description="Scheduled UTC epoch milliseconds.", ge=0)]
    timezone: Annotated[str, Field(description="IANA timezone used to display this instant.")]

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        """Reject invalid display timezone names.

        Args:
            value: User-selected IANA timezone name.
        Return:
            Validated timezone name.
        """
        result = _validate_timezone(value)
        return result


class ScheduleCronTrigger(StrictSchemaModel):
    """Recurring five-field cron trigger in an explicit IANA timezone."""

    kind: Annotated[Literal["cron"], Field(description="Recurring trigger kind.")]
    cron_expression: Annotated[
        str,
        Field(description="Bounded five-field cron expression.", min_length=9, max_length=80),
    ]
    timezone: Annotated[str, Field(description="IANA timezone for cron evaluation.")]

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        """Reject invalid cron timezone names.

        Args:
            value: User-selected IANA timezone name.
        Return:
            Validated timezone name.
        """
        result = _validate_timezone(value)
        return result

    @field_validator("cron_expression")
    @classmethod
    def validate_cron_expression(cls, value: str) -> str:
        """Check cron field count and supported characters at the API boundary.

        Args:
            value: Submitted five-field cron text.
        Return:
            Normalized single-space cron text.
        """
        fields = value.split()
        if len(fields) != 5:
            raise ValueError("cron_expression must contain five fields")
        allowed = set("0123456789*/,-")
        if any(not field or set(field) - allowed for field in fields):
            raise ValueError("cron_expression contains unsupported syntax")
        result = " ".join(fields)
        return result


type ScheduleTrigger = Annotated[
    ScheduleOnceTrigger | ScheduleCronTrigger,
    Field(discriminator="kind"),
]


class ScheduledAgentSlot(StrictSchemaModel):
    """One configured role/model entry consumed by the existing desktop Swarm driver."""

    slot_index: Annotated[int, Field(alias="slotIndex", description="Stable roster order.", ge=0)]
    roster_name: Annotated[
        str, Field(alias="rosterName", description="Human-readable roster name.", min_length=1)
    ]
    role: Annotated[WireScheduleComposerRole, Field(description="Existing composer role.")]
    provider: Annotated[
        WireScheduleCliProvider, Field(description="Configured local CLI provider.")
    ]
    model_id: Annotated[
        str, Field(alias="modelId", description="Configured model identifier.", min_length=1)
    ]
    effect: Annotated[str, Field(description="Configured reasoning effect.", min_length=1)]
    selection_mode: Annotated[
        WireScheduleSlotSelectionMode | None,
        Field(alias="selectionMode", description="Optional roster selection mode."),
    ]
    selection_reason: Annotated[
        str | None,
        Field(alias="selectionReason", description="Optional roster selection explanation."),
    ]
    write_files: Annotated[
        list[str] | None,
        Field(alias="writeFiles", description="Optional declared worker write paths."),
    ]
    objective: Annotated[str | None, Field(description="Optional role objective.")]
    allow_subagents: Annotated[
        bool | None,
        Field(alias="allowSubagents", description="Optional bounded subagent permission."),
    ]


class ScheduledSwarmAuthority(StrictSchemaModel):
    """Reference to an existing Forge participant and writer lease, never an authority grant."""

    writer_lease_id: Annotated[
        NonNilCanonicalSwarmUUID, Field(description="Existing Forge Writer Lease UUID.")
    ]
    expected_lease_revision: Annotated[
        int, Field(description="Observed Writer Lease revision.", ge=1)
    ]
    participant_id: Annotated[
        NonNilCanonicalSwarmUUID, Field(description="Existing Forge participant UUID.")
    ]


def _normalize_optional_swarm_authority(value: JsonValue) -> JsonValue:
    """Populate explicit None when optional Swarm authority is omitted.

    Args:
        value: Unvalidated JSON payload.
    Return:
        Normalized payload containing an explicit authority key.
    """
    if not isinstance(value, dict):
        return value
    if "authority" in value:
        return value
    normalized = dict(value)
    normalized["authority"] = None
    result: JsonValue = normalized
    return result


class ScheduledSwarmRequest(StrictSchemaModel):
    """Immutable declared Swarm configuration; live leases and snapshots are never stored."""

    scope: Annotated[ForgeWorkspaceScope, Field(description="Declared Forge scope snapshot.")]
    mode: Annotated[SwarmRunModeRequestSchema, Field(description="Requested Swarm mode.")]
    authority: Annotated[
        ScheduledSwarmAuthority | None,
        Field(
            description=(
                "Optional pinned lease reference; null selects lease-free read-only or "
                "just-in-time ephemeral write lease."
            )
        ),
    ]
    count: Annotated[int, Field(description="Requested agent count.", ge=1, le=12)]
    provider: Annotated[WireScheduleCliProvider, Field(description="Coordinator CLI provider.")]
    model_id: Annotated[str, Field(description="Coordinator model.", min_length=1)]
    effect: Annotated[str, Field(description="Coordinator reasoning effect.", min_length=1)]
    prompt: Annotated[str, Field(description="Swarm objective.", min_length=1, max_length=4000)]
    approval_mode: Annotated[
        WireScheduleApprovalMode | None,
        Field(description="Local execution approval mode."),
    ]
    agent_slots: Annotated[
        list[ScheduledAgentSlot], Field(description="Complete explicit composer roster.")
    ]
    excluded_model_ids: Annotated[
        list[str], Field(description="Models excluded from the scheduled run.")
    ]
    workspace_host_path: Annotated[
        str | None, Field(description="Optional local host project path.")
    ]
    staged_dag_waves: Annotated[
        bool, Field(description="Whether the existing driver stages DAG waves.")
    ]
    autonomous_coordinator: Annotated[
        bool, Field(description="Whether the existing driver runs the autonomous coordinator.")
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_authority(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when authority is omitted from Swarm schedule input.

        Args:
            value: Unvalidated Swarm schedule payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = _normalize_optional_swarm_authority(value=value)
        return result


class ScheduledChatAction(StrictSchemaModel):
    """A local chat turn to execute through the existing Console chat owner."""

    kind: Annotated[Literal["chat"], Field(description="Chat action discriminator.")]
    request: Annotated[ConsoleChatRequest, Field(description="Existing typed chat request.")]


class ScheduledDiscussionAction(StrictSchemaModel):
    """A Discussion to create through the existing Orchestration owner."""

    kind: Annotated[Literal["discussion"], Field(description="Discussion action discriminator.")]
    request: Annotated[
        CreateDiscussionRequest, Field(description="Existing typed Discussion request.")
    ]


class ScheduledSwarmAction(StrictSchemaModel):
    """A Swarm to execute through the existing desktop composer lifecycle."""

    kind: Annotated[Literal["swarm"], Field(description="Swarm action discriminator.")]
    request: Annotated[ScheduledSwarmRequest, Field(description="Explicit Swarm configuration.")]


type ScheduledAction = Annotated[
    ScheduledChatAction | ScheduledDiscussionAction | ScheduledSwarmAction,
    Field(discriminator="kind"),
]


class ScheduledOccurrenceItem(StrictSchemaModel):
    """Durable status and execution identity for one admitted schedule occurrence."""

    occurrence_id: Annotated[str, Field(description="Stable occurrence identity.")]
    schedule_id: Annotated[str, Field(description="Owning schedule identity.")]
    trigger_key: Annotated[str, Field(description="Unique timer/manual trigger identity.")]
    due_at_ms: Annotated[int, Field(description="Original due UTC epoch milliseconds.", ge=0)]
    created_at_ms: Annotated[int, Field(description="Admission epoch milliseconds.", ge=0)]
    updated_at_ms: Annotated[int, Field(description="Latest receipt epoch milliseconds.", ge=0)]
    status: Annotated[ScheduleOccurrenceStatusEnum, Field(description="Observed occurrence state.")]
    execution_kind: Annotated[ScheduleExecutionKindEnum, Field(description="Action kind.")]
    execution_id: Annotated[str | None, Field(description="Source execution identity if received.")]
    error: Annotated[str | None, Field(description="Bounded failure or uncertainty detail.")]


class ScheduledJobItem(StrictSchemaModel):
    """Persisted schedule intent and latest occurrence projection."""

    schedule_id: Annotated[str, Field(description="Unique schedule identifier.")]
    title: Annotated[str, Field(description="Human-readable schedule name.")]
    workspace_id: Annotated[str | None, Field(description="Optional target workspace UUID.")]
    workspace_name: Annotated[str, Field(description="Target workspace display label.")]
    prompt_text: Annotated[str, Field(description="Readable scheduled objective.")]
    cron_expression: Annotated[str, Field(description="Cron expression, or empty for one-shot.")]
    frequency_label: Annotated[str, Field(description="Human-readable schedule cadence.")]
    skill_package_id: Annotated[str | None, Field(description="Attached skill package identity.")]
    enabled: Annotated[bool, Field(description="Whether future occurrences may be admitted.")]
    last_run_at_ms: Annotated[int | None, Field(description="Latest admitted trigger time.")]
    last_run_status: Annotated[str | None, Field(description="Latest occurrence summary.")]
    created_at_ms: Annotated[int, Field(description="Creation epoch milliseconds.", ge=0)]
    trigger: Annotated[ScheduleTrigger | None, Field(description="Exact trigger configuration.")]
    action: Annotated[
        ScheduledAction | None, Field(description="Exact typed action configuration.")
    ]
    next_run_at_ms: Annotated[int | None, Field(description="Next due UTC epoch milliseconds.")]
    last_occurrence: Annotated[
        ScheduledOccurrenceItem | None, Field(description="Latest durable occurrence receipt.")
    ]


class SchedulesResponse(StrictSchemaModel):
    """Current schedule definitions and their latest durable occurrence receipts."""

    schedules: Annotated[list[ScheduledJobItem], Field(description="Configured schedules.")]


class CreateScheduleRequest(ConsoleInputModel):
    """Create a schedule with one explicit action and one explicit time trigger."""

    title: Annotated[str, Field(description="Schedule name.", min_length=1, max_length=160)]
    workspace_id: Annotated[
        str | None,
        Field(description="Optional local project/workspace identity.", max_length=160),
    ]
    workspace_name: Annotated[
        str, Field(description="Target workspace display label.", min_length=1, max_length=200)
    ]
    skill_package_id: Annotated[str | None, Field(description="Optional skill package identity.")]
    trigger: Annotated[ScheduleTrigger, Field(description="One-shot or recurring time trigger.")]
    action: Annotated[ScheduledAction, Field(description="Explicit action and execution settings.")]

    @field_validator("workspace_id")
    @classmethod
    def validate_optional_workspace_id(cls, value: str | None) -> str | None:
        """Normalize an optional workspace identity without inventing a local workspace.

        Args:
            value: Optional project/workspace identifier.
        Return:
            Null or the validated nonblank identifier.
        """
        if value is None:
            result: str | None = None
            return result
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("workspace_id must be null or a nonblank identifier")
        result = cleaned
        return result


class ToggleScheduleRequest(ConsoleInputModel):
    """Enable or pause future schedule occurrence admission."""

    enabled: Annotated[bool, Field(description="New schedule enabled state.")]


class RunScheduleNowRequest(ConsoleInputModel):
    """Request one idempotent manual occurrence using a stable request identity."""

    request_id: Annotated[UUID, Field(description="Stable UUID for this logical manual trigger.")]


class ClaimScheduleOccurrenceRequest(ConsoleInputModel):
    """Request the single desktop execution grant for a pending occurrence."""

    executor_id: Annotated[
        UUID, Field(description="Stable UUID identifying this desktop executor.")
    ]


class ClaimScheduleOccurrenceResponse(StrictSchemaModel):
    """One-time desktop claim result and immutable action snapshot."""

    claimed: Annotated[bool, Field(description="True only for the new winning claim transition.")]
    occurrence: Annotated[
        ScheduledOccurrenceItem | None, Field(description="Current occurrence readback.")
    ]
    claim_token: Annotated[str | None, Field(description="Token required for occurrence reports.")]
    action: Annotated[ScheduledAction | None, Field(description="Claimed action snapshot.")]


class PendingScheduleRun(StrictSchemaModel):
    """One immutable pending occurrence delivered to the local desktop executor."""

    occurrence: Annotated[ScheduledOccurrenceItem, Field(description="Pending occurrence.")]
    action: Annotated[ScheduledAction, Field(description="Action snapshot at admission.")]
    workspace_id: Annotated[str | None, Field(description="Optional bound workspace identity.")]
    workspace_name: Annotated[str, Field(description="Bound workspace display label.")]
    prompt_text: Annotated[str, Field(description="Human-readable objective.")]
    skill_ids: Annotated[list[str], Field(description="Resolved skill identifiers.")]


class PendingScheduleRunsResponse(StrictSchemaModel):
    """Bounded page of unclaimed occurrences waiting for the desktop executor."""

    runs: Annotated[list[PendingScheduleRun], Field(description="Pending execution snapshots.")]


class PendingScheduleRunsFilter(BaseFilter):
    """Bounded cursor-free pending schedule page query."""

    limit: Annotated[
        int,
        Field(
            description="Maximum pending occurrences to return.",
            ge=1,
            le=int(ScheduleBudgetEnum.PENDING_RUN_LIMIT),
        ),
    ] = 32


class ReportScheduleOccurrenceRequest(ConsoleInputModel):
    """Record source execution evidence from the original desktop claim holder."""

    claim_token: Annotated[UUID, Field(description="Original one-time desktop claim token.")]
    status: Annotated[ScheduleReportStatusEnum, Field(description="Observed execution status.")]
    execution_id: Annotated[str | None, Field(description="Actual source run/thread/session ID.")]
    error: Annotated[str | None, Field(description="Bounded failure or uncertainty detail.")]
