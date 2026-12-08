"""Normalize Orchestration DAG-run structured event replies and enforce source client fences."""

from functools import partial
from uuid import UUID

from fastapi import status
from pydantic import JsonValue

from app.orchestration.application.dag_run.dag_run_state_parsers import (
    parse_dag_run,
    parse_dag_run_event,
)
from app.orchestration.application.dag_run.dag_run_verification_parsers import (
    parse_dag_run_convergence_gate,
    parse_dag_run_verdict,
    parse_dag_run_verification_panel,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_event_inner_dto import (
    ConvergeDagRunResponseDto,
    DagRunEventsPageResponseDto,
    PostDagRunEventResponseDto,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_state_inner_dto import DagRunDto
from app.orchestration.application.inner_dto.types.dag_run.dag_run_event_types import (
    ConvergeDagRunResponseDict,
    DagRunEventsPageResponseDict,
    PostDagRunEventResponseDict,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_state_types import (
    DagRunDict,
    DagRunVerdictDict,
    DagRunVerificationPanelDict,
)
from app.orchestration.schema.types.orchestration_types import UInt32
from app.shared.filter_module.orchestration_filter import (
    MAX_DAG_RUN_EVENTS_PAGE_SIZE,
    DagRunEventsFilter,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import DagRunEventAuthorKindEnum
from app.shared.types.threaded_mapping import threaded_map
from app.shared.types.wire_scalar_types import UINT64_MAX
from app.shared.utils.wire_type_validation import (
    parse_wire_array,
    parse_wire_bool,
    parse_wire_int,
    parse_wire_uuid_tuple,
    require_wire_object,
    wire_optional,
)

_POST_EVENT_REQUIRED_KEYS = (
    "event",
    "wokenMemberIds",
    "coalescedWakeMemberIds",
    "replayed",
)
_EVENTS_PAGE_REQUIRED_KEYS = ("events", "hasMore")
_EVENTS_PAGE_OPTIONAL_KEYS = ("nextAfterSeq",)
_CONVERGENCE_REQUIRED_KEYS = ("run", "settled")
_CONVERGENCE_OPTIONAL_KEYS = ("gate",)


def _require_valid_run(run: DagRunDto, workspace_id: UUID, dag_run_id: UUID) -> None:
    """Apply the source client run validity and path identity checks.

    Args:
        run: Parsed source run record.
        workspace_id: Expected path workspace UUID.
        dag_run_id: Expected path run UUID.
    Return:
        None.
    """
    if run.dag_run_id.int == 0 or run.workspace_id != workspace_id or run.dag_run_id != dag_run_id:
        raise ValueError("DAG-run response path identity mismatch")
    if not run.title or run.revision < 1 or run.created_at_ms < 0:
        raise ValueError("DAG-run response failed source validity checks")
    if run.updated_at_ms < run.created_at_ms:
        raise ValueError("DAG-run response update time precedes creation time")


def _validate_replay_status(status_code: int, replayed: bool) -> None:
    """Require status code to agree with source replay metadata.

    Args:
        status_code: Original Orchestration success status.
        replayed: Source idempotency replay flag.
    Return:
        None.
    """
    expected_status = status.HTTP_200_OK if replayed else status.HTTP_201_CREATED
    if status_code != expected_status:
        raise ValueError("DAG-run replay metadata does not match source HTTP status")


def validate_post_event_status(
    status_code: int,
    response: PostDagRunEventResponseDict,
) -> None:
    """Validate event post status against its replay flag.

    Args:
        status_code: Original Orchestration success status.
        response: Typed event post response.
    Return:
        None.
    """
    _validate_replay_status(status_code=status_code, replayed=response["replayed"])


def validate_panel_status(status_code: int, response: DagRunVerificationPanelDict) -> None:
    """Validate panel creation status against its replay flag.

    Args:
        status_code: Original Orchestration success status.
        response: Typed verification panel response.
    Return:
        None.
    """
    _validate_replay_status(status_code=status_code, replayed=response["replayed"])


def validate_verdict_status(status_code: int, response: DagRunVerdictDict) -> None:
    """Validate verdict recording status against its replay flag.

    Args:
        status_code: Original Orchestration success status.
        response: Typed verifier verdict response.
    Return:
        None.
    """
    _validate_replay_status(status_code=status_code, replayed=response["replayed"])


def parse_post_event_result(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
    expected_event_id: UUID,
    expected_author_member_id: UUID | None,
) -> PostDagRunEventResponseDict:
    """Parse post response and enforce the source client correlation fences.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Exact Workspace path UUID.
        expected_dag_run_id: Exact DAG-run path UUID.
        expected_event_id: Exact event UUID from the request.
        expected_author_member_id: Requested author member UUID or system None.
    Return:
        Complete typed structured event post result.
    """
    payload = require_wire_object(
        payload=value, required_keys=_POST_EVENT_REQUIRED_KEYS, optional_keys=()
    )
    event = parse_dag_run_event(value=payload["event"])
    if event.event_id != expected_event_id or event.seq == 0:
        raise ValueError("DAG-run event response identity or sequence mismatch")
    if event.workspace_id != expected_workspace_id or event.dag_run_id != expected_dag_run_id:
        raise ValueError("DAG-run event response path identity mismatch")
    expected_author_kind = (
        DagRunEventAuthorKindEnum.SYSTEM
        if expected_author_member_id is None
        else DagRunEventAuthorKindEnum.MEMBER
    )
    if (
        event.author_member_id != expected_author_member_id
        or event.author_kind != expected_author_kind
    ):
        raise ValueError("DAG-run event response author mismatch")
    result = PostDagRunEventResponseDto(
        event=event,
        woken_member_ids=parse_wire_uuid_tuple(
            value=payload["wokenMemberIds"], label="wokenMemberIds"
        ),
        coalesced_wake_member_ids=parse_wire_uuid_tuple(
            value=payload["coalescedWakeMemberIds"],
            label="coalescedWakeMemberIds",
        ),
        replayed=parse_wire_bool(value=payload["replayed"], label="replayed"),
    ).to_dict()
    return result


def parse_events_page_result(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
    filters: DagRunEventsFilter,
) -> DagRunEventsPageResponseDict:
    """Parse one events page and enforce source cursor, order and count.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Exact Workspace path UUID.
        expected_dag_run_id: Exact DAG-run path UUID.
        filters: Validated events query filters.
    Return:
        Complete typed incremental events page.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=_EVENTS_PAGE_REQUIRED_KEYS,
        optional_keys=_EVENTS_PAGE_OPTIONAL_KEYS,
    )
    event_items = parse_wire_array(value=payload["events"], label="events")
    events = tuple(threaded_map(function=parse_dag_run_event, values=event_items))
    next_after_seq = wire_optional(
        value=payload.get("nextAfterSeq"),
        parser=partial(parse_wire_int, minimum=0, maximum=UINT64_MAX, label="nextAfterSeq"),
    )
    page = DagRunEventsPageResponseDto(
        events=events,
        next_after_seq=next_after_seq,
        has_more=parse_wire_bool(value=payload["hasMore"], label="hasMore"),
    )
    _validate_events_page(
        page=page,
        expected_workspace_id=expected_workspace_id,
        expected_dag_run_id=expected_dag_run_id,
        filters=filters,
    )
    result = page.to_dict()
    return result


def _validate_events_page(
    page: DagRunEventsPageResponseDto,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
    filters: DagRunEventsFilter,
) -> None:
    """Apply the source client's bounded, strictly increasing page checks.

    Args:
        page: Parsed immutable source events page.
        expected_workspace_id: Exact Workspace path UUID.
        expected_dag_run_id: Exact DAG-run path UUID.
        filters: Validated request query filters.
    Return:
        None.
    """
    result_limit = filters.limit if filters.limit is not None else MAX_DAG_RUN_EVENTS_PAGE_SIZE
    after_seq = filters.after_seq if filters.after_seq is not None else 0
    if len(page.events) > result_limit:
        raise ValueError("DAG-run events page exceeded the requested limit")
    for event in page.events:
        if event.event_id.int == 0:
            raise ValueError("DAG-run events page contains a nil event ID")
        if event.workspace_id != expected_workspace_id or event.dag_run_id != expected_dag_run_id:
            raise ValueError("DAG-run events page contains a foreign path identity")
        if event.seq <= after_seq:
            raise ValueError("DAG-run events page contains an event at or before its cursor")
    for previous, current in zip(page.events, page.events[1:], strict=False):
        if previous.seq >= current.seq:
            raise ValueError("DAG-run events page sequences are not strictly increasing")


def parse_panel_result(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
    expected_required_quorum: UInt32,
) -> DagRunVerificationPanelDict:
    """Parse a verification panel and validate its source correlation.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Exact Workspace path UUID.
        expected_dag_run_id: Exact DAG-run path UUID.
        expected_required_quorum: Quorum supplied by the request.
    Return:
        Complete typed verification panel.
    """
    panel = parse_dag_run_verification_panel(value=value)
    if panel.panel_id.int == 0:
        raise ValueError("DAG-run panel response has a nil panel ID")
    if panel.workspace_id != expected_workspace_id or panel.dag_run_id != expected_dag_run_id:
        raise ValueError("DAG-run panel response path identity mismatch")
    if panel.required_quorum != expected_required_quorum:
        raise ValueError("DAG-run panel response quorum mismatch")
    result = panel.to_dict()
    return result


def parse_verdict_result(
    value: JsonValue,
    *,
    expected_request_id: UUID,
    expected_dag_run_id: UUID,
    expected_verifier_member_id: UUID,
    expected_panel_id: UUID | None,
) -> DagRunVerdictDict:
    """Parse verdict response and validate request, verifier, run and panel.

    Args:
        value: Decoded Orchestration response JSON.
        expected_request_id: Exact request UUID.
        expected_dag_run_id: Exact DAG-run path UUID.
        expected_verifier_member_id: Exact verifier UUID from the request.
        expected_panel_id: Explicit panel UUID, when supplied.
    Return:
        Complete typed verifier verdict.
    """
    verdict = parse_dag_run_verdict(value=value)
    if verdict.verdict_id.int == 0 or verdict.panel_id.int == 0:
        raise ValueError("DAG-run verdict response contains a nil verdict or panel ID")
    if verdict.request_id != expected_request_id or verdict.dag_run_id != expected_dag_run_id:
        raise ValueError("DAG-run verdict response request or run identity mismatch")
    if verdict.verifier_member_id != expected_verifier_member_id:
        raise ValueError("DAG-run verdict response verifier identity mismatch")
    if expected_panel_id is not None and verdict.panel_id != expected_panel_id:
        raise ValueError("DAG-run verdict response panel identity mismatch")
    result = verdict.to_dict()
    return result


def parse_convergence_result(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
) -> ConvergeDagRunResponseDict:
    """Parse convergence response and validate the changed run identity.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Exact Workspace path UUID.
        expected_dag_run_id: Exact DAG-run path UUID.
    Return:
        Complete typed convergence response.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=_CONVERGENCE_REQUIRED_KEYS,
        optional_keys=_CONVERGENCE_OPTIONAL_KEYS,
    )
    run = parse_dag_run(value=payload["run"])
    _require_valid_run(run=run, workspace_id=expected_workspace_id, dag_run_id=expected_dag_run_id)
    gate = wire_optional(value=payload.get("gate"), parser=parse_dag_run_convergence_gate)
    result = ConvergeDagRunResponseDto(
        run=run,
        settled=parse_wire_bool(value=payload["settled"], label="settled"),
        gate=gate,
    ).to_dict()
    return result


def parse_settlement_result(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
) -> ConvergeDagRunResponseDict:
    """Parse settlement response and require its settled result.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Exact Workspace path UUID.
        expected_dag_run_id: Exact DAG-run path UUID.
    Return:
        Complete typed settlement response.
    """
    result = parse_convergence_result(
        value=value,
        expected_workspace_id=expected_workspace_id,
        expected_dag_run_id=expected_dag_run_id,
    )
    if not result["settled"]:
        raise ValueError("DAG-run settlement response did not mark the run settled")
    return result


def parse_abort_result(
    value: JsonValue,
    *,
    expected_workspace_id: UUID,
    expected_dag_run_id: UUID,
) -> DagRunDict:
    """Parse aborted run and validate source path identity and run validity.

    Args:
        value: Decoded Orchestration response JSON.
        expected_workspace_id: Exact Workspace path UUID.
        expected_dag_run_id: Exact DAG-run path UUID.
    Return:
        Complete typed DAG-run response.
    """
    run = parse_dag_run(value=value)
    _require_valid_run(run=run, workspace_id=expected_workspace_id, dag_run_id=expected_dag_run_id)
    result = run.to_dict()
    return result
