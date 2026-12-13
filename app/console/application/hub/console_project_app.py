"""Console Hub persistence, canonical lock resolution, and atomic deletion for local projects."""

import asyncio
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import status
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_lock_registry import (
    KeyedProjectLockRegistry,
    canonical_id_lock_key,
    canonical_ordered_lock_keys,
    canonical_path_lock_keys,
)
from app.console.application.hub.schedule.console_schedule_intent_app import (
    is_canonical_non_nil_uuid,
)
from app.console.application.oauth_mcp.console_mcp_organization_tools_app import (
    raise_on_orchestration_rejection,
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
from app.console.schema.hub.console_project_scope_intent_schema import (
    ScopeProvisionIntentRecord,
)
from app.console.utils.time_utils import next_monotonic_epoch_ms, now_epoch_ms
from app.orchestration.application.inner_dto.types.organization.organization_native_types import (
    OrganizationActivityDict,
)
from app.orchestration.application.organization.organization_native_app import (
    OrganizationNativeApplication,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_hub_enums import ConsoleItemKindEnum
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.types.json_contract import decode_json

__all__ = [
    "ConsoleProjectApplication",
    "batch_delete_console_projects_db",
    "batch_delete_console_projects_locked",
    "clear_workspace_tombstones",
    "delete_console_project_db",
    "delete_console_project_locked",
    "find_console_project_host_path",
    "load_console_projects",
    "load_hidden_workspace_ids",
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


def _parse_intent_record_lenient(*, raw_value: str) -> ScopeProvisionIntentRecord | None:
    """Parse one ConsoleScopeIntentORM JSON payload, returning None on corruption.

    Args:
        raw_value: Raw UTF-8 JSON payload stored in ConsoleScopeIntentORM.
    Return:
        Validated ScopeProvisionIntentRecord or None when malformed.
    """
    try:
        decoded = decode_json(payload=raw_value.encode("utf-8"))
        parsed = ScopeProvisionIntentRecord.model_validate(decoded)
    except ValidationError, ValueError:
        return None
    return parsed


def _record_alias_edge(
    *,
    project_to_workspaces: dict[str, set[str]],
    workspace_to_projects: dict[str, set[str]],
    project_id: str,
    workspace_id: str,
) -> None:
    """Insert one bidirectional project_id <-> workspace_id edge when distinct.

    Args:
        project_to_workspaces: Forward map from project_id to adopted workspace_ids.
        workspace_to_projects: Reverse map from adopted workspace_id to project_ids.
        project_id: Canonical Console project identifier.
        workspace_id: Adopted Forge Workspace identifier.
    Return:
        None.
    """
    if not project_id or not workspace_id or project_id == workspace_id:
        return
    project_to_workspaces.setdefault(project_id, set()).add(workspace_id)
    workspace_to_projects.setdefault(workspace_id, set()).add(project_id)


async def load_workspace_alias_maps(
    *,
    session: AsyncSession,
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Load bidirectional project_id <-> adopted workspace_id maps from console_projects and intents.

    Args:
        session: Open async console database session.
    Return:
        Tuple of ``(project_to_workspaces, workspace_to_projects)``.
    """
    project_to_workspaces: dict[str, set[str]] = {}
    workspace_to_projects: dict[str, set[str]] = {}
    project_alias_rows = (
        await session.execute(
            select(ConsoleProjectORM.project_id, ConsoleProjectORM.adopted_workspace_id).where(
                ConsoleProjectORM.adopted_workspace_id.is_not(None)
            )
        )
    ).all()
    for project_id, adopted_workspace_id in project_alias_rows:
        if adopted_workspace_id is not None:
            _record_alias_edge(
                project_to_workspaces=project_to_workspaces,
                workspace_to_projects=workspace_to_projects,
                project_id=project_id,
                workspace_id=adopted_workspace_id,
            )
    intent_rows = (await session.execute(select(ConsoleScopeIntentORM.payload_json))).scalars()
    for raw_value in intent_rows:
        intent = _parse_intent_record_lenient(raw_value=raw_value)
        if intent is not None and intent.workspace_id is not None:
            _record_alias_edge(
                project_to_workspaces=project_to_workspaces,
                workspace_to_projects=workspace_to_projects,
                project_id=intent.project_id,
                workspace_id=intent.workspace_id,
            )
    return (project_to_workspaces, workspace_to_projects)


def _expand_alias_closure(
    *,
    seed_ids: set[str],
    project_to_workspaces: dict[str, set[str]],
    workspace_to_projects: dict[str, set[str]],
) -> tuple[set[str], set[str]]:
    """Expand seed IDs across project_id <-> adopted workspace_id edges.

    Args:
        seed_ids: Initial project or workspace IDs.
        project_to_workspaces: Map from canonical project_id to adopted workspace_ids.
        workspace_to_projects: Reverse map from adopted workspace_id to canonical project_ids.
    Return:
        Tuple of ``(canonical_project_ids, all_related_ids)``.
    """
    canonical_projects: set[str] = set(seed_ids)
    all_ids: set[str] = set(seed_ids)
    frontier: list[str] = list(seed_ids)
    while frontier:
        current = frontier.pop()
        for linked_project in workspace_to_projects.get(current, ()):
            canonical_projects.add(linked_project)
            if linked_project not in all_ids:
                all_ids.add(linked_project)
                frontier.append(linked_project)
        for linked_ws in project_to_workspaces.get(current, ()):
            if linked_ws not in all_ids:
                all_ids.add(linked_ws)
                frontier.append(linked_ws)
    return (canonical_projects, all_ids)


async def resolve_project_lock_keys(
    *,
    database: ConsoleDatabase,
    target_ids: Sequence[str],
    host_paths: Sequence[str] = (),
) -> tuple[str, ...]:
    """Resolve the complete canonical sorted lock key set for project/workspace IDs and paths.

    Opens a short independent DB session, performs column-projection lookups across
    ``console_projects`` and ``console_scope_intents``, and closes the session before returning.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        target_ids: Requested project or workspace identifiers.
        host_paths: Optional local filesystem paths participating in the operation.
    Return:
        Globally sorted deduplicated tuple of canonical ``id:`` and ``path:`` lock keys.
    """
    await database.ensure_schema()
    cleaned_ids = {item.strip() for item in target_ids if item.strip()}
    cleaned_paths = {item.strip() for item in host_paths if item.strip()}
    session = database.create_session()
    try:
        project_to_ws, ws_to_project = await load_workspace_alias_maps(session=session)
        matched_rows: list[tuple[str, str]] = []
        if cleaned_paths:
            by_path_rows = (
                await session.execute(
                    select(ConsoleProjectORM.project_id, ConsoleProjectORM.host_path).where(
                        ConsoleProjectORM.host_path.in_(sorted(cleaned_paths))
                    )
                )
            ).all()
            matched_rows.extend((pid, hpath) for pid, hpath in by_path_rows)
            for pid, _hpath in matched_rows:
                cleaned_ids.add(pid)
        canonical_projects, all_ids = _expand_alias_closure(
            seed_ids=cleaned_ids,
            project_to_workspaces=project_to_ws,
            workspace_to_projects=ws_to_project,
        )
        if canonical_projects:
            by_id_rows = (
                await session.execute(
                    select(ConsoleProjectORM.project_id, ConsoleProjectORM.host_path).where(
                        ConsoleProjectORM.project_id.in_(sorted(canonical_projects))
                    )
                )
            ).all()
            matched_rows.extend((pid, hpath) for pid, hpath in by_id_rows)
    finally:
        await session.close()

    keys: set[str] = set()
    for ident in all_ids:
        key = canonical_id_lock_key(identifier=ident)
        if key:
            keys.add(key)
    for pid, hpath in matched_rows:
        keys.add(canonical_id_lock_key(identifier=pid))
        keys.update(canonical_path_lock_keys(host_path=hpath))
    for hpath in cleaned_paths:
        keys.update(canonical_path_lock_keys(host_path=hpath))
    result = canonical_ordered_lock_keys(keys=list(keys))
    return result


async def resolve_upsert_lock_keys(
    *,
    database: ConsoleDatabase,
    payload: UpsertConsoleProjectRequest,
    provisional_project_id: str,
) -> tuple[str, ...]:
    """Resolve canonical lock keys for a project upsert including new-path reservations.

    When neither ``payload.host_path`` nor ``payload.project_id`` matches an existing row,
    the lock set includes both the normalized path reservation key(s) and the provisional
    project_id key so concurrent upserts for the same new path and follow-up operations
    serialize on the exact same boundary.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        payload: Validated project upsert request.
        provisional_project_id: Pre-allocated UUID used if a new row is created.
    Return:
        Globally sorted tuple of canonical lock keys.
    """
    await database.ensure_schema()
    seed_ids: list[str] = []
    if payload.project_id is not None:
        seed_ids.append(payload.project_id)
    session = database.create_session()
    try:
        existing_by_path = await session.scalar(
            select(ConsoleProjectORM.project_id).where(
                ConsoleProjectORM.host_path == payload.host_path
            )
        )
        existing_by_id = (
            await session.scalar(
                select(ConsoleProjectORM.project_id).where(
                    ConsoleProjectORM.project_id == payload.project_id
                )
            )
            if payload.project_id is not None
            else None
        )
    finally:
        await session.close()

    if existing_by_path is not None:
        seed_ids.append(existing_by_path)
    if existing_by_id is not None:
        seed_ids.append(existing_by_id)
    if existing_by_path is None and existing_by_id is None:
        seed_ids.append(provisional_project_id)

    result = await resolve_project_lock_keys(
        database=database,
        target_ids=seed_ids,
        host_paths=(payload.host_path,),
    )
    return result


async def clear_workspace_tombstones(
    *,
    session: AsyncSession,
    workspace_ids: Sequence[str],
) -> None:
    """Clear deleted flags when a user explicitly re-registers a local project.

    Args:
        session: Open async console database session.
        workspace_ids: Project and adopted workspace identifiers to unhide.
    Return:
        None.
    """
    cleaned_ids = sorted({item.strip() for item in workspace_ids if item.strip()})
    if not cleaned_ids:
        return
    stmt = select(ConsoleItemMetaORM).where(
        ConsoleItemMetaORM.item_kind == ConsoleItemKindEnum.WORKSPACE.value,
        ConsoleItemMetaORM.item_id.in_(cleaned_ids),
    )
    rows = await session.scalars(stmt)
    now_ms = now_epoch_ms()
    for existing in rows:
        if existing.is_deleted:
            existing.is_deleted = False
            existing.updated_at_ms = now_ms


async def _tombstone_workspace_ids(
    *,
    session: AsyncSession,
    workspace_ids: list[str],
    now_ms: int,
) -> None:
    """Mark a batch of workspace identifiers as deleted in console item metadata.

    Args:
        session: Open async console database session.
        workspace_ids: Validated list of workspace or project identifiers.
        now_ms: Current monotonic epoch timestamp in milliseconds.
    Return:
        None.
    """
    existing_stmt = select(ConsoleItemMetaORM).where(
        ConsoleItemMetaORM.item_kind == ConsoleItemKindEnum.WORKSPACE.value,
        ConsoleItemMetaORM.item_id.in_(workspace_ids),
    )
    existing_rows = await session.scalars(existing_stmt)
    existing_by_id = {row.item_id: row for row in existing_rows}
    for ws_id in workspace_ids:
        existing = existing_by_id.get(ws_id)
        if existing is None:
            session.add(
                ConsoleItemMetaORM(
                    item_kind=ConsoleItemKindEnum.WORKSPACE.value,
                    item_id=ws_id,
                    workspace_id=ws_id,
                    custom_title=None,
                    is_favorite=False,
                    is_deleted=True,
                    parent_item_id=None,
                    execution_mode=None,
                    updated_at_ms=now_ms,
                )
            )
        else:
            existing.workspace_id = ws_id
            existing.is_deleted = True
            existing.updated_at_ms = now_ms


async def _mark_intents_delete_requested(
    *,
    session: AsyncSession,
    canonical_project_ids: set[str],
    tombstone_ids: set[str],
    now_ms: int,
) -> None:
    """Mark valid durable console_scope_intents rows matching deleted projects as delete_requested.

    Args:
        session: Open async console database session.
        canonical_project_ids: Canonical Console project IDs resolved through alias closure.
        tombstone_ids: Complete set of project and adopted workspace IDs being tombstoned.
        now_ms: Current monotonic epoch timestamp in milliseconds.
    Return:
        None.
    """
    if not canonical_project_ids:
        return
    rows = await session.scalars(
        select(ConsoleScopeIntentORM).where(
            ConsoleScopeIntentORM.project_id.in_(sorted(canonical_project_ids))
        )
    )
    for row in rows:
        parsed = _parse_intent_record_lenient(raw_value=row.payload_json)
        if parsed is None:
            continue
        matches_project = parsed.project_id in canonical_project_ids
        matches_workspace = parsed.workspace_id is not None and parsed.workspace_id in tombstone_ids
        if not matches_project and not matches_workspace:
            continue
        if parsed.delete_requested:
            continue
        next_updated_ms = max(now_ms, parsed.updated_at_ms)
        updated = ScopeProvisionIntentRecord(
            schema_version=parsed.schema_version,
            project_id=parsed.project_id,
            attempt_id=parsed.attempt_id,
            status=parsed.status,
            stage=parsed.stage,
            host_path=parsed.host_path,
            input_digest=parsed.input_digest,
            location_id=parsed.location_id,
            location_revision=parsed.location_revision,
            workspace_id=parsed.workspace_id,
            workspace_revision=parsed.workspace_revision,
            locator=parsed.locator,
            orchestration_request_id=parsed.orchestration_request_id,
            expected_scope_revision=parsed.expected_scope_revision,
            scope_revision=parsed.scope_revision,
            generation=parsed.generation,
            delete_requested=True,
            uncertain_reason=parsed.uncertain_reason,
            created_at_ms=parsed.created_at_ms,
            updated_at_ms=next_updated_ms,
        )
        row.payload_json = updated.model_dump_json()
        row.updated_at_ms = next_updated_ms


async def load_hidden_workspace_ids(*, session: AsyncSession) -> list[str]:
    """Load all workspace identifiers marked deleted in Console metadata.

    Args:
        session: Open async console database session.
    Return:
        Sorted list of hidden workspace identifiers.
    """
    stmt = (
        select(ConsoleItemMetaORM.item_id)
        .where(
            ConsoleItemMetaORM.item_kind == ConsoleItemKindEnum.WORKSPACE.value,
            ConsoleItemMetaORM.is_deleted.is_(True),
        )
        .order_by(ConsoleItemMetaORM.item_id.asc())
    )
    rows = await session.scalars(stmt)
    result = list(rows)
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

    project_to_ws, _ws_to_project = await load_workspace_alias_maps(session=session)
    clear_ids = [resolved_id, *sorted(project_to_ws.get(resolved_id, ()))]
    await clear_workspace_tombstones(session=session, workspace_ids=clear_ids)
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise console_conflict_error(
            message="Console project registration conflicted with an existing project row"
        ) from error
    projects = await load_console_projects(session=session)
    return (projects, resolved_id)


async def _atomic_delete_and_tombstone(
    *,
    session: AsyncSession,
    raw_ids: Sequence[str],
) -> None:
    """Atomically delete local projects, tombstone all aliased workspace IDs, and mark intents.

    Args:
        session: Open async console database session.
        raw_ids: Requested project or workspace identifiers to delete and tombstone.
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
    now_ms = now_epoch_ms()
    await session.execute(
        delete(ConsoleProjectORM).where(
            ConsoleProjectORM.project_id.in_(sorted(canonical_project_ids))
        )
    )
    await _tombstone_workspace_ids(
        session=session,
        workspace_ids=sorted(all_related_ids),
        now_ms=now_ms,
    )
    await _mark_intents_delete_requested(
        session=session,
        canonical_project_ids=canonical_project_ids,
        tombstone_ids=all_related_ids,
        now_ms=now_ms,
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
        outcome = await organizations.fetch_workspace_organization(workspace_id=UUID(workspace_id))
        raise_on_orchestration_rejection(outcome=outcome)
        read = outcome.response
        if "workspaceId" not in read:
            continue
        organization, activity = read["organization"], read["activity"]
        if organization is None:
            continue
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
        if activity is not None:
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
    """Delete a Console project, tombstone all aliased IDs, and flag intents in one transaction.

    Args:
        session: Open async console database session.
        project_id: Target project or adopted workspace identifier string.
    Return:
        Remaining list of persisted ConsoleProjectItem objects.
    """
    cleaned = project_id.strip()
    if cleaned:
        await _atomic_delete_and_tombstone(session=session, raw_ids=(cleaned,))
    result = await load_console_projects(session=session)
    return result


async def batch_delete_console_projects_db(
    *,
    session: AsyncSession,
    project_ids: list[str],
) -> BatchDeleteConsoleProjectsResponse:
    """Atomically remove matching local projects, tombstone aliased IDs, and flag intents.

    Args:
        session: Open async console database session.
        project_ids: Validated list of project or workspace IDs to remove or hide.
    Return:
        BatchDeleteConsoleProjectsResponse containing remaining projects and hidden IDs.
    """
    await _atomic_delete_and_tombstone(session=session, raw_ids=sorted(set(project_ids)))
    projects = await load_console_projects(session=session)
    hidden_workspace_ids = await load_hidden_workspace_ids(session=session)
    result = BatchDeleteConsoleProjectsResponse(
        projects=projects,
        hidden_workspace_ids=hidden_workspace_ids,
    )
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
    project_id: str,
) -> ConsoleProjectsResponse:
    """Under the canonical identity locks, archive the project's Organization, then delete it.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        lock_registry: Application-scoped canonical identity lock registry.
        orchestration_calling: Request-scoped Orchestration caller.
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
    project_ids: list[str],
    expected_project: ExpectedConsoleProjectDeleteTarget | None = None,
) -> BatchDeleteConsoleProjectsResponse:
    """Under canonical locks, archive every project's Organization, then batch-delete projects.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        lock_registry: Application-scoped canonical identity lock registry.
        orchestration_calling: Request-scoped Orchestration caller.
        project_ids: Validated list of project or workspace IDs.
        expected_project: Optional exact project snapshot for guarded deletion.
    Return:
        BatchDeleteConsoleProjectsResponse containing remaining projects and hidden IDs.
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
