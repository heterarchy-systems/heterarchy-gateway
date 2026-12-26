"""Orchestration workspace scope registration and T1/T2 fencing helpers."""

import logging
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy.exc import SQLAlchemyError

from app.console.application.hub.console_project_scope_forge_probe import (
    _derive_orchestration_register_request_id,
)
from app.console.application.hub.console_project_scope_intent_store import (
    _persist_intent_update,
    _ProvisionUncertainError,
    _read_db_fence_snapshot,
    _ResolvedForgeWorkspace,
    _serialize_intent_dto,
)
from app.console.application.inner_dto.console_project_scope_intent_dto import (
    ScopeProvisionIntentDto,
    transition_intent_for_orchestration_phase,
    transition_intent_to_confirmed,
    transition_intent_to_t2_uncertain,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import (
    ConsoleScopeIntentORM,
)
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
)
from app.console.utils.time_utils import now_epoch_ms
from app.orchestration.application.autonomy.autonomy_scope_app import AutonomyScopeApplication
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.autonomy.autonomy_scope_types import (
    RegisteredWorkspaceScopeDict,
    WorkspaceScopeQueryResponseDict,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
    WorkspaceScopeRegisterRequest,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.base_schema import StrictSchemaModel
from app.shared.exception import OrchestrationExcept
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScopeIntentUncertainReasonEnum,
    ScopeProvisionStageEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind

logger = logging.getLogger(__name__)

_SCOPE_LIST_ADAPTER = TypeAdapter(list[RegisteredWorkspaceScopeDict])
_SCOPE_ITEM_ADAPTER = TypeAdapter(RegisteredWorkspaceScopeDict)
_SCOPE_QUERY_ADAPTER = TypeAdapter(WorkspaceScopeQueryResponseDict)


def _require_orchestration_outcome_success[ResultDictT](
    *,
    outcome: OrchestrationOutcomeDto[ResultDictT],
    adapter: TypeAdapter[ResultDictT],
    workspace_id: UUID,
) -> ResultDictT:
    """Validate an Orchestration autonomy outcome or translate errors into OrchestrationExcept."""
    if outcome.body_kind is UpstreamReplyKind.ERROR:
        backend_error = OrchestrationBackendErrorResponse.model_validate(outcome.response)
        raise OrchestrationExcept(
            status_code=outcome.status_code,
            code=backend_error.code,
            message=backend_error.message,
            retryable=backend_error.retryable,
            workspace_id=workspace_id,
        )
    return adapter.validate_python(outcome.response, strict=True)


class _ScopeIdentitySnapshot(StrictSchemaModel):
    """Required-field identity vector verifying an active Orchestration Workspace scope."""

    active: bool
    workspace_id: str
    location_id: str
    location_revision: int
    workspace_revision: int
    locator: str


def _scope_matches_workspace(
    *,
    scope: RegisteredWorkspaceScopeDict,
    forge_ws: _ResolvedForgeWorkspace,
) -> bool:
    """Return True when an active Orchestration scope matches all 5 Forge identity fields."""
    observed = _ScopeIdentitySnapshot(
        active=scope["active"] is True,
        workspace_id=scope["workspaceId"],
        location_id=scope["locationId"],
        location_revision=scope["locationRevision"],
        workspace_revision=scope["workspaceRevision"],
        locator=scope["locator"],
    )
    expected = _ScopeIdentitySnapshot(
        active=True,
        workspace_id=str(forge_ws.workspace_id),
        location_id=str(forge_ws.location_id),
        location_revision=forge_ws.location_revision,
        workspace_revision=forge_ws.workspace_revision,
        locator=forge_ws.locator,
    )
    return observed == expected


def _scope_matches_receipt(
    *,
    current_scope: RegisteredWorkspaceScopeDict,
    receipt: RegisteredWorkspaceScopeDict,
    forge_ws: _ResolvedForgeWorkspace,
) -> bool:
    """Verify current fetched scope matches active flag, 5 identity fields, revision, generation."""
    return (
        _scope_matches_workspace(scope=current_scope, forge_ws=forge_ws)
        and current_scope["revision"] == receipt["revision"]
        and current_scope["generation"] == receipt["generation"]
    )


async def _run_t1_fence_and_update_intent(
    *,
    database: ConsoleDatabase,
    project_id: str,
    expected_host_path: str,
    forge_ws: _ResolvedForgeWorkspace,
    intent: ScopeProvisionIntentDto,
    next_stage: ScopeProvisionStageEnum,
    request_id: UUID | None,
    expected_revision: int | None,
) -> ScopeProvisionIntentDto:
    """Execute T1 DB fence right before Orchestration register_scope / final verify."""
    session = database.create_session()
    try:
        snapshot = await _read_db_fence_snapshot(
            session=session,
            project_id=project_id,
            workspace_id=str(forge_ws.workspace_id),
            attempt_id=intent.attempt_id,
        )
    finally:
        await session.close()

    if not snapshot.project_exists:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.PROJECT_DELETED_DURING_PROVISIONING,
            stage=next_stage,
            public_error=console_conflict_error(
                message=(
                    f"Console project '{project_id}' was deleted before Orchestration registration"
                )
            ),
            mark_delete_requested=True,
        )
    if snapshot.host_path != expected_host_path:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.HOST_PATH_CHANGED,
            stage=next_stage,
            public_error=console_conflict_error(
                message=(
                    f"Console project '{project_id}' host_path drifted before Orchestration "
                    "registration"
                )
            ),
            mark_delete_requested=False,
        )
    if snapshot.delete_requested:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.PROJECT_DELETED_DURING_PROVISIONING,
            stage=next_stage,
            public_error=console_conflict_error(
                message=(
                    f"Console project '{project_id}' deletion was requested during provisioning"
                )
            ),
            mark_delete_requested=True,
        )

    updated_intent = await _persist_intent_update(
        database=database,
        intent=transition_intent_for_orchestration_phase(
            base=intent,
            stage=next_stage,
            location_id=str(forge_ws.location_id),
            location_revision=forge_ws.location_revision,
            workspace_id=str(forge_ws.workspace_id),
            workspace_revision=forge_ws.workspace_revision,
            locator=forge_ws.locator,
            orchestration_request_id=str(request_id) if request_id is not None else None,
            expected_scope_revision=expected_revision,
            now_ms=now_epoch_ms(),
        ),
    )
    return updated_intent


async def _run_t2_fence_and_confirm_intent(
    *,
    database: ConsoleDatabase,
    project_id: str,
    expected_host_path: str,
    forge_ws: _ResolvedForgeWorkspace,
    intent: ScopeProvisionIntentDto,
    confirmed_scope: RegisteredWorkspaceScopeDict,
) -> ScopeProvisionIntentDto:
    """Execute T2 DB fence immediately after fetch_workspace_scope readback and confirm intent."""
    session = database.create_session()
    try:
        snapshot = await _read_db_fence_snapshot(
            session=session,
            project_id=project_id,
            workspace_id=str(forge_ws.workspace_id),
            attempt_id=intent.attempt_id,
        )
        if (
            not snapshot.project_exists
            or snapshot.host_path != expected_host_path
            or snapshot.delete_requested
        ):
            reason = (
                ScopeIntentUncertainReasonEnum.HOST_PATH_CHANGED
                if (
                    snapshot.project_exists
                    and not snapshot.delete_requested
                    and snapshot.host_path != expected_host_path
                )
                else ScopeIntentUncertainReasonEnum.DELAYED_COMMIT_AFTER_DELETE
            )
            uncertain_dto = transition_intent_to_t2_uncertain(
                base=intent,
                location_id=str(forge_ws.location_id),
                location_revision=forge_ws.location_revision,
                workspace_id=str(forge_ws.workspace_id),
                workspace_revision=forge_ws.workspace_revision,
                locator=forge_ws.locator,
                scope_revision=confirmed_scope["revision"],
                generation=confirmed_scope["generation"],
                reason=reason,
                delete_requested=(
                    reason == ScopeIntentUncertainReasonEnum.DELAYED_COMMIT_AFTER_DELETE
                    or snapshot.delete_requested
                ),
                now_ms=now_epoch_ms(),
            )
            existing = await session.get(ConsoleScopeIntentORM, (project_id, intent.attempt_id))
            serialized = _serialize_intent_dto(dto=uncertain_dto)
            if existing is None:
                session.add(
                    ConsoleScopeIntentORM(
                        project_id=project_id,
                        attempt_id=intent.attempt_id,
                        status=uncertain_dto.status.value,
                        updated_at_ms=uncertain_dto.updated_at_ms,
                        payload_json=serialized,
                    )
                )
            else:
                existing.status = uncertain_dto.status.value
                existing.updated_at_ms = uncertain_dto.updated_at_ms
                existing.payload_json = serialized
            await session.commit()
            raise console_conflict_error(
                message=(
                    f"Console project '{project_id}' was deleted or modified before scope "
                    "confirmation completed"
                )
            )

        confirmed_dto = transition_intent_to_confirmed(
            base=intent,
            location_id=str(forge_ws.location_id),
            location_revision=forge_ws.location_revision,
            workspace_id=str(forge_ws.workspace_id),
            workspace_revision=forge_ws.workspace_revision,
            locator=forge_ws.locator,
            scope_revision=confirmed_scope["revision"],
            generation=confirmed_scope["generation"],
            now_ms=now_epoch_ms(),
        )
        existing = await session.get(ConsoleScopeIntentORM, (project_id, intent.attempt_id))
        serialized = _serialize_intent_dto(dto=confirmed_dto)
        if existing is None:
            session.add(
                ConsoleScopeIntentORM(
                    project_id=project_id,
                    attempt_id=intent.attempt_id,
                    status=confirmed_dto.status.value,
                    updated_at_ms=confirmed_dto.updated_at_ms,
                    payload_json=serialized,
                )
            )
        else:
            existing.status = confirmed_dto.status.value
            existing.updated_at_ms = confirmed_dto.updated_at_ms
            existing.payload_json = serialized
        await session.commit()
    except SQLAlchemyError:
        await session.rollback()
        raise
    finally:
        await session.close()
    return confirmed_dto


async def _ensure_orchestration_scope_with_fences(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    project_id: str,
    expected_host_path: str,
    forge_ws: _ResolvedForgeWorkspace,
    intent: ScopeProvisionIntentDto,
) -> tuple[RegisteredWorkspaceScopeDict, ScopeProvisionIntentDto]:
    """Ensure active Orchestration scope using deterministic request_id, T1 fence, and fetch readback."""
    scope_app = AutonomyScopeApplication(orchestration_calling=orchestration_calling)
    list_outcome = await scope_app.list_scopes()
    scopes = _require_orchestration_outcome_success(
        outcome=list_outcome,
        adapter=_SCOPE_LIST_ADAPTER,
        workspace_id=forge_ws.workspace_id,
    )
    target_ws_str = str(forge_ws.workspace_id)
    existing = next((item for item in scopes if item["workspaceId"] == target_ws_str), None)
    needs_register = existing is None or not _scope_matches_workspace(
        scope=existing,
        forge_ws=forge_ws,
    )

    if needs_register:
        expected_revision = existing["revision"] if existing is not None else 0
        request_id = _derive_orchestration_register_request_id(
            expected_revision=expected_revision,
            forge_ws=forge_ws,
        )
        intent = await _run_t1_fence_and_update_intent(
            database=database,
            project_id=project_id,
            expected_host_path=expected_host_path,
            forge_ws=forge_ws,
            intent=intent,
            next_stage=ScopeProvisionStageEnum.ORCHESTRATION_REGISTER,
            request_id=request_id,
            expected_revision=expected_revision,
        )
        reg_outcome = await scope_app.register_scope(
            request=WorkspaceScopeRegisterRequest(
                requestId=request_id,
                expectedRevision=expected_revision,
                scope=WorkspaceQueryScopeSchema(
                    workspaceId=forge_ws.workspace_id,
                    locationId=forge_ws.location_id,
                    locationRevision=forge_ws.location_revision,
                    workspaceRevision=forge_ws.workspace_revision,
                    locator=forge_ws.locator,
                ),
            )
        )
        receipt = _require_orchestration_outcome_success(
            outcome=reg_outcome,
            adapter=_SCOPE_ITEM_ADAPTER,
            workspace_id=forge_ws.workspace_id,
        )
    else:
        if existing is None:
            raise RuntimeError("Expected verified existing scope receipt")
        receipt = existing
        intent = await _run_t1_fence_and_update_intent(
            database=database,
            project_id=project_id,
            expected_host_path=expected_host_path,
            forge_ws=forge_ws,
            intent=intent,
            next_stage=ScopeProvisionStageEnum.ORCHESTRATION_VERIFY,
            request_id=None,
            expected_revision=None,
        )

    # S1-1: Mandatory current-row verification via fetch_workspace_scope before returning.
    # Historical replayed=true receipts alone are never accepted as completion.
    fetch_outcome = await scope_app.fetch_workspace_scope(workspace_id=forge_ws.workspace_id)
    query_response = _require_orchestration_outcome_success(
        outcome=fetch_outcome,
        adapter=_SCOPE_QUERY_ADAPTER,
        workspace_id=forge_ws.workspace_id,
    )
    current_scope = query_response["scope"]
    if current_scope is None or not _scope_matches_receipt(
        current_scope=current_scope,
        receipt=receipt,
        forge_ws=forge_ws,
    ):
        if receipt["replayed"]:
            reason = ScopeIntentUncertainReasonEnum.ORCHESTRATION_REPLAY_UNCONFIRMED
            detail = (
                "Orchestration returned a replayed scope receipt, but current active scope "
                "readback is missing or does not match"
            )
        elif current_scope is None:
            reason = ScopeIntentUncertainReasonEnum.ORCHESTRATION_READBACK_MISSING
            detail = "Orchestration scope readback returned no active scope after registration"
        else:
            reason = ScopeIntentUncertainReasonEnum.ORCHESTRATION_READBACK_MISMATCH
            detail = "Orchestration scope readback does not match the registered scope receipt"
        raise _ProvisionUncertainError(
            reason=reason,
            stage=ScopeProvisionStageEnum.ORCHESTRATION_VERIFY,
            public_error=console_conflict_error(message=detail),
            mark_delete_requested=False,
        )

    return (current_scope, intent)
