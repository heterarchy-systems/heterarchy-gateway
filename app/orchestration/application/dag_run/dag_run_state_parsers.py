"""Source-shape parsers for shared Orchestration DAG-run leaf records."""

from functools import partial

from pydantic import JsonValue

from app.orchestration.application.inner_dto.dag_run.dag_run_state_inner_dto import (
    DagRunDto,
    DagRunEventDto,
    DagRunMemberDto,
    DagRunMemberIdentityDto,
)
from app.orchestration.application.inner_dto.orchestration_execution_dto import (
    ExecutionPreferenceDto,
    PrincipalIdentityDto,
)
from app.orchestration.schema.types.dag_run_types import DagRunUInt8
from app.orchestration.schema.types.orchestration_types import UInt32, UInt64
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunEventAuthorKindEnum,
    DagRunMemberStateEnum,
    DagRunRoleKindEnum,
    DagRunStateEnum,
    DagRunWorkspaceModeEnum,
)
from app.shared.ingredient_element.orchestration.execution_contract_enums import (
    ExecutionPlanKindEnum,
    StaffingPolicyKindEnum,
)
from app.shared.ingredient_element.orchestration.principal_enums import PrincipalKindEnum
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.types.base_types import JsonObject
from app.shared.types.wire_scalar_types import (
    UINT8_MAX,
    UINT32_MAX,
    UINT64_MAX,
    parse_wire_enum,
    parse_wire_uuid,
)
from app.shared.utils.wire_type_validation import (
    parse_wire_bool,
    parse_wire_int,
    parse_wire_str,
    parse_wire_str_tuple,
    require_wire_object,
    wire_optional,
)

_RUN_REQUIRED_KEYS = (
    "dagRunId",
    "workspaceId",
    "title",
    "state",
    "executionPlan",
    "staffingPolicy",
    "maxMembers",
    "maxSpawnDepth",
    "maxTotalTurns",
    "totalTurnsUsed",
    "requiredVerifierQuorum",
    "baselineCommitOid",
    "baselineTreeBlake3Hex",
    "revision",
    "createdAtMs",
    "updatedAtMs",
    "replayed",
)
_RUN_OPTIONAL_KEYS = (
    "convergedCommitOid",
    "convergedTreeBlake3Hex",
    "convergedDiffDigestHex",
    "settlementRequestId",
    "excludedModels",
    "teamId",
    "organizationId",
)
_MEMBER_OPTIONAL_KEYS = (
    "parentMemberId",
    "worktreePath",
    "activeSnapshotId",
    "latestSnapshotId",
    "latestSnapshotAttempt",
    "lastOutputCommitOid",
    "lastOutputTreeBlake3Hex",
    "executionPreference",
)
_EVENT_OPTIONAL_KEYS = ("authorMemberId", "authorEpoch")


def _dag_run_object(
    value: JsonValue,
    required_keys: tuple[str, ...],
    optional_keys: tuple[str, ...] = (),
) -> JsonObject:
    """Require one DAG-run wire JSON object with only its declared keys.

    Args:
        value: Decoded JSON value.
        required_keys: Keys required by the Rust wire type.
        optional_keys: Keys source-omitted while serializing None or empty collections.
    Return:
        Validated JSON object mapping.
    """
    result = require_wire_object(
        payload=value,
        required_keys=required_keys,
        optional_keys=optional_keys,
        label="DAG-run result",
    )
    return result


def _uint8(payload: JsonObject, key: str) -> DagRunUInt8:
    """Parse one required unsigned-8 DAG-run wire field.

    Args:
        payload: Validated source JSON object.
        key: Required field key.
    Return:
        Validated unsigned-8 integer.
    """
    result = parse_wire_int(value=payload[key], minimum=0, maximum=UINT8_MAX, label=key)
    return result


def _uint32(payload: JsonObject, key: str) -> UInt32:
    """Parse one required unsigned-32 DAG-run wire field.

    Args:
        payload: Validated source JSON object.
        key: Required field key.
    Return:
        Validated unsigned-32 integer.
    """
    result = parse_wire_int(value=payload[key], minimum=0, maximum=UINT32_MAX, label=key)
    return result


def _uint64(payload: JsonObject, key: str) -> UInt64:
    """Parse one required unsigned-64 DAG-run wire field.

    Args:
        payload: Validated source JSON object.
        key: Required field key.
    Return:
        Validated unsigned-64 integer.
    """
    result = parse_wire_int(value=payload[key], minimum=0, maximum=UINT64_MAX, label=key)
    return result


def parse_dag_run(value: JsonValue) -> DagRunDto:
    """Parse one source DAG-run projection and its legal omissions.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable DAG-run DTO.
    """
    payload = _dag_run_object(
        value=value,
        required_keys=_RUN_REQUIRED_KEYS,
        optional_keys=_RUN_OPTIONAL_KEYS,
    )
    excluded_raw = payload.get("excludedModels")
    excluded_models = (
        ()
        if excluded_raw is None
        else parse_wire_str_tuple(value=excluded_raw, label="excludedModels")
    )
    result = DagRunDto(
        dag_run_id=parse_wire_uuid(value=payload["dagRunId"]),
        workspace_id=parse_wire_uuid(value=payload["workspaceId"]),
        title=parse_wire_str(value=payload["title"], label="title"),
        state=parse_wire_enum(enum_type=DagRunStateEnum, value=payload["state"]),
        execution_plan=parse_wire_enum(
            enum_type=ExecutionPlanKindEnum,
            value=payload["executionPlan"],
        ),
        staffing_policy=parse_wire_enum(
            enum_type=StaffingPolicyKindEnum,
            value=payload["staffingPolicy"],
        ),
        max_members=_uint32(payload=payload, key="maxMembers"),
        max_spawn_depth=_uint8(payload=payload, key="maxSpawnDepth"),
        max_total_turns=_uint64(payload=payload, key="maxTotalTurns"),
        total_turns_used=_uint64(payload=payload, key="totalTurnsUsed"),
        required_verifier_quorum=_uint32(payload=payload, key="requiredVerifierQuorum"),
        baseline_commit_oid=parse_wire_str(
            value=payload["baselineCommitOid"], label="baselineCommitOid"
        ),
        baseline_tree_blake3_hex=parse_wire_str(
            value=payload["baselineTreeBlake3Hex"], label="baselineTreeBlake3Hex"
        ),
        converged_commit_oid=wire_optional(
            value=payload.get("convergedCommitOid"),
            parser=partial(parse_wire_str, label="convergedCommitOid"),
        ),
        converged_tree_blake3_hex=wire_optional(
            value=payload.get("convergedTreeBlake3Hex"),
            parser=partial(parse_wire_str, label="convergedTreeBlake3Hex"),
        ),
        converged_diff_digest_hex=wire_optional(
            value=payload.get("convergedDiffDigestHex"),
            parser=partial(parse_wire_str, label="convergedDiffDigestHex"),
        ),
        settlement_request_id=wire_optional(
            value=payload.get("settlementRequestId"), parser=parse_wire_uuid
        ),
        revision=parse_wire_int(
            value=payload["revision"], minimum=1, maximum=UINT64_MAX, label="revision"
        ),
        created_at_ms=parse_wire_int(value=payload["createdAtMs"], label="createdAtMs"),
        updated_at_ms=parse_wire_int(value=payload["updatedAtMs"], label="updatedAtMs"),
        replayed=parse_wire_bool(value=payload["replayed"], label="replayed"),
        excluded_models=excluded_models,
        team_id=wire_optional(value=payload.get("teamId"), parser=parse_wire_uuid),
        organization_id=wire_optional(value=payload.get("organizationId"), parser=parse_wire_uuid),
    )
    if result.title == "":
        raise ValueError("DAG-run response title must be nonempty")
    if result.created_at_ms < 0:
        raise ValueError("DAG-run response creation time is negative")
    if result.updated_at_ms < result.created_at_ms:
        raise ValueError("DAG-run response update time precedes creation time")
    return result


def parse_dag_run_member_identity(value: JsonValue) -> DagRunMemberIdentityDto:
    """Parse one three-axis source DAG-run member identity.

    The source gives a missing principal `id` the explicit default empty string.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable member identity DTO.
    """
    payload = _dag_run_object(
        value=value, required_keys=("profileId", "participantId", "principal")
    )
    principal = _parse_principal_identity(value=payload["principal"])
    result = DagRunMemberIdentityDto(
        profile_id=parse_wire_uuid(value=payload["profileId"]),
        participant_id=parse_wire_uuid(value=payload["participantId"]),
        principal=principal,
    )
    return result


def parse_execution_preference(value: JsonValue) -> ExecutionPreferenceDto:
    """Parse one source execution preference and normalize nullable omissions.

    Args:
        value: Decoded Orchestration execution-preference JSON object.
    Return:
        Immutable validated execution preference DTO.
    """
    payload = require_wire_object(
        payload=value,
        required_keys=("cliEngine", "preferredModel", "capabilities"),
        optional_keys=("preferredReasoning", "rolePromptDigestHex"),
        label="DAG-run executionPreference",
    )
    result = ExecutionPreferenceDto(
        cli_engine=parse_wire_enum(enum_type=CliEngineEnum, value=payload["cliEngine"]),
        preferred_model=parse_wire_str(value=payload["preferredModel"], label="preferredModel"),
        preferred_reasoning=wire_optional(
            value=payload.get("preferredReasoning"),
            parser=partial(parse_wire_str, label="preferredReasoning"),
        ),
        capabilities=parse_wire_str_tuple(value=payload["capabilities"], label="capabilities"),
        role_prompt_digest_hex=wire_optional(
            value=payload.get("rolePromptDigestHex"),
            parser=partial(parse_wire_str, label="rolePromptDigestHex"),
        ),
    )
    if result.preferred_model == "":
        raise ValueError("DAG-run execution preference preferredModel must be nonempty")
    return result


def parse_dag_run_member(value: JsonValue) -> DagRunMemberDto:
    """Parse one source DAG-run member projection and legal omissions.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable DAG-run member DTO.
    """
    payload = _dag_run_object(
        value=value,
        required_keys=(
            "memberId",
            "dagRunId",
            "workspaceId",
            "rosterName",
            "roleKind",
            "spawnDepth",
            "workspaceMode",
            "memberState",
            "identity",
            "committedSeenSeq",
            "inflightTargetSeq",
            "queuedWakeSeq",
            "attemptEpoch",
            "turnsUsed",
            "createdAtMs",
            "updatedAtMs",
        ),
        optional_keys=_MEMBER_OPTIONAL_KEYS,
    )
    execution_preference = wire_optional(
        value=payload.get("executionPreference"),
        parser=parse_execution_preference,
    )
    result = DagRunMemberDto(
        member_id=parse_wire_uuid(value=payload["memberId"]),
        dag_run_id=parse_wire_uuid(value=payload["dagRunId"]),
        workspace_id=parse_wire_uuid(value=payload["workspaceId"]),
        roster_name=parse_wire_str(value=payload["rosterName"], label="rosterName"),
        role_kind=parse_wire_enum(enum_type=DagRunRoleKindEnum, value=payload["roleKind"]),
        parent_member_id=wire_optional(value=payload.get("parentMemberId"), parser=parse_wire_uuid),
        spawn_depth=_uint8(payload=payload, key="spawnDepth"),
        workspace_mode=parse_wire_enum(
            enum_type=DagRunWorkspaceModeEnum, value=payload["workspaceMode"]
        ),
        worktree_path=wire_optional(
            value=payload.get("worktreePath"),
            parser=partial(parse_wire_str, label="worktreePath"),
        ),
        member_state=parse_wire_enum(enum_type=DagRunMemberStateEnum, value=payload["memberState"]),
        identity=parse_dag_run_member_identity(value=payload["identity"]),
        execution_preference=execution_preference,
        committed_seen_seq=_uint64(payload=payload, key="committedSeenSeq"),
        inflight_target_seq=_uint64(payload=payload, key="inflightTargetSeq"),
        queued_wake_seq=_uint64(payload=payload, key="queuedWakeSeq"),
        active_snapshot_id=wire_optional(
            value=payload.get("activeSnapshotId"), parser=parse_wire_uuid
        ),
        latest_snapshot_id=wire_optional(
            value=payload.get("latestSnapshotId"), parser=parse_wire_uuid
        ),
        latest_snapshot_attempt=wire_optional(
            value=payload.get("latestSnapshotAttempt"),
            parser=partial(
                parse_wire_int,
                minimum=1,
                maximum=UINT32_MAX,
                label="latestSnapshotAttempt",
            ),
        ),
        attempt_epoch=_uint64(payload=payload, key="attemptEpoch"),
        turns_used=_uint64(payload=payload, key="turnsUsed"),
        last_output_commit_oid=wire_optional(
            value=payload.get("lastOutputCommitOid"),
            parser=partial(parse_wire_str, label="lastOutputCommitOid"),
        ),
        last_output_tree_blake3_hex=wire_optional(
            value=payload.get("lastOutputTreeBlake3Hex"),
            parser=partial(parse_wire_str, label="lastOutputTreeBlake3Hex"),
        ),
        created_at_ms=parse_wire_int(value=payload["createdAtMs"], label="createdAtMs"),
        updated_at_ms=parse_wire_int(value=payload["updatedAtMs"], label="updatedAtMs"),
    )
    if result.roster_name == "":
        raise ValueError("DAG-run member response roster name must be nonempty")
    return result


def parse_dag_run_event(value: JsonValue) -> DagRunEventDto:
    """Parse one source structured DAG-run event and its legal omissions.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable DAG-run event DTO.
    """
    payload = _dag_run_object(
        value=value,
        required_keys=(
            "eventId",
            "workspaceId",
            "dagRunId",
            "seq",
            "authorKind",
            "authorName",
            "body",
            "createdAtMs",
        ),
        optional_keys=_EVENT_OPTIONAL_KEYS,
    )
    result = DagRunEventDto(
        event_id=parse_wire_uuid(value=payload["eventId"]),
        workspace_id=parse_wire_uuid(value=payload["workspaceId"]),
        dag_run_id=parse_wire_uuid(value=payload["dagRunId"]),
        seq=_uint64(payload=payload, key="seq"),
        author_kind=parse_wire_enum(
            enum_type=DagRunEventAuthorKindEnum,
            value=payload["authorKind"],
        ),
        author_member_id=wire_optional(value=payload.get("authorMemberId"), parser=parse_wire_uuid),
        author_name=parse_wire_str(value=payload["authorName"], label="authorName"),
        author_epoch=wire_optional(
            value=payload.get("authorEpoch"),
            parser=partial(parse_wire_int, minimum=0, maximum=UINT64_MAX, label="authorEpoch"),
        ),
        body=parse_wire_str(value=payload["body"], label="body"),
        created_at_ms=parse_wire_int(value=payload["createdAtMs"], label="createdAtMs"),
    )
    return result


def _parse_principal_identity(value: JsonValue) -> PrincipalIdentityDto:
    """Parse a principal identity and source-defaulted ID.

    Args:
        value: Decoded Orchestration JSON value.
    Return:
        Immutable principal identity DTO.
    """
    payload = _dag_run_object(value=value, required_keys=("kind",), optional_keys=("id",))
    principal_id = "" if "id" not in payload else parse_wire_str(value=payload["id"], label="id")
    result = PrincipalIdentityDto(
        kind=parse_wire_enum(enum_type=PrincipalKindEnum, value=payload["kind"]),
        id=principal_id,
    )
    return result
