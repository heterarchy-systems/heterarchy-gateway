"""Internal immutable DTOs for Console project scope provisioning intents and fences."""

from dataclasses import dataclass

from app.console.application.inner_dto.types.console_wire_types import (
    ScopeProvisionIntentWireDict,
)
from app.console.schema.hub.console_project_scope_intent_schema import (
    SCOPE_INTENT_SCHEMA_VERSION,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScopeIntentUncertainReasonEnum,
    ScopeProvisionIntentStatusEnum,
    ScopeProvisionStageEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ScopeProvisionIntentDto:
    """Immutable internal DTO for one durable scope provisioning attempt."""

    project_id: str
    attempt_id: str
    status: ScopeProvisionIntentStatusEnum
    stage: ScopeProvisionStageEnum
    host_path: str
    input_digest: str
    location_id: str | None
    location_revision: int | None
    workspace_id: str | None
    workspace_revision: int | None
    locator: str | None
    orchestration_request_id: str | None
    expected_scope_revision: int | None
    scope_revision: int | None
    generation: int | None
    delete_requested: bool
    uncertain_reason: ScopeIntentUncertainReasonEnum | None
    created_at_ms: int
    updated_at_ms: int

    def to_dict(self) -> ScopeProvisionIntentWireDict:
        """Serialize this intent DTO into its closed versioned wire dictionary.

        Args:
            None.
        Return:
            Closed ScopeProvisionIntentWireDict ready for strict schema validation.
        """
        reason = self.uncertain_reason.value if self.uncertain_reason is not None else None
        result = ScopeProvisionIntentWireDict(
            schema_version=SCOPE_INTENT_SCHEMA_VERSION,
            project_id=self.project_id,
            attempt_id=self.attempt_id,
            status=self.status.value,
            stage=self.stage.value,
            host_path=self.host_path,
            input_digest=self.input_digest,
            location_id=self.location_id,
            location_revision=self.location_revision,
            workspace_id=self.workspace_id,
            workspace_revision=self.workspace_revision,
            locator=self.locator,
            orchestration_request_id=self.orchestration_request_id,
            expected_scope_revision=self.expected_scope_revision,
            scope_revision=self.scope_revision,
            generation=self.generation,
            delete_requested=self.delete_requested,
            uncertain_reason=reason,
            created_at_ms=self.created_at_ms,
            updated_at_ms=self.updated_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ScopeFenceSnapshotDto:
    """Immutable point-in-time DB fence observation collected via column-projection queries."""

    project_id: str
    project_exists: bool
    display_name: str | None
    host_path: str | None
    delete_requested: bool
    adopted_workspace_id: str | None


def transition_intent_for_location_register(
    *,
    base: ScopeProvisionIntentDto,
    location_id: str,
    now_ms: int,
) -> ScopeProvisionIntentDto:
    """Transition an IN_FLIGHT intent before registering a Forge location.

    Args:
        base: Current immutable scope provision intent snapshot.
        location_id: Canonical target Forge location UUID string.
        now_ms: Current server Unix epoch milliseconds.
    Return:
        Updated ScopeProvisionIntentDto at stage FORGE_LOCATION.
    """
    result = ScopeProvisionIntentDto(
        project_id=base.project_id,
        attempt_id=base.attempt_id,
        status=ScopeProvisionIntentStatusEnum.IN_FLIGHT,
        stage=ScopeProvisionStageEnum.FORGE_LOCATION,
        host_path=base.host_path,
        input_digest=base.input_digest,
        location_id=location_id,
        location_revision=base.location_revision,
        workspace_id=base.workspace_id,
        workspace_revision=base.workspace_revision,
        locator=base.locator,
        orchestration_request_id=base.orchestration_request_id,
        expected_scope_revision=base.expected_scope_revision,
        scope_revision=base.scope_revision,
        generation=base.generation,
        delete_requested=base.delete_requested,
        uncertain_reason=base.uncertain_reason,
        created_at_ms=base.created_at_ms,
        updated_at_ms=max(now_ms, base.updated_at_ms),
    )
    return result


def transition_intent_for_workspace_register(
    *,
    base: ScopeProvisionIntentDto,
    location_id: str,
    location_revision: int,
    workspace_id: str,
    locator: str,
    now_ms: int,
) -> ScopeProvisionIntentDto:
    """Transition an IN_FLIGHT intent before registering a Forge workspace.

    Args:
        base: Current immutable scope provision intent snapshot.
        location_id: Verified Forge location UUID string.
        location_revision: Mandatory Forge location fencing revision.
        workspace_id: Proposed Forge workspace UUID string.
        locator: Canonical Forge workspace locator string.
        now_ms: Current server Unix epoch milliseconds.
    Return:
        Updated ScopeProvisionIntentDto at stage FORGE_WORKSPACE.
    """
    result = ScopeProvisionIntentDto(
        project_id=base.project_id,
        attempt_id=base.attempt_id,
        status=ScopeProvisionIntentStatusEnum.IN_FLIGHT,
        stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
        host_path=base.host_path,
        input_digest=base.input_digest,
        location_id=location_id,
        location_revision=location_revision,
        workspace_id=workspace_id,
        workspace_revision=base.workspace_revision,
        locator=locator,
        orchestration_request_id=base.orchestration_request_id,
        expected_scope_revision=base.expected_scope_revision,
        scope_revision=base.scope_revision,
        generation=base.generation,
        delete_requested=base.delete_requested,
        uncertain_reason=base.uncertain_reason,
        created_at_ms=base.created_at_ms,
        updated_at_ms=max(now_ms, base.updated_at_ms),
    )
    return result


def transition_intent_to_workspace_ready(
    *,
    base: ScopeProvisionIntentDto,
    location_id: str,
    location_revision: int,
    workspace_id: str,
    workspace_revision: int,
    locator: str,
    now_ms: int,
) -> ScopeProvisionIntentDto:
    """Record confirmed Forge location/workspace revisions after workspace resolution.

    Args:
        base: Current immutable scope provision intent snapshot.
        location_id: Verified Forge location UUID string.
        location_revision: Mandatory verified Forge location revision.
        workspace_id: Verified or adopted Forge workspace UUID string.
        workspace_revision: Mandatory verified Forge workspace revision.
        locator: Canonical Forge workspace locator string.
        now_ms: Current server Unix epoch milliseconds.
    Return:
        Updated ScopeProvisionIntentDto at stage FORGE_WORKSPACE with mandatory revisions.
    """
    result = ScopeProvisionIntentDto(
        project_id=base.project_id,
        attempt_id=base.attempt_id,
        status=ScopeProvisionIntentStatusEnum.IN_FLIGHT,
        stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
        host_path=base.host_path,
        input_digest=base.input_digest,
        location_id=location_id,
        location_revision=location_revision,
        workspace_id=workspace_id,
        workspace_revision=workspace_revision,
        locator=locator,
        orchestration_request_id=base.orchestration_request_id,
        expected_scope_revision=base.expected_scope_revision,
        scope_revision=base.scope_revision,
        generation=base.generation,
        delete_requested=base.delete_requested,
        uncertain_reason=base.uncertain_reason,
        created_at_ms=base.created_at_ms,
        updated_at_ms=max(now_ms, base.updated_at_ms),
    )
    return result


def transition_intent_for_orchestration_phase(
    *,
    base: ScopeProvisionIntentDto,
    stage: ScopeProvisionStageEnum,
    location_id: str,
    location_revision: int,
    workspace_id: str,
    workspace_revision: int,
    locator: str,
    orchestration_request_id: str | None,
    expected_scope_revision: int | None,
    now_ms: int,
) -> ScopeProvisionIntentDto:
    """Advance an IN_FLIGHT intent into Orchestration register/verify with explicit fencing args.

    Args:
        base: Current immutable scope provision intent snapshot.
        stage: Target Orchestration provisioning stage.
        location_id: Verified Forge location UUID string.
        location_revision: Mandatory verified Forge location revision.
        workspace_id: Verified Forge workspace UUID string.
        workspace_revision: Mandatory verified Forge workspace revision.
        locator: Canonical Forge workspace locator string.
        orchestration_request_id: Explicit registration idempotency UUID or None for verify-only.
        expected_scope_revision: Explicit expected Orchestration scope revision or None if new.
        now_ms: Current server Unix epoch milliseconds.
    Return:
        Updated ScopeProvisionIntentDto with mandatory Forge revisions and Orchestration fence.
    """
    result = ScopeProvisionIntentDto(
        project_id=base.project_id,
        attempt_id=base.attempt_id,
        status=ScopeProvisionIntentStatusEnum.IN_FLIGHT,
        stage=stage,
        host_path=base.host_path,
        input_digest=base.input_digest,
        location_id=location_id,
        location_revision=location_revision,
        workspace_id=workspace_id,
        workspace_revision=workspace_revision,
        locator=locator,
        orchestration_request_id=(
            orchestration_request_id
            if orchestration_request_id is not None
            else base.orchestration_request_id
        ),
        expected_scope_revision=(
            expected_scope_revision
            if expected_scope_revision is not None
            else base.expected_scope_revision
        ),
        scope_revision=base.scope_revision,
        generation=base.generation,
        delete_requested=base.delete_requested,
        uncertain_reason=base.uncertain_reason,
        created_at_ms=base.created_at_ms,
        updated_at_ms=max(now_ms, base.updated_at_ms),
    )
    return result


def transition_intent_to_confirmed(
    *,
    base: ScopeProvisionIntentDto,
    location_id: str,
    location_revision: int,
    workspace_id: str,
    workspace_revision: int,
    locator: str,
    scope_revision: int,
    generation: int,
    now_ms: int,
) -> ScopeProvisionIntentDto:
    """Finalize an intent as CONFIRMED with all mandatory Forge and Orchestration revisions.

    Args:
        base: Current immutable scope provision intent snapshot.
        location_id: Verified Forge location UUID string.
        location_revision: Mandatory verified Forge location revision.
        workspace_id: Verified Forge workspace UUID string.
        workspace_revision: Mandatory verified Forge workspace revision.
        locator: Canonical Forge workspace locator string.
        scope_revision: Confirmed Orchestration workspace scope revision.
        generation: Confirmed Orchestration workspace scope generation.
        now_ms: Current server Unix epoch milliseconds.
    Return:
        Confirmed ScopeProvisionIntentDto with cleared uncertain_reason and delete_requested=False.
    """
    result = ScopeProvisionIntentDto(
        project_id=base.project_id,
        attempt_id=base.attempt_id,
        status=ScopeProvisionIntentStatusEnum.CONFIRMED,
        stage=ScopeProvisionStageEnum.CONFIRMED,
        host_path=base.host_path,
        input_digest=base.input_digest,
        location_id=location_id,
        location_revision=location_revision,
        workspace_id=workspace_id,
        workspace_revision=workspace_revision,
        locator=locator,
        orchestration_request_id=base.orchestration_request_id,
        expected_scope_revision=base.expected_scope_revision,
        scope_revision=scope_revision,
        generation=generation,
        delete_requested=False,
        uncertain_reason=None,
        created_at_ms=base.created_at_ms,
        updated_at_ms=max(now_ms, base.updated_at_ms),
    )
    return result


def transition_intent_to_uncertain(
    *,
    base: ScopeProvisionIntentDto,
    stage: ScopeProvisionStageEnum,
    reason: ScopeIntentUncertainReasonEnum,
    delete_requested: bool,
    now_ms: int,
) -> ScopeProvisionIntentDto:
    """Transition an IN_FLIGHT intent into UNCERTAIN preserving all recorded fencing fields.

    Args:
        base: Current immutable scope provision intent snapshot.
        stage: Provisioning stage reached when the failure occurred.
        reason: Closed sanitized reason code explaining the uncertain state.
        delete_requested: Monotonic deletion flag (True overrides False, never clears True).
        now_ms: Current server Unix epoch milliseconds.
    Return:
        Updated ScopeProvisionIntentDto with status UNCERTAIN.
    """
    result = ScopeProvisionIntentDto(
        project_id=base.project_id,
        attempt_id=base.attempt_id,
        status=ScopeProvisionIntentStatusEnum.UNCERTAIN,
        stage=stage,
        host_path=base.host_path,
        input_digest=base.input_digest,
        location_id=base.location_id,
        location_revision=base.location_revision,
        workspace_id=base.workspace_id,
        workspace_revision=base.workspace_revision,
        locator=base.locator,
        orchestration_request_id=base.orchestration_request_id,
        expected_scope_revision=base.expected_scope_revision,
        scope_revision=base.scope_revision,
        generation=base.generation,
        delete_requested=base.delete_requested or delete_requested,
        uncertain_reason=reason,
        created_at_ms=base.created_at_ms,
        updated_at_ms=max(now_ms, base.updated_at_ms),
    )
    return result


def transition_intent_to_t2_uncertain(
    *,
    base: ScopeProvisionIntentDto,
    location_id: str,
    location_revision: int,
    workspace_id: str,
    workspace_revision: int,
    locator: str,
    scope_revision: int,
    generation: int,
    reason: ScopeIntentUncertainReasonEnum,
    delete_requested: bool,
    now_ms: int,
) -> ScopeProvisionIntentDto:
    """Transition an intent into UNCERTAIN after T2 fence failure with confirmed scope revisions.

    Args:
        base: Current immutable scope provision intent snapshot.
        location_id: Verified Forge location UUID string.
        location_revision: Mandatory verified Forge location revision.
        workspace_id: Verified Forge workspace UUID string.
        workspace_revision: Mandatory verified Forge workspace revision.
        locator: Canonical Forge workspace locator string.
        scope_revision: Confirmed Orchestration scope revision observed during readback.
        generation: Confirmed Orchestration scope generation observed during readback.
        reason: Closed sanitized reason code explaining the T2 fence rejection.
        delete_requested: Whether local project deletion or tombstoning triggered rejection.
        now_ms: Current server Unix epoch milliseconds.
    Return:
        Updated ScopeProvisionIntentDto at ORCHESTRATION_VERIFY with status UNCERTAIN.
    """
    result = ScopeProvisionIntentDto(
        project_id=base.project_id,
        attempt_id=base.attempt_id,
        status=ScopeProvisionIntentStatusEnum.UNCERTAIN,
        stage=ScopeProvisionStageEnum.ORCHESTRATION_VERIFY,
        host_path=base.host_path,
        input_digest=base.input_digest,
        location_id=location_id,
        location_revision=location_revision,
        workspace_id=workspace_id,
        workspace_revision=workspace_revision,
        locator=locator,
        orchestration_request_id=base.orchestration_request_id,
        expected_scope_revision=base.expected_scope_revision,
        scope_revision=scope_revision,
        generation=generation,
        delete_requested=delete_requested,
        uncertain_reason=reason,
        created_at_ms=base.created_at_ms,
        updated_at_ms=max(now_ms, base.updated_at_ms),
    )
    return result


def with_intent_delete_requested(
    *,
    base: ScopeProvisionIntentDto,
    delete_requested: bool,
    now_ms: int,
) -> ScopeProvisionIntentDto:
    """Stamp monotonic delete_requested and updated_at_ms prior to persisting an intent row.

    Args:
        base: Current immutable scope provision intent snapshot.
        delete_requested: Effective delete_requested flag to persist.
        now_ms: Current server Unix epoch milliseconds.
    Return:
        Updated ScopeProvisionIntentDto with refreshed updated_at_ms and delete_requested.
    """
    result = ScopeProvisionIntentDto(
        project_id=base.project_id,
        attempt_id=base.attempt_id,
        status=base.status,
        stage=base.stage,
        host_path=base.host_path,
        input_digest=base.input_digest,
        location_id=base.location_id,
        location_revision=base.location_revision,
        workspace_id=base.workspace_id,
        workspace_revision=base.workspace_revision,
        locator=base.locator,
        orchestration_request_id=base.orchestration_request_id,
        expected_scope_revision=base.expected_scope_revision,
        scope_revision=base.scope_revision,
        generation=base.generation,
        delete_requested=delete_requested,
        uncertain_reason=base.uncertain_reason,
        created_at_ms=base.created_at_ms,
        updated_at_ms=max(now_ms, base.updated_at_ms),
    )
    return result
