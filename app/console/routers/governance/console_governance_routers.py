"""HTTP route entry points for read-only Console organization governance snapshots."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute
from fastapi import APIRouter, Depends, Query, status

from app.console.application.governance.console_governance_app import (
    ConsoleGovernanceApplication,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.governance.console_governance_schema import OrganizationGovernanceResponse
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.shared.filter_module.console_filter import ConsoleGovernanceWorkspaceFilter

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-governance"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.get(
    "/governance",
    response_model=OrganizationGovernanceResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_governance_route(
    filters: Annotated[ConsoleGovernanceWorkspaceFilter, Query()],
) -> OrganizationGovernanceResponse:
    """Load read-only organization governance state for one workspace."""
    result = ConsoleGovernanceApplication().read_governance(workspace_id=filters.workspace_id)
    return result
