"""Typed HTTP entrypoints for 2-tier Organization Collaboration launch and inspection."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.database.console_db_engine import ConsoleDatabase
from app.orchestration.application.organization_collab.organization_collab_app import (
    OrganizationCollabApplication,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
    build_idempotent_replay_responses,
)
from app.orchestration.schema.organization_collab.orchestration_organization_collab_request_schema import (
    OrganizationCollabLaunchRequest,
)
from app.orchestration.schema.organization_collab.orchestration_organization_collab_schema import (
    DeleteOrganizationCollabResponse,
    OrganizationCollabInspectionResponse,
    OrganizationCollabListResponse,
)
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.filter_module.orchestration_filter import OrganizationCollabListFilter
from app.shared.types.http_types import (
    ResponseModelDefinition,
    ResponseModels,
    build_response_models,
    merge_response_models,
)
from app.shared.utils.query_validation import checked_query_filter

router = APIRouter(
    prefix="/organizations/{organization_id}/collaborations",
    tags=["orchestration-organization-collaboration"],
    route_class=DishkaRoute,
)

_LAUNCH_COLLAB_RESPONSES: ResponseModels = merge_response_models(
    build_idempotent_replay_responses(
        model=OrganizationCollabInspectionResponse,
    ),
    build_response_models(
        definitions=(
            ResponseModelDefinition(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                model=OrchestrationBackendErrorResponse,
            ),
        )
    ),
)


@router.post(
    "/launch",
    response_model=OrganizationCollabInspectionResponse | OrchestrationBackendErrorResponse,
    responses=_LAUNCH_COLLAB_RESPONSES,
    status_code=status.HTTP_201_CREATED,
)
async def launch_organization_collaboration_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    payload: OrganizationCollabLaunchRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
    database: FromDishka[ConsoleDatabase],
    runner_calling: FromDishka[RunnerCalling],
) -> OrganizationCollabInspectionResponse | OrchestrationBackendErrorResponse:
    """Launch or replay a 2-tier Organization collaboration session with R2 MCP injection.

    Args:
        organization_id: Canonical Organization UUID from the path.
        payload: Strict 2-tier collaboration launch request.
        response: HTTP response carrying the upstream status code.
        calling: Request-scoped authenticated Orchestration caller.
        database: Application-scoped ConsoleDatabase owner for R2 MCP catalog lookup.
        runner_calling: Pooled heterarchy-runner caller for best-effort MCP sync.
    Return:
        Typed collaboration inspection response or backend rejection.
    """
    outcome = await OrganizationCollabApplication(calling=calling).launch_collaboration(
        organization_id=organization_id,
        request=payload,
        database=database,
        runner_calling=runner_calling,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationCollabInspectionResponse,
        workspace_id=payload.workspace_id,
    )
    return result


@router.get(
    "",
    response_model=OrganizationCollabListResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def list_organization_collaborations_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    request: Request,
    response: Response,
    filters: Annotated[OrganizationCollabListFilter, Depends()],
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationCollabListResponse | OrchestrationBackendErrorResponse:
    """List bounded 2-tier collaboration sessions for one Organization.

    Args:
        organization_id: Canonical Organization UUID from the path.
        request: Incoming HTTP request used to enforce query key multiplicity.
        response: HTTP response carrying the upstream status code.
        filters: Optional bounded limit query filter.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed collaboration session list or backend rejection.
    """
    checked_filters = checked_query_filter(request=request, filters=filters)
    outcome = await OrganizationCollabApplication(calling=calling).list_collaborations(
        organization_id=organization_id,
        filters=checked_filters,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationCollabListResponse,
        workspace_id=None,
    )
    return result


@router.get(
    "/{collab_session_id}",
    response_model=OrganizationCollabInspectionResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def inspect_organization_collaboration_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    collab_session_id: NonNilCanonicalOrganizationUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> OrganizationCollabInspectionResponse | OrchestrationBackendErrorResponse:
    """Read one 2-tier Organization collaboration session with child runs, packets, and receipts.

    Args:
        organization_id: Canonical Organization UUID from the path.
        collab_session_id: Canonical collaboration session UUID from the path.
        response: HTTP response carrying the upstream status code.
        calling: Request-scoped authenticated Orchestration caller.
    Return:
        Typed collaboration inspection response or backend rejection.
    """
    outcome = await OrganizationCollabApplication(calling=calling).inspect_collaboration(
        organization_id=organization_id,
        collab_session_id=collab_session_id,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=OrganizationCollabInspectionResponse,
        workspace_id=None,
    )
    return result


@router.delete(
    "/{collab_session_id}",
    response_model=DeleteOrganizationCollabResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
    status_code=status.HTTP_200_OK,
)
async def delete_organization_collaboration_route(
    organization_id: NonNilCanonicalOrganizationUUID,
    collab_session_id: NonNilCanonicalOrganizationUUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
    session: FromDishka[AsyncSession],
) -> DeleteOrganizationCollabResponse | OrchestrationBackendErrorResponse:
    """Authoritatively hard-delete one 2-tier collaboration session and clean Console metadata.

    Args:
        organization_id: Canonical Organization UUID from the path.
        collab_session_id: Canonical collaboration session UUID from the path.
        response: HTTP response carrying the upstream status code.
        calling: Request-scoped authenticated Orchestration caller.
        session: Request-scoped Console database session for child DAG-run metadata cleanup.
    Return:
        Typed collaboration hard-delete receipt or backend rejection.
    """
    outcome = await OrganizationCollabApplication(calling=calling).delete_collaboration(
        organization_id=organization_id,
        collab_session_id=collab_session_id,
        session=session,
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=DeleteOrganizationCollabResponse,
        workspace_id=None,
    )
    return result
