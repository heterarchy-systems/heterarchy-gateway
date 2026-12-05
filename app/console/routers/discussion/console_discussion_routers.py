"""HTTP routes passing Discussion Arena harness and session lifecycle to Orchestration."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_discussion_app import ConsoleDiscussionApplication
from app.console.application.console_discussion_relay import open_discussion_stream_response
from app.console.application.notifications.console_notification_reconciler import (
    ConsoleNotificationReconciler,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.discussion.console_discussion_harness_schema import (
    DiscussionHarnessResponse,
)
from app.console.schema.discussion.console_discussion_schema import (
    CreateDiscussionRequest,
    DiscussionDeleteResponse,
    DiscussionInterventionRequest,
    DiscussionListResponse,
    DiscussionSessionResponse,
    UpdateDiscussionRequest,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.console.utils.notification_recovery_utils import extract_recipient_id_from_headers
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.orchestration_event_calling import OrchestrationEventCalling
from app.shared.filter_module.console_filter import (
    DiscussionHarnessPresetFilter,
    DiscussionListWorkspaceFilter,
)
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.types.http_types import build_sse_stream_responses

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-discussion"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


def _discussion_recipient_context(*, request: Request) -> tuple[str | None, str | None]:
    """Extract recipient scope and explicit caller authorization from Discussion HTTP requests.

    Args:
        request: Incoming FastAPI HTTP request.
    Return:
        Tuple ``(recipient_id, explicit_authorization)``.
    """
    orch_auth = request.headers.get("x-orchestration-authorization")
    bearer_auth = request.headers.get("authorization")
    recipient_id = extract_recipient_id_from_headers(
        orchestration_authorization=orch_auth,
        authorization=bearer_auth,
    )
    raw = orch_auth if orch_auth is not None and orch_auth.strip() else bearer_auth
    cleaned_auth = raw.strip() if raw is not None and raw.strip() else None
    pair = (recipient_id, cleaned_auth)
    return pair


@router.get(
    "/discussion/harness",
    response_model=DiscussionHarnessResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_discussion_harness_route(
    filters: Annotated[DiscussionHarnessPresetFilter, Query()],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DiscussionHarnessResponse:
    """Serve the Discussion Arena harness template from Orchestration SSOT."""
    result = await ConsoleDiscussionApplication(
        orchestration_calling=orchestration_calling
    ).read_harness(preset=filters.preset)
    return result


@router.get(
    "/discussions",
    response_model=DiscussionListResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_discussions_route(
    filters: Annotated[DiscussionListWorkspaceFilter, Query()],
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DiscussionListResponse:
    """List persisted Discussion Arena sessions owned by Orchestration."""
    result = await ConsoleDiscussionApplication(
        orchestration_calling=orchestration_calling
    ).list_sessions(workspace_id=filters.workspace_id)
    return result


@router.post(
    "/discussions",
    response_model=DiscussionSessionResponse,
    status_code=status.HTTP_201_CREATED,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def create_discussion_route(
    request: Request,
    payload: CreateDiscussionRequest,
    orchestration_calling: FromDishka[OrchestrationCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    session: FromDishka[AsyncSession],
    reconciler: FromDishka[ConsoleNotificationReconciler],
) -> DiscussionSessionResponse:
    """Create and launch a Discussion Arena session in Orchestration."""
    recipient_id, explicit_auth = _discussion_recipient_context(request=request)
    reconciler.register_recipient(recipient_id=recipient_id, authorization=explicit_auth)
    result = await ConsoleDiscussionApplication(
        orchestration_calling=orchestration_calling
    ).create_session(
        request=payload,
        global_skill_roots=tuple(runtime_settings.global_skill_roots),
        plugin_skill_roots=tuple(runtime_settings.plugin_skill_roots),
        session=session,
    )
    return result


@router.get(
    "/discussions/{session_id}",
    response_model=DiscussionSessionResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_discussion_route(
    session_id: str,
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DiscussionSessionResponse:
    """Read durable and live state for one Discussion Arena session."""
    result = await ConsoleDiscussionApplication(
        orchestration_calling=orchestration_calling
    ).read_session(session_id=session_id)
    return result


@router.patch(
    "/discussions/{session_id}",
    response_model=DiscussionSessionResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def update_discussion_route(
    session_id: str,
    payload: UpdateDiscussionRequest,
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DiscussionSessionResponse:
    """Update title or favorite status on an Orchestration Discussion session."""
    result = await ConsoleDiscussionApplication(
        orchestration_calling=orchestration_calling
    ).update_session(session_id=session_id, request=payload)
    return result


@router.delete(
    "/discussions/{session_id}",
    response_model=DiscussionDeleteResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_discussion_route(
    session_id: str,
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DiscussionDeleteResponse:
    """Cancel if active and delete one Discussion session in Orchestration."""
    result = await ConsoleDiscussionApplication(
        orchestration_calling=orchestration_calling
    ).delete_session(session_id=session_id)
    return result


@router.post(
    "/discussions/{session_id}/interventions",
    response_model=DiscussionSessionResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def submit_discussion_intervention_route(
    session_id: str,
    payload: DiscussionInterventionRequest,
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DiscussionSessionResponse:
    """Submit mid-run steering or post-conclusion follow-up to Orchestration."""
    result = await ConsoleDiscussionApplication(
        orchestration_calling=orchestration_calling
    ).submit_intervention(session_id=session_id, request=payload)
    return result


@router.post(
    "/discussions/{session_id}/stop",
    response_model=DiscussionSessionResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def stop_discussion_route(
    session_id: str,
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DiscussionSessionResponse:
    """Explicitly stop an active Orchestration Discussion session."""
    result = await ConsoleDiscussionApplication(
        orchestration_calling=orchestration_calling
    ).stop_session(session_id=session_id)
    return result


@router.get(
    "/discussions/{session_id}/stream",
    response_class=StreamingResponse,
    status_code=status.HTTP_200_OK,
    responses=build_sse_stream_responses(
        description="SSE stream forwarding Discussion Arena snapshots, live CLI events, and done marker.",
        error_responses=CONSOLE_ERROR_RESPONSES,
    ),
)
async def stream_discussion_route(
    request: Request,
    session_id: str,
    event_calling: FromDishka[OrchestrationEventCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
    reconciler: FromDishka[ConsoleNotificationReconciler],
) -> StreamingResponse:
    """Pass through the live Orchestration Discussion Arena SSE stream."""
    recipient_id, explicit_auth = _discussion_recipient_context(request=request)
    reconciler.register_recipient(recipient_id=recipient_id, authorization=explicit_auth)

    async def _on_done() -> None:
        await reconciler.reconcile_session_now(
            session_id=session_id,
            orchestration_calling=orchestration_calling,
            recipient_id=recipient_id,
            authorization=explicit_auth,
            is_missed_recovery=False,
        )

    result = await open_discussion_stream_response(
        calling=event_calling,
        session_id=session_id,
        on_done=_on_done,
    )
    return result
