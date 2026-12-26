"""Strict schedule triggers, actions, and occurrence receipts for the Console Hub."""

from typing import Annotated, Literal, Self
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, Field, JsonValue, field_validator, model_validator

from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.discussion.console_discussion_request_schema import CreateDiscussionRequest
from app.console.schema.types.console_schedule_types import (
    WireScheduleApprovalDecision,
    WireScheduleApprovalMode,
    WireScheduleCliProvider,
    WireScheduleComposerRole,
    WireScheduleCreatorKind,
    WireScheduleOccurrenceResolution,
    WireScheduleSlotSelectionMode,
)
from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.orchestration.schema.types.dag_run_types import (
    DagSettlementMode,
    NonNilCanonicalDagRunUUID,
    SeatCriticality,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalStateEnum,
    ScheduleBudgetEnum,
    ScheduleCreatorKindEnum,
    ScheduleExecutionKindEnum,
    ScheduleOccurrenceStatusEnum,
    ScheduleOnParkedPolicyEnum,
    ScheduleReportStatusEnum,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    SettlementQualityEnum,
)
from app.shared.types.base_types import JsonObject
from app.shared.types.wire_scalar_types import fill_optional_wire_keys

_SCHEDULE_SLOT_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (("seatCriticality", None),)
_SCHEDULE_DAG_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("authority", None),
    ("settlement_mode", None),
    ("ceo_full_delegation", None),
    ("allow_degraded_ceo_settlement", None),
)


def _validate_timezone(value: str) -> str:
    """Require a real IANA timezone identifier.

    Args:
        value: Candidate IANA timezone string.
    Return:
        Validated IANA timezone string.
    """
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValueError("timezone must be a valid IANA timezone") from error
    return value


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
    """One configured role/model entry consumed by the existing desktop DAG-run driver."""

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
    seat_criticality: Annotated[
        SeatCriticality | None,
        Field(
            alias="seatCriticality",
            description="Optional criticality tier forwarded to Orchestration launch.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_slot_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when seatCriticality is omitted from legacy schedule slots.

        Args:
            value: Unvalidated schedule agent slot payload.
        Return:
            Normalized slot payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_SCHEDULE_SLOT_OPTIONAL_KEYS)
        return result


class ScheduledDagAuthority(StrictSchemaModel):
    """Reference to an existing Forge participant and writer lease, never an authority grant."""

    writer_lease_id: Annotated[
        NonNilCanonicalDagRunUUID, Field(description="Existing Forge Writer Lease UUID.")
    ]
    expected_lease_revision: Annotated[
        int, Field(description="Observed Writer Lease revision.", ge=1)
    ]
    participant_id: Annotated[
        NonNilCanonicalDagRunUUID, Field(description="Existing Forge participant UUID.")
    ]


def _normalize_optional_dag_authority(value: JsonValue) -> JsonValue:
    """Populate explicit None when optional DAG schedule fields are omitted.

    Args:
        value: Unvalidated JSON payload.
    Return:
        Normalized payload containing explicit optional DAG keys.
    """
    result = fill_optional_wire_keys(value=value, defaults=_SCHEDULE_DAG_OPTIONAL_KEYS)
    return result


class ScheduledDagRequest(StrictSchemaModel):
    """Immutable declared DAG-run configuration; live leases and snapshots are never stored."""

    scope: Annotated[ForgeWorkspaceScope, Field(description="Declared Forge scope snapshot.")]
    authority: Annotated[
        ScheduledDagAuthority | None,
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
    prompt: Annotated[str, Field(description="DAG-run objective.", min_length=1, max_length=4000)]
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
    settlement_mode: Annotated[
        DagSettlementMode | None,
        Field(description="Optional settlement lane override forwarded to Orchestration."),
    ]
    ceo_full_delegation: Annotated[
        bool | None,
        Field(description="Whether the CEO delegated bounded degraded settlement authority."),
    ]
    allow_degraded_ceo_settlement: Annotated[
        bool | None,
        Field(description="Whether eligible partial-roster degraded settlement is permitted."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_authority(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when authority is omitted from DAG schedule input.

        Args:
            value: Unvalidated DAG schedule payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = _normalize_optional_dag_authority(value=value)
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


class ScheduledDagAction(StrictSchemaModel):
    """A DAG run to execute through the existing desktop composer lifecycle."""

    kind: Annotated[Literal["dag"], Field(description="DAG action discriminator.")]
    request: Annotated[ScheduledDagRequest, Field(description="Explicit DAG-run configuration.")]


type ScheduledAction = Annotated[
    ScheduledChatAction | ScheduledDiscussionAction | ScheduledDagAction,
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
    result_summary: Annotated[
        str | None,
        Field(description="Bounded conclusion summary captured upon completion."),
    ]


class ScheduleLivenessProjection(StrictSchemaModel):
    """Live circuit breaker and dead-man switch health metrics projected onto ScheduledJobItem."""

    consecutive_failures: Annotated[
        int,
        Field(ge=0, description="Consecutive non-provider failure count since last healthy run."),
    ]
    consecutive_degraded_count: Annotated[
        int,
        Field(ge=0, description="Consecutive degraded partial-roster completions."),
    ]
    max_consecutive_failures: Annotated[
        int,
        Field(ge=0, description="Consecutive failures or degraded runs opening circuit breaker."),
    ]
    circuit_open_at_ms: Annotated[
        int | None,
        Field(description="Epoch milliseconds when circuit breaker opened, or null when closed."),
    ]
    last_healthy_at_ms: Annotated[
        int | None,
        Field(description="Latest normal completion epoch milliseconds, or null before first."),
    ]
    deadman_alerted_at_ms: Annotated[
        int | None,
        Field(description="Epoch milliseconds of active dead-man alert, or null if clear."),
    ]
    forced_full_audit_every_k: Annotated[
        int | None,
        Field(description="Optional cadence K forcing full LLM audit every K ticks."),
    ]
    tier0_tick_count: Annotated[
        int,
        Field(ge=0, description="Total scheduled ticks evaluated by Tier-0 triage."),
    ]
    tier0_scout_miss_count: Annotated[
        int,
        Field(ge=0, description="Forced full audits whose outcome was not NO_TRADE/SAFE_NO_OP."),
    ]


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
    updated_at_ms: Annotated[int, Field(description="Last update epoch milliseconds.", ge=0)]
    team_id: Annotated[str | None, Field(description="Optional assigned Organization Team UUID.")]
    team_name: Annotated[
        str | None, Field(description="Optional assigned Organization Team display name.")
    ]
    organization_id: Annotated[
        str | None,
        Field(
            description=(
                "Native Organization UUID owning team_id; null for no team or a legacy "
                "workspace-scoped team."
            )
        ),
    ]
    organizer_profile_id: Annotated[
        str | None,
        Field(
            description=(
                "Agent Profile UUID of the scheduling party / organizer (CEO, team leader, or "
                "team member) who placed or hosts this schedule."
            )
        ),
    ]
    organizer_name: Annotated[
        str | None,
        Field(description="Display name of the schedule organizer (주최자)."),
    ]
    organizer_role: Annotated[
        str | None,
        Field(description="Organization role label of the schedule organizer (주최자)."),
    ]
    created_by_kind: Annotated[
        ScheduleCreatorKindEnum, Field(description="Origin category that created this schedule.")
    ]
    source_session_id: Annotated[
        str | None, Field(description="Optional originating Discussion or chat session identifier.")
    ]
    approval_state: Annotated[
        ScheduleApprovalStateEnum, Field(description="Autonomous or CEO governance approval state.")
    ]
    escalation_reason: Annotated[
        str | None, Field(description="Reason CEO approval was required, when escalated.")
    ]
    inject_prior_summary: Annotated[
        bool,
        Field(
            description="Whether to prepend the latest completed result summary on next execution."
        ),
    ]
    trigger: Annotated[ScheduleTrigger | None, Field(description="Exact trigger configuration.")]
    action: Annotated[
        ScheduledAction | None, Field(description="Exact typed action configuration.")
    ]
    next_run_at_ms: Annotated[int | None, Field(description="Next due UTC epoch milliseconds.")]
    last_occurrence: Annotated[
        ScheduledOccurrenceItem | None,
        Field(description="Latest active or unresolved receipt, or latest receipt otherwise."),
    ]
    recent_occurrences: Annotated[
        list[ScheduledOccurrenceItem],
        Field(
            description=(
                "Up to 10 most recent durable occurrences newest first; an older active or "
                "unresolved receipt remains available as last_occurrence."
            )
        ),
    ]
    on_parked: Annotated[
        ScheduleOnParkedPolicyEnum,
        Field(description="Behavior when an earlier occurrence is parked for review."),
    ]
    max_tick_duration_seconds: Annotated[
        int | None,
        Field(description="Optional per-tick hard runtime timebox in seconds."),
    ]
    max_consecutive_failures: Annotated[
        int,
        Field(
            ge=0,
            description="Consecutive failures/degraded settlements before opening circuit breaker.",
        ),
    ]
    liveness: Annotated[
        ScheduleLivenessProjection | None,
        Field(description="Optional liveness counter and circuit breaker snapshot."),
    ]

    @model_validator(mode="after")
    def validate_team_and_organizer_invariants(self) -> Self:
        """Enforce coupled Organization-Team and organizer field invariants on projected schedules.

        Args:
            None.
        Return:
            Validated ScheduledJobItem projection.
        """
        if self.organization_id is not None and self.team_id is None:
            raise ValueError("ScheduledJobItem organization_id requires a non-null team_id")
        result = self
        return result


class SchedulesResponse(StrictSchemaModel):
    """Current schedule definitions and their latest durable occurrence receipts."""

    schedules: Annotated[list[ScheduledJobItem], Field(description="Configured schedules.")]


class ScheduleTier0ThresholdsBps(StrictSchemaModel):
    """Rolling multi-window Tier-0 delta thresholds in basis points."""

    window_1h: Annotated[
        int,
        Field(alias="1h", ge=0, description="1-hour delta threshold in basis points."),
    ]
    window_24h: Annotated[
        int,
        Field(alias="24h", ge=0, description="24-hour delta threshold in basis points."),
    ]
    window_7d: Annotated[
        int,
        Field(alias="7d", ge=0, description="7-day delta threshold in basis points."),
    ]


def _require_non_blank_workspace_id(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("workspace_id must be null or a nonblank identifier")
    return cleaned


class CreateScheduleRequest(ConsoleInputModel):
    """Create a schedule with one explicit action and one explicit time trigger."""

    title: Annotated[str, Field(description="Schedule name.", min_length=1, max_length=160)]
    workspace_id: Annotated[
        str | None,
        Field(description="Optional local project/workspace identity.", max_length=160),
        AfterValidator(_require_non_blank_workspace_id),
    ]
    workspace_name: Annotated[
        str, Field(description="Target workspace display label.", min_length=1, max_length=200)
    ]
    skill_package_id: Annotated[str | None, Field(description="Optional skill package identity.")]
    trigger: Annotated[ScheduleTrigger, Field(description="One-shot or recurring time trigger.")]
    action: Annotated[ScheduledAction, Field(description="Explicit action and execution settings.")]
    frequency_label: Annotated[
        str | None,
        Field(
            description=(
                "Human-readable cadence label override; required, null uses the label "
                "of the trigger."
            ),
            max_length=128,
        ),
    ]
    team_id: Annotated[
        str | None,
        Field(
            description="Assigned Organization Team UUID; required, null for none.", max_length=128
        ),
    ]
    team_name: Annotated[
        str | None,
        Field(
            description="Assigned Organization Team display name; required, null for none.",
            max_length=255,
        ),
    ]
    organization_id: Annotated[
        str | None,
        Field(
            description=(
                "Native Organization UUID; needs team_id and makes the Organization "
                "ledger the team authority. Required, null for none."
            ),
            max_length=128,
        ),
    ]
    organizer_profile_id: Annotated[
        str | None,
        Field(
            description=(
                "Agent Profile UUID of the party placing or hosting this schedule (CEO "
                "orchestrator, team leader, or specific team member); required, null "
                "for none."
            ),
            max_length=128,
        ),
    ]
    organizer_name: Annotated[
        str | None,
        Field(
            description="Display label of the schedule organizer; required, null for none.",
            max_length=255,
        ),
    ]
    organizer_role: Annotated[
        str | None,
        Field(
            description="Role label of the schedule organizer; required, null for none.",
            max_length=128,
        ),
    ]
    created_by_kind: Annotated[
        WireScheduleCreatorKind,
        Field(description="Schedule creator origin category."),
    ] = ScheduleCreatorKindEnum.USER
    source_session_id: Annotated[
        str | None,
        Field(
            description="Originating Discussion or chat session ID; required, null for none.",
            max_length=160,
        ),
    ]
    inject_prior_summary: Annotated[
        bool,
        Field(description="Whether to prepend the latest completed result summary into next runs."),
    ] = True
    requires_ceo_approval: Annotated[
        bool,
        Field(description="Explicitly escalate schedule activation to CEO approval."),
    ] = False
    escalation_reason: Annotated[
        str | None,
        Field(
            description="Explanation when CEO approval is requested; required, null for none.",
            max_length=500,
        ),
    ]
    on_parked: Annotated[
        ScheduleOnParkedPolicyEnum,
        Field(description="Policy for subsequent cron ticks when an occurrence is parked."),
    ] = ScheduleOnParkedPolicyEnum.SKIP
    max_tick_duration_seconds: Annotated[
        int | None,
        Field(description="Optional per-tick runtime cap in seconds (<= 85% min cron interval)."),
    ] = None
    max_consecutive_failures: Annotated[
        int,
        Field(
            ge=0,
            le=100,
            description="Consecutive failure/degraded cap opening circuit breaker (0 disables).",
        ),
    ] = 3
    forced_full_audit_every_k: Annotated[
        int | None,
        Field(
            ge=1,
            le=1000,
            description="Optional cadence K forcing full LLM audit every K ticks.",
        ),
    ] = None
    tier0_thresholds_bps: Annotated[
        ScheduleTier0ThresholdsBps | None,
        Field(description="Optional 1h/24h/7d delta thresholds in basis points for Tier-0 triage."),
    ] = None
    tier0_state: Annotated[
        JsonObject | None,
        Field(description="Optional initial Tier-0 observation/state JSON payload."),
    ] = None


class UpdateScheduleRequest(ConsoleInputModel):
    """Replace mutable trigger, action, team assignment, and continuity settings on a schedule."""

    title: Annotated[str, Field(description="Schedule name.", min_length=1, max_length=160)]
    workspace_id: Annotated[
        str | None,
        Field(
            description="Local project/workspace identity; required, null clears it.",
            max_length=160,
        ),
        AfterValidator(_require_non_blank_workspace_id),
    ]
    workspace_name: Annotated[
        str, Field(description="Target workspace display label.", min_length=1, max_length=200)
    ]
    frequency_label: Annotated[
        str | None,
        Field(
            description=(
                "Human-readable cadence label override; required, null uses the label "
                "of the trigger."
            ),
            max_length=128,
        ),
    ]
    skill_package_id: Annotated[
        str | None, Field(description="Skill package identity; required, null clears it.")
    ]
    trigger: Annotated[ScheduleTrigger, Field(description="One-shot or recurring time trigger.")]
    action: Annotated[ScheduledAction, Field(description="Explicit action and execution settings.")]
    team_id: Annotated[
        str | None,
        Field(
            description="Assigned Organization Team UUID; required, null clears it.", max_length=128
        ),
    ]
    team_name: Annotated[
        str | None,
        Field(
            description="Assigned Organization Team display name; required, null clears it.",
            max_length=255,
        ),
    ]
    organization_id: Annotated[
        str | None,
        Field(
            description=(
                "Native Organization UUID; needs team_id and makes the Organization "
                "ledger the team authority. Required, null clears it."
            ),
            max_length=128,
        ),
    ]
    organizer_profile_id: Annotated[
        str | None,
        Field(
            description=(
                "Agent Profile UUID of the party hosting this schedule (CEO "
                "orchestrator, team leader, or specific team member); required, null "
                "clears it."
            ),
            max_length=128,
        ),
    ]
    organizer_name: Annotated[
        str | None,
        Field(
            description="Display label of the schedule organizer; required, null clears it.",
            max_length=255,
        ),
    ]
    organizer_role: Annotated[
        str | None,
        Field(
            description="Role label of the schedule organizer; required, null clears it.",
            max_length=128,
        ),
    ]
    inject_prior_summary: Annotated[
        bool,
        Field(description="Whether to prepend the latest completed result summary into next runs."),
    ] = True
    enabled: Annotated[bool, Field(description="Whether future occurrences may be admitted.")] = (
        True
    )
    on_parked: Annotated[
        ScheduleOnParkedPolicyEnum | None,
        Field(description="Optional updated policy when an earlier occurrence is parked."),
    ] = None
    max_tick_duration_seconds: Annotated[
        int | None,
        Field(description="Optional updated per-tick runtime cap in seconds."),
    ] = None
    max_consecutive_failures: Annotated[
        int | None,
        Field(
            ge=0,
            le=100,
            description="Optional updated failure/degraded circuit breaker threshold.",
        ),
    ] = None
    forced_full_audit_every_k: Annotated[
        int | None,
        Field(
            ge=1,
            le=1000,
            description="Optional updated cadence K forcing full LLM audit every K ticks.",
        ),
    ] = None
    tier0_thresholds_bps: Annotated[
        ScheduleTier0ThresholdsBps | None,
        Field(description="Optional updated 1h/24h/7d delta thresholds in basis points."),
    ] = None
    tier0_state: Annotated[
        JsonObject | None,
        Field(description="Optional updated Tier-0 observation/state JSON payload."),
    ] = None


class DecideScheduleApprovalRequest(ConsoleInputModel):
    """Approve or reject a schedule awaiting CEO governance authorization."""

    decision: Annotated[
        WireScheduleApprovalDecision,
        Field(description="CEO approval decision: approve or reject."),
    ]


class ResolveScheduleOccurrenceRequest(ConsoleInputModel):
    """Manually resolve an interrupted dispatch_unknown occurrence as failed or completed."""

    resolution: Annotated[
        WireScheduleOccurrenceResolution,
        Field(description="Operator resolution target: mark_failed or mark_completed."),
    ]
    note: Annotated[
        str | None,
        Field(
            description=("Operator audit note explaining the resolution; required, null for none."),
            max_length=500,
        ),
    ]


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
    result_summary: Annotated[
        str | None,
        Field(
            description=(
                "Bounded conclusion summary captured on completion; required, null when"
                " there is none."
            ),
            max_length=int(ScheduleBudgetEnum.RESULT_SUMMARY_MAX_CHARS),
        ),
    ]
    settlement_quality: Annotated[
        SettlementQualityEnum | None,
        Field(
            description=(
                "Settlement completeness quality observed for DAG completion; required,"
                " null when none was observed."
            )
        ),
    ]
