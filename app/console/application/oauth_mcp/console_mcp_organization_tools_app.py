"""Read-only native Organization MCP tools (list and ledger) backed by Orchestration."""

import json
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    McpToolInputSchema,
    McpToolPropertySchema,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.organization.organization_native_app import (
    OrganizationNativeApplication,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationLedgerResponse,
    OrganizationListResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind


def list_organizations_input_schema() -> McpToolInputSchema:
    """Input schema of heterarchy_list_organizations (no arguments).

    Args:
        None.
    Return:
        McpToolInputSchema without properties.
    """
    result = McpToolInputSchema(
        type="object", properties={}, required=[], additional_properties=False
    )
    return result


def organization_ledger_input_schema() -> McpToolInputSchema:
    """Input schema of heterarchy_get_organization_ledger.

    Args:
        None.
    Return:
        McpToolInputSchema requiring organization_id.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "organization_id": McpToolPropertySchema(
                type="string",
                description="Native Organization UUID (canonical lowercase hyphenated).",
            )
        },
        required=["organization_id"],
        additional_properties=False,
    )
    return result


def raise_on_orchestration_rejection[ResultDictT](
    *,
    outcome: OrchestrationOutcomeDto[ResultDictT],
) -> None:
    """Re-raise an Orchestration rejection with its original status and code.

    Args:
        outcome: Typed Orchestration outcome of one read.
    Return:
        None when the outcome carries a result.
    """
    if outcome.body_kind is UpstreamReplyKind.ERROR:
        error = OrchestrationBackendErrorResponse.model_validate(outcome.response)
        raise OrchestrationExcept(
            status_code=outcome.status_code,
            code=error.code,
            message=error.message,
            retryable=error.retryable,
        )


def render_mcp_json(model: BaseModel) -> str:
    """Render a validated public response model as indented camelCase JSON text.

    Args:
        model: Strict public response model.
    Return:
        JSON text for an MCP tool result.
    """
    result = json.dumps(model.model_dump(mode="json", by_alias=True), ensure_ascii=False, indent=2)
    return result


def canonical_uuid_argument(*, arguments: ToolArguments, name: str) -> UUID:
    """Read one required canonical non-nil lowercase UUID tool argument.

    Args:
        arguments: MCP tool arguments.
        name: Argument name.
    Return:
        Parsed UUID.
    """
    raw = arguments.get(name)
    if not isinstance(raw, str):
        raise ValueError(f"{name} must be a canonical UUID string")
    parsed = UUID(raw)
    if parsed.int == 0 or str(parsed) != raw:
        raise ValueError(f"{name} must be a canonical non-nil lowercase UUID")
    result = parsed
    return result


async def list_organizations_mcp_tool(
    _arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """List native Organizations exactly as Orchestration returns them.

    Args:
        _arguments: Unused tool arguments.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of the Organization list response.
    """
    outcome = await OrganizationNativeApplication(
        calling=orchestration_calling
    ).list_organizations()
    raise_on_orchestration_rejection(outcome=outcome)
    result = render_mcp_json(model=OrganizationListResponse.model_validate(outcome.response))
    return result


async def organization_ledger_mcp_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Read one native Organization ledger exactly as Orchestration returns it.

    Args:
        arguments: Tool arguments carrying organization_id.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of the Organization ledger response.
    """
    organization_id = canonical_uuid_argument(arguments=arguments, name="organization_id")
    outcome = await OrganizationNativeApplication(calling=orchestration_calling).fetch_ledger(
        organization_id=organization_id,
    )
    raise_on_orchestration_rejection(outcome=outcome)
    result = render_mcp_json(model=OrganizationLedgerResponse.model_validate(outcome.response))
    return result
