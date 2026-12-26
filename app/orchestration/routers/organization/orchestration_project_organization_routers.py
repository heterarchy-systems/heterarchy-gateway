"""Typed HTTP entrypoints for the one native Organization that lives inside a Console project."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Response, status

from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_project_organization_app import (
    create_project_organization,
    read_project_organization,
    read_project_organizations,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.orchestration.application.organization.organization_situation_board_app import (
    read_project_situation_board,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.organization.orchestration_native_organization_request_schema import (
    OrganizationCreateRequest,
)
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationCreateResponse,
    ProjectOrganizationResponse,
    ProjectOrganizationsResponse,
)
from app.orchestration.schema.organization.orchestration_situation_board_schema import (
    ProjectSituationBoardResponse,
)
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

router = APIRouter(
    prefix="/projects",
    tags=["orchestration-project-organization"],
    route_class=DishkaRoute,
)


@router.get(
    "/{project_id}/organization",
    response_model=ProjectOrganizationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_project_organization_route(
    project_id: str,
    response: Response,
    database: FromDishka[ConsoleDatabase],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ProjectOrganizationResponse | OrchestrationBackendErrorResponse:
    """Read the project's ACTIVE Organization and its activity, or none."""
    outcome = await read_project_organization(
        database=database,
        orchestration_calling=orchestration_calling,
        project_id=project_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=ProjectOrganizationResponse,
        workspace_id=None,
    )
    return result


@router.get(
    "/{project_id}/organizations",
    response_model=ProjectOrganizationsResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_project_organizations_route(
    project_id: str,
    response: Response,
    database: FromDishka[ConsoleDatabase],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ProjectOrganizationsResponse | OrchestrationBackendErrorResponse:
    """Read all ACTIVE Organizations of one Console project ordered newest first."""
    outcome = await read_project_organizations(
        database=database,
        orchestration_calling=orchestration_calling,
        project_id=project_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=ProjectOrganizationsResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/{project_id}/organization/create",
    response_model=OrganizationCreateResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_organization_route(
    project_id: str,
    payload: OrganizationCreateRequest,
    response: Response,
    database: FromDishka[ConsoleDatabase],
    lock_registry: FromDishka[KeyedProjectLockRegistry],
    forge_calling: FromDishka[ForgeCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> OrganizationCreateResponse | OrchestrationBackendErrorResponse:
    """Provision the project's scope and create (or replay) its Organization by requestId."""
    outcome = await create_project_organization(
        database=database,
        lock_registry=lock_registry,
        forge_calling=forge_calling,
        orchestration_calling=orchestration_calling,
        project_id=project_id,
        request=payload,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationCreateResponse,
        workspace_id=None,
    )
    return result


@router.get(
    "/{project_id}/situation-board",
    response_model=ProjectSituationBoardResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def fetch_project_situation_board_route(
    project_id: str,
    response: Response,
    database: FromDishka[ConsoleDatabase],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ProjectSituationBoardResponse | OrchestrationBackendErrorResponse:
    """Read the project's Situation Board merging Orchestration B7 and Console schedules."""
    outcome = await read_project_situation_board(
        database=database,
        orchestration_calling=orchestration_calling,
        project_id=project_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=ProjectSituationBoardResponse,
        workspace_id=None,
    )
    return result
