"""Strict schemas for S5 degraded-mode subsystem health isolation and 1-click Doctor playbooks."""

from typing import Annotated

from pydantic import Field, JsonValue, model_validator

from app.console.schema.types.console_system_health_types import WireDoctorActionKind
from app.shared.base_schema import StrictSchemaModel
from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.gateway.console_system_health_enums import (
    DoctorActionKindEnum,
    DoctorReceiptStatusEnum,
    SubsystemDiagnosticReasonEnum,
    SubsystemHealthStateEnum,
    SubsystemIdEnum,
    SubsystemTierEnum,
    SystemHealthBudgetEnum,
)
from app.shared.types.wire_scalar_types import fill_optional_wire_keys

_I64_MAX = 9_223_372_036_854_775_807
_DOCTOR_REQUEST_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("projectId", None),
    ("requestId", None),
)


class ConsoleSystemHealthQueryFilter(BaseFilter):
    """Optional GET query filter scoping system-health diagnostics to an active project."""

    project_id: Annotated[
        str | None,
        Field(
            alias="projectId",
            max_length=128,
            description="Optional active Console project identifier for CodeGraph index probes.",
        ),
    ] = None


class SubsystemHealthEntry(StrictSchemaModel):
    """Isolated health probe status for one core or auxiliary Console subsystem."""

    subsystem: Annotated[
        SubsystemIdEnum,
        Field(description="Closed subsystem identifier."),
    ]
    tier: Annotated[
        SubsystemTierEnum,
        Field(description="Authority tier (CORE or AUXILIARY)."),
    ]
    status: Annotated[
        SubsystemHealthStateEnum,
        Field(description="Observed tri-state health (HEALTHY, DEGRADED, or OFFLINE)."),
    ]
    reason_code: Annotated[
        SubsystemDiagnosticReasonEnum,
        Field(alias="reasonCode", description="Machine-readable diagnostic reason code."),
    ]
    summary: Annotated[
        str,
        Field(
            min_length=1,
            max_length=int(SystemHealthBudgetEnum.MAX_DETAIL_CHARS),
            description="Concise human-readable status summary.",
        ),
    ]
    impact: Annotated[
        str | None,
        Field(
            max_length=int(SystemHealthBudgetEnum.MAX_DETAIL_CHARS),
            description="Non-intrusive degraded impact badge text when impaired, else None.",
        ),
    ]
    latency_ms: Annotated[
        int | None,
        Field(
            alias="latencyMs",
            ge=0,
            description="Observed bounded probe latency in milliseconds when measured.",
        ),
    ]
    recommended_action: Annotated[
        DoctorActionKindEnum | None,
        Field(
            alias="recommendedAction",
            description="Suggested 1-click idempotent Doctor playbook action when impaired.",
        ),
    ]


class ConsoleSystemHealthResponse(StrictSchemaModel):
    """Separated core-vs-auxiliary health aggregation isolating auxiliary degradation."""

    overall_status: Annotated[
        SubsystemHealthStateEnum,
        Field(alias="overallStatus", description="Aggregated overall Console health state."),
    ]
    core_operational: Annotated[
        bool,
        Field(
            alias="coreOperational",
            description="True when both core authorities (Forge and Orchestration) are HEALTHY.",
        ),
    ]
    degraded_auxiliary_count: Annotated[
        int,
        Field(
            alias="degradedAuxiliaryCount",
            ge=0,
            description="Count of auxiliary subsystems currently DEGRADED or OFFLINE.",
        ),
    ]
    checked_at_ms: Annotated[
        int,
        Field(
            alias="checkedAtMs",
            ge=0,
            le=_I64_MAX,
            description="Server probe completion timestamp in Unix milliseconds.",
        ),
    ]
    core: Annotated[
        list[SubsystemHealthEntry],
        Field(
            description="Core authority subsystem health entries (core_forge, core_orchestration)."
        ),
    ]
    auxiliary: Annotated[
        list[SubsystemHealthEntry],
        Field(
            description=(
                "Auxiliary subsystem entries (aux_notifications, aux_alexandria, "
                "aux_codegraph, aux_runner) isolated from core operations."
            ),
        ),
    ]
    available_doctor_actions: Annotated[
        list[DoctorActionKindEnum],
        Field(
            alias="availableDoctorActions",
            description="Closed list of idempotent 1-click Doctor actions exposed by this BFF.",
        ),
    ]


class ConsoleDoctorActionRequest(StrictSchemaModel):
    """Strict request payload executing one idempotent 1-click Doctor playbook."""

    action: Annotated[
        WireDoctorActionKind,
        Field(description="Target idempotent Doctor playbook action."),
    ]
    project_id: Annotated[
        str | None,
        Field(
            alias="projectId",
            max_length=128,
            description="Optional Console project identifier scoping workspace/CodeGraph checks.",
        ),
    ]
    request_id: Annotated[
        str | None,
        Field(
            alias="requestId",
            max_length=128,
            description="Optional caller idempotency key producing a deterministic receiptId.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None for omitted optional projectId and requestId fields.

        Args:
            value: Unvalidated Doctor playbook JSON request payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_DOCTOR_REQUEST_OPTIONAL_KEYS)
        return result


class ConsoleDoctorStepResult(StrictSchemaModel):
    """One deterministic diagnostic or recovery step recorded inside a Doctor receipt."""

    name: Annotated[
        str,
        Field(min_length=1, max_length=128, description="Step identifier."),
    ]
    status: Annotated[
        DoctorReceiptStatusEnum,
        Field(description="Step outcome (SUCCEEDED, DEGRADED, FAILED, or SKIPPED)."),
    ]
    reason_code: Annotated[
        SubsystemDiagnosticReasonEnum,
        Field(alias="reasonCode", description="Machine-readable diagnostic reason code."),
    ]
    detail: Annotated[
        str,
        Field(
            min_length=1,
            max_length=int(SystemHealthBudgetEnum.MAX_DETAIL_CHARS),
            description="Concise bounded diagnostic detail for this step.",
        ),
    ]


class ConsoleDoctorReceiptResponse(StrictSchemaModel):
    """Structured idempotent execution receipt returned by POST /diagnostics/console/doctor/run."""

    receipt_id: Annotated[
        str,
        Field(
            alias="receiptId",
            min_length=1,
            max_length=128,
            description="Stable execution receipt identifier.",
        ),
    ]
    action: Annotated[
        DoctorActionKindEnum,
        Field(description="Executed Doctor playbook action."),
    ]
    idempotent: Annotated[
        bool,
        Field(description="Always True; indicates the action is safe to re-run repeatedly."),
    ]
    status: Annotated[
        DoctorReceiptStatusEnum,
        Field(description="Aggregate playbook execution status."),
    ]
    subsystem: Annotated[
        SubsystemIdEnum | None,
        Field(description="Primary subsystem targeted by this playbook, when applicable."),
    ]
    before_status: Annotated[
        SubsystemHealthStateEnum | None,
        Field(alias="beforeStatus", description="Subsystem health observed before execution."),
    ]
    after_status: Annotated[
        SubsystemHealthStateEnum | None,
        Field(alias="afterStatus", description="Subsystem health observed after execution."),
    ]
    summary: Annotated[
        str,
        Field(
            min_length=1,
            max_length=int(SystemHealthBudgetEnum.MAX_DETAIL_CHARS),
            description="Concise human-readable playbook outcome summary.",
        ),
    ]
    executed_at_ms: Annotated[
        int,
        Field(
            alias="executedAtMs",
            ge=0,
            le=_I64_MAX,
            description="Playbook completion timestamp in Unix milliseconds.",
        ),
    ]
    steps: Annotated[
        list[ConsoleDoctorStepResult],
        Field(
            max_length=int(SystemHealthBudgetEnum.MAX_DOCTOR_STEPS),
            description="Ordered step-by-step verification and recovery outcomes.",
        ),
    ]
    recommended_commands: Annotated[
        list[str],
        Field(
            alias="recommendedCommands",
            max_length=int(SystemHealthBudgetEnum.MAX_RECOMMENDED_COMMANDS),
            description="Optional actionable CLI commands for manual follow-up when degraded.",
        ),
    ]
