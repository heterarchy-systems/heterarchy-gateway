"""Typed Profile HTTP contracts backed by Orchestration."""

from typing import Annotated
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Request, Response, status

from app.orchestration.application.profile_app import ProfileApplication
from app.orchestration.exceptions.orchestration_exceptions import (
    ORCHESTRATION_ERROR_RESPONSES,
    OrchestrationBackendErrorResponse,
    build_idempotent_replay_responses,
)
from app.orchestration.schema.profile.orchestration_profile_schema import (
    CreateProfileRequest,
    ProfileCreateResponse,
    ProfileLifecycleRequest,
    ProfileListResponse,
    ProfileMutationResponse,
    ProfileResponse,
    UpdateProfileConfigRequest,
)
from app.orchestration.utils.orchestration_route_utils import orchestration_http_response
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.orchestration_filter import ProfileListFilter
from app.shared.utils.query_validation import checked_query_filter

router = APIRouter(
    prefix="/profiles",
    tags=["orchestration-profile"],
    route_class=DishkaRoute,
)


@router.post(
    "",
    response_model=ProfileCreateResponse | OrchestrationBackendErrorResponse,
    status_code=status.HTTP_201_CREATED,
    responses=build_idempotent_replay_responses(model=ProfileCreateResponse),
)
async def create_profile_route(
    payload: CreateProfileRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> ProfileCreateResponse | OrchestrationBackendErrorResponse:
    """Create or idempotently replay an Agent Profile.

    Args:
        payload: Strictly validated Profile creation command.
        response: FastAPI response carrying the upstream status code.
        calling: Request-scoped Orchestration caller.
    Return:
        Typed Profile creation outcome or declared backend error.
    """
    outcome = await ProfileApplication(orchestration_calling=calling).create_profile(
        request=payload
    )
    result = orchestration_http_response(
        outcome=outcome, response=response, response_model=ProfileCreateResponse, workspace_id=None
    )
    return result


@router.get(
    "",
    response_model=ProfileListResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def list_profiles_route(
    request: Request,
    filters: Annotated[ProfileListFilter, Query()],
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> ProfileListResponse | OrchestrationBackendErrorResponse:
    """List bounded Agent Profiles from the Orchestration catalog.

    Args:
        request: Incoming HTTP request carrying the raw query multimap.
        filters: Validated bounded Profile list query parameters.
        response: FastAPI response carrying the upstream status code.
        calling: Request-scoped Orchestration caller.
    Return:
        Root-array Profile list or declared backend error.
    """
    query = checked_query_filter(request=request, filters=filters)
    outcome = await ProfileApplication(orchestration_calling=calling).fetch_profiles(filters=query)
    result = orchestration_http_response(
        outcome=outcome, response=response, response_model=ProfileListResponse, workspace_id=None
    )
    return result


@router.get(
    "/{profile_id}",
    response_model=ProfileResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def fetch_profile_route(
    profile_id: UUID,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> ProfileResponse | OrchestrationBackendErrorResponse:
    """Fetch one authoritative Agent Profile by its exact UUID.

    Args:
        profile_id: Agent Profile UUID selected by the public route.
        response: FastAPI response carrying the upstream status code.
        calling: Request-scoped Orchestration caller.
    Return:
        Typed Agent Profile readback or declared backend error.
    """
    outcome = await ProfileApplication(orchestration_calling=calling).fetch_profile(
        profile_id=profile_id
    )
    result = orchestration_http_response(
        outcome=outcome, response=response, response_model=ProfileResponse, workspace_id=None
    )
    return result


@router.put(
    "/{profile_id}/configuration",
    response_model=ProfileMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def update_profile_configuration_route(
    profile_id: UUID,
    payload: UpdateProfileConfigRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> ProfileMutationResponse | OrchestrationBackendErrorResponse:
    """Replace mutable Agent Profile configuration at an expected revision.

    Args:
        profile_id: Agent Profile UUID selected by the public route.
        payload: Strictly validated Profile configuration update.
        response: FastAPI response carrying the upstream status code.
        calling: Request-scoped Orchestration caller.
    Return:
        Typed Profile mutation receipt or declared backend error.
    """
    outcome = await ProfileApplication(orchestration_calling=calling).update_profile_config(
        profile_id=profile_id, request=payload
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=ProfileMutationResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/{profile_id}/disable",
    response_model=ProfileMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def disable_profile_route(
    profile_id: UUID,
    payload: ProfileLifecycleRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> ProfileMutationResponse | OrchestrationBackendErrorResponse:
    """Disable an Agent Profile at an expected revision.

    Args:
        profile_id: Agent Profile UUID selected by the public route.
        payload: Strictly validated Profile lifecycle command.
        response: FastAPI response carrying the upstream status code.
        calling: Request-scoped Orchestration caller.
    Return:
        Typed Profile mutation receipt or declared backend error.
    """
    outcome = await ProfileApplication(orchestration_calling=calling).disable_profile(
        profile_id=profile_id, request=payload
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=ProfileMutationResponse,
        workspace_id=None,
    )
    return result


@router.post(
    "/{profile_id}/retire",
    response_model=ProfileMutationResponse | OrchestrationBackendErrorResponse,
    responses=ORCHESTRATION_ERROR_RESPONSES,
)
async def retire_profile_route(
    profile_id: UUID,
    payload: ProfileLifecycleRequest,
    response: Response,
    calling: FromDishka[OrchestrationCalling],
) -> ProfileMutationResponse | OrchestrationBackendErrorResponse:
    """Retire an Agent Profile at an expected revision.

    Args:
        profile_id: Agent Profile UUID selected by the public route.
        payload: Strictly validated Profile lifecycle command.
        response: FastAPI response carrying the upstream status code.
        calling: Request-scoped Orchestration caller.
    Return:
        Typed Profile mutation receipt or declared backend error.
    """
    outcome = await ProfileApplication(orchestration_calling=calling).retire_profile(
        profile_id=profile_id, request=payload
    )
    result = orchestration_http_response(
        outcome=outcome,
        response=response,
        response_model=ProfileMutationResponse,
        workspace_id=None,
    )
    return result
