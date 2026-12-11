"""The one native Organization of a Console project: read it, or provision the scope and create it."""

from collections.abc import Awaitable
from dataclasses import dataclass
from uuid import UUID

import httpx
from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_app import resolve_project_lock_keys
from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_project_scope_app import (
    _execute_phase_one_under_lock,
    _execute_phase_two_under_lock,
    _ProvisionPhaseOneResult,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import (
    ConsoleProjectORM,
    ScheduledOccurrenceORM,
    ScheduleORM,
)
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.orchestration_outcome_types import (
    OrchestrationBackendErrorDict,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_types import (
    OrganizationCreateResponseDict,
    ProjectOrganizationResponseDict,
)
from app.orchestration.application.organization.organization_native_app import (
    OrganizationNativeApplication,
)
from app.orchestration.schema.organization.orchestration_native_organization_request_schema import (
    OrganizationCreateRequest,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalStateEnum,
    ScheduleOccurrenceStatusEnum,
)

_PROVISIONING_ERRORS = (
    BaseExcept,
    httpx.HTTPError,
    HTTPException,
    OSError,
    ValueError,
    ValidationError,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ConsoleProjectInboxEntryDto:
    """Immutable Console project snapshot row with its resolved workspace and schedule attention."""

    project_id: str
    display_name: str
    workspace_id: str
    created_at_ms: int
    schedule_attention_count: int


def resolve_project_workspace_uuid(row: ConsoleProjectORM) -> UUID:
    """Resolve one project's Orchestration workspace UUID (adopted id, else project id).

    Args:
        row: Persisted ConsoleProjectORM row.
    Return:
        Canonical workspace UUID for the project.
    """
    result = UUID(row.adopted_workspace_id or row.project_id)
    return result


async def _load_schedule_attention_by_key(
    *,
    session: AsyncSession,
    keys: set[str],
) -> dict[str, int]:
    """Count pending CEO approvals and dispatch_unknown occurrences by ScheduleORM.workspace_id.

    Args:
        session: Open async console database session.
        keys: Set of live project workspace/project keys to match.
    Return:
        Mapping from ScheduleORM.workspace_id string to attention item count.
    """
    if not keys:
        return {}
    counts: dict[str, int] = {}
    pending_rows = (
        await session.execute(
            select(ScheduleORM.workspace_id, func.count())
            .where(
                ScheduleORM.workspace_id.in_(keys),
                ScheduleORM.approval_state == ScheduleApprovalStateEnum.PENDING_CEO_APPROVAL.value,
            )
            .group_by(ScheduleORM.workspace_id)
        )
    ).all()
    for workspace_id, count in pending_rows:
        if workspace_id is not None:
            counts[workspace_id] = counts.get(workspace_id, 0) + count
    unknown_rows = (
        await session.execute(
            select(ScheduleORM.workspace_id, func.count())
            .select_from(ScheduledOccurrenceORM)
            .join(ScheduleORM, ScheduledOccurrenceORM.schedule_id == ScheduleORM.schedule_id)
            .where(
                ScheduleORM.workspace_id.in_(keys),
                ScheduledOccurrenceORM.status
                == ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
            )
            .group_by(ScheduleORM.workspace_id)
        )
    ).all()
    for workspace_id, count in unknown_rows:
        if workspace_id is not None:
            counts[workspace_id] = counts.get(workspace_id, 0) + count
    return counts


async def load_project_inbox_entries(
    *,
    database: ConsoleDatabase,
) -> tuple[ConsoleProjectInboxEntryDto, ...]:
    """Load all live Console projects with resolved workspace UUIDs and schedule attention counts.

    Args:
        database: Application-scoped ConsoleDatabase owner.
    Return:
        Immutable tuple ordered by updated_at_ms DESC, project_id ASC.
    """
    await database.ensure_schema()
    session = database.create_session()
    try:
        rows = list(
            await session.scalars(
                select(ConsoleProjectORM).order_by(
                    ConsoleProjectORM.updated_at_ms.desc(),
                    ConsoleProjectORM.project_id.asc(),
                )
            )
        )
        project_keys = [
            (
                row,
                str(resolve_project_workspace_uuid(row=row)),
                {row.adopted_workspace_id or row.project_id, row.project_id},
            )
            for row in rows
        ]
        all_keys: set[str] = set()
        for _row, _workspace_id, keys in project_keys:
            all_keys.update(keys)
        attention_by_key = await _load_schedule_attention_by_key(session=session, keys=all_keys)
    finally:
        await session.close()
    result = tuple(
        ConsoleProjectInboxEntryDto(
            project_id=row.project_id,
            display_name=row.display_name,
            workspace_id=workspace_id,
            created_at_ms=row.created_at_ms,
            schedule_attention_count=sum(attention_by_key.get(key, 0) for key in keys),
        )
        for row, workspace_id, keys in project_keys
    )
    return result


async def _require_project_workspace_id(*, database: ConsoleDatabase, project_id: str) -> UUID:
    """Resolve a project's workspace (adopted id, else project id); 404 unless the id is exact."""
    await database.ensure_schema()
    session = database.create_session()
    try:
        row = await session.get(ConsoleProjectORM, project_id)
    finally:
        await session.close()
    if row is None:
        raise BaseExcept(
            status_code=status.HTTP_404_NOT_FOUND,
            code="PROJECT_NOT_FOUND",
            message=f"Console project '{project_id}' was not found",
            retryable=False,
        )
    result = resolve_project_workspace_uuid(row=row)
    return result


async def _refuse_shared_workspace(
    *,
    database: ConsoleDatabase,
    project_id: str,
    workspace_id: UUID,
) -> None:
    """Refuse when another live project resolves to the same workspace (a copied folder)."""
    session = database.create_session()
    try:
        other = await session.scalar(
            select(ConsoleProjectORM.project_id)
            .where(
                ConsoleProjectORM.project_id != project_id,
                or_(
                    ConsoleProjectORM.project_id == str(workspace_id),
                    ConsoleProjectORM.adopted_workspace_id == str(workspace_id),
                ),
            )
            .limit(1)
        )
    finally:
        await session.close()
    if other is not None:
        raise BaseExcept(
            status_code=status.HTTP_409_CONFLICT,
            code="PROJECT_WORKSPACE_SHARED",
            message=f"Console project '{other}' resolves to the same workspace {workspace_id}",
            retryable=False,
        )


async def _provisioned[ResultT](step: Awaitable[ResultT]) -> ResultT:
    """Run one provisioning step, reporting any failure as PROJECT_SCOPE_UNAVAILABLE."""
    try:
        result = await step
    except _PROVISIONING_ERRORS as error:
        if isinstance(error, BaseExcept):
            code, detail, retryable = error.code, error.message, error.retryable
        elif isinstance(error, HTTPException):
            code, detail, retryable = f"HTTP_{error.status_code}", error.detail, False
        else:
            code, detail, retryable = type(error).__name__, "provisioning failed", False
        raise BaseExcept(
            status_code=status.HTTP_409_CONFLICT,
            code="PROJECT_SCOPE_UNAVAILABLE",
            message=f"Project scope is unavailable ({code}): {detail}",
            retryable=retryable,
        ) from error
    return result


async def read_project_organization(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    project_id: str,
) -> OrchestrationOutcomeDto[ProjectOrganizationResponseDict]:
    """Read the ACTIVE Organization and activity of the project's workspace.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Request-scoped Orchestration caller.
        project_id: Exact Console project identifier.
    Return:
        Original source HTTP status and typed project read or backend error.
    """
    workspace_id = await _require_project_workspace_id(database=database, project_id=project_id)
    outcome = await OrganizationNativeApplication(
        calling=orchestration_calling
    ).fetch_workspace_organization(workspace_id=workspace_id)
    read = outcome.response
    response: ProjectOrganizationResponseDict | OrchestrationBackendErrorDict = (
        ProjectOrganizationResponseDict(
            projectId=project_id,
            workspaceId=read["workspaceId"],
            organization=read["organization"],
            activity=read["activity"],
        )
        if "workspaceId" in read
        else read
    )
    result = OrchestrationOutcomeDto[ProjectOrganizationResponseDict](
        status_code=outcome.status_code,
        body_kind=outcome.body_kind,
        response=response,
    )
    return result


async def _create_in_scope(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    phase_one: _ProvisionPhaseOneResult,
    request: OrganizationCreateRequest,
) -> OrchestrationOutcomeDto[OrganizationCreateResponseDict]:
    """Confirm the Orchestration scope, then create the Organization in that workspace.

    The workspace G1 reads (``adopted ?? project_id``) and the scope just provisioned must be
    the same one; otherwise the Organization would be created where the project cannot see it.
    """
    await _provisioned(
        _execute_phase_two_under_lock(
            database=database,
            orchestration_calling=orchestration_calling,
            phase_one=phase_one,
        )
    )
    workspace_id = phase_one.forge_ws.workspace_id
    resolved_id = await _require_project_workspace_id(
        database=database, project_id=phase_one.project_id
    )
    if resolved_id != workspace_id:
        raise BaseExcept(
            status_code=status.HTTP_409_CONFLICT,
            code="PROJECT_SCOPE_UNAVAILABLE",
            message=(
                f"Project scope is unavailable: project resolves to workspace {resolved_id} "
                f"but its scope was provisioned for {workspace_id}"
            ),
            retryable=False,
        )
    await _refuse_shared_workspace(
        database=database,
        project_id=phase_one.project_id,
        workspace_id=workspace_id,
    )
    result = await OrganizationNativeApplication(calling=orchestration_calling).create_organization(
        request=request, workspace_id=workspace_id
    )
    return result


async def create_project_organization(
    *,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
    project_id: str,
    request: OrganizationCreateRequest,
) -> OrchestrationOutcomeDto[OrganizationCreateResponseDict]:
    """Provision the project's scope and create its Organization under the project lock.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        lock_registry: Application-scoped canonical project/workspace lock registry.
        forge_calling: Request-scoped Forge caller used by scope provisioning.
        orchestration_calling: Request-scoped Orchestration caller.
        project_id: Exact Console project identifier.
        request: Strict Organization create command without any workspace.
    Return:
        Original source HTTP status and typed create result or backend error.
    """

    async def _resolve() -> tuple[str, ...]:
        keys = await resolve_project_lock_keys(database=database, target_ids=(project_id,))
        return keys

    async with lock_registry.acquire_stable(resolve_keys=_resolve) as held_keys:
        await _require_project_workspace_id(database=database, project_id=project_id)
        phase_one = await _provisioned(
            _execute_phase_one_under_lock(
                database=database,
                forge_calling=forge_calling,
                project_id=project_id,
                held_lock_keys=held_keys,
            )
        )
        if not phase_one.needs_lock_upgrade:
            return await _create_in_scope(
                database=database,
                orchestration_calling=orchestration_calling,
                phase_one=phase_one,
                request=request,
            )
    # A first adoption must also hold the adopted id's lock, as ensure-scope does.
    async with lock_registry.acquire_stable(resolve_keys=_resolve):
        return await _create_in_scope(
            database=database,
            orchestration_calling=orchestration_calling,
            phase_one=phase_one,
            request=request,
        )
