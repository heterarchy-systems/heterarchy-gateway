"""Workspace alias graph resolution and lock-key closure helpers."""

from collections.abc import Sequence

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_lock_registry import (
    canonical_id_lock_key,
    canonical_ordered_lock_keys,
    canonical_path_lock_keys,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import (
    ConsoleProjectORM,
    ConsoleScopeIntentORM,
)
from app.console.schema.hub.console_hub_schema import (
    UpsertConsoleProjectRequest,
)
from app.console.schema.hub.console_project_scope_intent_schema import (
    ScopeProvisionIntentRecord,
)
from app.shared.types.json_contract import decode_json

__all__ = [
    "load_workspace_alias_maps",
    "resolve_project_lock_keys",
    "resolve_upsert_lock_keys",
]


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
