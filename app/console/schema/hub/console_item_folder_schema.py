"""Strict schemas for record folders, drag-and-drop filing, and DAG/Discussion record cleanup."""

from typing import Annotated

from pydantic import Field, field_validator

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.types.console_item_folder_types import WireFolderItemKind
from app.orchestration.schema.types.dag_run_types import NonNilCanonicalDagRunUUID
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.shared.base_schema import StrictSchemaModel
from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.gateway.console_hub_enums import ConsoleFolderItemKindEnum

_FOLDER_NAME_MAX = 80
_BULK_ITEM_MAX = 200


def _clean_folder_name(value: str) -> str:
    """Trim and require a nonblank folder name.

    Args:
        value: Raw folder name.
    Return:
        Trimmed folder name.
    """
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("folder name must not be blank")
    return cleaned


class ConsoleItemFolder(StrictSchemaModel):
    """One user-defined record folder with its current item count."""

    folder_id: Annotated[str, Field(description="Stable folder identifier.")]
    item_kind: Annotated[ConsoleFolderItemKindEnum, Field(description="Record kind held.")]
    workspace_id: Annotated[str | None, Field(description="Owning workspace, when scoped.")]
    name: Annotated[str, Field(description="Folder display name.")]
    item_count: Annotated[int, Field(description="Visible records filed here.", ge=0)]
    created_at_ms: Annotated[int, Field(description="Creation epoch milliseconds.", ge=0)]
    updated_at_ms: Annotated[int, Field(description="Last update epoch milliseconds.", ge=0)]


class ConsoleItemFolderAssignment(StrictSchemaModel):
    """One record filed into a user-defined folder."""

    item_id: Annotated[
        str, Field(description="DAG run UUID, Discussion session ID, or Organization UUID.")
    ]
    folder_id: Annotated[str, Field(description="Folder holding the record.")]


class ConsoleItemFoldersResponse(StrictSchemaModel):
    """Folders and record assignments for one record kind."""

    item_kind: Annotated[ConsoleFolderItemKindEnum, Field(description="Record kind listed.")]
    folders: Annotated[list[ConsoleItemFolder], Field(description="Folders by name.")]
    assignments: Annotated[
        list[ConsoleItemFolderAssignment], Field(description="Record-to-folder assignments.")
    ]


class ConsoleItemFoldersFilter(BaseFilter):
    """Record kind and optional workspace scope of a folder listing."""

    item_kind: Annotated[
        WireFolderItemKind, Field(description="Record kind: dag, discussion, or organization.")
    ]
    workspace_id: Annotated[
        str | None, Field(description="Optional workspace scope.", max_length=160)
    ] = None


class CreateConsoleItemFolderRequest(ConsoleInputModel):
    """Create one record folder."""

    item_kind: Annotated[
        WireFolderItemKind, Field(description="Record kind: dag, discussion, or organization.")
    ]
    name: Annotated[
        str, Field(description="Folder name.", min_length=1, max_length=_FOLDER_NAME_MAX)
    ]
    workspace_id: Annotated[
        str | None,
        Field(
            description="Owning workspace; required, null when the folder belongs to none.",
            max_length=160,
        ),
    ]

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Trim the folder name.

        Args:
            value: Raw folder name.
        Return:
            Trimmed folder name.
        """
        result = _clean_folder_name(value)
        return result


class RenameConsoleItemFolderRequest(ConsoleInputModel):
    """Rename one record folder."""

    name: Annotated[str, Field(description="New name.", min_length=1, max_length=_FOLDER_NAME_MAX)]

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Trim the folder name.

        Args:
            value: Raw folder name.
        Return:
            Trimmed folder name.
        """
        result = _clean_folder_name(value)
        return result


class DeleteConsoleItemFolderRequest(ConsoleInputModel):
    """Delete one record folder, optionally deleting the records inside it."""

    delete_items: Annotated[
        bool, Field(description="Also stop and delete the records filed in the folder.")
    ] = False


class DeleteConsoleItemFolderResponse(StrictSchemaModel):
    """Outcome of a folder deletion."""

    folder_id: Annotated[str, Field(description="Deleted folder.")]
    released_item_ids: Annotated[
        list[str], Field(description="Records moved back to their default grouping.")
    ]
    deleted_item_ids: Annotated[list[str], Field(description="Records deleted with the folder.")]


class MoveConsoleItemsToFolderRequest(ConsoleInputModel):
    """File records into a folder, or unfile them with a null folder_id."""

    item_kind: Annotated[
        WireFolderItemKind, Field(description="Record kind: dag, discussion, or organization.")
    ]
    item_ids: Annotated[
        list[str],
        Field(description="Record IDs to move.", min_length=1, max_length=_BULK_ITEM_MAX),
    ]
    folder_id: Annotated[
        str | None, Field(description="Target folder; null moves records out of folders.")
    ]
    workspace_id: Annotated[
        str | None,
        Field(
            description=(
                "Workspace of the records; required, null uses the target folder's workspace."
            ),
            max_length=160,
        ),
    ]


class DeleteDagRunRecordsRequest(ConsoleInputModel):
    """Stop (if open) and delete DAG run records of one workspace."""

    workspace_id: Annotated[NonNilCanonicalDagRunUUID, Field(description="Workspace UUID.")]
    dag_run_ids: Annotated[
        list[NonNilCanonicalDagRunUUID],
        Field(description="DAG run UUIDs to delete.", min_length=1, max_length=_BULK_ITEM_MAX),
    ]


class DeleteDagRunRecordsResponse(StrictSchemaModel):
    """Outcome of a DAG run record deletion."""

    deleted_dag_run_ids: Annotated[list[str], Field(description="Deleted DAG run UUIDs.")]
    aborted_dag_run_ids: Annotated[
        list[str], Field(description="Open DAG runs stopped before deletion.")
    ]


class DeleteDiscussionRecordsRequest(ConsoleInputModel):
    """Stop (if running) and delete Discussion records."""

    session_ids: Annotated[
        list[str],
        Field(description="Discussion session IDs.", min_length=1, max_length=_BULK_ITEM_MAX),
    ]
    workspace_id: Annotated[
        str | None,
        Field(
            description="Workspace of the records; required, null when they belong to none.",
            max_length=160,
        ),
    ]


class StopDagRunRecordRequest(ConsoleInputModel):
    """Stop (abort) one open DAG run."""

    workspace_id: Annotated[NonNilCanonicalDagRunUUID, Field(description="Workspace UUID.")]
    dag_run_id: Annotated[NonNilCanonicalDagRunUUID, Field(description="DAG run UUID.")]


class DeleteDiscussionRecordsResponse(StrictSchemaModel):
    """Outcome of a Discussion record deletion."""

    deleted_session_ids: Annotated[list[str], Field(description="Deleted session IDs.")]


class DeleteOrganizationRecordsRequest(ConsoleInputModel):
    """Authoritatively hard-delete Native Organizations (preserving Agent Profiles & Presets)."""

    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(
            description=(
                "Workspace UUID owning the Organizations; required, null when it is not known."
            )
        ),
    ]
    organization_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID],
        Field(
            description="Native Organization UUIDs to hard-delete.",
            min_length=1,
            max_length=_BULK_ITEM_MAX,
        ),
    ]


class DeleteOrganizationRecordsResponse(StrictSchemaModel):
    """Outcome of bulk Native Organization hard-deletion."""

    deleted_organization_ids: Annotated[
        list[str], Field(description="Hard-deleted Organization UUIDs.")
    ]
    deleted_dag_run_ids: Annotated[
        list[str], Field(description="Bound DAG-run UUIDs hard-deleted alongside Organizations.")
    ]
    deleted_team_ids: Annotated[
        list[str], Field(description="Team UUIDs hard-deleted alongside Organizations.")
    ]
    deleted_schedule_ids: Annotated[
        list[str], Field(description="Console schedule IDs hard-deleted alongside Organizations.")
    ]
    deleted_ceo_message_count: Annotated[
        int, Field(description="Total CEO Executive Chat messages deleted.", ge=0)
    ]


class StopRecordResponse(StrictSchemaModel):
    """Outcome of stopping one DAG run or Discussion record."""

    record_id: Annotated[str, Field(description="DAG run UUID or Discussion session ID.")]
    result: Annotated[str, Field(description="aborted, not_open, or the resulting status.")]


class DagRunRecordItem(StrictSchemaModel):
    """One visible DAG run record with its folder."""

    dag_run_id: Annotated[str, Field(description="DAG run UUID.")]
    title: Annotated[str, Field(description="Run title.")]
    state: Annotated[str, Field(description="Durable run state.")]
    team_id: Annotated[str | None, Field(description="Owning team, if any.")]
    organization_id: Annotated[str | None, Field(description="Owning organization, if any.")]
    folder_id: Annotated[str | None, Field(description="User folder holding the record.")]
    updated_at_ms: Annotated[int, Field(description="Last update epoch milliseconds.", ge=0)]


class DagRunRecordsResponse(StrictSchemaModel):
    """Visible DAG run records and folders of one workspace."""

    workspace_id: Annotated[str, Field(description="Workspace UUID.")]
    runs: Annotated[list[DagRunRecordItem], Field(description="Runs, newest first.")]
    folders: Annotated[list[ConsoleItemFolder], Field(description="DAG record folders.")]


class DiscussionRecordItem(StrictSchemaModel):
    """One visible Discussion record with its folder."""

    session_id: Annotated[str, Field(description="Discussion session ID.")]
    title: Annotated[str, Field(description="Discussion title.")]
    status: Annotated[str, Field(description="Session lifecycle status.")]
    folder_id: Annotated[str | None, Field(description="User folder holding the record.")]
    updated_at_ms: Annotated[int, Field(description="Last update epoch milliseconds.", ge=0)]


class DiscussionRecordsResponse(StrictSchemaModel):
    """Visible Discussion records and folders."""

    sessions: Annotated[list[DiscussionRecordItem], Field(description="Discussions, newest first.")]
    folders: Annotated[list[ConsoleItemFolder], Field(description="Discussion record folders.")]
