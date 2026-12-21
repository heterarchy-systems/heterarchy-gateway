"""MCP tools letting agents stop, delete, and file DAG run and Discussion records into folders."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_discussion_app import ConsoleDiscussionApplication
from app.console.application.hub.folders.console_item_folder_app import (
    ConsoleItemFolderApplication,
    delete_record_folder,
)
from app.console.application.hub.folders.console_record_cleanup_app import (
    ConsoleRecordCleanupApplication,
)
from app.console.application.oauth_mcp.console_mcp_organization_tools_app import (
    canonical_uuid_argument,
    render_mcp_json,
)
from app.console.application.oauth_mcp.console_mcp_schedule_helpers_app import optional_mcp_bool
from app.console.exceptions.console_exceptions import console_invalid_error
from app.console.schema.hub.console_item_folder_schema import (
    CreateConsoleItemFolderRequest,
    DagRunRecordItem,
    DagRunRecordsResponse,
    DeleteDagRunRecordsRequest,
    DeleteDiscussionRecordsRequest,
    DiscussionRecordItem,
    DiscussionRecordsResponse,
    MoveConsoleItemsToFolderRequest,
    RenameConsoleItemFolderRequest,
    StopRecordResponse,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.console.utils.json_field_utils import optional_non_empty_str
from app.orchestration.application.dag_run.dag_run_run_app import DagRunApplication
from app.orchestration.schema.dag_run.orchestration_dag_run_run_schema import DagRunListResponse
from app.orchestration.schema.dag_run.orchestration_dag_run_state_schema import DagRunSchema
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.orchestration_filter import MAX_DAG_RUN_LIST_SIZE, DagRunListFilter
from app.shared.ingredient_element.gateway.console_hub_enums import ConsoleFolderItemKindEnum
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind


def _required_str(*, arguments: ToolArguments, name: str) -> str:
    """Read one required nonblank string argument.

    Args:
        arguments: MCP tool arguments.
        name: Argument name.
    Return:
        Trimmed argument value.
    """
    value = optional_non_empty_str(value=arguments.get(name))
    if value is None:
        raise console_invalid_error(message=f"{name} is required")
    return value


def string_list_argument(*, arguments: ToolArguments, name: str) -> list[str]:
    """Read one required nonempty array-of-strings argument.

    Args:
        arguments: MCP tool arguments.
        name: Argument name.
    Return:
        Trimmed nonblank strings in order.
    """
    raw = arguments.get(name)
    if not isinstance(raw, list):
        raise console_invalid_error(message=f"{name} must be an array of strings")
    values = [item.strip() for item in raw if isinstance(item, str) and item.strip()]
    if not values or len(values) != len(raw):
        raise console_invalid_error(message=f"{name} must contain only nonblank strings")
    return values


def _item_kind_argument(*, arguments: ToolArguments) -> ConsoleFolderItemKindEnum:
    """Read the required record kind argument.

    Args:
        arguments: MCP tool arguments.
    Return:
        Parsed record kind.
    """
    raw = _required_str(arguments=arguments, name="item_kind").lower()
    try:
        return ConsoleFolderItemKindEnum(raw)
    except ValueError as error:
        raise console_invalid_error(message="item_kind must be 'dag' or 'discussion'") from error


async def list_dag_run_records_mcp_tool(
    arguments: ToolArguments, session: AsyncSession, orchestration_calling: OrchestrationCalling
) -> str:
    """List visible DAG run records of a workspace with their folders.

    Args:
        arguments: Tool arguments carrying workspace_id.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of DagRunRecordsResponse.
    """
    workspace_id = canonical_uuid_argument(arguments=arguments, name="workspace_id")
    folders = await ConsoleItemFolderApplication(session=session).list_folders(
        item_kind=ConsoleFolderItemKindEnum.DAG, workspace_id=str(workspace_id)
    )
    outcome = await DagRunApplication(calling=orchestration_calling).fetch_dag_runs(
        workspace_id=workspace_id, filters=DagRunListFilter(limit=MAX_DAG_RUN_LIST_SIZE)
    )
    runs: list[DagRunSchema] = (
        list(DagRunListResponse.model_validate(outcome.response).runs)
        if outcome.body_kind is UpstreamReplyKind.RESULT
        else []
    )
    deleted = set(folders.deleted_item_ids)
    folder_by_item = {item.item_id: item.folder_id for item in folders.assignments}
    items = [
        DagRunRecordItem(
            dag_run_id=str(run.dag_run_id),
            title=run.title,
            state=str(run.state),
            team_id=str(run.team_id) if run.team_id is not None else None,
            organization_id=str(run.organization_id) if run.organization_id is not None else None,
            folder_id=folder_by_item.get(str(run.dag_run_id)),
            updated_at_ms=run.updated_at_ms,
        )
        for run in sorted(runs, key=lambda item: item.updated_at_ms, reverse=True)
        if str(run.dag_run_id) not in deleted
    ]
    return render_mcp_json(
        model=DagRunRecordsResponse(
            workspace_id=str(workspace_id), runs=items, folders=folders.folders
        )
    )


async def stop_dag_run_mcp_tool(
    arguments: ToolArguments, session: AsyncSession, orchestration_calling: OrchestrationCalling
) -> str:
    """Abort one open DAG run.

    Args:
        arguments: Tool arguments carrying workspace_id and dag_run_id.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of DeleteDagRunRecordsResponse-like stop receipt.
    """
    workspace_id = canonical_uuid_argument(arguments=arguments, name="workspace_id")
    dag_run_id = canonical_uuid_argument(arguments=arguments, name="dag_run_id")
    aborted = await ConsoleRecordCleanupApplication(
        session=session, orchestration_calling=orchestration_calling
    ).stop_dag_run(workspace_id=workspace_id, dag_run_id=dag_run_id)
    state = "aborted" if aborted else "not_open"
    return render_mcp_json(model=StopRecordResponse(record_id=str(dag_run_id), result=state))


async def delete_dag_run_records_mcp_tool(
    arguments: ToolArguments, session: AsyncSession, orchestration_calling: OrchestrationCalling
) -> str:
    """Stop open DAG runs and delete their records.

    Args:
        arguments: Tool arguments carrying workspace_id and dag_run_ids.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of DeleteDagRunRecordsResponse.
    """
    payload = DeleteDagRunRecordsRequest.model_validate(
        {
            "workspace_id": str(canonical_uuid_argument(arguments=arguments, name="workspace_id")),
            "dag_run_ids": string_list_argument(arguments=arguments, name="dag_run_ids"),
        }
    )
    response = await ConsoleRecordCleanupApplication(
        session=session, orchestration_calling=orchestration_calling
    ).delete_dag_runs(payload=payload)
    return render_mcp_json(model=response)


async def list_discussion_records_mcp_tool(
    arguments: ToolArguments, session: AsyncSession, orchestration_calling: OrchestrationCalling
) -> str:
    """List visible Discussion records with their folders.

    Args:
        arguments: Tool arguments carrying optional workspace_id.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of DiscussionRecordsResponse.
    """
    workspace_id = optional_non_empty_str(value=arguments.get("workspace_id"))
    folders = await ConsoleItemFolderApplication(session=session).list_folders(
        item_kind=ConsoleFolderItemKindEnum.DISCUSSION, workspace_id=workspace_id
    )
    listed = await ConsoleDiscussionApplication(
        orchestration_calling=orchestration_calling
    ).list_sessions(workspace_id=workspace_id)
    deleted = set(folders.deleted_item_ids)
    folder_by_item = {item.item_id: item.folder_id for item in folders.assignments}
    items = [
        DiscussionRecordItem(
            session_id=entry.session_id,
            title=entry.title,
            status=str(entry.status),
            folder_id=folder_by_item.get(entry.session_id),
            updated_at_ms=entry.updated_at_ms,
        )
        for entry in listed.sessions
        if entry.session_id not in deleted
    ]
    return render_mcp_json(model=DiscussionRecordsResponse(sessions=items, folders=folders.folders))


async def stop_discussion_mcp_tool(
    arguments: ToolArguments, session: AsyncSession, orchestration_calling: OrchestrationCalling
) -> str:
    """Stop one running Discussion.

    Args:
        arguments: Tool arguments carrying session_id.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text with the resulting status.
    """
    session_id = _required_str(arguments=arguments, name="session_id")
    status_text = await ConsoleRecordCleanupApplication(
        session=session, orchestration_calling=orchestration_calling
    ).stop_discussion(session_id=session_id)
    return render_mcp_json(model=StopRecordResponse(record_id=session_id, result=status_text))


async def delete_discussion_records_mcp_tool(
    arguments: ToolArguments, session: AsyncSession, orchestration_calling: OrchestrationCalling
) -> str:
    """Stop running Discussions and delete their records.

    Args:
        arguments: Tool arguments carrying session_ids and optional workspace_id.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of DeleteDiscussionRecordsResponse.
    """
    payload = DeleteDiscussionRecordsRequest(
        session_ids=string_list_argument(arguments=arguments, name="session_ids"),
        workspace_id=optional_non_empty_str(value=arguments.get("workspace_id")),
    )
    response = await ConsoleRecordCleanupApplication(
        session=session, orchestration_calling=orchestration_calling
    ).delete_discussions(payload=payload)
    return render_mcp_json(model=response)


async def list_item_folders_mcp_tool(
    arguments: ToolArguments, session: AsyncSession, orchestration_calling: OrchestrationCalling
) -> str:
    """List record folders and assignments of one record kind.

    Args:
        arguments: Tool arguments carrying item_kind and optional workspace_id.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller (unused).
    Return:
        JSON text of ConsoleItemFoldersResponse.
    """
    response = await ConsoleItemFolderApplication(session=session).list_folders(
        item_kind=_item_kind_argument(arguments=arguments),
        workspace_id=optional_non_empty_str(value=arguments.get("workspace_id")),
    )
    return render_mcp_json(model=response)


async def create_item_folder_mcp_tool(
    arguments: ToolArguments, session: AsyncSession, orchestration_calling: OrchestrationCalling
) -> str:
    """Create one record folder.

    Args:
        arguments: Tool arguments carrying item_kind, name, and optional workspace_id.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller (unused).
    Return:
        JSON text of the created ConsoleItemFolder.
    """
    payload = CreateConsoleItemFolderRequest(
        item_kind=_item_kind_argument(arguments=arguments),
        name=_required_str(arguments=arguments, name="name"),
        workspace_id=optional_non_empty_str(value=arguments.get("workspace_id")),
    )
    folder = await ConsoleItemFolderApplication(session=session).create_folder(payload=payload)
    return render_mcp_json(model=folder)


async def rename_item_folder_mcp_tool(
    arguments: ToolArguments, session: AsyncSession, orchestration_calling: OrchestrationCalling
) -> str:
    """Rename one record folder.

    Args:
        arguments: Tool arguments carrying folder_id and name.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller (unused).
    Return:
        JSON text of the renamed ConsoleItemFolder.
    """
    folder = await ConsoleItemFolderApplication(session=session).rename_folder(
        folder_id=_required_str(arguments=arguments, name="folder_id"),
        payload=RenameConsoleItemFolderRequest(
            name=_required_str(arguments=arguments, name="name")
        ),
    )
    return render_mcp_json(model=folder)


async def delete_item_folder_mcp_tool(
    arguments: ToolArguments, session: AsyncSession, orchestration_calling: OrchestrationCalling
) -> str:
    """Delete one record folder, optionally deleting its records.

    Args:
        arguments: Tool arguments carrying folder_id and optional delete_items.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of DeleteConsoleItemFolderResponse.
    """
    response = await delete_record_folder(
        session=session,
        orchestration_calling=orchestration_calling,
        folder_id=_required_str(arguments=arguments, name="folder_id"),
        delete_items=optional_mcp_bool(arguments=arguments, key="delete_items", default=False),
    )
    return render_mcp_json(model=response)


async def move_items_to_folder_mcp_tool(
    arguments: ToolArguments, session: AsyncSession, orchestration_calling: OrchestrationCalling
) -> str:
    """File records into a folder, or out of folders when folder_id is omitted or blank.

    Args:
        arguments: Tool arguments carrying item_kind, item_ids, folder_id, and workspace_id.
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller (unused).
    Return:
        JSON text of the refreshed ConsoleItemFoldersResponse.
    """
    payload = MoveConsoleItemsToFolderRequest(
        item_kind=_item_kind_argument(arguments=arguments),
        item_ids=string_list_argument(arguments=arguments, name="item_ids"),
        folder_id=optional_non_empty_str(value=arguments.get("folder_id")),
        workspace_id=optional_non_empty_str(value=arguments.get("workspace_id")),
    )
    response = await ConsoleItemFolderApplication(session=session).move_items(payload=payload)
    return render_mcp_json(model=response)
