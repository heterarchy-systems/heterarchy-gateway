"""HTTP routes for Discussion v2 resume, fork, handoff, ADR, and workspace citations."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Body, Depends, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_discussion_handoff_app import (
    ConsoleDiscussionHandoffApplication,
    submit_discussion_extension_decision,
    submit_discussion_schedule_handoff,
)
from app.console.application.console_discussion_relay import (
    open_discussion_plan_handoff_stream_response,
)
from app.console.application.discussion.console_autopilot_preflight_app import (
    evaluate_autopilot_preflight_coverage,
)
from app.console.application.notifications.console_notification_reconciler import (
    ConsoleNotificationReconciler,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.discussion.console_discussion_blueprint_schema import (
    AutopilotPreflightCoverageRequest,
    AutopilotPreflightCoverageResponse,
)
from app.console.schema.discussion.console_discussion_epoch_schema import (
    DiscussionExtensionDecisionRequest,
)
from app.console.schema.discussion.console_discussion_handoff_schema import (
    CommitDiscussionAdrRequest,
    CommitDiscussionAdrResponse,
    CreateDiscussionAdrDraftRequest,
    CreateDiscussionCompactionRequest,
    DiscussionAdrDraftResponse,
    DiscussionPlanHandoffResponse,
    DiscussionScheduleHandoffResponse,
    ForkDiscussionRequest,
    PlanDiscussionHandoffRequest,
    ReadDiscussionSourceSnippetRequest,
    ReadDiscussionSourceSnippetResponse,
    ResumeDiscussionRequest,
    ScheduleDiscussionHandoffRequest,
    VerifyDiscussionCitationsRequest,
    VerifyDiscussionCitationsResponse,
)
from app.console.schema.discussion.console_discussion_schema import DiscussionSessionResponse
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.console.utils.discussion_citation_utils import (
    read_workspace_source_snippet,
    verify_workspace_citations,
)
from app.console.utils.notification_recovery_utils import local_notification_recipient_id
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.orchestration_event_calling import OrchestrationEventCalling
from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionStatusEnum
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.types.http_types import build_sse_stream_responses

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-discussion"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.post(
    "/discussions/{session_id}/resume",
    response_model=DiscussionSessionResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def resume_discussion_route(
    session_id: str,
    orchestration_calling: FromDishka[OrchestrationCalling],
    session: FromDishka[AsyncSession],
    payload: Annotated[ResumeDiscussionRequest | None, Body()] = None,
) -> DiscussionSessionResponse:
    """Resume a halted or partial Discussion session with optional seat model swap."""
    resolved = payload if payload is not None else ResumeDiscussionRequest()
    result = await ConsoleDiscussionHandoffApplication(
        orchestration_calling=orchestration_calling
    ).resume_session(session_id=session_id, request=resolved, session=session)
    return result


@router.post(
    "/discussions/{session_id}/fork",
    response_model=DiscussionSessionResponse,
    status_code=status.HTTP_201_CREATED,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def fork_discussion_route(
    session_id: str,
    payload: ForkDiscussionRequest,
    orchestration_calling: FromDishka[OrchestrationCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
    session: FromDishka[AsyncSession],
) -> DiscussionSessionResponse:
    """Fork a Discussion session up to a turn cutoff into a new branch."""
    result = await ConsoleDiscussionHandoffApplication(
        orchestration_calling=orchestration_calling
    ).fork_session(
        session_id=session_id,
        request=payload,
        global_skill_roots=tuple(runtime_settings.global_skill_roots),
        plugin_skill_roots=tuple(runtime_settings.plugin_skill_roots),
        session=session,
    )
    return result


@router.post(
    "/discussions/{session_id}/plan-handoff",
    response_model=DiscussionPlanHandoffResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def plan_discussion_handoff_route(
    session_id: str,
    orchestration_calling: FromDishka[OrchestrationCalling],
    payload: Annotated[PlanDiscussionHandoffRequest | None, Body()] = None,
) -> DiscussionPlanHandoffResponse:
    """Synthesize an implementation execution plan prompt via Moderator."""
    resolved = payload if payload is not None else PlanDiscussionHandoffRequest()
    result = await ConsoleDiscussionHandoffApplication(
        orchestration_calling=orchestration_calling
    ).plan_handoff(session_id=session_id, request=resolved)
    return result


@router.post(
    "/discussions/{session_id}/plan-handoff/stream",
    response_class=StreamingResponse,
    status_code=status.HTTP_200_OK,
    responses=build_sse_stream_responses(
        description="SSE stream forwarding live Moderator planning progress and final handoff draft.",
        error_responses=CONSOLE_ERROR_RESPONSES,
    ),
)
async def stream_discussion_plan_handoff_route(
    session_id: str,
    event_calling: FromDishka[OrchestrationEventCalling],
    payload: Annotated[PlanDiscussionHandoffRequest | None, Body()] = None,
) -> StreamingResponse:
    """Pass through the live Orchestration Moderator planning SSE stream."""
    resolved = payload if payload is not None else PlanDiscussionHandoffRequest()
    result = await open_discussion_plan_handoff_stream_response(
        calling=event_calling,
        session_id=session_id,
        request=resolved,
    )
    return result


@router.post(
    "/discussions/{session_id}/schedule-handoff",
    response_model=DiscussionScheduleHandoffResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def schedule_discussion_handoff_route(
    session_id: str,
    orchestration_calling: FromDishka[OrchestrationCalling],
    payload: Annotated[ScheduleDiscussionHandoffRequest | None, Body()] = None,
) -> DiscussionScheduleHandoffResponse:
    """Synthesize an autonomous recurring or follow-up schedule draft via Moderator."""
    resolved = payload if payload is not None else ScheduleDiscussionHandoffRequest()
    result = await submit_discussion_schedule_handoff(
        calling=orchestration_calling,
        session_id=session_id,
        request=resolved,
    )
    return result


@router.post(
    "/discussions/{session_id}/adr-draft",
    response_model=DiscussionAdrDraftResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def create_discussion_adr_draft_route(
    session_id: str,
    orchestration_calling: FromDishka[OrchestrationCalling],
    payload: Annotated[CreateDiscussionAdrDraftRequest | None, Body()] = None,
) -> DiscussionAdrDraftResponse:
    """Author a reviewable ADR Markdown draft via Discussion Moderator."""
    resolved = payload if payload is not None else CreateDiscussionAdrDraftRequest()
    result = await ConsoleDiscussionHandoffApplication(
        orchestration_calling=orchestration_calling
    ).create_adr_draft(session_id=session_id, request=resolved)
    return result


@router.post(
    "/discussions/{session_id}/adr-commit",
    response_model=CommitDiscussionAdrResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def commit_discussion_adr_route(
    session_id: str,
    payload: CommitDiscussionAdrRequest,
    orchestration_calling: FromDishka[OrchestrationCalling],
    alexandria_calling: FromDishka[AlexandriaCalling],
) -> CommitDiscussionAdrResponse:
    """Commit a human-approved ADR to Alexandria and persist the receipt in Orchestration."""
    result = await ConsoleDiscussionHandoffApplication(
        orchestration_calling=orchestration_calling
    ).commit_adr(
        session_id=session_id,
        request=payload,
        alexandria_calling=alexandria_calling,
    )
    return result


@router.post(
    "/discussions/{session_id}/compactions",
    response_model=DiscussionSessionResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def create_discussion_compaction_route(
    session_id: str,
    orchestration_calling: FromDishka[OrchestrationCalling],
    payload: Annotated[CreateDiscussionCompactionRequest | None, Body()] = None,
) -> DiscussionSessionResponse:
    """Trigger a Moderator compaction synthesis pass on a Discussion session."""
    resolved = payload if payload is not None else CreateDiscussionCompactionRequest()
    result = await ConsoleDiscussionHandoffApplication(
        orchestration_calling=orchestration_calling
    ).create_compaction(session_id=session_id, request=resolved)
    return result


@router.post(
    "/discussions/{session_id}/extension-decision",
    response_model=DiscussionSessionResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def extension_decision_discussion_route(
    request: Request,
    session_id: str,
    payload: DiscussionExtensionDecisionRequest,
    orchestration_calling: FromDishka[OrchestrationCalling],
    reconciler: FromDishka[ConsoleNotificationReconciler],
) -> DiscussionSessionResponse:
    """Approve or decline extra Discussion rounds after an unresolved maxRounds cap."""
    result = await submit_discussion_extension_decision(
        calling=orchestration_calling,
        session_id=session_id,
        request=payload,
    )
    if result.status == DiscussionStatusEnum.COMPLETED and result.latest_completion is not None:
        orch_auth = request.headers.get("x-orchestration-authorization")
        bearer_auth = request.headers.get("authorization")
        recipient_id = local_notification_recipient_id()
        raw_auth = orch_auth if orch_auth is not None and orch_auth.strip() else bearer_auth
        cleaned_auth = raw_auth.strip() if raw_auth is not None and raw_auth.strip() else None
        await reconciler.reconcile_session_now(
            session_id=session_id,
            orchestration_calling=orchestration_calling,
            recipient_id=recipient_id,
            authorization=cleaned_auth,
            is_missed_recovery=False,
        )
    return result


@router.post(
    "/discussion/verify-citations",
    response_model=VerifyDiscussionCitationsResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
def verify_discussion_citations_route(
    payload: VerifyDiscussionCitationsRequest,
) -> VerifyDiscussionCitationsResponse:
    """Verify cited file paths and URLs within the active workspace root."""
    result = verify_workspace_citations(
        workspace_path=payload.workspace_path,
        targets=payload.targets,
    )
    return result


@router.post(
    "/discussion/source-snippet",
    response_model=ReadDiscussionSourceSnippetResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
def read_discussion_source_snippet_route(
    payload: ReadDiscussionSourceSnippetRequest,
) -> ReadDiscussionSourceSnippetResponse:
    """Read a bounded line-numbered UTF-8 preview window from a cited workspace file."""
    result = read_workspace_source_snippet(
        workspace_path=payload.workspace_path,
        relative_path=payload.relative_path,
        start_line=payload.start_line,
        end_line=payload.end_line,
    )
    return result


@router.post(
    "/autopilot/preflight-coverage",
    response_model=AutopilotPreflightCoverageResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
def evaluate_autopilot_preflight_coverage_route(
    payload: AutopilotPreflightCoverageRequest,
) -> AutopilotPreflightCoverageResponse:
    """Evaluate 3-axis goal coverage and compile structured DAG acceptance criteria.

    Args:
        payload: Operator goal prompt, optional explicit criteria, and interview answers.
    Return:
        AutopilotPreflightCoverageResponse indicating readiness, missing questions, and criteria.
    """
    result = evaluate_autopilot_preflight_coverage(request=payload)
    return result
