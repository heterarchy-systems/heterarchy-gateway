"""Application service forwarding Discussion persona CRUD operations to Orchestration."""

from fastapi import status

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
from app.console.utils.discussion_request_validation_utils import (
    validate_and_serialize_moderator_prompt_upsert,
    validate_discussion_path_segment,
    validate_moderator_prompt_not_builtin,
)
from app.console.utils.discussion_response_normalize_utils import (
    normalize_discussion_persona_item_payload,
    normalize_discussion_persona_list_payload,
)
from app.console.utils.discussion_upstream_utils import forward_orchestration_json
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.types.base_types import JsonValue


class ConsoleDiscussionPersonaApplication:
    """BFF application orchestrating Discussion .toml persona CRUD via Orchestration."""

    def __init__(self, *, orchestration_calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            orchestration_calling: Pooled caller carrying forwarded operator authorization.
        Return:
            None.
        """
        self._calling = orchestration_calling

    async def list_personas(self) -> DiscussionPersonaListResponse:
        """List built-in and custom TOML Discussion personas from Orchestration.

        Args:
            None.
        Return:
            DiscussionPersonaListResponse containing ordered persona descriptors.
        """
        result = await forward_orchestration_json(
            calling=self._calling,
            method="GET",
            path="/v1/discussion-personas",
            model=DiscussionPersonaListResponse,
            expected_statuses=(status.HTTP_200_OK,),
            normalizer=lambda payload: normalize_discussion_persona_list_payload(payload=payload),
            body=None,
            params=None,
        )
        return result

    async def upsert_persona(
        self,
        *,
        request: UpsertDiscussionPersonaRequest,
    ) -> DiscussionPersonaItem:
        """Validate and persist one custom .toml persona file via Orchestration.

        Args:
            request: Validated TOML persona upsert payload.
        Return:
            Persisted DiscussionPersonaItem returned by Orchestration.
        """
        body: dict[str, JsonValue] = dict(
            request.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        result = await forward_orchestration_json(
            calling=self._calling,
            method="POST",
            path="/v1/discussion-personas",
            model=DiscussionPersonaItem,
            expected_statuses=(status.HTTP_201_CREATED, status.HTTP_200_OK),
            body=body,
            normalizer=lambda payload: normalize_discussion_persona_item_payload(payload=payload),
            params=None,
        )
        return result

    async def delete_persona(self, *, persona_id: str) -> DiscussionPersonaDeleteResponse:
        """Delete one custom .toml persona file from Orchestration.

        Args:
            persona_id: Target persona identifier slug.
        Return:
            DiscussionPersonaDeleteResponse confirming removal.
        """
        segment = validate_discussion_path_segment(raw_id=persona_id, label="persona")
        result = await forward_orchestration_json(
            calling=self._calling,
            method="DELETE",
            path=f"/v1/discussion-personas/{segment}",
            model=DiscussionPersonaDeleteResponse,
            expected_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            normalizer=None,
        )
        return result

    async def list_moderator_prompts(self) -> ModeratorSystemPromptListResponse:
        """List built-in and custom Moderator system prompt protocols from Orchestration.

        Args:
            None.
        Return:
            ModeratorSystemPromptListResponse containing ordered protocol descriptors.
        """
        result = await forward_orchestration_json(
            calling=self._calling,
            method="GET",
            path="/v1/discussion-moderator-prompts",
            model=ModeratorSystemPromptListResponse,
            expected_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            normalizer=None,
        )
        return result

    async def upsert_moderator_prompt(
        self,
        *,
        request: UpsertModeratorSystemPromptRequest,
    ) -> ModeratorSystemPromptItem:
        """Validate and persist one custom Moderator system prompt protocol via Orchestration.

        Args:
            request: Validated moderator prompt upsert payload.
        Return:
            Persisted ModeratorSystemPromptItem returned by Orchestration.
        """
        body = validate_and_serialize_moderator_prompt_upsert(request=request)
        result = await forward_orchestration_json(
            calling=self._calling,
            method="POST",
            path="/v1/discussion-moderator-prompts",
            model=ModeratorSystemPromptItem,
            expected_statuses=(status.HTTP_201_CREATED, status.HTTP_200_OK),
            body=body,
            params=None,
            normalizer=None,
        )
        return result

    async def delete_moderator_prompt(
        self, *, prompt_id: str
    ) -> ModeratorSystemPromptDeleteResponse:
        """Delete one custom Moderator system prompt protocol from Orchestration.

        Args:
            prompt_id: Target moderator prompt identifier slug.
        Return:
            ModeratorSystemPromptDeleteResponse confirming removal.
        """
        segment = validate_discussion_path_segment(
            raw_id=prompt_id, label="moderator system prompt"
        )
        validate_moderator_prompt_not_builtin(prompt_id=prompt_id)
        result = await forward_orchestration_json(
            calling=self._calling,
            method="DELETE",
            path=f"/v1/discussion-moderator-prompts/{segment}",
            model=ModeratorSystemPromptDeleteResponse,
            expected_statuses=(status.HTTP_200_OK,),
            body=None,
            params=None,
            normalizer=None,
        )
        return result
