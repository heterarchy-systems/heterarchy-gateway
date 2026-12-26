"""Typed command application for Forge workspace.inventory and workspace.find lookups."""

from functools import partial

from pydantic import JsonValue

from app.forge.application.forge_command_utils import execute_forge_operation
from app.forge.application.inner_dto.forge_envelope_dto import (
    ForgeCommandOutcomeDto,
    ForgeCommandSuccessEnvelopeDto,
)
from app.forge.application.inner_dto.forge_workspace_inventory_dto import (
    ForgeRegisteredInventoryEntryDto,
    ForgeWorkspaceInventoryCommandDto,
    ForgeWorkspaceInventoryResultDto,
)
from app.forge.application.inner_dto.types.forge_workspace_inventory_types import (
    ForgeWorkspaceFindPayloadDict,
    ForgeWorkspaceFindResultDict,
    ForgeWorkspaceInventoryResultDict,
)
from app.forge.application.inner_dto.types.forge_workspace_types import (
    ForgeWorkspaceEntryDict,
    ForgeWorkspaceListResultDict,
)
from app.forge.schema.workspace.forge_workspace_inventory_schema import (
    ForgeRegisteredInventoryEntry,
    ForgeWorkspaceFindPayload,
    ForgeWorkspaceFindRequest,
    ForgeWorkspaceFindResult,
    ForgeWorkspaceInventoryPayload,
    ForgeWorkspaceInventoryRequest,
    ForgeWorkspaceInventoryResult,
)
from app.forge.schema.workspace.forge_workspace_schema import (
    ForgeWorkspaceScopeSnapshotRequest,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    WorkspaceInventoryEntryStatusEnum,
)


def _parse_workspace_inventory_result(
    request: ForgeWorkspaceInventoryPayload,
    payload: JsonValue,
) -> ForgeWorkspaceInventoryResultDict:
    """Validate workspace.inventory result fields and Location correlation.

    Args:
        request: Validated workspace.inventory request identity.
        payload: Source result JSON value.
    Return:
        Closed workspace inventory result TypedDict.
    """
    response = ForgeWorkspaceInventoryResult.model_validate(payload)
    if (
        response.location_id != request.location_id
        or response.location_revision != request.expected_revision
    ):
        raise ValueError("Forge workspace inventory escaped the requested Location revision")
    for entry in response.entries:
        if (
            isinstance(entry, ForgeRegisteredInventoryEntry)
            and entry.workspace.location_id != request.location_id
        ):
            raise ValueError("Forge workspace inventory entry escaped the requested Location")
    result = ForgeWorkspaceInventoryResultDto.from_schema(result_schema=response).to_dict()
    return result


def _parse_workspace_find_result(
    request: ForgeWorkspaceFindPayload,
    payload: JsonValue,
) -> ForgeWorkspaceFindResultDict:
    """Validate the workspace.find result and its Workspace and Location correlation.

    Args:
        request: Validated workspace.find request identity.
        payload: Source result JSON value.
    Return:
        Closed workspace find result TypedDict.
    """
    response = ForgeWorkspaceFindResult.model_validate(payload)
    [entry] = response.entries
    if entry.workspace.workspace_id != request.workspace_id:
        raise ValueError("Forge workspace find returned another Workspace")
    if entry.workspace.location_id != response.location_id:
        raise ValueError("Forge workspace find entry escaped its Location")
    result = ForgeWorkspaceFindResultDict(
        location_id=response.location_id,
        location_revision=response.location_revision,
        entries=[ForgeRegisteredInventoryEntryDto.from_schema(entry=entry).to_dict()],
    )
    return result


def _project_registered_scope_snapshot(
    *,
    inventory_result: ForgeWorkspaceInventoryResultDict,
) -> ForgeWorkspaceListResultDict:
    """Project only registered inventory entries without host-path or fingerprint fields.

    Args:
        inventory_result: Validated workspace.inventory result dictionary.
    Return:
        Sanitized workspace list result stripping root_path_base64, root_fingerprint,
        and unavailable entries.
    """
    entries: list[ForgeWorkspaceEntryDict] = []
    for entry in inventory_result["entries"]:
        if entry["status"] == WorkspaceInventoryEntryStatusEnum.REGISTERED:
            workspace = entry["workspace"]
            entries.append(
                ForgeWorkspaceEntryDict(
                    locator=entry["locator"],
                    display_name=entry["display_name"],
                    workspace_id=workspace["workspace_id"],
                    workspace_revision=workspace["workspace_revision"],
                )
            )
    result = ForgeWorkspaceListResultDict(entries=entries)
    return result


class ForgeInventoryApplication:
    """Execute Forge workspace.inventory and workspace.find commands without inventing workspace paths."""

    def __init__(self, forge_calling: ForgeCalling) -> None:
        """Initialize the Forge inventory application.

        Args:
            forge_calling: Request-scoped caller for the Forge command endpoint.
        Return:
            None.
        """
        self._forge_calling = forge_calling

    async def read_workspace_inventory(
        self,
        request: ForgeWorkspaceInventoryRequest,
    ) -> ForgeCommandOutcomeDto[ForgeWorkspaceInventoryResultDict]:
        """Read registered workspaces and their root paths under one Location revision.

        Args:
            request: Validated workspace.inventory command envelope.
        Return:
            Typed Source response and preserved HTTP status.
        """
        command = ForgeWorkspaceInventoryCommandDto.from_payload(payload=request.payload)
        result = await execute_forge_operation(
            calling=self._forge_calling,
            request=request,
            operation=ForgeCommandOpEnum.WORKSPACE_INVENTORY,
            payload=command.to_dict(),
            parse_result=partial(_parse_workspace_inventory_result, request.payload),
        )
        return result

    async def find_workspace(
        self,
        request: ForgeWorkspaceFindRequest,
    ) -> ForgeCommandOutcomeDto[ForgeWorkspaceFindResultDict]:
        """Find one registered workspace by identity across all enabled Locations.

        Args:
            request: Validated workspace.find command envelope.
        Return:
            Typed Source response and preserved HTTP status.
        """
        result = await execute_forge_operation(
            calling=self._forge_calling,
            request=request,
            operation=ForgeCommandOpEnum.WORKSPACE_FIND,
            payload=ForgeWorkspaceFindPayloadDict(workspace_id=str(request.payload.workspace_id)),
            parse_result=partial(_parse_workspace_find_result, request.payload),
        )
        return result

    async def read_workspace_scope_snapshot(
        self,
        request: ForgeWorkspaceScopeSnapshotRequest,
    ) -> ForgeCommandOutcomeDto[ForgeWorkspaceListResultDict]:
        """Read registered workspaces via workspace.inventory and strip host-path metadata.

        Args:
            request: Validated workspace.scope_snapshot command envelope.
        Return:
            Sanitized workspace list response and preserved HTTP status.
        """
        inventory_request = ForgeWorkspaceInventoryRequest(
            forge_api=request.forge_api,
            request_id=request.request_id,
            op=ForgeCommandOpEnum.WORKSPACE_INVENTORY,
            payload=request.payload,
        )
        outcome = await self.read_workspace_inventory(request=inventory_request)
        if not isinstance(outcome.response, ForgeCommandSuccessEnvelopeDto):
            failure_result: ForgeCommandOutcomeDto[ForgeWorkspaceListResultDict] = (
                ForgeCommandOutcomeDto(
                    status_code=outcome.status_code,
                    response=outcome.response,
                )
            )
            return failure_result
        projected = _project_registered_scope_snapshot(
            inventory_result=outcome.response.result,
        )
        envelope = ForgeCommandSuccessEnvelopeDto(
            forge_api=outcome.response.forge_api,
            request_id=outcome.response.request_id,
            result=projected,
        )
        result: ForgeCommandOutcomeDto[ForgeWorkspaceListResultDict] = ForgeCommandOutcomeDto(
            status_code=outcome.status_code,
            response=envelope,
        )
        return result
