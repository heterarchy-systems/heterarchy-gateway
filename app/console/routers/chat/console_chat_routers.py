"""HTTP route entry points for Console conversational CLI chat and thread history."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_chat_app import (
    ConsoleChatHistoryApplication,
    ConsoleChatTurnApplication,
)
from app.console.application.console_chat_stream_app import ConsoleChatStreamApplication
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.chat.console_chat_schema import (
    ConsoleChatDeleteResponse,
    ConsoleChatHistoryResponse,
    ConsoleChatRequest,
    ConsoleChatResponse,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.api_calling_box.runner_stream_calling import RunnerStreamCalling
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.types.http_types import build_sse_stream_responses

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-chat"],
    route_class=DishkaRoute,
)


@router.post(
    "/chat",
    response_model=ConsoleChatResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def console_chat_route(
    payload: ConsoleChatRequest,
    request: Request,
    database: FromDishka[ConsoleDatabase],
    runner_calling: FromDishka[RunnerCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
) -> ConsoleChatResponse:
    """Execute one local CLI chat turn via heterarchy-runner and persist its messages."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleChatTurnApplication(
        database=database,
        runner_calling=runner_calling,
        runner_url=runtime_settings.runner_url,
        default_http_timeout_seconds=runtime_settings.http_timeout_seconds,
        orchestration_calling=orchestration_calling,
    ).run_turn(request=payload)
    return result


@router.post(
    "/chat/stream",
    response_class=StreamingResponse,
    status_code=status.HTTP_200_OK,
    responses=build_sse_stream_responses(
        description="SSE stream of live CLI chat thoughts, deltas, and completion.",
        error_responses=CONSOLE_ERROR_RESPONSES,
    ),
)
async def console_chat_stream_route(
    payload: ConsoleChatRequest,
    request: Request,
    database: FromDishka[ConsoleDatabase],
    runner_calling: FromDishka[RunnerCalling],
    runner_stream_calling: FromDishka[RunnerStreamCalling],
    orchestration_calling: FromDishka[OrchestrationCalling],
    runtime_settings: FromDishka[GatewayRuntimeSettings],
) -> StreamingResponse:
    """Stream live Runner CLI events over SSE and emit the persisted final chat turn."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleChatStreamApplication(
        database=database,
        runner_calling=runner_calling,
        runner_stream_calling=runner_stream_calling,
        runner_url=runtime_settings.runner_url,
        orchestration_calling=orchestration_calling,
    ).stream_turn(request=payload)
    return result


@router.get(
    "/chat/{thread_id}",
    response_model=ConsoleChatHistoryResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def console_chat_history_route(
    thread_id: str,
    request: Request,
    session: FromDishka[AsyncSession],
) -> ConsoleChatHistoryResponse:
    """Load persisted chronological messages for one console chat thread."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleChatHistoryApplication(session=session).read_history(thread_id=thread_id)
    return result


@router.delete(
    "/chat/{thread_id}",
    response_model=ConsoleChatDeleteResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_console_chat_thread_route(
    thread_id: str,
    request: Request,
    session: FromDishka[AsyncSession],
) -> ConsoleChatDeleteResponse:
    """Delete all persisted messages belonging to one console chat thread."""
    ensure_local_cli_chat_request(request=request)
    result = await ConsoleChatHistoryApplication(session=session).delete_history(
        thread_id=thread_id
    )
    return result
