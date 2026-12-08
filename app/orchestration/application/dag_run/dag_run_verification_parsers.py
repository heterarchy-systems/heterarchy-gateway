"""Source-shape parsers for Orchestration DAG-run verification panels, gates, and criteria."""

from functools import partial

from pydantic import JsonValue

from app.orchestration.application.inner_dto.dag_run.dag_run_state_inner_dto import (
    DagRunAcceptanceCriterionDto,
    DagRunConvergenceGateDto,
    DagRunPanelSeatDto,
    DagRunVerdictDto,
    DagRunVerificationPanelDto,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunAcceptanceCriterionStatusEnum,
    DagRunPanelSeatKindEnum,
    DagRunVerdictOutcomeEnum,
)
from app.shared.types.wire_scalar_types import UINT32_MAX, parse_wire_enum, parse_wire_uuid
from app.shared.utils.wire_type_validation import (
    parse_wire_bool,
    parse_wire_int,
    parse_wire_object_items,
    parse_wire_str,
    require_wire_object,
    wire_optional,
)

_PANEL_KEYS = (
    "panelId",
    "dagRunId",
    "workspaceId",
    "requiredQuorum",
    "autoCreated",
    "seats",
    "createdAtMs",
    "replayed",
)


def parse_dag_run_panel_seat(value: JsonValue) -> DagRunPanelSeatDto:
    """Parse one source DAG-run verification panel seat.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable panel seat DTO.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=("memberId", "seatKind", "assignedAtMs"),
        label="DAG-run result",
    )
    result = DagRunPanelSeatDto(
        member_id=parse_wire_uuid(value=payload["memberId"]),
        seat_kind=parse_wire_enum(enum_type=DagRunPanelSeatKindEnum, value=payload["seatKind"]),
        assigned_at_ms=parse_wire_int(value=payload["assignedAtMs"], label="assignedAtMs"),
    )
    return result


def parse_dag_run_verification_panel(value: JsonValue) -> DagRunVerificationPanelDto:
    """Parse one source DAG-run verification panel with nested seats.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable verification panel DTO.
    """
    payload = require_wire_object(payload=value, required_keys=_PANEL_KEYS, label="DAG-run result")
    seats = parse_wire_object_items(
        value=payload["seats"], parser=parse_dag_run_panel_seat, label="seats"
    )
    result = DagRunVerificationPanelDto(
        panel_id=parse_wire_uuid(value=payload["panelId"]),
        dag_run_id=parse_wire_uuid(value=payload["dagRunId"]),
        workspace_id=parse_wire_uuid(value=payload["workspaceId"]),
        required_quorum=parse_wire_int(
            value=payload["requiredQuorum"],
            minimum=0,
            maximum=UINT32_MAX,
            label="requiredQuorum",
        ),
        auto_created=parse_wire_bool(value=payload["autoCreated"], label="autoCreated"),
        seats=seats,
        created_at_ms=parse_wire_int(value=payload["createdAtMs"], label="createdAtMs"),
        replayed=parse_wire_bool(value=payload["replayed"], label="replayed"),
    )
    return result


def parse_dag_run_verdict(value: JsonValue) -> DagRunVerdictDto:
    """Parse one source immutable DAG-run verifier verdict.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable DAG-run verdict DTO.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=(
            "verdictId",
            "requestId",
            "panelId",
            "dagRunId",
            "verifierMemberId",
            "outcome",
            "reviewedDiffDigestHex",
            "rationale",
            "recordedAtMs",
            "replayed",
        ),
        label="DAG-run result",
    )
    result = DagRunVerdictDto(
        verdict_id=parse_wire_uuid(value=payload["verdictId"]),
        request_id=parse_wire_uuid(value=payload["requestId"]),
        panel_id=parse_wire_uuid(value=payload["panelId"]),
        dag_run_id=parse_wire_uuid(value=payload["dagRunId"]),
        verifier_member_id=parse_wire_uuid(value=payload["verifierMemberId"]),
        outcome=parse_wire_enum(enum_type=DagRunVerdictOutcomeEnum, value=payload["outcome"]),
        reviewed_diff_digest_hex=parse_wire_str(
            value=payload["reviewedDiffDigestHex"], label="reviewedDiffDigestHex"
        ),
        rationale=parse_wire_str(value=payload["rationale"], label="rationale"),
        recorded_at_ms=parse_wire_int(value=payload["recordedAtMs"], label="recordedAtMs"),
        replayed=parse_wire_bool(value=payload["replayed"], label="replayed"),
    )
    return result


def parse_dag_run_acceptance_criterion(value: JsonValue) -> DagRunAcceptanceCriterionDto:
    """Parse one source acceptance criterion and its closed evaluation status.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable acceptance criterion DTO.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=("id", "text", "status", "evidence"),
        label="DAG-run acceptance criterion",
    )
    result = DagRunAcceptanceCriterionDto(
        id=parse_wire_str(value=payload["id"], label="acceptance criterion id"),
        text=parse_wire_str(value=payload["text"], label="acceptance criterion text"),
        status=parse_wire_enum(
            enum_type=DagRunAcceptanceCriterionStatusEnum,
            value=payload["status"],
        ),
        evidence=wire_optional(
            value=payload["evidence"],
            parser=partial(parse_wire_str, label="acceptance criterion evidence"),
        ),
    )
    return result


def parse_dag_run_convergence_gate(value: JsonValue) -> DagRunConvergenceGateDto:
    """Parse one source verified DAG-run convergence gate.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable convergence gate DTO.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=(
            "panelId",
            "dagRunId",
            "convergedDiffDigestHex",
            "requiredQuorum",
            "acceptedVerdicts",
        ),
        label="DAG-run result",
    )
    verdicts = parse_wire_object_items(
        value=payload["acceptedVerdicts"],
        parser=parse_dag_run_verdict,
        label="acceptedVerdicts",
    )
    result = DagRunConvergenceGateDto(
        panel_id=parse_wire_uuid(value=payload["panelId"]),
        dag_run_id=parse_wire_uuid(value=payload["dagRunId"]),
        converged_diff_digest_hex=parse_wire_str(
            value=payload["convergedDiffDigestHex"], label="convergedDiffDigestHex"
        ),
        required_quorum=parse_wire_int(
            value=payload["requiredQuorum"],
            minimum=0,
            maximum=UINT32_MAX,
            label="requiredQuorum",
        ),
        accepted_verdicts=verdicts,
    )
    return result
