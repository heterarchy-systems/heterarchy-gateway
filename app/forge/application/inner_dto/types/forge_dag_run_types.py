"""Closed wire dictionaries owned by the corresponding internal Forge DAG-run DTOs."""

from typing import Literal, NotRequired
from uuid import UUID

from typing_extensions import TypedDict

from app.forge.application.inner_dto.types.forge_envelope_types import (
    ForgeSessionActorDict,
    ForgeWorkspaceScopeDict,
)
from app.shared.ingredient_element.forge.forge_enums import (
    DagRunWorkspaceModeEnum,
    SettlementJournalStateEnum,
)


class ForgeDagRunWorkspaceProvisionPayloadDict(TypedDict, total=True, closed=True):
    """Closed request body for `dag_run.workspace_provision`."""

    scope: ForgeWorkspaceScopeDict
    actor: ForgeSessionActorDict
    dag_run_id: str
    member_id: str
    mode: str
    candidate_commit_oid: str | None
    observed_at_ms: int


class ForgeDagRunWorkspaceGetPayloadDict(TypedDict, total=True, closed=True):
    """Closed request body for `dag_run.workspace_get`."""

    scope: ForgeWorkspaceScopeDict
    dag_run_id: str
    member_id: str


class ForgeDagRunMemberCapturePayloadDict(TypedDict, total=True, closed=True):
    """Closed request body for `dag_run.member_capture`."""

    scope: ForgeWorkspaceScopeDict
    actor: ForgeSessionActorDict
    dag_run_id: str
    member_id: str
    captured_at_ms: int


class ForgeDagRunConvergenceCandidateDict(TypedDict, total=True, closed=True):
    """Convergence candidate serialized with Serde's omitted optional keys."""

    member_id: str
    expected_output_commit_oid: NotRequired[str]
    expected_diff_digest: NotRequired[str]


class ForgeDagRunConvergePayloadDict(TypedDict, total=True, closed=True):
    """Closed request body for `dag_run.converge`."""

    scope: ForgeWorkspaceScopeDict
    actor: ForgeSessionActorDict
    dag_run_id: str
    candidates: list[ForgeDagRunConvergenceCandidateDict]
    observed_at_ms: int


class ForgeDagRunSettlePayloadDict(TypedDict, total=True, closed=True):
    """Closed request body for `dag_run.settle`."""

    scope: ForgeWorkspaceScopeDict
    activity_id: str | None
    actor: ForgeSessionActorDict
    coordinator_agent_id: str
    dag_run_id: str
    settlement_id: str
    converged_commit_oid: str
    expected_diff_digest: str | None
    settled_at_ms: int


class ForgeDagRunSettlementGetPayloadDict(TypedDict, total=True, closed=True):
    """Closed request body for `dag_run.settlement_get`."""

    scope: ForgeWorkspaceScopeDict
    dag_run_id: str


class ForgeDagRunPurgePayloadDict(TypedDict, total=True, closed=True):
    """Closed request body for `dag_run.purge`."""

    scope: ForgeWorkspaceScopeDict
    actor: ForgeSessionActorDict
    dag_run_id: str


ForgeDagRunCommandPayloadDict = (
    ForgeDagRunWorkspaceProvisionPayloadDict
    | ForgeDagRunWorkspaceGetPayloadDict
    | ForgeDagRunMemberCapturePayloadDict
    | ForgeDagRunConvergePayloadDict
    | ForgeDagRunSettlePayloadDict
    | ForgeDagRunSettlementGetPayloadDict
    | ForgeDagRunPurgePayloadDict
)


class ForgeDagRunMemberOutputResponseDict(TypedDict, total=True, closed=True):
    """Validated Gateway view of a captured member output."""

    dag_run_id: UUID
    member_id: UUID
    mode: DagRunWorkspaceModeEnum
    input_commit_oid: str
    output_commit_oid: str
    initial_tree_blake3: str
    final_tree_blake3: str
    final_file_count: int
    changed_paths: list[str]
    diff_digest: str
    captured_at_ms: int


class ForgeDagRunWorkspaceReceiptResponseDict(TypedDict, total=True, closed=True):
    """Validated Gateway view of a provisioned member workspace."""

    dag_run_id: UUID
    member_id: UUID
    mode: DagRunWorkspaceModeEnum
    worktree_path: str
    provisioned_at_ms: int
    initial_tree_blake3: str
    initial_file_count: int
    input_commit_oid: str
    completed: ForgeDagRunMemberOutputResponseDict | None


class ForgeDagRunWorkspaceGetResponseDict(TypedDict, total=True, closed=True):
    """Validated Gateway view of a DAG-run workspace lookup."""

    workspace_id: UUID
    dag_run_id: UUID
    member_id: UUID
    found: bool
    receipt: ForgeDagRunWorkspaceReceiptResponseDict | None


class ForgeDagRunConvergedResponseDict(TypedDict, total=True, closed=True):
    """Tagged converged result serialized from Forge."""

    status: Literal["converged"]
    dag_run_id: UUID
    converged_commit_oid: str
    converged_tree_blake3: str
    converged_diff_digest: str
    changed_files: list[str]


class ForgeDagRunConflictResponseDict(TypedDict, total=True, closed=True):
    """Tagged conflict result serialized from Forge."""

    status: Literal["conflict"]
    dag_run_id: UUID
    conflicting_member_id: UUID
    details: list[str]


ForgeDagRunConvergenceResponseDict = (
    ForgeDagRunConvergedResponseDict | ForgeDagRunConflictResponseDict
)


class ForgeDagRunSettlementReceiptResponseDict(TypedDict, total=True, closed=True):
    """Validated Gateway view of a DAG-run settlement receipt."""

    settlement_id: str
    dag_run_id: UUID
    state: SettlementJournalStateEnum
    settled_at_ms: int
    baseline_commit_oid: str
    converged_commit_oid: str
    baseline_tree_blake3: str
    settled_tree_blake3: str
    converged_diff_digest: str
    settled_file_count: int
    upserted_paths: list[str]
    deleted_paths: list[str]


class ForgeDagRunSettleResponseDict(TypedDict, total=True, closed=True):
    """Validated Gateway view of a DAG-run settle operation."""

    receipt: ForgeDagRunSettlementReceiptResponseDict
    outbox_sequence: int | None


class ForgeDagRunSettledEffectFactResponseDict(TypedDict, total=True, closed=True):
    """Validated Gateway view of one DAG-run settled effect fact."""

    kind: Literal["dag_run_settled"]
    settlement_id: UUID
    workspace_id: UUID
    activity_id: UUID | None
    dag_run_id: UUID
    settled_file_count: int
    settled_tree_digest: str
    converged_diff_digest: str
    coordinator_agent_id: UUID
    coordinator_session_id: UUID | None
    settled_at_ms: int


class ForgeDagRunSettledOutboxEntryResponseDict(TypedDict, total=True, closed=True):
    """Validated Gateway view of a DAG-run settlement outbox row."""

    sequence: int
    migration_id: UUID
    destination_id: UUID
    workspace_id: UUID
    fact: ForgeDagRunSettledEffectFactResponseDict


class ForgeDagRunSettlementGetResponseDict(TypedDict, total=True, closed=True):
    """Validated Gateway view of a DAG-run settlement lookup."""

    workspace_id: UUID
    dag_run_id: UUID
    receipt: ForgeDagRunSettlementReceiptResponseDict | None
    outbox_entry: ForgeDagRunSettledOutboxEntryResponseDict | None


class ForgeDagRunPurgeResponseDict(TypedDict, total=True, closed=True):
    """Validated Gateway view of a DAG-run purge result."""

    workspace_id: UUID
    dag_run_id: UUID
    purged: bool
