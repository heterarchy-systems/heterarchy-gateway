"""Typed command application for Forge workspace.inventory lookups."""

from functools import partial

from pydantic import JsonValue

from app.forge.application.forge_command_utils import execute_forge_operation
from app.forge.application.inner_dto.forge_envelope_dto import ForgeCommandOutcomeDto
from app.forge.application.inner_dto.forge_workspace_inventory_dto import (
    ForgeWorkspaceInventoryCommandDto,
    ForgeWorkspaceInventoryResultDto,
)
from app.forge.application.inner_dto.types.forge_workspace_inventory_types import (
    ForgeWorkspaceInventoryResultDict,
)
from app.forge.schema.workspace.forge_workspace_inventory_schema import (
    ForgeRegisteredInventoryEntry,
    ForgeWorkspaceInventoryPayload,
    ForgeWorkspaceInventoryRequest,
    ForgeWorkspaceInventoryResult,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.ingredient_element.forge.forge_enums import ForgeCommandOpEnum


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


class ForgeInventoryApplication:
    """Execute Forge workspace.inventory commands without inventing workspace paths."""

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
            mismatch_message="Forge command operation does not match workspace.inventory",
        )
        return result
