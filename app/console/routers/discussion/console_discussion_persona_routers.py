"""HTTP routes for Discussion Arena .toml persona registry CRUD."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, status

from app.console.application.console_discussion_persona_app import (
    ConsoleDiscussionPersonaApplication,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.discussion.console_discussion_persona_schema import (
    DiscussionPersonaDeleteResponse,
    DiscussionPersonaItem,
    DiscussionPersonaListResponse,
    ModeratorSystemPromptDeleteResponse,
    ModeratorSystemPromptItem,
    ModeratorSystemPromptListResponse,
    UpsertDiscussionPersonaRequest,
    UpsertModeratorSystemPromptRequest,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-discussion"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.get(
    "/discussion/personas",
    response_model=DiscussionPersonaListResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_discussion_personas_route(
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DiscussionPersonaListResponse:
    """List built-in and custom TOML Discussion Arena personas."""
    result = await ConsoleDiscussionPersonaApplication(
        orchestration_calling=orchestration_calling
    ).list_personas()
    return result


@router.post(
    "/discussion/personas",
    response_model=DiscussionPersonaItem,
    status_code=status.HTTP_201_CREATED,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def upsert_discussion_persona_route(
    payload: UpsertDiscussionPersonaRequest,
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DiscussionPersonaItem:
    """Validate and save a custom .toml Discussion persona via Orchestration."""
    result = await ConsoleDiscussionPersonaApplication(
        orchestration_calling=orchestration_calling
    ).upsert_persona(request=payload)
    return result


@router.delete(
    "/discussion/personas/{persona_id}",
    response_model=DiscussionPersonaDeleteResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_discussion_persona_route(
    persona_id: str,
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> DiscussionPersonaDeleteResponse:
    """Delete a custom .toml Discussion persona from Orchestration."""
    result = await ConsoleDiscussionPersonaApplication(
        orchestration_calling=orchestration_calling
    ).delete_persona(persona_id=persona_id)
    return result


@router.get(
    "/discussion/moderator-prompts",
    response_model=ModeratorSystemPromptListResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_discussion_moderator_prompts_route(
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ModeratorSystemPromptListResponse:
    """List built-in and custom Moderator system prompt protocols."""
    result = await ConsoleDiscussionPersonaApplication(
        orchestration_calling=orchestration_calling
    ).list_moderator_prompts()
    return result


@router.post(
    "/discussion/moderator-prompts",
    response_model=ModeratorSystemPromptItem,
    status_code=status.HTTP_201_CREATED,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def upsert_discussion_moderator_prompt_route(
    payload: UpsertModeratorSystemPromptRequest,
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ModeratorSystemPromptItem:
    """Validate and save a custom Moderator system prompt protocol via Orchestration."""
    result = await ConsoleDiscussionPersonaApplication(
        orchestration_calling=orchestration_calling
    ).upsert_moderator_prompt(request=payload)
    return result


@router.delete(
    "/discussion/moderator-prompts/{prompt_id}",
    response_model=ModeratorSystemPromptDeleteResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_discussion_moderator_prompt_route(
    prompt_id: str,
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ModeratorSystemPromptDeleteResponse:
    """Delete a custom Moderator system prompt protocol from Orchestration."""
    result = await ConsoleDiscussionPersonaApplication(
        orchestration_calling=orchestration_calling
    ).delete_moderator_prompt(prompt_id=prompt_id)
    return result
