"""Application facade coordinating locked Console project scope provisioning."""

import asyncio
import logging
from uuid import uuid4

import httpx
from fastapi import HTTPException
from pydantic import ValidationError

from app.console.application.hub.console_project_alias_lock_app import (
    resolve_project_lock_keys,
    resolve_upsert_lock_keys,
)
from app.console.application.hub.console_project_app import upsert_console_project_db_with_target
from app.console.application.hub.console_project_lock_registry import (
    KeyedProjectLockRegistry,
    canonical_id_lock_key,
)
from app.console.application.hub.console_project_scope_forge_app import _ensure_forge_workspace
from app.console.application.hub.console_project_scope_forge_probe import _resolve_project_directory
from app.console.application.hub.console_project_scope_intent_store import (
    _classify_uncertain_reason,
    _commit_in_flight_intent,
    _mark_intent_uncertain_safe,
    _persist_adopted_workspace_alias,
    _persist_intent_update,
    _ProvisionPhaseOneResult,
    _ProvisionUncertainError,
    _run_t0_fence_and_validate_project,
)
from app.console.application.hub.console_project_scope_orchestration_app import (
    _ensure_orchestration_scope_with_fences,
    _run_t2_fence_and_confirm_intent,
)
from app.console.application.inner_dto.console_project_scope_intent_dto import (
    transition_intent_to_workspace_ready,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.exceptions.console_exceptions import (
    console_bad_request_error,
)
from app.console.schema.hub.console_hub_schema import (
    ConsoleProjectItem,
    ConsoleProjectsResponse,
    EnsureConsoleProjectScopeResponse,
    UpsertConsoleProjectRequest,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScopeProvisionStageEnum,
)

logger = logging.getLogger(__name__)


async def _execute_phase_one_under_lock(
    *,
    database: ConsoleDatabase,
    forge_calling: ForgeCalling,
    project_id: str,
    held_lock_keys: tuple[str, ...],
) -> _ProvisionPhaseOneResult:
    """Run T0 fence, directory validation, IN_FLIGHT commit, Forge ensure, and alias recording."""
    cleaned_id = project_id.strip()
    if not cleaned_id:
        raise console_bad_request_error(message="Project identifier must not be blank")

    display_name, host_path = await _run_t0_fence_and_validate_project(
        database=database,
        project_id=cleaned_id,
    )
    resolved_dir, parent_path, relative_name = await asyncio.to_thread(
        _resolve_project_directory,
        raw_path=host_path,
    )
    intent = await _commit_in_flight_intent(
        database=database,
        project_id=cleaned_id,
        host_path=host_path,
    )

    try:
        forge_ws, intent = await _ensure_forge_workspace(
            database=database,
            forge_calling=forge_calling,
            project_id=cleaned_id,
            resolved_dir=resolved_dir,
            parent_path=parent_path,
            relative_name=relative_name,
            intent=intent,
        )
        if str(forge_ws.workspace_id) != cleaned_id:
            await _persist_adopted_workspace_alias(
                database=database,
                project_id=cleaned_id,
                workspace_id=str(forge_ws.workspace_id),
            )
            intent = await _persist_intent_update(
                database=database,
                intent=transition_intent_to_workspace_ready(
                    base=intent,
                    location_id=str(forge_ws.location_id),
                    location_revision=forge_ws.location_revision,
                    workspace_id=str(forge_ws.workspace_id),
                    workspace_revision=forge_ws.workspace_revision,
                    locator=forge_ws.locator,
                    now_ms=now_epoch_ms(),
                ),
            )
    except asyncio.CancelledError:
        # Preserve IN_FLIGHT durable record intact on cancellation and propagate immediately.
        raise
    except _ProvisionUncertainError as error:
        await _mark_intent_uncertain_safe(
            database=database,
            intent=intent,
            stage=error.stage,
            reason=error.reason,
            mark_delete_requested=error.mark_delete_requested,
        )
        raise error.public_error from error
    except (
        BaseExcept,
        httpx.HTTPError,
        HTTPException,
        OSError,
        ValueError,
        ValidationError,
    ) as error:
        reason = _classify_uncertain_reason(error=error, stage=intent.stage)
        await _mark_intent_uncertain_safe(
            database=database,
            intent=intent,
            stage=intent.stage,
            reason=reason,
            mark_delete_requested=False,
        )
        raise

    ws_lock_key = canonical_id_lock_key(identifier=str(forge_ws.workspace_id))
    needs_lock_upgrade = bool(ws_lock_key and ws_lock_key not in held_lock_keys)
    return _ProvisionPhaseOneResult(
        project_id=cleaned_id,
        display_name=display_name,
        host_path=host_path,
        resolved_dir=resolved_dir,
        forge_ws=forge_ws,
        intent=intent,
        needs_lock_upgrade=needs_lock_upgrade,
    )


async def _execute_phase_two_under_lock(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    phase_one: _ProvisionPhaseOneResult,
) -> EnsureConsoleProjectScopeResponse:
    """Run T1 fence, Orchestration register/fetch readback, and T2 confirmation fence."""
    intent = phase_one.intent
    try:
        confirmed_scope, intent = await _ensure_orchestration_scope_with_fences(
            database=database,
            orchestration_calling=orchestration_calling,
            project_id=phase_one.project_id,
            expected_host_path=phase_one.host_path,
            forge_ws=phase_one.forge_ws,
            intent=intent,
        )
    except asyncio.CancelledError:
        # Preserve IN_FLIGHT durable record intact on cancellation and propagate immediately.
        raise
    except _ProvisionUncertainError as error:
        await _mark_intent_uncertain_safe(
            database=database,
            intent=intent,
            stage=error.stage,
            reason=error.reason,
            mark_delete_requested=error.mark_delete_requested,
        )
        raise error.public_error from error
    except (
        BaseExcept,
        httpx.HTTPError,
        HTTPException,
        OSError,
        ValueError,
        ValidationError,
    ) as error:
        stage = ScopeProvisionStageEnum.ORCHESTRATION_REGISTER
        reason = _classify_uncertain_reason(error=error, stage=stage)
        await _mark_intent_uncertain_safe(
            database=database,
            intent=intent,
            stage=stage,
            reason=reason,
            mark_delete_requested=False,
        )
        raise

    await _run_t2_fence_and_confirm_intent(
        database=database,
        project_id=phase_one.project_id,
        expected_host_path=phase_one.host_path,
        forge_ws=phase_one.forge_ws,
        intent=intent,
        confirmed_scope=confirmed_scope,
    )

    return EnsureConsoleProjectScopeResponse(
        projectId=phase_one.project_id,
        workspaceId=str(phase_one.forge_ws.workspace_id),
        displayName=phase_one.display_name,
        hostPath=str(phase_one.resolved_dir),
        locationId=str(phase_one.forge_ws.location_id),
        locationRevision=phase_one.forge_ws.location_revision,
        workspaceRevision=phase_one.forge_ws.workspace_revision,
        locator=phase_one.forge_ws.locator,
        scopeRevision=confirmed_scope["revision"],
        generation=confirmed_scope["generation"],
        active=confirmed_scope["active"],
    )


async def _provision_project_scope_locked(
    *,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
    project_id: str,
) -> EnsureConsoleProjectScopeResponse:
    """Acquire canonical APP locks and execute full two-phase fenced provisioning."""
    cleaned_id = project_id.strip()
    if not cleaned_id:
        raise console_bad_request_error(message="Project identifier must not be blank")

    async def _resolve() -> tuple[str, ...]:
        keys = await resolve_project_lock_keys(database=database, target_ids=(cleaned_id,))
        return keys

    phase_one: _ProvisionPhaseOneResult | None = None
    async with lock_registry.acquire_stable(resolve_keys=_resolve) as held_keys:
        phase_one = await _execute_phase_one_under_lock(
            database=database,
            forge_calling=forge_calling,
            project_id=cleaned_id,
            held_lock_keys=held_keys,
        )
        if not phase_one.needs_lock_upgrade:
            return await _execute_phase_two_under_lock(
                database=database,
                orchestration_calling=orchestration_calling,
                phase_one=phase_one,
            )

    # First-time adopted workspace_id != project_id: release and re-acquire in global sorted order
    # so both canonical project_id and adopted workspace_id are locked before T1/Orchestration.
    if phase_one is None:
        raise RuntimeError("Expected phase-one scope context before lock upgrade")
    async with lock_registry.acquire_stable(resolve_keys=_resolve):
        return await _execute_phase_two_under_lock(
            database=database,
            orchestration_calling=orchestration_calling,
            phase_one=phase_one,
        )


def _log_best_effort_provisioning_warning(
    *,
    project_id: str,
    error: BaseException,
) -> None:
    """Emit a structured sanitized warning without raw prompts, tokens, or upstream payloads."""
    status_code: int | None = None
    if isinstance(error, HTTPException):
        status_code = error.status_code
    elif isinstance(error, BaseExcept):
        status_code = error.status_code
    logger.warning(
        "Best-effort project scope provisioning failed project_id=%s error_type=%s status_code=%s",
        project_id,
        type(error).__name__,
        status_code,
    )


async def _upsert_and_try_ensure_locked(
    *,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
    payload: UpsertConsoleProjectRequest,
) -> ConsoleProjectsResponse:
    """Hold canonical APP lock from local DB upsert through best-effort provisioning completion."""
    await database.ensure_schema()
    provisional_id = payload.project_id or str(uuid4())

    async def _resolve_for_upsert() -> tuple[str, ...]:
        keys = await resolve_upsert_lock_keys(
            database=database,
            payload=payload,
            provisional_project_id=provisional_id,
        )
        return keys

    projects: list[ConsoleProjectItem] = []
    resolved_project_id = ""
    pending_phase_one: _ProvisionPhaseOneResult | None = None

    async with lock_registry.acquire_stable(resolve_keys=_resolve_for_upsert) as held_keys:
        # Short local DB transaction closed BEFORE any upstream HTTP I/O (S1-4).
        session = database.create_session()
        try:
            projects, resolved_project_id = await upsert_console_project_db_with_target(
                session=session,
                payload=payload,
                provisional_project_id=provisional_id,
            )
        finally:
            await session.close()

        # Best-effort provisioning executes under the SAME APP lock with 0 open DB sessions.
        try:
            phase_one = await _execute_phase_one_under_lock(
                database=database,
                forge_calling=forge_calling,
                project_id=resolved_project_id,
                held_lock_keys=held_keys,
            )
            if not phase_one.needs_lock_upgrade:
                await _execute_phase_two_under_lock(
                    database=database,
                    orchestration_calling=orchestration_calling,
                    phase_one=phase_one,
                )
            else:
                pending_phase_one = phase_one
        except (
            BaseExcept,
            httpx.HTTPError,
            HTTPException,
            OSError,
            ValueError,
            ValidationError,
        ) as error:
            _log_best_effort_provisioning_warning(project_id=resolved_project_id, error=error)

    if pending_phase_one is not None:

        async def _resolve_for_upgrade() -> tuple[str, ...]:
            keys = await resolve_project_lock_keys(
                database=database,
                target_ids=(resolved_project_id,),
            )
            return keys

        try:
            async with lock_registry.acquire_stable(resolve_keys=_resolve_for_upgrade):
                await _execute_phase_two_under_lock(
                    database=database,
                    orchestration_calling=orchestration_calling,
                    phase_one=pending_phase_one,
                )
        except (
            BaseExcept,
            httpx.HTTPError,
            HTTPException,
            OSError,
            ValueError,
            ValidationError,
        ) as error:
            _log_best_effort_provisioning_warning(project_id=resolved_project_id, error=error)

    return ConsoleProjectsResponse(projects=projects)


class ConsoleProjectScopeApplication:
    """Coordinate locked, fenced Forge + Orchestration Workspace Scope provisioning for projects."""

    def __init__(
        self,
        *,
        database: ConsoleDatabase,
        lock_registry: KeyedProjectLockRegistry,
        forge_calling: ForgeCalling,
        orchestration_calling: OrchestrationCalling,
    ) -> None:
        """Bind ConsoleDatabase, Scope.APP lock registry, and upstream Forge/Orchestration callers.

        Args:
            database: Application-scoped ConsoleDatabase owner for short fenced sessions.
            lock_registry: Application-scoped canonical project/workspace lock registry.
            forge_calling: Request-scoped Forge upstream caller.
            orchestration_calling: Request-scoped Orchestration upstream caller.
        Return:
            None.
        """
        self._database = database
        self._lock_registry = lock_registry
        self._forge_calling = forge_calling
        self._orchestration_calling = orchestration_calling

    async def ensure_scope(self, *, project_id: str) -> EnsureConsoleProjectScopeResponse:
        """Ensure a persisted Console project has a verified Forge Workspace and active Scope.

        Args:
            project_id: Target ConsoleProjectORM identifier.
        Return:
            EnsureConsoleProjectScopeResponse containing verified Forge and Orchestration scope.
        """
        result = await _provision_project_scope_locked(
            database=self._database,
            lock_registry=self._lock_registry,
            forge_calling=self._forge_calling,
            orchestration_calling=self._orchestration_calling,
            project_id=project_id,
        )
        return result

    async def upsert_project_and_try_ensure_scope(
        self,
        *,
        payload: UpsertConsoleProjectRequest,
    ) -> ConsoleProjectsResponse:
        """Upsert a local project and run best-effort scope provisioning under one continuous APP lock.

        Args:
            payload: Validated project upsert request payload.
        Return:
            Unchanged ConsoleProjectsResponse containing persisted local projects.
        """
        result = await _upsert_and_try_ensure_locked(
            database=self._database,
            lock_registry=self._lock_registry,
            forge_calling=self._forge_calling,
            orchestration_calling=self._orchestration_calling,
            payload=payload,
        )
        return result
