"""Console project CRUD, guarded delete, organization archival, and application facade."""

import asyncio
import logging
from collections.abc import Sequence
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import httpx
from fastapi import status
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_alias_lock_app import (
    _expand_alias_closure,
    _parse_intent_record_lenient,
    load_workspace_alias_maps,
    resolve_project_lock_keys,
    resolve_upsert_lock_keys,
)
from app.console.application.hub.console_project_lock_registry import (
    KeyedProjectLockRegistry,
)
from app.console.application.hub.schedule.console_schedule_intent_app import (
    is_canonical_non_nil_uuid,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import (
    ConsoleItemMetaORM,
    ConsoleProjectORM,
    ConsoleScopeIntentORM,
)
from app.console.exceptions.console_exceptions import console_conflict_error
from app.console.schema.hub.console_hub_schema import (
    BatchDeleteConsoleProjectsResponse,
    ConsoleProjectItem,
    ConsoleProjectsResponse,
    ExpectedConsoleProjectDeleteTarget,
    UpsertConsoleProjectRequest,
)
from app.console.utils.time_utils import next_monotonic_epoch_ms, now_epoch_ms
from app.forge.application.forge_workspace_app import ForgeWorkspaceApplication
from app.forge.application.inner_dto.forge_envelope_dto import ForgeCommandSuccessEnvelopeDto
from app.forge.schema.location.forge_location_schema import (
    ForgeLocationListPayload,
    ForgeLocationListRequest,
    ForgeLocationRemoveModeListOnly,
    ForgeLocationRemovePayload,
    ForgeLocationRemoveRequest,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_types import (
    OrganizationActivityDict,
)
from app.orchestration.application.organization.organization_native_app import (
    OrganizationNativeApplication,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
)
from app.orchestration.utils.orchestration_route_utils import raise_on_orchestration_rejection
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept, ForgeExcept
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    ForgeLocationRemovalModeKindEnum,
    LocationStateEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import ConsoleItemKindEnum
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind

_LOGGER = logging.getLogger(__name__)

__all__ = [
    "ConsoleProjectApplication",
    "batch_delete_console_projects_db",
    "batch_delete_console_projects_locked",
    "delete_console_project_db",
    "delete_console_project_locked",
    "find_console_project_host_path",
    "load_console_projects",
    "load_workspace_alias_maps",
    "resolve_project_lock_keys",
    "resolve_upsert_lock_keys",
    "upsert_console_project_db_with_target",
]


def _orm_to_project_item(*, row: ConsoleProjectORM) -> ConsoleProjectItem:
    """Convert one ConsoleProjectORM row into its typed public schema item.

    Args:
        row: SQLAlchemy ConsoleProjectORM instance.
    Return:
        ConsoleProjectItem representation.
    """
    result = ConsoleProjectItem(
        project_id=row.project_id,
        workspace_id=row.adopted_workspace_id or row.project_id,
        display_name=row.display_name,
        host_path=row.host_path,
        created_at_ms=row.created_at_ms,
        updated_at_ms=row.updated_at_ms,
    )
    return result


async def load_console_projects(*, session: AsyncSession) -> list[ConsoleProjectItem]:
    """Load all persisted Console projects ordered by updated_at_ms DESC.

    Args:
        session: Open async console database session.
    Return:
        Ordered list of ConsoleProjectItem entries.
    """
    stmt = select(ConsoleProjectORM).order_by(
        ConsoleProjectORM.updated_at_ms.desc(),
        ConsoleProjectORM.project_id.asc(),
    )
    rows = await session.scalars(stmt)
    result = [_orm_to_project_item(row=row) for row in rows]
    return result


def _validate_non_symlink_path(*, raw_path: str) -> Path | None:
    """Validate an absolute non-symlink directory path off the event loop.

    Args:
        raw_path: Persisted host_path string.
    Return:
        Path when absolute and non-symlink, otherwise None.
    """
    candidate = Path(raw_path)
    if not candidate.is_absolute() or candidate.is_symlink():
        return None
    return candidate


async def find_console_project_host_path(
    *,
    session: AsyncSession,
    project_id: str,
) -> Path | None:
    """Resolve a safe non-symlink absolute directory path for a persisted Console project.

    Args:
        session: Open async console database session.
        project_id: Normalized project UUID string.
    Return:
        Validated Path when registered and non-symlink, otherwise None.
    """
    row = await session.get(ConsoleProjectORM, project_id.strip())
    if row is None:
        return None
    result = await asyncio.to_thread(_validate_non_symlink_path, raw_path=row.host_path)
    return result


async def upsert_console_project_db_with_target(
    *,
    session: AsyncSession,
    payload: UpsertConsoleProjectRequest,
    provisional_project_id: str | None = None,
) -> tuple[list[ConsoleProjectItem], str]:
    """Insert or update one ConsoleProjectORM row, rejecting S1-3/S1-6 conflicts with 409.

    Args:
        session: Open async console database session.
        payload: Validated project upsert request.
        provisional_project_id: Optional pre-allocated UUID to use when inserting a new row.
    Return:
        Tuple of ``(refreshed_projects, resolved_project_id)``.
    Raises:
        HTTPException: 409 Conflict when project_id and host_path refer to distinct rows,
            when changing host_path on an existing project_id (S1-6), or on DB constraint conflict.
    """
    current_projects = await load_console_projects(session=session)
    by_path = await session.scalar(
        select(ConsoleProjectORM).where(ConsoleProjectORM.host_path == payload.host_path)
    )
    by_id = (
        await session.get(ConsoleProjectORM, payload.project_id)
        if payload.project_id is not None
        else None
    )
    if by_id is not None and by_path is not None and by_id.project_id != by_path.project_id:
        raise console_conflict_error(
            message="Specified project_id and host_path refer to different existing Console projects"
        )
    if by_id is not None and by_id.host_path != payload.host_path:
        raise console_conflict_error(
            message="Changing host_path for an existing Console project_id is not permitted"
        )
    existing = by_path if by_path is not None else by_id
    timestamp = next_monotonic_epoch_ms(
        base_ms=now_epoch_ms(),
        existing_timestamps=[
            item.updated_at_ms
            for item in current_projects
            if existing is None or item.project_id != existing.project_id
        ],
    )
    resolved_id = (
        existing.project_id
        if existing is not None
        else (payload.project_id or provisional_project_id or str(uuid4()))
    )
    if existing is None:
        session.add(
            ConsoleProjectORM(
                project_id=resolved_id,
                display_name=payload.display_name,
                host_path=payload.host_path,
                adopted_workspace_id=None,
                created_at_ms=timestamp,
                updated_at_ms=timestamp,
            )
        )
    else:
        existing.display_name = payload.display_name
        existing.updated_at_ms = timestamp

    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise console_conflict_error(
            message="Console project registration conflicted with an existing project row"
        ) from error
    projects = await load_console_projects(session=session)
    return (projects, resolved_id)


def _derived_parent_location_ids(*, host_path: str) -> set[UUID]:
    """Derive candidate deterministic Forge Location UUIDs for a project's parent directory.

    Args:
        host_path: Persisted project host path string.
    Return:
        Set of non-nil candidate parent Location UUIDs.
    """
    candidates: set[Path] = set()
    raw = Path(host_path)
    if raw.parent != raw:
        candidates.add(raw.parent)
    try:
        resolved = raw.resolve(strict=False)
        if resolved.parent != resolved:
            candidates.add(resolved.parent)
    except OSError:
        pass
    location_ids: set[UUID] = set()
    for parent in candidates:
        derived = uuid5(NAMESPACE_URL, f"heterarchy-console-location:{parent}")
        if derived.int != 0:
            location_ids.add(derived)
    return location_ids


async def _collect_orphan_forge_location_ids(
    *,
    database: ConsoleDatabase,
    raw_ids: Sequence[str],
) -> set[UUID]:
    """Identify Forge Location UUIDs referenced only by projects being deleted.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        raw_ids: Requested project or workspace identifiers being deleted.
    Return:
        Set of Forge Location UUIDs no longer used by any surviving Console project.
    """
    seed_ids = {item.strip() for item in raw_ids if item.strip()}
    if not seed_ids:
        return set()
    session = database.create_session()
    try:
        project_to_ws, ws_to_project = await load_workspace_alias_maps(session=session)
        project_rows = (
            await session.execute(select(ConsoleProjectORM.project_id, ConsoleProjectORM.host_path))
        ).all()
        intent_rows = (
            await session.execute(
                select(ConsoleScopeIntentORM.project_id, ConsoleScopeIntentORM.payload_json)
            )
        ).all()
    finally:
        await session.close()
    deleted_projects, _related_ids = _expand_alias_closure(
        seed_ids=seed_ids,
        project_to_workspaces=project_to_ws,
        workspace_to_projects=ws_to_project,
    )
    deleted_locations: set[UUID] = set()
    surviving_locations: set[UUID] = set()
    for project_id, host_path in project_rows:
        loc_ids = _derived_parent_location_ids(host_path=host_path)
        if project_id in deleted_projects:
            deleted_locations.update(loc_ids)
        else:
            surviving_locations.update(loc_ids)
    for project_id, payload_json in intent_rows:
        parsed = _parse_intent_record_lenient(raw_value=payload_json)
        if parsed is None or parsed.location_id is None:
            continue
        if not is_canonical_non_nil_uuid(value=parsed.location_id):
            continue
        loc_uuid = UUID(parsed.location_id)
        if project_id in deleted_projects:
            deleted_locations.add(loc_uuid)
        else:
            surviving_locations.add(loc_uuid)
    result = deleted_locations - surviving_locations
    return result


async def _remove_orphan_forge_locations(
    *,
    forge_calling: ForgeCalling,
    orphan_location_ids: set[UUID],
) -> None:
    """Best-effort disable orphan Forge Locations through ForgeWorkspaceApplication.remove_location.

    Args:
        forge_calling: Request-scoped Forge caller.
        orphan_location_ids: Forge Location UUIDs not referenced by any surviving project.
    Return:
        None.
    """
    if not orphan_location_ids:
        return
    workspace_app = ForgeWorkspaceApplication(forge_calling=forge_calling)
    try:
        list_outcome = await workspace_app.list_locations(
            request=ForgeLocationListRequest(
                forge_api=1,
                request_id=uuid4(),
                op=ForgeCommandOpEnum.LOCATION_LIST,
                payload=ForgeLocationListPayload(),
            )
        )
    except (BaseExcept, ForgeExcept, httpx.HTTPError) as error:
        _LOGGER.warning(
            "Skipping Forge location.remove after list failure: %s", type(error).__name__
        )
        return
    if not isinstance(list_outcome.response, ForgeCommandSuccessEnvelopeDto):
        return
    for entry in list_outcome.response.result["entries"]:
        if (
            entry["location_id"] not in orphan_location_ids
            or entry["state"] != LocationStateEnum.ENABLED
        ):
            continue
        try:
            await workspace_app.remove_location(
                request=ForgeLocationRemoveRequest(
                    forge_api=1,
                    request_id=uuid4(),
                    op=ForgeCommandOpEnum.LOCATION_REMOVE,
                    payload=ForgeLocationRemovePayload(
                        location_id=entry["location_id"],
                        expected_revision=entry["revision"],
                        mode=ForgeLocationRemoveModeListOnly(
                            kind=ForgeLocationRemovalModeKindEnum.LIST_ONLY
                        ),
                    ),
                )
            )
        except (BaseExcept, ForgeExcept, httpx.HTTPError) as error:
            _LOGGER.warning(
                "Forge location.remove failed for %s: %s",
                entry["location_id"],
                type(error).__name__,
            )


async def _atomic_hard_delete_project_rows(
    *,
    session: AsyncSession,
    raw_ids: Sequence[str],
) -> None:
    """Atomically hard-delete local projects, scope intents, and workspace metadata rows.

    Args:
        session: Open async console database session.
        raw_ids: Requested project or workspace identifiers to hard-delete.
    Return:
        None.
    """
    seed_ids = {item.strip() for item in raw_ids if item.strip()}
    if not seed_ids:
        return
    project_to_ws, ws_to_project = await load_workspace_alias_maps(session=session)
    canonical_project_ids, all_related_ids = _expand_alias_closure(
        seed_ids=seed_ids,
        project_to_workspaces=project_to_ws,
        workspace_to_projects=ws_to_project,
    )
    ordered_projects = sorted(canonical_project_ids)
    ordered_related = sorted(all_related_ids)
    await session.execute(
        delete(ConsoleProjectORM).where(ConsoleProjectORM.project_id.in_(ordered_projects))
    )
    await session.execute(
        delete(ConsoleScopeIntentORM).where(ConsoleScopeIntentORM.project_id.in_(ordered_projects))
    )
    await session.execute(
        delete(ConsoleItemMetaORM).where(
            or_(
                and_(
                    ConsoleItemMetaORM.item_kind == ConsoleItemKindEnum.WORKSPACE.value,
                    ConsoleItemMetaORM.item_id.in_(ordered_related),
                ),
                ConsoleItemMetaORM.workspace_id.in_(ordered_related),
            )
        )
    )
    await session.commit()


def _organization_busy_error(*, organization_id: str, detail: str) -> BaseExcept:
    """Build the refusal that keeps a project while its Organization still has work."""
    result = BaseExcept(
        status_code=status.HTTP_409_CONFLICT,
        code="PROJECT_ORGANIZATION_BUSY",
        message=f"Organization {organization_id} of this project is busy: {detail}",
        retryable=False,
    )
    return result


def _busy_detail(*, activity: OrganizationActivityDict) -> str:
    """Name the non-zero activity categories, or return an empty string when idle."""
    result = ", ".join(f"{name}={count}" for name, count in activity.items() if count > 0)
    return result


async def _archive_project_organizations(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    raw_ids: Sequence[str],
    expected_project: ExpectedConsoleProjectDeleteTarget | None = None,
) -> None:
    """Archive the ACTIVE Organizations of the projects being deleted, refusing while any is busy.

    Every workspace is read before anything changes and a failed read stops the delete:
    deleting blind could leave an ACTIVE Organization without its project. A workspace that a
    surviving project still resolves to keeps its Organization: it is archived only with the
    last project of that workspace. Under guarded deletion, an ACTIVE Organization on a
    historical alias distinct from ``expected_project.workspace_id`` is rejected before archiving.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Request-scoped Orchestration caller.
        raw_ids: Requested project or workspace identifiers.
        expected_project: Optional exact project snapshot for guarded deletion.
    Return:
        None.
    """
    session = database.create_session()
    try:
        project_to_ws, ws_to_project = await load_workspace_alias_maps(session=session)
        project_rows = (
            await session.execute(
                select(ConsoleProjectORM.project_id, ConsoleProjectORM.adopted_workspace_id)
            )
        ).all()
    finally:
        await session.close()
    deleted_projects, related_ids = _expand_alias_closure(
        seed_ids={item.strip() for item in raw_ids if item.strip()},
        project_to_workspaces=project_to_ws,
        workspace_to_projects=ws_to_project,
    )
    surviving_workspaces = {
        adopted or project_id
        for project_id, adopted in project_rows
        if project_id not in deleted_projects
    }
    organizations = OrganizationNativeApplication(calling=orchestration_calling)
    active: dict[str, OrganizationActivityDict] = {}
    for workspace_id in sorted(related_ids - surviving_workspaces):
        if not is_canonical_non_nil_uuid(value=workspace_id):
            continue
        outcome = await organizations.fetch_workspace_organizations(workspace_id=UUID(workspace_id))
        raise_on_orchestration_rejection(outcome=outcome)
        read = outcome.response
        if "organizations" not in read:
            continue
        for entry in read["organizations"]:
            organization = entry["organization"]
            activity = entry["activity"]
            if expected_project is not None and workspace_id != expected_project.workspace_id:
                raise BaseExcept(
                    status_code=status.HTTP_409_CONFLICT,
                    code="PROJECT_DELETE_TARGET_CHANGED",
                    message=(
                        "The guarded project has an active organization on a historical workspace "
                        "outside the confirmed target."
                    ),
                    retryable=False,
                )
            active[organization["organizationId"]] = activity
    for organization_id, activity in active.items():
        detail = _busy_detail(activity=activity)
        if detail:
            raise _organization_busy_error(organization_id=organization_id, detail=detail)
    for organization_id in sorted(active):
        outcome = await organizations.archive_organization(organization_id=UUID(organization_id))
        if outcome.body_kind is UpstreamReplyKind.ERROR:
            code = OrchestrationBackendErrorResponse.model_validate(outcome.response).code
            if code == "ORGANIZATION_ARCHIVED":
                continue
            if code == "ORGANIZATION_BUSY":
                raise _organization_busy_error(
                    organization_id=organization_id, detail="work started after the check"
                )
            raise_on_orchestration_rejection(outcome=outcome)


async def delete_console_project_db(
    *,
    session: AsyncSession,
    project_id: str,
) -> list[ConsoleProjectItem]:
    """Hard-delete a Console project, its scope intents, and workspace metadata in one transaction.

    Args:
        session: Open async console database session.
        project_id: Target project or adopted workspace identifier string.
    Return:
        Remaining list of persisted ConsoleProjectItem objects.
    """
    cleaned = project_id.strip()
    if cleaned:
        await _atomic_hard_delete_project_rows(session=session, raw_ids=(cleaned,))
    result = await load_console_projects(session=session)
    return result


async def batch_delete_console_projects_db(
    *,
    session: AsyncSession,
    project_ids: list[str],
) -> BatchDeleteConsoleProjectsResponse:
    """Atomically hard-delete matching local projects, scope intents, and workspace metadata.

    Args:
        session: Open async console database session.
        project_ids: Validated list of project or workspace IDs to hard-delete.
    Return:
        BatchDeleteConsoleProjectsResponse containing remaining projects.
    """
    await _atomic_hard_delete_project_rows(session=session, raw_ids=sorted(set(project_ids)))
    projects = await load_console_projects(session=session)
    result = BatchDeleteConsoleProjectsResponse(projects=projects)
    return result


async def _verify_guarded_project_delete_target(
    *,
    database: ConsoleDatabase,
    expected_project: ExpectedConsoleProjectDeleteTarget,
) -> None:
    """Verify an exact live project snapshot and reject aliases outside the confirmed target.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        expected_project: Exact project snapshot confirmed by the caller.
    Return:
        None.
    """
    session = database.create_session()
    try:
        project = await session.get(ConsoleProjectORM, expected_project.project_id)
        if (
            project is None
            or project.project_id != expected_project.project_id
            or (project.adopted_workspace_id or project.project_id) != expected_project.workspace_id
            or project.display_name != expected_project.display_name
            or project.host_path != expected_project.host_path
        ):
            raise BaseExcept(
                status_code=status.HTTP_409_CONFLICT,
                code="PROJECT_DELETE_TARGET_CHANGED",
                message="The guarded project target changed; refresh the project and retry.",
                retryable=False,
            )

        project_to_workspaces, workspace_to_projects = await load_workspace_alias_maps(
            session=session
        )
        project_rows = (
            await session.execute(
                select(ConsoleProjectORM.project_id, ConsoleProjectORM.adopted_workspace_id)
            )
        ).all()
        canonical_project_ids, related_ids = _expand_alias_closure(
            seed_ids={expected_project.project_id},
            project_to_workspaces=project_to_workspaces,
            workspace_to_projects=workspace_to_projects,
        )
    finally:
        await session.close()

    other_project_ids = {
        project_id
        for project_id, adopted_workspace_id in project_rows
        if project_id != expected_project.project_id
        and (project_id in related_ids or (adopted_workspace_id or project_id) in related_ids)
    }
    if other_project_ids:
        raise BaseExcept(
            status_code=status.HTTP_409_CONFLICT,
            code="PROJECT_DELETE_SHARED_WORKSPACE",
            message="The guarded project shares a workspace alias with another registered project.",
            retryable=False,
        )

    confirmed_ids = {expected_project.project_id, expected_project.workspace_id}
    if canonical_project_ids != {expected_project.project_id} or not related_ids.issubset(
        confirmed_ids
    ):
        raise BaseExcept(
            status_code=status.HTTP_409_CONFLICT,
            code="PROJECT_DELETE_TARGET_CHANGED",
            message=(
                "The guarded project is linked to historical workspace aliases outside "
                "the confirmed target."
            ),
            retryable=False,
        )


async def delete_console_project_locked(
    *,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    orchestration_calling: OrchestrationCalling,
    forge_calling: ForgeCalling,
    project_id: str,
) -> ConsoleProjectsResponse:
    """Under canonical locks, archive idle Organizations, remove orphan Forge Locations, and delete.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        lock_registry: Application-scoped canonical identity lock registry.
        orchestration_calling: Request-scoped Orchestration caller.
        forge_calling: Request-scoped Forge caller for orphaned Forge location cleanup.
        project_id: Target project or adopted workspace identifier.
    Return:
        Updated ConsoleProjectsResponse.
    """
    await database.ensure_schema()
    cleaned = project_id.strip()
    if not cleaned:
        session = database.create_session()
        try:
            projects = await load_console_projects(session=session)
        finally:
            await session.close()
        return ConsoleProjectsResponse(projects=projects)

    async def _resolve() -> tuple[str, ...]:
        keys = await resolve_project_lock_keys(database=database, target_ids=(cleaned,))
        return keys

    async with lock_registry.acquire_stable(resolve_keys=_resolve):
        await _archive_project_organizations(
            database=database,
            orchestration_calling=orchestration_calling,
            raw_ids=(cleaned,),
        )
        orphan_locations = await _collect_orphan_forge_location_ids(
            database=database,
            raw_ids=(cleaned,),
        )
        await _remove_orphan_forge_locations(
            forge_calling=forge_calling,
            orphan_location_ids=orphan_locations,
        )
        session = database.create_session()
        try:
            projects = await delete_console_project_db(session=session, project_id=cleaned)
        finally:
            await session.close()
    result = ConsoleProjectsResponse(projects=projects)
    return result


async def batch_delete_console_projects_locked(
    *,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    orchestration_calling: OrchestrationCalling,
    forge_calling: ForgeCalling,
    project_ids: list[str],
    expected_project: ExpectedConsoleProjectDeleteTarget | None = None,
) -> BatchDeleteConsoleProjectsResponse:
    """Under canonical locks, archive idle Organizations, remove orphan Forge Locations, and delete.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        lock_registry: Application-scoped canonical identity lock registry.
        orchestration_calling: Request-scoped Orchestration caller.
        forge_calling: Request-scoped Forge caller for orphaned Forge location cleanup.
        project_ids: Validated list of project or workspace IDs.
        expected_project: Optional exact project snapshot for guarded deletion.
    Return:
        BatchDeleteConsoleProjectsResponse containing remaining projects.
    """
    await database.ensure_schema()
    ordered_ids = sorted(set(project_ids))

    async def _resolve() -> tuple[str, ...]:
        keys = await resolve_project_lock_keys(database=database, target_ids=ordered_ids)
        return keys

    async with lock_registry.acquire_stable(resolve_keys=_resolve):
        if expected_project is not None:
            await _verify_guarded_project_delete_target(
                database=database,
                expected_project=expected_project,
            )
        await _archive_project_organizations(
            database=database,
            orchestration_calling=orchestration_calling,
            raw_ids=ordered_ids,
            expected_project=expected_project,
        )
        orphan_locations = await _collect_orphan_forge_location_ids(
            database=database,
            raw_ids=ordered_ids,
        )
        await _remove_orphan_forge_locations(
            forge_calling=forge_calling,
            orphan_location_ids=orphan_locations,
        )
        session = database.create_session()
        try:
            result = await batch_delete_console_projects_db(
                session=session,
                project_ids=ordered_ids,
            )
        finally:
            await session.close()
    return result


class ConsoleProjectApplication:
    """Coordinate CRUD persistence for user-registered local Console projects."""

    def __init__(self, *, session: AsyncSession) -> None:
        """Bind the request-scoped database session.

        Args:
            session: Open async console database session.
        Return:
            None.
        """
        self._session = session

    async def list_projects(self) -> ConsoleProjectsResponse:
        """Read all persisted local Console projects.

        Args:
            None.
        Return:
            ConsoleProjectsResponse containing persisted project entries.
        """
        projects = await load_console_projects(session=self._session)
        result = ConsoleProjectsResponse(projects=projects)
        return result
