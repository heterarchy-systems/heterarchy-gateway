"""Input schemas and registry entries for DAG/Discussion record and folder MCP tools."""

from app.console.application.oauth_mcp.tools.console_mcp_record_folder_tools_app import (
    create_item_folder_mcp_tool,
    delete_dag_run_records_mcp_tool,
    delete_discussion_records_mcp_tool,
    delete_item_folder_mcp_tool,
    list_dag_run_records_mcp_tool,
    list_discussion_records_mcp_tool,
    list_item_folders_mcp_tool,
    move_items_to_folder_mcp_tool,
    rename_item_folder_mcp_tool,
    stop_dag_run_mcp_tool,
    stop_discussion_mcp_tool,
)
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    McpToolArrayPropertySchema,
    McpToolInputSchema,
    McpToolPropertySchema,
    McpToolScalarArrayItemSchema,
)
from app.console.schema.types.console_oauth_mcp_types import ToolRunner
from app.shared.ingredient_element.gateway.oauth_mcp_enums import HeterarchyMcpToolNameEnum

_WORKSPACE = McpToolPropertySchema(
    type="string", description="Workspace UUID (canonical lowercase hyphenated)."
)
_OPTIONAL_WORKSPACE = McpToolPropertySchema(
    type="string", description="Optional workspace UUID scoping the records/folders."
)
_ITEM_KIND = McpToolPropertySchema(
    type="string",
    description="Record kind: 'dag' (DAG run records), 'discussion', or 'organization'.",
)
_FOLDER_ID = McpToolPropertySchema(type="string", description="Record folder ID (fld-...).")
_FOLDER_NAME = McpToolPropertySchema(type="string", description="Folder name (1..80 chars).")


def _ids(description: str) -> McpToolArrayPropertySchema:
    """Build an array-of-string identifier property.

    Args:
        description: Property description.
    Return:
        McpToolArrayPropertySchema of strings.
    """
    return McpToolArrayPropertySchema(
        type="array", description=description, items=McpToolScalarArrayItemSchema(type="string")
    )


def _schema(
    properties: dict[str, McpToolPropertySchema | McpToolArrayPropertySchema], required: list[str]
) -> McpToolInputSchema:
    """Build a closed object input schema.

    Args:
        properties: Tool argument properties.
        required: Required argument names.
    Return:
        McpToolInputSchema.
    """
    return McpToolInputSchema(
        type="object", properties=properties, required=required, additional_properties=False
    )


RECORD_FOLDER_TOOL_SCHEMAS: dict[HeterarchyMcpToolNameEnum, McpToolInputSchema] = {
    HeterarchyMcpToolNameEnum.LIST_DAG_RUN_RECORDS: _schema(
        {"workspace_id": _WORKSPACE}, ["workspace_id"]
    ),
    HeterarchyMcpToolNameEnum.STOP_DAG_RUN: _schema(
        {
            "workspace_id": _WORKSPACE,
            "dag_run_id": McpToolPropertySchema(type="string", description="DAG run UUID."),
        },
        ["workspace_id", "dag_run_id"],
    ),
    HeterarchyMcpToolNameEnum.DELETE_DAG_RUN_RECORDS: _schema(
        {"workspace_id": _WORKSPACE, "dag_run_ids": _ids("DAG run UUIDs to stop and delete.")},
        ["workspace_id", "dag_run_ids"],
    ),
    HeterarchyMcpToolNameEnum.LIST_DISCUSSION_RECORDS: _schema(
        {"workspace_id": _OPTIONAL_WORKSPACE}, []
    ),
    HeterarchyMcpToolNameEnum.STOP_DISCUSSION: _schema(
        {"session_id": McpToolPropertySchema(type="string", description="Discussion session ID.")},
        ["session_id"],
    ),
    HeterarchyMcpToolNameEnum.DELETE_DISCUSSION_RECORDS: _schema(
        {
            "session_ids": _ids("Discussion session IDs to stop and delete."),
            "workspace_id": _OPTIONAL_WORKSPACE,
        },
        ["session_ids"],
    ),
    HeterarchyMcpToolNameEnum.LIST_ITEM_FOLDERS: _schema(
        {"item_kind": _ITEM_KIND, "workspace_id": _OPTIONAL_WORKSPACE}, ["item_kind"]
    ),
    HeterarchyMcpToolNameEnum.CREATE_ITEM_FOLDER: _schema(
        {"item_kind": _ITEM_KIND, "name": _FOLDER_NAME, "workspace_id": _OPTIONAL_WORKSPACE},
        ["item_kind", "name"],
    ),
    HeterarchyMcpToolNameEnum.RENAME_ITEM_FOLDER: _schema(
        {"folder_id": _FOLDER_ID, "name": _FOLDER_NAME}, ["folder_id", "name"]
    ),
    HeterarchyMcpToolNameEnum.DELETE_ITEM_FOLDER: _schema(
        {
            "folder_id": _FOLDER_ID,
            "delete_items": McpToolPropertySchema(
                type="boolean",
                description="When true, also stop and delete the records filed in the folder "
                "(default false: records return to their default grouping).",
            ),
        },
        ["folder_id"],
    ),
    HeterarchyMcpToolNameEnum.MOVE_ITEMS_TO_FOLDER: _schema(
        {
            "item_kind": _ITEM_KIND,
            "item_ids": _ids(
                "DAG run UUIDs, Discussion session IDs, or Organization UUIDs to move."
            ),
            "folder_id": McpToolPropertySchema(
                type="string",
                description="Target folder ID; omit or pass '' to move records out of folders.",
            ),
            "workspace_id": _OPTIONAL_WORKSPACE,
        },
        ["item_kind", "item_ids"],
    ),
}

RECORD_FOLDER_TOOLS: tuple[tuple[HeterarchyMcpToolNameEnum, str, ToolRunner | None], ...] = (
    (
        HeterarchyMcpToolNameEnum.LIST_DAG_RUN_RECORDS,
        "List visible DAG run records (run receipts) of a workspace with state and folder.",
        list_dag_run_records_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.STOP_DAG_RUN,
        "Stop (abort) one open DAG run; terminal runs are left untouched.",
        stop_dag_run_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.DELETE_DAG_RUN_RECORDS,
        "Stop open DAG runs and delete their records from every list (bulk, up to 200).",
        delete_dag_run_records_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_DISCUSSION_RECORDS,
        "List visible Discussion records with status and folder.",
        list_discussion_records_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.STOP_DISCUSSION,
        "Stop one running Discussion session.",
        stop_discussion_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.DELETE_DISCUSSION_RECORDS,
        "Stop running Discussions and delete their records (bulk, up to 200).",
        delete_discussion_records_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.LIST_ITEM_FOLDERS,
        "List user folders and record assignments for DAG run, Discussion, or Organization records.",
        list_item_folders_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.CREATE_ITEM_FOLDER,
        "Create a folder for DAG run, Discussion, or Organization records.",
        create_item_folder_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.RENAME_ITEM_FOLDER,
        "Rename a record folder.",
        rename_item_folder_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.DELETE_ITEM_FOLDER,
        "Delete a record folder; optionally stop and delete the records inside it.",
        delete_item_folder_mcp_tool,
    ),
    (
        HeterarchyMcpToolNameEnum.MOVE_ITEMS_TO_FOLDER,
        "File DAG run, Discussion, or Organization records into a folder, or move them out.",
        move_items_to_folder_mcp_tool,
    ),
)
