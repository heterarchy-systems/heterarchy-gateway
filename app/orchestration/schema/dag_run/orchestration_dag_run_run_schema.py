"""Strict request and response contracts for Orchestration DAG-run operations."""

from typing import Annotated

from pydantic import Field, JsonValue, model_validator

from app.orchestration.schema.dag_run.orchestration_dag_run_state_schema import (
    DagRunAcceptanceCriterionSchema,
    DagRunMemberSchema,
    DagRunSchema,
    DagRunVerdictSchema,
    DagRunVerificationPanelSchema,
)
from app.orchestration.schema.types.dag_run_types import (
    DagRunDriverStatus,
    DagRunEscalationReasonCode,
    DagRunTerminalDisposition,
    DagSettlementMode,
    EscalationLifecycleStatus,
    NonNilCanonicalDagRunUUID,
    SettlementQuality,
    SettlementQualityReason,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    MAX_DAG_RUN_TERMINAL_SUMMARY_CHARS,
)
from app.shared.types.wire_scalar_types import fill_optional_wire_keys

MAX_DAG_RUN_MEMBERS = 12


class DagRunListResponse(StrictSchemaModel):
    """Bounded list of DAG runs in one Workspace."""

    runs: Annotated[list[DagRunSchema], Field(description="Canonical DAG-run records.")]


class DagRunEscalationSchema(StrictSchemaModel):
    """First-class persistent HUMAN_REVIEW escalation record on DAG-run inspection."""

    escalation_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="escalationId", description="Unique canonical escalation UUID."),
    ]
    reason_code: Annotated[
        DagRunEscalationReasonCode,
        Field(alias="reasonCode", description="Machine-readable escalation reason code."),
    ]
    lifecycle_status: Annotated[
        EscalationLifecycleStatus,
        Field(alias="lifecycleStatus", description="Escalation resolution lifecycle state."),
    ]
    summary: Annotated[str, Field(description="Human-readable summary of why escalation opened.")]
    failed_member_ids: Annotated[
        list[NonNilCanonicalDagRunUUID],
        Field(
            alias="failedMemberIds",
            description="Canonical member UUIDs linked to the escalation.",
        ),
    ]
    opened_at_ms: Annotated[
        int,
        Field(alias="openedAtMs", ge=0, description="Epoch milliseconds when escalation opened."),
    ]
    resolved_at_ms: Annotated[
        int | None,
        Field(
            alias="resolvedAtMs",
            description="Epoch milliseconds when resolved, or null when open.",
        ),
    ]
    resolved_by: Annotated[
        str | None,
        Field(alias="resolvedBy", description="Identity or flow that resolved the escalation."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional escalation resolution keys are omitted.

        Args:
            value: Unvalidated escalation payload.
        Return:
            Normalized escalation payload ready for strict validation.
        """
        result = fill_optional_wire_keys(
            value=value, defaults=(("resolvedAtMs", None), ("resolvedBy", None))
        )
        return result


class DagRunInspectionResponse(StrictSchemaModel):
    """Canonical DAG-run snapshot, roster members, verification panel, verdicts, and driver state."""

    run: Annotated[DagRunSchema, Field(description="Canonical run readback.")]
    members: Annotated[list[DagRunMemberSchema], Field(description="Current run roster.")]
    verification_panel: Annotated[
        DagRunVerificationPanelSchema | None,
        Field(
            alias="verificationPanel",
            description="Active verification panel, or null when absent.",
        ),
    ]
    verdicts: Annotated[list[DagRunVerdictSchema], Field(description="Recorded verifier verdicts.")]
    driver_status: Annotated[
        DagRunDriverStatus | None,
        Field(
            alias="driverStatus",
            description="Optional autonomous driver lifecycle status, or null when absent.",
        ),
    ]
    terminal_disposition: Annotated[
        DagRunTerminalDisposition | None,
        Field(
            alias="terminalDisposition",
            description="Optional autonomous terminal disposition, or null when absent.",
        ),
    ]
    terminal_summary: Annotated[
        str | None,
        Field(
            alias="terminalSummary",
            max_length=MAX_DAG_RUN_TERMINAL_SUMMARY_CHARS,
            description="Optional coordinator terminal synthesis summary, or null when absent.",
        ),
    ]
    acceptance_criteria: Annotated[
        list[DagRunAcceptanceCriterionSchema],
        Field(
            alias="acceptanceCriteria",
            description="Declared acceptance criteria with evaluation status; empty when none.",
        ),
    ]
    settlement_mode: Annotated[
        DagSettlementMode | None,
        Field(
            alias="settlementMode",
            description="Configured settlement lane for this DAG run, or null if legacy.",
        ),
    ]
    settlement_quality: Annotated[
        SettlementQuality | None,
        Field(
            alias="settlementQuality",
            description="Observed settlement completeness quality, or null when unsettled.",
        ),
    ]
    settlement_quality_reason: Annotated[
        SettlementQualityReason | None,
        Field(
            alias="settlementQualityReason",
            description="Reported cause of a degraded settlement quality, or null when none.",
        ),
    ]
    active_escalation: Annotated[
        DagRunEscalationSchema | None,
        Field(
            alias="activeEscalation",
            description="Open HUMAN_REVIEW escalation details, or null when none is open.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional panel or driver keys are omitted.

        Args:
            value: Unvalidated inspection payload.
        Return:
            Normalized inspection payload ready for strict validation.
        """
        result = fill_optional_wire_keys(
            value=value,
            defaults=(
                ("verificationPanel", None),
                ("driverStatus", None),
                ("terminalDisposition", None),
                ("terminalSummary", None),
                ("settlementMode", None),
                ("settlementQuality", None),
                ("settlementQualityReason", None),
                ("activeEscalation", None),
            ),
        )
        return result


class DeleteDagRunResponse(StrictSchemaModel):
    """Authoritative hard-delete receipt from DELETE /v1/workspaces/{id}/dag-runs/{id}."""

    workspace_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="workspaceId", description="Workspace UUID owning the DAG run."),
    ]
    dag_run_id: Annotated[
        NonNilCanonicalDagRunUUID,
        Field(alias="dagRunId", description="Target DAG-run UUID."),
    ]
    deleted: Annotated[
        bool,
        Field(description="True when the DAG run existed and was hard-deleted."),
    ]
