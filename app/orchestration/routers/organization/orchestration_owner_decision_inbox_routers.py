"""Typed HTTP entrypoint for the global owner decision Inbox (G6)."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Response, status

from app.console.database.console_db_engine import ConsoleDatabase
from app.orchestration.application.organization.organization_owner_decision_inbox_app import (
    read_owner_decision_inbox,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.organization.orchestration_owner_decision_inbox_schema import (
    OwnerDecisionInboxResponse,
)
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

router = APIRouter(
    tags=["orchestration-owner-decision-inbox"],
    route_class=DishkaRoute,
)


@router.get(
    "/owner-decisions",
    response_model=OwnerDecisionInboxResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_owner_decision_inbox_route(
    response: Response,
    database: FromDishka[ConsoleDatabase],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> OwnerDecisionInboxResponse | OrchestrationBackendErrorResponse:
    """Read all OPEN governance owner decisions joined with Console projects and schedule attention.

    Args:
        response: FastAPI response carrying the upstream status code.
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        Joined G6 inbox response or backend-owned error response.
    """
    outcome = await read_owner_decision_inbox(
        database=database,
        orchestration_calling=orchestration_calling,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OwnerDecisionInboxResponse,
        workspace_id=None,
    )
    return result
