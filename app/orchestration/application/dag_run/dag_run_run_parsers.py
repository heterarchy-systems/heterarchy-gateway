"""Wire parsers and identity validators for the Orchestration DAG-run lane."""

from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.dag_run.dag_run_state_parsers import (
    parse_dag_run,
    parse_dag_run_member,
)
from app.orchestration.application.dag_run.dag_run_verification_parsers import (
    parse_dag_run_acceptance_criterion,
    parse_dag_run_verdict,
    parse_dag_run_verification_panel,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_run_inner_dto import (
    CreateDagRunInnerDto,
    DagRunEscalationDto,
    DagRunInspectionInnerDto,
    DagRunListInnerDto,
    DeleteDagRunInnerDto,
    ForgeCreateDagRunInnerDto,
    KillDagRunMemberInnerDto,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_state_inner_dto import (
    DagRunDto,
    DagRunMemberDto,
)
from app.orchestration.application.inner_dto.orchestration_execution_dto import (
    PrincipalIdentityDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_run_types import (
    CreateDagRunResponseDict,
    DagRunInspectionResponseDict,
    DagRunListResponseDict,
    DeleteDagRunResponseDict,
    ForgeCreateDagRunResponseDict,
    KillDagRunMemberResponseDict,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_state_types import (
    DagRunMemberDict,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_run_schema import (
    DagRunMemberScopeIdentity,
    DagRunScopeIdentity,
    DeleteDagRunResponse,
)
from app.shared.exception import OrchestrationExcept
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    MAX_DAG_RUN_TERMINAL_SUMMARY_CHARS,
    DagRunDriverStatusEnum,
    DagRunEscalationReasonCodeEnum,
    DagRunTerminalDispositionEnum,
    DagSettlementModeEnum,
    EscalationLifecycleStatusEnum,
    SettlementQualityEnum,
)
from app.shared.ingredient_element.orchestration.principal_enums import PrincipalKindEnum
from app.shared.types.threaded_mapping import threaded_map
from app.shared.types.wire_scalar_types import parse_wire_enum, parse_wire_uuid
from app.shared.utils.wire_type_validation import (
    parse_wire_array,
    parse_wire_int,
    parse_wire_str,
    require_wire_object,
    wire_optional,
)


def parse_dag_run_escalation(value: JsonValue) -> DagRunEscalationDto:
    """Parse one persistent HUMAN_REVIEW escalation record from Orchestration wire JSON.

    Args:
        value: Decoded JSON object for ``activeEscalation``.
    Return:
        Typed immutable DagRunEscalationDto.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=(
            "escalationId",
            "reasonCode",
            "lifecycleStatus",
            "summary",
            "failedMemberIds",
            "openedAtMs",
        ),
        optional_keys=("resolvedAtMs", "resolvedBy"),
        label="DAG-run escalation",
    )
    failed_member_ids = tuple(
        parse_wire_uuid(item)
        for item in parse_wire_array(value=payload["failedMemberIds"], label="failedMemberIds")
    )
    return DagRunEscalationDto(
        escalation_id=parse_wire_uuid(payload["escalationId"]),
        reason_code=parse_wire_enum(DagRunEscalationReasonCodeEnum, payload["reasonCode"]),
        lifecycle_status=parse_wire_enum(EscalationLifecycleStatusEnum, payload["lifecycleStatus"]),
        summary=parse_wire_str(value=payload["summary"], label="summary"),
        failed_member_ids=failed_member_ids,
        opened_at_ms=parse_wire_int(value=payload["openedAtMs"], minimum=0, label="openedAtMs"),
        resolved_at_ms=wire_optional(
            value=payload.get("resolvedAtMs"),
            parser=partial(parse_wire_int, minimum=0, label="resolvedAtMs"),
        ),
        resolved_by=wire_optional(
            value=payload.get("resolvedBy"),
            parser=partial(parse_wire_str, label="resolvedBy"),
        ),
    )


def parse_dag_run_terminal_summary(value: JsonValue) -> str:
    """Parse and bound an optional coordinator terminal synthesis summary string.

    Args:
        value: Decoded Orchestration JSON value for ``terminalSummary``.
    Return:
        Validated summary string within MAX_DAG_RUN_TERMINAL_SUMMARY_CHARS.
    """
    parsed = parse_wire_str(value=value, label="terminalSummary")
    if len(parsed) > MAX_DAG_RUN_TERMINAL_SUMMARY_CHARS:
        raise ValueError("DAG-run terminalSummary exceeds maximum character length")
    return parsed


def validate_create_scope(
    workspace_id: UUID,
    scope: WorkspaceQueryScopeSchema | None,
) -> None:
    """Match the source client's Workspace-scope request preflight.

    Args:
        workspace_id: Workspace selected by the Gateway path.
        scope: Optional or required Workspace scope from a public DAG-run command.
    Return:
        None.
    """
    if scope is not None and (scope.workspace_id != workspace_id or scope.location_id.int == 0):
        raise OrchestrationExcept(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="orchestration_invalid_request",
            message="DAG-run scope does not match the Workspace path or has a nil Location identity",
            retryable=False,
            workspace_id=workspace_id,
        )


def validate_create_dag_run_status(
    status_code: int,
    result: CreateDagRunResponseDict | ForgeCreateDagRunResponseDict,
) -> None:
    """Keep new-run and exact-replay source statuses paired with replay state.

    Args:
        status_code: Original Orchestration HTTP status.
        result: Parsed create or replay result.
    Return:
        None.
    """
    expected_status = status.HTTP_200_OK if result["run"]["replayed"] else status.HTTP_201_CREATED
    if status_code != expected_status:
        raise ValueError("DAG-run replay marker does not match source HTTP status")


def parse_create_dag_run(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
) -> CreateDagRunResponseDict:
    """Parse and echo-check a DAG-run create response.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Workspace selected by the Gateway path.
    Return:
        Typed create result with normalized source-omitted optional values.
    """
    payload = require_wire_object(payload=value, required_keys=("run",), optional_keys=())
    run = parse_dag_run(value=payload["run"])
    _require_run_scope(expected_workspace_id=expected_workspace_id, run=run)
    result = CreateDagRunInnerDto(run=run).to_dict()
    return result


def parse_forge_create_dag_run(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
) -> ForgeCreateDagRunResponseDict:
    """Parse a Forge-backed create result and its authenticated creator.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Workspace selected by the Gateway path.
    Return:
        Typed run result with the validated authenticated principal.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=("run", "principal"),
        optional_keys=(),
    )
    run = parse_dag_run(value=payload["run"])
    principal_payload = require_wire_object(
        payload=payload["principal"],
        required_keys=("kind", "id"),
        optional_keys=(),
        label="DAG-run create principal",
    )
    principal = PrincipalIdentityDto(
        kind=parse_wire_enum(enum_type=PrincipalKindEnum, value=principal_payload["kind"]),
        id=parse_wire_str(value=principal_payload["id"], label="DAG-run create principal id"),
    )
    _require_run_scope(expected_workspace_id=expected_workspace_id, run=run)
    result = ForgeCreateDagRunInnerDto(run=run, principal=principal).to_dict()
    return result


def parse_dag_run_list(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    max_result_count: int,
) -> DagRunListResponseDict:
    """Parse and workspace-check one bounded run list.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Workspace selected by the Gateway path.
        max_result_count: Maximum number of results selected by the source query.
    Return:
        Typed DAG-run list result.
    """
    payload = require_wire_object(payload=value, required_keys=("runs",), optional_keys=())
    raw_runs = parse_wire_array(value=payload["runs"], label="runs")
    if len(raw_runs) > max_result_count:
        raise ValueError("DAG-run list exceeded the requested result limit")
    runs = tuple(threaded_map(function=parse_dag_run, values=raw_runs))
    for run in runs:
        _require_run_scope(expected_workspace_id=expected_workspace_id, run=run)
    result = DagRunListInnerDto(runs=runs).to_dict()
    return result


def parse_dag_run_inspection(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
) -> DagRunInspectionResponseDict:
    """Parse a full inspection and check every source run scope echo.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Workspace selected by the Gateway path.
        expected_dag_run_id: DAG run selected by the Gateway path.
    Return:
        Typed immutable inspection snapshot.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=("run", "members", "verdicts", "acceptanceCriteria"),
        optional_keys=(
            "verificationPanel",
            "driverStatus",
            "terminalDisposition",
            "terminalSummary",
            "settlementMode",
            "settlementQuality",
            "activeEscalation",
        ),
    )
    run = parse_dag_run(value=payload["run"])
    members = tuple(
        threaded_map(
            function=parse_dag_run_member,
            values=parse_wire_array(value=payload["members"], label="members"),
        )
    )
    panel = wire_optional(
        value=payload.get("verificationPanel"), parser=parse_dag_run_verification_panel
    )
    verdicts = tuple(
        threaded_map(
            function=parse_dag_run_verdict,
            values=parse_wire_array(value=payload["verdicts"], label="verdicts"),
        )
    )
    _require_run_path_identity(
        expected_workspace_id=expected_workspace_id,
        expected_dag_run_id=expected_dag_run_id,
        observed_workspace_id=run.workspace_id,
        observed_dag_run_id=run.dag_run_id,
    )
    for member in members:
        _require_member_scope(
            expected_workspace_id=expected_workspace_id,
            expected_dag_run_id=expected_dag_run_id,
            member=member,
        )
    for verdict in verdicts:
        if verdict.dag_run_id != expected_dag_run_id:
            raise ValueError("DAG-run verdict run identity does not match its path")
    if panel is not None:
        _require_run_path_identity(
            expected_workspace_id=expected_workspace_id,
            expected_dag_run_id=expected_dag_run_id,
            observed_workspace_id=panel.workspace_id,
            observed_dag_run_id=panel.dag_run_id,
        )
    driver_status = wire_optional(
        value=payload.get("driverStatus"),
        parser=partial(parse_wire_enum, DagRunDriverStatusEnum),
    )
    terminal_disposition = wire_optional(
        value=payload.get("terminalDisposition"),
        parser=partial(parse_wire_enum, DagRunTerminalDispositionEnum),
    )
    terminal_summary = wire_optional(
        value=payload.get("terminalSummary"),
        parser=parse_dag_run_terminal_summary,
    )
    acceptance_criteria = tuple(
        parse_dag_run_acceptance_criterion(value=item)
        for item in parse_wire_array(
            value=payload["acceptanceCriteria"], label="acceptanceCriteria"
        )
    )
    settlement_mode = wire_optional(
        value=payload.get("settlementMode"),
        parser=partial(parse_wire_enum, DagSettlementModeEnum),
    )
    settlement_quality = wire_optional(
        value=payload.get("settlementQuality"),
        parser=partial(parse_wire_enum, SettlementQualityEnum),
    )
    active_escalation = wire_optional(
        value=payload.get("activeEscalation"),
        parser=parse_dag_run_escalation,
    )
    result = DagRunInspectionInnerDto(
        run=run,
        members=members,
        verification_panel=panel,
        verdicts=verdicts,
        driver_status=driver_status,
        terminal_disposition=terminal_disposition,
        terminal_summary=terminal_summary,
        acceptance_criteria=acceptance_criteria,
        settlement_mode=settlement_mode,
        settlement_quality=settlement_quality,
        active_escalation=active_escalation,
    ).to_dict()
    return result


def parse_added_member(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
    expected_member_id: UUID,
) -> DagRunMemberDict:
    """Parse and path-check one added member response.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Workspace selected by the Gateway path.
        expected_dag_run_id: DAG run selected by the Gateway path.
        expected_member_id: Member identity from the public request.
    Return:
        Typed member response.
    """
    member = parse_dag_run_member(value=value)
    require_member_path_identity(
        expected_workspace_id=expected_workspace_id,
        expected_dag_run_id=expected_dag_run_id,
        expected_member_id=expected_member_id,
        member=member,
    )
    result = member.to_dict()
    return result


def parse_killed_members(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
    expected_member_id: UUID,
) -> KillDagRunMemberResponseDict:
    """Parse and scope-check the target and cascade-killed members.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Workspace selected by the Gateway path.
        expected_dag_run_id: DAG run selected by the Gateway path.
        expected_member_id: Target member selected by the Gateway path.
    Return:
        Typed killed-member result.
    """
    payload = require_wire_object(payload=value, required_keys=("killedMembers",), optional_keys=())
    members = tuple(
        threaded_map(
            function=parse_dag_run_member,
            values=parse_wire_array(value=payload["killedMembers"], label="killedMembers"),
        )
    )
    for member in members:
        _require_member_scope(
            expected_workspace_id=expected_workspace_id,
            expected_dag_run_id=expected_dag_run_id,
            member=member,
        )
    if not any(member.member_id == expected_member_id for member in members):
        raise ValueError("DAG-run kill response omitted the requested member")
    result = KillDagRunMemberInnerDto(killed_members=members).to_dict()
    return result


def _require_run_scope(expected_workspace_id: UUID, run: DagRunDto) -> None:
    """Require one source run to remain inside the requested Workspace.

    Args:
        expected_workspace_id: Workspace selected by the Gateway path.
        run: Parsed source run record.
    Return:
        None.
    """
    expected = DagRunScopeIdentity(
        workspace_id=expected_workspace_id,
        dag_run_id=run.dag_run_id,
    )
    observed = DagRunScopeIdentity(
        workspace_id=run.workspace_id,
        dag_run_id=run.dag_run_id,
    )
    if expected != observed or run.dag_run_id.int == 0:
        raise ValueError("DAG-run response identity does not match its Workspace path")


def _require_run_path_identity(
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
    observed_workspace_id: UUID,
    observed_dag_run_id: UUID,
) -> None:
    """Require a source run identity to match both Gateway path coordinates.

    Args:
        expected_workspace_id: Workspace selected by the Gateway path.
        expected_dag_run_id: DAG run selected by the Gateway path.
        observed_workspace_id: Workspace echoed by Orchestration.
        observed_dag_run_id: DAG run echoed by Orchestration.
    Return:
        None.
    """
    expected = DagRunScopeIdentity(
        workspace_id=expected_workspace_id,
        dag_run_id=expected_dag_run_id,
    )
    observed = DagRunScopeIdentity(
        workspace_id=observed_workspace_id,
        dag_run_id=observed_dag_run_id,
    )
    if expected != observed:
        raise ValueError("DAG-run response identity does not match its Workspace and run path")


def _require_member_scope(
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
    member: DagRunMemberDto,
) -> None:
    """Require one source member to remain inside the requested run.

    Args:
        expected_workspace_id: Workspace selected by the Gateway path.
        expected_dag_run_id: DAG run selected by the Gateway path.
        member: Parsed source member record.
    Return:
        None.
    """
    require_member_path_identity(
        expected_workspace_id=expected_workspace_id,
        expected_dag_run_id=expected_dag_run_id,
        expected_member_id=member.member_id,
        member=member,
    )


def require_member_path_identity(
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
    expected_member_id: UUID,
    member: DagRunMemberDto,
) -> None:
    """Require one member identity to echo its route and request.

    Args:
        expected_workspace_id: Workspace selected by the Gateway path.
        expected_dag_run_id: DAG run selected by the Gateway path.
        expected_member_id: Member identity selected by the route or request.
        member: Parsed source member record.
    Return:
        None.
    """
    expected = DagRunMemberScopeIdentity(
        workspace_id=expected_workspace_id,
        dag_run_id=expected_dag_run_id,
        member_id=expected_member_id,
    )
    observed = DagRunMemberScopeIdentity(
        workspace_id=member.workspace_id,
        dag_run_id=member.dag_run_id,
        member_id=member.member_id,
    )
    if expected != observed or member.member_id.int == 0:
        raise ValueError("DAG-run member response identity does not match its route and request")


def parse_delete_dag_run(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
) -> DeleteDagRunResponseDict:
    """Parse and echo-check an authoritative DAG-run hard-delete response.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Workspace selected by the Gateway path.
        expected_dag_run_id: DAG run selected by the Gateway path.
    Return:
        Validated camelCase DAG-run hard-delete receipt dictionary.
    """
    schema = DeleteDagRunResponse.model_validate(value)
    if schema.workspace_id != expected_workspace_id or schema.dag_run_id != expected_dag_run_id:
        raise ValueError("DAG-run delete response identity does not match its route")
    result = DeleteDagRunInnerDto(
        workspace_id=schema.workspace_id,
        dag_run_id=schema.dag_run_id,
        deleted=schema.deleted,
    ).to_dict()
    return result
