"""Wire parsers and identity validators for the Orchestration DAG-run turn lane."""

from functools import partial
from uuid import UUID

from pydantic import JsonValue

from app.orchestration.application.dag_run.dag_run_run_parsers import (
    require_member_path_identity,
)
from app.orchestration.application.dag_run.dag_run_state_parsers import (
    parse_dag_run_event,
    parse_dag_run_member,
    parse_execution_preference,
)
from app.orchestration.application.dag_run.dag_run_turn_snapshot_parsers import (
    parse_committed_snapshot,
    parse_launch_ledger_record,
)
from app.orchestration.application.inner_dto.dag_run.dag_run_turn_inner_dto import (
    DagRunClaimedTurnBatchDto,
    DagRunModelSwitchInnerDto,
    DispatchDagRunTurnInnerDto,
    DispatchedTurnDispositionDto,
    DispatchedTurnSupervisionDto,
    ModelAutoFailoverReceiptDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_turn_types import (
    DagRunModelSwitchResponseDict,
    DispatchDagRunTurnResponseDict,
)
from app.shared.types.threaded_mapping import threaded_map
from app.shared.types.wire_scalar_types import (
    INT32_MAX,
    INT32_MIN,
    INT64_MAX,
    UINT64_MAX,
    parse_wire_uuid,
)
from app.shared.utils.wire_type_validation import (
    parse_wire_array,
    parse_wire_bool,
    parse_wire_int,
    parse_wire_str,
    parse_wire_uint32,
    require_wire_object,
    wire_optional,
)


def parse_dispatch_result(
    value: JsonValue,
    *,
    workspace_id: UUID,
    dag_run_id: UUID,
    member_id: UUID,
    snapshot_id: UUID,
) -> DispatchDagRunTurnResponseDict:
    """Parse and correlate the full supervised dispatch receipt.

    Args:
        value: Decoded Orchestration JSON result.
        workspace_id: Workspace identity selected by the route.
        dag_run_id: DAG-run identity selected by the route.
        member_id: Member identity selected by the route.
        snapshot_id: Snapshot identity supplied by the request.
    Return:
        Closed typed dispatch result.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=(
            "claimedBatch",
            "committedSnapshot",
            "supervision",
            "disposition",
            "usedParentSpawnerSlot",
        ),
    )
    response = DispatchDagRunTurnInnerDto(
        claimed_batch=_parse_claimed_batch(value=payload["claimedBatch"]),
        committed_snapshot=parse_committed_snapshot(value=payload["committedSnapshot"]),
        supervision=_parse_supervision(value=payload["supervision"]),
        disposition=_parse_disposition(value=payload["disposition"]),
        used_parent_spawner_slot=parse_wire_bool(
            value=payload["usedParentSpawnerSlot"], label="usedParentSpawnerSlot"
        ),
    )
    _require_dispatch_context(
        response=response,
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        member_id=member_id,
        snapshot_id=snapshot_id,
    )
    result = response.to_dict()
    return result


def parse_model_switch_result(
    value: JsonValue,
    *,
    workspace_id: UUID,
    dag_run_id: UUID,
    member_id: UUID,
) -> DagRunModelSwitchResponseDict:
    """Parse and correlate a source model-switch receipt.

    Args:
        value: Decoded Orchestration JSON result.
        workspace_id: Workspace identity selected by the route.
        dag_run_id: DAG-run identity selected by the route.
        member_id: Member identity selected by the route.
    Return:
        Closed typed model-switch result.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=("member", "profileId", "profileRevision", "resolvedPreference"),
    )
    preference = parse_execution_preference(value=payload["resolvedPreference"])
    response = DagRunModelSwitchInnerDto(
        member=parse_dag_run_member(value=payload["member"]),
        profile_id=parse_wire_uuid(value=payload["profileId"]),
        profile_revision=parse_wire_int(
            value=payload["profileRevision"],
            minimum=1,
            maximum=INT64_MAX,
            label="profileRevision",
        ),
        resolved_preference=preference,
    )
    require_member_path_identity(
        member=response.member,
        expected_workspace_id=workspace_id,
        expected_dag_run_id=dag_run_id,
        expected_member_id=member_id,
    )
    if response.profile_id.int == 0 or response.profile_revision <= 0:
        raise ValueError("Model-switch response contains an invalid Profile identity or revision")
    result = response.to_dict()
    return result


def _parse_claimed_batch(value: JsonValue) -> DagRunClaimedTurnBatchDto:
    """Parse one exact source claimed turn batch and its bounded structured events.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable source claimed turn batch DTO.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=(
            "dagRunId",
            "member",
            "snapshotId",
            "committedSeenSeq",
            "inflightTargetSeq",
            "events",
            "totalBodyBytes",
        ),
    )
    event_values = parse_wire_array(value=payload["events"], label="events")
    events = tuple(threaded_map(function=parse_dag_run_event, values=event_values))
    result = DagRunClaimedTurnBatchDto(
        dag_run_id=parse_wire_uuid(value=payload["dagRunId"]),
        member=parse_dag_run_member(value=payload["member"]),
        snapshot_id=parse_wire_uuid(value=payload["snapshotId"]),
        committed_seen_seq=parse_wire_int(
            value=payload["committedSeenSeq"],
            minimum=0,
            maximum=UINT64_MAX,
            label="committedSeenSeq",
        ),
        inflight_target_seq=parse_wire_int(
            value=payload["inflightTargetSeq"],
            minimum=0,
            maximum=UINT64_MAX,
            label="inflightTargetSeq",
        ),
        events=events,
        total_body_bytes=parse_wire_int(
            value=payload["totalBodyBytes"],
            minimum=0,
            maximum=UINT64_MAX,
            label="totalBodyBytes",
        ),
    )
    return result


def _require_claimed_batch_context(
    batch: DagRunClaimedTurnBatchDto,
    workspace_id: UUID,
    dag_run_id: UUID,
    member_id: UUID,
    snapshot_id: UUID,
) -> None:
    """Check the source client claimed turn batch and member identity correlations.

    Args:
        batch: Parsed claimed turn batch.
        workspace_id: Workspace identity selected by the route.
        dag_run_id: DAG-run identity selected by the route.
        member_id: Member identity selected by the route.
        snapshot_id: Snapshot identity supplied by the request.
    """
    observed = (batch.dag_run_id, batch.snapshot_id)
    expected = (dag_run_id, snapshot_id)
    if observed != expected:
        raise ValueError("DAG-run claimed batch response escaped the requested run snapshot")
    require_member_path_identity(
        member=batch.member,
        expected_workspace_id=workspace_id,
        expected_dag_run_id=dag_run_id,
        expected_member_id=member_id,
    )


def _parse_supervision(value: JsonValue) -> DispatchedTurnSupervisionDto:
    """Parse one source supervision projection and launch-ledger record.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable dispatch supervision DTO.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=("status", "ledger"),
        optional_keys=("exitCode", "termination", "unknownReason"),
    )
    result = DispatchedTurnSupervisionDto(
        status=parse_wire_str(value=payload["status"], label="status"),
        ledger=parse_launch_ledger_record(value=payload["ledger"]),
        exit_code=wire_optional(
            value=payload.get("exitCode"),
            parser=partial(parse_wire_int, minimum=INT32_MIN, maximum=INT32_MAX, label="exitCode"),
        ),
        termination=wire_optional(
            value=payload.get("termination"),
            parser=partial(parse_wire_str, label="termination"),
        ),
        unknown_reason=wire_optional(
            value=payload.get("unknownReason"),
            parser=partial(parse_wire_str, label="unknownReason"),
        ),
    )
    return result


def _parse_auto_failover_receipt(value: JsonValue) -> ModelAutoFailoverReceiptDto:
    """Parse one source automatic model-failover receipt.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable automatic model-failover receipt DTO.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=(
            "workspaceId",
            "dagRunId",
            "memberId",
            "rosterName",
            "fromProvider",
            "fromModelId",
            "toProvider",
            "toModelId",
            "toEffect",
            "failureKind",
            "cooldownUntilMs",
            "switchOrdinalForTurn",
            "preservedCommittedSeenSeq",
            "switchedAtMs",
        ),
    )
    result = ModelAutoFailoverReceiptDto(
        workspace_id=parse_wire_uuid(value=payload["workspaceId"]),
        dag_run_id=parse_wire_uuid(value=payload["dagRunId"]),
        member_id=parse_wire_uuid(value=payload["memberId"]),
        roster_name=parse_wire_str(value=payload["rosterName"], label="rosterName"),
        from_provider=parse_wire_str(value=payload["fromProvider"], label="fromProvider"),
        from_model_id=parse_wire_str(value=payload["fromModelId"], label="fromModelId"),
        to_provider=parse_wire_str(value=payload["toProvider"], label="toProvider"),
        to_model_id=parse_wire_str(value=payload["toModelId"], label="toModelId"),
        to_effect=parse_wire_str(value=payload["toEffect"], label="toEffect"),
        failure_kind=parse_wire_str(value=payload["failureKind"], label="failureKind"),
        cooldown_until_ms=parse_wire_int(
            value=payload["cooldownUntilMs"], minimum=0, maximum=INT64_MAX, label="cooldownUntilMs"
        ),
        switch_ordinal_for_turn=parse_wire_uint32(
            value=payload["switchOrdinalForTurn"], label="switchOrdinalForTurn"
        ),
        preserved_committed_seen_seq=parse_wire_int(
            value=payload["preservedCommittedSeenSeq"],
            minimum=0,
            maximum=UINT64_MAX,
            label="preservedCommittedSeenSeq",
        ),
        switched_at_ms=parse_wire_int(
            value=payload["switchedAtMs"], minimum=0, maximum=INT64_MAX, label="switchedAtMs"
        ),
    )
    return result


def _parse_disposition(value: JsonValue) -> DispatchedTurnDispositionDto:
    """Parse one source-owned member disposition.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable member disposition DTO.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=("kind", "member", "timedOut"),
        optional_keys=("exitCode", "autoFailoverReceipt"),
    )
    result = DispatchedTurnDispositionDto(
        kind=parse_wire_str(value=payload["kind"], label="kind"),
        member=parse_dag_run_member(value=payload["member"]),
        exit_code=wire_optional(
            value=payload.get("exitCode"),
            parser=partial(parse_wire_int, minimum=INT32_MIN, maximum=INT32_MAX, label="exitCode"),
        ),
        timed_out=parse_wire_bool(value=payload["timedOut"], label="timedOut"),
        auto_failover_receipt=wire_optional(
            value=payload.get("autoFailoverReceipt"),
            parser=_parse_auto_failover_receipt,
        ),
    )
    return result


def _require_dispatch_context(
    response: DispatchDagRunTurnInnerDto,
    workspace_id: UUID,
    dag_run_id: UUID,
    member_id: UUID,
    snapshot_id: UUID,
) -> None:
    """Apply exactly the Rust client dispatch snapshot and member readback checks.

    Args:
        response: Parsed dispatch receipt.
        workspace_id: Workspace identity selected by the route.
        dag_run_id: DAG-run identity selected by the route.
        member_id: Member identity selected by the route.
        snapshot_id: Snapshot identity supplied by the request.
    """
    batch = response.claimed_batch
    _require_claimed_batch_context(
        batch=batch,
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        member_id=member_id,
        snapshot_id=snapshot_id,
    )
    snapshot = response.committed_snapshot
    if (snapshot.snapshot_id, snapshot.workspace_id) != (snapshot_id, workspace_id):
        raise ValueError("Committed snapshot response escaped the requested scope")
    ledger = response.supervision.ledger
    if (ledger.snapshot_id, ledger.workspace_id) != (snapshot_id, workspace_id):
        raise ValueError("Launch ledger response escaped the requested snapshot scope")
    if not response.supervision.status or not response.disposition.kind:
        raise ValueError("Dispatch response contains an empty supervision or disposition kind")
    require_member_path_identity(
        member=response.disposition.member,
        expected_workspace_id=workspace_id,
        expected_dag_run_id=dag_run_id,
        expected_member_id=member_id,
    )
