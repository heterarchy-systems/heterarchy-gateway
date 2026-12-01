"""Typed Source application for Forge Writer Lease readback."""

from functools import partial

from pydantic import JsonValue

from app.forge.application.forge_command_utils import (
    execute_forge_operation,
    workspace_scope_dto,
)
from app.forge.application.inner_dto.forge_envelope_dto import ForgeCommandOutcomeDto
from app.forge.application.inner_dto.forge_writer_lease_dto import (
    ForgeWriterLeaseGetCommandDto,
    ForgeWriterLeaseGetMissingResultDto,
    writer_lease_get_result_dict,
)
from app.forge.application.inner_dto.types.forge_writer_lease_types import (
    ForgeWriterLeaseGetResultDict,
)
from app.forge.schema.types.forge_types import UInt64
from app.forge.schema.writer_lease.forge_writer_lease_schema import (
    ForgeWriterLeaseGetFoundResult,
    ForgeWriterLeaseGetMissingResult,
    ForgeWriterLeaseGetPayload,
    ForgeWriterLeaseGetRequest,
    ForgeWriterLeaseGetResult,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.ingredient_element.forge.forge_enums import ForgeCommandOpEnum


class ForgeWriterLeaseApplication:
    """Execute one revision-fenced, bounded Forge Writer Lease readback."""

    def __init__(self, forge_calling: ForgeCalling) -> None:
        """Initialize the operation with the request-scoped Forge caller.

        Args:
            forge_calling: Request-scoped caller for the Forge command endpoint.
        Return:
            None.
        """
        self._forge_calling = forge_calling

    async def read_writer_lease(
        self,
        request: ForgeWriterLeaseGetRequest,
    ) -> ForgeCommandOutcomeDto[ForgeWriterLeaseGetResultDict]:
        """Read one exact Writer Lease and preserve the Source response status.

        Args:
            request: Validated writer_lease.get command envelope.
        Return:
            Typed Source response and preserved HTTP status.
        """
        payload = request.payload
        command = ForgeWriterLeaseGetCommandDto.from_payload(
            payload=payload,
            scope=workspace_scope_dto(scope=payload.scope),
        )
        result = await execute_forge_operation(
            calling=self._forge_calling,
            request=request,
            operation=ForgeCommandOpEnum.WRITER_LEASE_GET,
            payload=command.to_dict(),
            parse_result=partial(_parse_writer_lease_get_result, payload),
            mismatch_message="Forge command operation does not match writer_lease.get",
        )
        return result


def _parse_writer_lease_get_result(
    request: ForgeWriterLeaseGetPayload,
    payload: JsonValue,
) -> ForgeWriterLeaseGetResultDict:
    """Validate Source readback identity, owner aliases, and bounded page metadata.

    Args:
        request: Exact lease identity, Workspace scope, and expected revision.
        payload: Decoded Source result JSON value.
    Return:
        Closed found-or-missing Writer Lease result dictionary.
    """
    response = ForgeWriterLeaseGetResult.model_validate(payload)
    if isinstance(response.root, ForgeWriterLeaseGetMissingResult):
        result = ForgeWriterLeaseGetMissingResultDto().to_dict()
        return result

    found: ForgeWriterLeaseGetFoundResult = response.root
    if (
        found.writer_lease_id != request.writer_lease_id
        or found.scope != request.scope
        or found.workspace_id != request.scope.workspace_id
        or found.revision != request.expected_revision
        or found.owner_activity_id != found.activity_id
        or found.owner_session_id != found.session_id
    ):
        raise ValueError("Forge Writer Lease projection does not match the request identity")

    if found.scope_offset != 0:
        raise ValueError(
            "Forge Writer Lease projection did not return the first bounded scope page"
        )
    scope_count = len(found.scopes)
    if scope_count > found.scope_page_limit or found.total_scope_count < scope_count:
        raise ValueError("Forge Writer Lease scope page exceeded its Source bounds")
    expected_next_offset: UInt64 | None = (
        found.scope_offset + scope_count
        if found.scope_offset + scope_count < found.total_scope_count
        else None
    )
    if found.next_scope_offset != expected_next_offset:
        raise ValueError("Forge Writer Lease next scope offset does not match its page")

    scope = workspace_scope_dto(scope=found.scope)
    result = writer_lease_get_result_dict(response=found, scope=scope)
    return result
