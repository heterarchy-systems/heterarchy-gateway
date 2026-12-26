"""User-defined folders and drag-and-drop filing for DAG run and Discussion records."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.folders.console_record_cleanup_app import (
    ConsoleRecordCleanupApplication,
)
from app.console.database.console_hub_orm import ConsoleItemFolderORM, ConsoleItemMetaORM
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
    console_invalid_error,
    console_not_found_error,
)
from app.console.schema.hub.console_item_folder_schema import (
    ConsoleItemFolder,
    ConsoleItemFolderAssignment,
    ConsoleItemFoldersResponse,
    CreateConsoleItemFolderRequest,
    DeleteConsoleItemFolderResponse,
    DeleteDagRunRecordsRequest,
    DeleteDiscussionRecordsRequest,
    DeleteOrganizationRecordsRequest,
    MoveConsoleItemsToFolderRequest,
    RenameConsoleItemFolderRequest,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_hub_enums import ConsoleFolderItemKindEnum

_DAG_ID_PREFIX = "dag-run-"


def normalize_record_id(*, item_kind: ConsoleFolderItemKindEnum, item_id: str) -> str:
    """Strip the legacy ``dag-run-`` prefix so one DAG run has one record identity.

    Args:
        item_kind: Record kind.
        item_id: Raw record identifier.
    Return:
        Canonical record identifier.
    """
    cleaned = item_id.strip()
    if str(item_kind) == ConsoleFolderItemKindEnum.DAG.value and cleaned.startswith(_DAG_ID_PREFIX):
        cleaned = cleaned[len(_DAG_ID_PREFIX) :]
    return cleaned


class ConsoleItemFolderApplication:
    """Create, rename, delete, and file records into user-defined record folders."""

    def __init__(self, *, session: AsyncSession) -> None:
        """Bind the request-scoped database session.

        Args:
            session: Open async console database session.
        Return:
            None.
        """
        self._session = session

    async def list_folders(
        self, *, item_kind: ConsoleFolderItemKindEnum, workspace_id: str | None
    ) -> ConsoleItemFoldersResponse:
        """List folders, assignments, and deleted record IDs of one record kind.

        Args:
            item_kind: Record kind to list.
            workspace_id: Optional workspace scope for folders.
        Return:
            ConsoleItemFoldersResponse snapshot.
        """
        folder_stmt = select(ConsoleItemFolderORM).where(
            ConsoleItemFolderORM.item_kind == str(item_kind)
        )
        if workspace_id is not None:
            folder_stmt = folder_stmt.where(ConsoleItemFolderORM.workspace_id == workspace_id)
        folders = list(await self._session.scalars(folder_stmt.order_by(ConsoleItemFolderORM.name)))
        folder_ids = {row.folder_id for row in folders}
        meta_rows = list(
            await self._session.scalars(
                select(ConsoleItemMetaORM).where(ConsoleItemMetaORM.item_kind == str(item_kind))
            )
        )
        assignments = [
            ConsoleItemFolderAssignment(item_id=row.item_id, folder_id=row.folder_id)
            for row in meta_rows
            if row.folder_id is not None and row.folder_id in folder_ids
        ]
        counts: dict[str, int] = {}
        for assignment in assignments:
            counts[assignment.folder_id] = counts.get(assignment.folder_id, 0) + 1
        result = ConsoleItemFoldersResponse(
            item_kind=ConsoleFolderItemKindEnum(str(item_kind)),
            folders=[
                _folder_item(row=row, item_count=counts.get(row.folder_id, 0)) for row in folders
            ],
            assignments=assignments,
        )
        return result

    async def create_folder(self, *, payload: CreateConsoleItemFolderRequest) -> ConsoleItemFolder:
        """Create one empty record folder.

        Args:
            payload: Folder kind, name, and optional workspace.
        Return:
            Created ConsoleItemFolder.
        """
        now_ms = now_epoch_ms()
        workspace_id = payload.workspace_id.strip() if payload.workspace_id else None
        row = ConsoleItemFolderORM(
            folder_id=f"fld-{uuid4().hex[:16]}",
            item_kind=str(payload.item_kind),
            workspace_id=workspace_id or None,
            name=payload.name,
            created_at_ms=now_ms,
            updated_at_ms=now_ms,
        )
        self._session.add(row)
        await self._session.commit()
        result = _folder_item(row=row, item_count=0)
        return result

    async def rename_folder(
        self, *, folder_id: str, payload: RenameConsoleItemFolderRequest
    ) -> ConsoleItemFolder:
        """Rename one record folder.

        Args:
            folder_id: Target folder.
            payload: New folder name.
        Return:
            Renamed ConsoleItemFolder.
        """
        row = await self._require_folder(folder_id=folder_id)
        row.name = payload.name
        row.updated_at_ms = now_epoch_ms()
        await self._session.commit()
        count = await self._count_items(folder_id=folder_id)
        result = _folder_item(row=row, item_count=count)
        return result

    async def release_folder(self, *, folder_id: str) -> tuple[ConsoleItemFolderORM, list[str]]:
        """Delete a folder row and move its records back to their default grouping.

        Args:
            folder_id: Target folder.
        Return:
            Tuple of the deleted folder row and the released record IDs.
        """
        row = await self._require_folder(folder_id=folder_id)
        released = list(
            await self._session.scalars(
                select(ConsoleItemMetaORM.item_id).where(
                    ConsoleItemMetaORM.folder_id == folder_id,
                )
            )
        )
        await self._session.execute(
            update(ConsoleItemMetaORM)
            .where(ConsoleItemMetaORM.folder_id == folder_id)
            .values(folder_id=None, updated_at_ms=now_epoch_ms())
            .execution_options(synchronize_session=False)
        )
        await self._session.delete(row)
        await self._session.commit()
        result = (row, released)
        return result

    async def _resolve_move_target(
        self, *, payload: MoveConsoleItemsToFolderRequest
    ) -> tuple[str | None, str | None]:
        """Validate the move target folder and derive the records' workspace.

        Args:
            payload: Move request.
        Return:
            Tuple of (target folder ID or None, workspace ID or None).
        """
        target = payload.folder_id.strip() if payload.folder_id else None
        workspace_id = payload.workspace_id.strip() if payload.workspace_id else None
        if not target:
            result: tuple[str | None, str | None] = (None, workspace_id)
            return result
        folder = await self._require_folder(folder_id=target)
        if folder.item_kind != str(payload.item_kind):
            raise console_conflict_error(
                message=f"Folder '{target}' holds {folder.item_kind} records, not {payload.item_kind!s}"
            )
        result = (target, workspace_id or folder.workspace_id)
        return result

    async def move_items(
        self, *, payload: MoveConsoleItemsToFolderRequest
    ) -> ConsoleItemFoldersResponse:
        """File records into a folder (or out of all folders when folder_id is null).

        Args:
            payload: Record kind, record IDs, target folder, and optional workspace.
        Return:
            Refreshed ConsoleItemFoldersResponse for the record kind.
        """
        target, workspace_id = await self._resolve_move_target(payload=payload)
        now_ms = now_epoch_ms()
        item_ids = [
            normalize_record_id(item_kind=payload.item_kind, item_id=raw_id)
            for raw_id in dict.fromkeys(payload.item_ids)
        ]
        if any(not item_id for item_id in item_ids):
            raise console_invalid_error(message="item_ids must not contain blank identifiers")
        for item_id in item_ids:
            await self._assign(
                item_kind=str(payload.item_kind),
                item_id=item_id,
                folder_id=target,
                workspace_id=workspace_id,
                now_ms=now_ms,
            )
        await self._session.commit()
        result = await self.list_folders(item_kind=payload.item_kind, workspace_id=workspace_id)
        return result

    async def _assign(
        self,
        *,
        item_kind: str,
        item_id: str,
        folder_id: str | None,
        workspace_id: str | None,
        now_ms: int,
    ) -> None:
        """Upsert one record's folder assignment.

        Args:
            item_kind: Record kind value.
            item_id: Canonical record identifier.
            folder_id: Target folder, or None to unfile.
            workspace_id: Optional workspace of the record.
            now_ms: Current Unix epoch milliseconds.
        Return:
            None.
        """
        existing = await self._session.get(ConsoleItemMetaORM, (item_kind, item_id))
        if existing is None:
            self._session.add(
                ConsoleItemMetaORM(
                    item_kind=item_kind,
                    item_id=item_id,
                    workspace_id=workspace_id,
                    custom_title=None,
                    is_favorite=False,
                    parent_item_id=None,
                    execution_mode=None,
                    folder_id=folder_id,
                    updated_at_ms=now_ms,
                )
            )
            return
        existing.folder_id = folder_id
        existing.workspace_id = existing.workspace_id or workspace_id
        existing.updated_at_ms = now_ms

    async def _require_folder(self, *, folder_id: str) -> ConsoleItemFolderORM:
        """Load one folder or raise 404.

        Args:
            folder_id: Target folder.
        Return:
            Persisted ConsoleItemFolderORM.
        """
        row = await self._session.get(ConsoleItemFolderORM, folder_id)
        if row is None:
            raise console_not_found_error(message=f"Folder '{folder_id}' was not found")
        result = row
        return result

    async def _count_items(self, *, folder_id: str) -> int:
        """Count visible records filed in one folder.

        Args:
            folder_id: Target folder.
        Return:
            Number of non-deleted records in the folder.
        """
        rows = await self._session.scalars(
            select(ConsoleItemMetaORM.item_id).where(
                ConsoleItemMetaORM.folder_id == folder_id,
            )
        )
        result = len(list(rows))
        return result


def _folder_item(*, row: ConsoleItemFolderORM, item_count: int) -> ConsoleItemFolder:
    """Project one folder row into its public schema.

    Args:
        row: Persisted folder row.
        item_count: Visible records filed in the folder.
    Return:
        ConsoleItemFolder projection.
    """
    result = ConsoleItemFolder(
        folder_id=row.folder_id,
        item_kind=ConsoleFolderItemKindEnum(row.item_kind),
        workspace_id=row.workspace_id,
        name=row.name,
        item_count=item_count,
        created_at_ms=row.created_at_ms,
        updated_at_ms=row.updated_at_ms,
    )
    return result


async def delete_record_folder(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    folder_id: str,
    delete_items: bool,
) -> DeleteConsoleItemFolderResponse:
    """Delete a folder; optionally stop and delete every record that was filed in it.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
        folder_id: Target folder.
        delete_items: Whether to delete the folder's records too.
    Return:
        DeleteConsoleItemFolderResponse.
    """
    folder_app = ConsoleItemFolderApplication(session=session)
    folder, released = await folder_app.release_folder(folder_id=folder_id)
    if not delete_items or not released:
        kept = DeleteConsoleItemFolderResponse(
            folder_id=folder_id, released_item_ids=released, deleted_item_ids=[]
        )
        return kept
    cleanup = ConsoleRecordCleanupApplication(
        session=session, orchestration_calling=orchestration_calling
    )
    if folder.item_kind == ConsoleFolderItemKindEnum.DISCUSSION.value:
        outcome = await cleanup.delete_discussions(
            payload=DeleteDiscussionRecordsRequest(
                session_ids=released, workspace_id=folder.workspace_id
            )
        )
        deleted = outcome.deleted_session_ids
    elif folder.item_kind == ConsoleFolderItemKindEnum.ORGANIZATION.value:
        org_ids = [uuid for raw in released if (uuid := _canonical_uuid_or_none(value=raw))]
        workspace_uuid = _canonical_uuid_or_none(value=folder.workspace_id)
        if org_ids:
            org_outcome = await cleanup.delete_organizations(
                payload=DeleteOrganizationRecordsRequest(
                    workspace_id=workspace_uuid,
                    organization_ids=org_ids,
                )
            )
            deleted: list[str] = org_outcome.deleted_organization_ids
        else:
            deleted = []
    else:
        workspace_uuid = _canonical_uuid_or_none(value=folder.workspace_id)
        run_ids = [uuid for raw in released if (uuid := _canonical_uuid_or_none(value=raw))]
        if workspace_uuid is None:
            raise console_conflict_error(
                message="DAG folder has no workspace; its records cannot be deleted with it"
            )
        dag_outcome = await cleanup.delete_dag_runs(
            payload=DeleteDagRunRecordsRequest(workspace_id=workspace_uuid, dag_run_ids=run_ids)
        )
        deleted = dag_outcome.deleted_dag_run_ids
    result = DeleteConsoleItemFolderResponse(
        folder_id=folder_id,
        released_item_ids=[item for item in released if item not in deleted],
        deleted_item_ids=deleted,
    )
    return result


def _canonical_uuid_or_none(*, value: str | None) -> UUID | None:
    """Parse a canonical non-nil UUID string.

    Args:
        value: Candidate UUID string.
    Return:
        Parsed UUID, or None when absent or not canonical.
    """
    if value is None:
        return None
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    result = parsed if parsed.int != 0 and str(parsed) == value else None
    return result
