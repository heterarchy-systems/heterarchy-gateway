"""HTTP routes for record folders, drag-and-drop filing, and DAG/Discussion record cleanup."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.folders.console_item_folder_app import (
    ConsoleItemFolderApplication,
    delete_record_folder,
)
from app.console.application.hub.folders.console_record_cleanup_app import (
    ConsoleRecordCleanupApplication,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.hub.console_item_folder_schema import (
    ConsoleItemFolder,
    ConsoleItemFoldersFilter,
    ConsoleItemFoldersResponse,
    CreateConsoleItemFolderRequest,
    DeleteConsoleItemFolderRequest,
    DeleteConsoleItemFolderResponse,
    DeleteDagRunRecordsRequest,
    DeleteDagRunRecordsResponse,
    DeleteDiscussionRecordsRequest,
    DeleteDiscussionRecordsResponse,
    DeleteOrganizationRecordsRequest,
    DeleteOrganizationRecordsResponse,
    MoveConsoleItemsToFolderRequest,
    RenameConsoleItemFolderRequest,
    StopDagRunRecordRequest,
    StopRecordResponse,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.utils.query_validation import checked_query_filter

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-hub"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.get(
    "/item-folders",
    response_model=ConsoleItemFoldersResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_item_folders_route(
    request: Request,
    filters: Annotated[ConsoleItemFoldersFilter, Query()],
    session: FromDishka[AsyncSession],
) -> ConsoleItemFoldersResponse:
    """List record folders, record assignments, and deleted record IDs of one record kind."""
    checked = checked_query_filter(request=request, filters=filters)
    return await ConsoleItemFolderApplication(session=session).list_folders(
        item_kind=checked.item_kind, workspace_id=checked.workspace_id
    )


@router.post(
    "/item-folders",
    response_model=ConsoleItemFolder,
    status_code=status.HTTP_201_CREATED,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def create_item_folder_route(
    payload: CreateConsoleItemFolderRequest,
    session: FromDishka[AsyncSession],
) -> ConsoleItemFolder:
    """Create one record folder."""
    return await ConsoleItemFolderApplication(session=session).create_folder(payload=payload)


@router.patch(
    "/item-folders/{folder_id}",
    response_model=ConsoleItemFolder,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def rename_item_folder_route(
    folder_id: str,
    payload: RenameConsoleItemFolderRequest,
    session: FromDishka[AsyncSession],
) -> ConsoleItemFolder:
    """Rename one record folder."""
    return await ConsoleItemFolderApplication(session=session).rename_folder(
        folder_id=folder_id, payload=payload
    )


@router.post(
    "/item-folders/{folder_id}/delete",
    response_model=DeleteConsoleItemFolderResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_item_folder_route(
    folder_id: str,
    payload: DeleteConsoleItemFolderRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DeleteConsoleItemFolderResponse:
    """Delete one record folder, optionally deleting the records filed in it."""
    return await delete_record_folder(
        session=session,
        orchestration_calling=orchestration_calling,
        folder_id=folder_id,
        delete_items=payload.delete_items,
    )


@router.post(
    "/item-folders/move",
    response_model=ConsoleItemFoldersResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def move_items_to_folder_route(
    payload: MoveConsoleItemsToFolderRequest,
    session: FromDishka[AsyncSession],
) -> ConsoleItemFoldersResponse:
    """File records into a folder, or out of all folders when folder_id is null."""
    return await ConsoleItemFolderApplication(session=session).move_items(payload=payload)


@router.post(
    "/dag-run-records/stop",
    response_model=StopRecordResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def stop_dag_run_record_route(
    payload: StopDagRunRecordRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> StopRecordResponse:
    """Stop (abort) one open DAG run; terminal runs report not_open."""
    aborted = await ConsoleRecordCleanupApplication(
        session=session, orchestration_calling=orchestration_calling
    ).stop_dag_run(workspace_id=payload.workspace_id, dag_run_id=payload.dag_run_id)
    result = StopRecordResponse(
        record_id=str(payload.dag_run_id), result="aborted" if aborted else "not_open"
    )
    return result


@router.post(
    "/dag-run-records/delete",
    response_model=DeleteDagRunRecordsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_dag_run_records_route(
    payload: DeleteDagRunRecordsRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DeleteDagRunRecordsResponse:
    """Stop open DAG runs and delete their records."""
    return await ConsoleRecordCleanupApplication(
        session=session, orchestration_calling=orchestration_calling
    ).delete_dag_runs(payload=payload)


@router.post(
    "/discussion-records/delete",
    response_model=DeleteDiscussionRecordsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_discussion_records_route(
    payload: DeleteDiscussionRecordsRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DeleteDiscussionRecordsResponse:
    """Stop running Discussions and delete their records."""
    return await ConsoleRecordCleanupApplication(
        session=session, orchestration_calling=orchestration_calling
    ).delete_discussions(payload=payload)


@router.post(
    "/organization-records/delete",
    response_model=DeleteOrganizationRecordsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_organization_records_route(
    payload: DeleteOrganizationRecordsRequest,
    session: FromDishka[AsyncSession],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DeleteOrganizationRecordsResponse:
    """Authoritatively hard-delete Native Organizations (preserving Agent Profiles & Presets)."""
    result = await ConsoleRecordCleanupApplication(
        session=session, orchestration_calling=orchestration_calling
    ).delete_organizations(payload=payload)
    return result
