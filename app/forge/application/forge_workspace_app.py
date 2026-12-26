"""Typed command application for Forge Location commands."""

from functools import partial

from pydantic import JsonValue

from app.forge.application.forge_command_utils import (
    execute_forge_operation,
)
from app.forge.application.inner_dto.forge_envelope_dto import ForgeCommandOutcomeDto
from app.forge.application.inner_dto.forge_location_remove_dto import (
    ForgeLocationRemoveCommandDto,
    ForgeLocationRemoveResultDto,
)
from app.forge.application.inner_dto.forge_workspace_dto import (
    ForgeLocationListCommandDto,
    ForgeLocationListResultDto,
)
from app.forge.application.inner_dto.types.forge_location_remove_types import (
    ForgeLocationRemoveResultDict,
)
from app.forge.application.inner_dto.types.forge_workspace_types import (
    ForgeLocationListResultDict,
)
from app.forge.schema.location.forge_location_schema import (
    ForgeLocationListRequest,
    ForgeLocationListResult,
    ForgeLocationRemovePayload,
    ForgeLocationRemoveRequest,
    ForgeLocationRemoveResult,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.ingredient_element.forge.forge_enums import ForgeCommandOpEnum


class ForgeWorkspaceApplication:
    """Map typed Forge Location commands to typed Source envelopes."""

    def __init__(self, forge_calling: ForgeCalling) -> None:
        """Initialize the feature command application.

        Args:
            forge_calling: Request-scoped caller for the Forge command endpoint.
        Return:
            None.
        """
        self._forge_calling = forge_calling

    async def list_locations(
        self,
        request: ForgeLocationListRequest,
    ) -> ForgeCommandOutcomeDto[ForgeLocationListResultDict]:
        """List registered Forge Locations.

        Args:
            request: Validated location.list command envelope.
        Return:
            Typed Source response and preserved HTTP status.
        """
        command = ForgeLocationListCommandDto()
        result = await execute_forge_operation(
            calling=self._forge_calling,
            request=request,
            operation=ForgeCommandOpEnum.LOCATION_LIST,
            payload=command.to_dict(),
            parse_result=_parse_location_list_result,
        )
        return result

    async def remove_location(
        self,
        request: ForgeLocationRemoveRequest,
    ) -> ForgeCommandOutcomeDto[ForgeLocationRemoveResultDict]:
        """Remove or disable a registered Forge Location through location.remove.

        Args:
            request: Validated location.remove command envelope.
        Return:
            Typed Source response and preserved HTTP status.
        """
        command = ForgeLocationRemoveCommandDto.from_payload(payload=request.payload)
        result = await execute_forge_operation(
            calling=self._forge_calling,
            request=request,
            operation=ForgeCommandOpEnum.LOCATION_REMOVE,
            payload=command.to_dict(),
            parse_result=partial(_parse_location_remove_result, request.payload),
        )
        return result


def _parse_location_list_result(payload: JsonValue) -> ForgeLocationListResultDict:
    """Validate and map location.list's nested Source result object.

    Args:
        payload: Source result JSON value.
    Return:
        Closed Location result TypedDict.
    """
    response = ForgeLocationListResult.model_validate(payload)
    result = ForgeLocationListResultDto.from_schema(result_schema=response).to_dict()
    return result


def _parse_location_remove_result(
    request: ForgeLocationRemovePayload,
    payload: JsonValue,
) -> ForgeLocationRemoveResultDict:
    """Validate and map location.remove's nested Source result object.

    Args:
        request: Validated location.remove payload carrying expected Location identity.
        payload: Source result JSON value.
    Return:
        Closed Location removal result TypedDict.
    """
    response = ForgeLocationRemoveResult.model_validate(payload)
    if response.location.location_id != request.location_id:
        raise ValueError("Forge location.remove answered a different Location identity")
    result = ForgeLocationRemoveResultDto.from_schema(result_schema=response).to_dict()
    return result
