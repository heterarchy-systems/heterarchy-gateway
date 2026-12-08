"""Application service forwarding Console Discussion Arena lifecycle to Orchestration."""

import asyncio

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.runtime.console_runtime_settings_app import (
    assert_cli_providers_enabled,
)
from app.console.exceptions.console_exceptions import console_invalid_error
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
from app.console.utils.discussion_payload_utils import (
    active_discussion_model_debater_count,
    collect_discussion_providers,
    forward_orchestration_json,
    normalize_discussion_harness_payload,
    normalize_discussion_list_payload,
    normalize_discussion_session_payload,
    validate_and_serialize_discussion_models,
    validate_and_serialize_discussion_participants,
    validate_discussion_call_budget,
    validate_discussion_path_segment,
)
from app.console.utils.discussion_skill_utils import (
    collect_create_workspace_ids,
    preload_console_project_paths,
    resolve_create_discussion_skills_sync,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.types.base_types import JsonValue


def validate_discussion_session_segment(*, session_id: str) -> str:
    """Validate and URL-encode a Discussion session path segment cleanly.

    Args:
        session_id: Raw path parameter supplied by the caller.
    Return:
        Validated URL-escaped session identifier.
    """
    result = validate_discussion_path_segment(raw_id=session_id, label="session")
    return result


async def _build_create_discussion_body(
    *,
    request: CreateDiscussionRequest,
    global_skill_roots: tuple[str, ...],
    plugin_skill_roots: tuple[str, ...],
    session: AsyncSession | None,
) -> dict[str, JsonValue]:
    """Validate roster, 2N+3 call budget, and per-seat skills before upstream creation.

    Args:
        request: Validated discussion creation request.
        global_skill_roots: Configured global skill directories from GatewayRuntimeSettings.
        plugin_skill_roots: Configured plugin skill directories from GatewayRuntimeSettings.
        session: Optional request-scoped Console DB session for workspaceId resolution.
    Return:
        Canonical JSON body ready for Orchestration POST /v1/discussions.
    """
    if request.models is None and request.participants is None:
        raise console_invalid_error(
            message="CreateDiscussionRequest must supply either participants or models."
        )
    if session is not None:
        await assert_cli_providers_enabled(
            session=session,
            providers=collect_discussion_providers(
                models=request.models,
                participants=request.participants,
            ),
        )
    raw_body: dict[str, JsonValue] = dict(
        request.model_dump(mode="json", by_alias=True, exclude_none=True)
    )
    if request.models is not None:
        raw_body["models"] = validate_and_serialize_discussion_models(models=request.models)
        if request.participants is None and request.models.c is None:
            raw_body.pop("round1Mode", None)
    if request.participants is not None:
        raw_body["participants"] = validate_and_serialize_discussion_participants(
            participants=request.participants
        )
        debater_count = sum(1 for seat in request.participants if str(seat.role) != "moderator")
    elif request.models is not None:
        debater_count = active_discussion_model_debater_count(models=request.models)
    else:
        debater_count = 2

    validate_discussion_call_budget(
        debater_count=debater_count,
        total_call_budget=request.total_call_budget,
    )

    console_project_paths = await preload_console_project_paths(
        session=session,
        workspace_ids=collect_create_workspace_ids(request=request),
    )
    skills_outcome = await asyncio.to_thread(
        resolve_create_discussion_skills_sync,
        request=request,
        global_skill_roots=global_skill_roots,
        plugin_skill_roots=plugin_skill_roots,
        console_project_paths=console_project_paths,
    )
    raw_body["attachedSkills"] = skills_outcome.room_attached_skills
    raw_body["skillInstructions"] = skills_outcome.skill_instructions
    return raw_body


class ConsoleDiscussionApplication:
    """BFF application orchestrating Discussion Arena pass-through to Orchestration."""

    def __init__(self, *, orchestration_calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            orchestration_calling: Pooled caller carrying forwarded operator authorization.
        Return:
            None.
        """
        self._calling = orchestration_calling

    async def read_harness(self, *, preset: str | None) -> DiscussionHarnessResponse:
        """Fetch declarative Discussion Arena harness configuration from Orchestration.

        Args:
            preset: Optional harness preset slug query override.
        Return:
            Validated DiscussionHarnessResponse served directly from Orchestration SSOT.
        """
        params = {"preset": preset} if preset is not None else None
        result = await forward_orchestration_json(
            calling=self._calling,
            method="GET",
            path="/v1/discussion-harness",
            model=DiscussionHarnessResponse,
            expected_statuses=(status.HTTP_200_OK,),
            params=params,
            normalizer=lambda payload: normalize_discussion_harness_payload(payload=payload),
        )
        return result

    async def list_sessions(self, *, workspace_id: str | None) -> DiscussionListResponse:
        """List Discussion sessions persisted in Orchestration, optionally filtered by workspace.

        Args:
            workspace_id: Optional workspace scope identifier.
        Return:
            DiscussionListResponse ordered by latest activity.
        """
        params = {"workspaceId": workspace_id} if workspace_id is not None else None
        result = await forward_orchestration_json(
            calling=self._calling,
            method="GET",
            path="/v1/discussions",
            model=DiscussionListResponse,
            expected_statuses=(status.HTTP_200_OK,),
            params=params,
            normalizer=lambda payload: normalize_discussion_list_payload(payload=payload),
        )
        return result

    async def create_session(
        self,
        *,
        request: CreateDiscussionRequest,
        global_skill_roots: tuple[str, ...] = (),
        plugin_skill_roots: tuple[str, ...] = (),
        session: AsyncSession | None = None,
    ) -> DiscussionSessionResponse:
        """Resolve attached skill contents locally (fail-closed) and create an Orchestration Discussion.

        Args:
            request: Validated discussion creation request.
            global_skill_roots: Configured global skill directories from GatewayRuntimeSettings.
            plugin_skill_roots: Configured plugin skill directories from GatewayRuntimeSettings.
            session: Optional request-scoped Console DB session for workspaceId lookup.
        Return:
            Created DiscussionSessionResponse snapshot from Orchestration.
        """
        raw_body = await _build_create_discussion_body(
            request=request,
            global_skill_roots=global_skill_roots,
            plugin_skill_roots=plugin_skill_roots,
            session=session,
        )
        result = await forward_orchestration_json(
            calling=self._calling,
            method="POST",
            path="/v1/discussions",
            model=DiscussionSessionResponse,
            expected_statuses=(status.HTTP_201_CREATED, status.HTTP_200_OK),
            body=raw_body,
            normalizer=lambda payload: normalize_discussion_session_payload(payload=payload),
        )
        return result

    async def read_session(self, *, session_id: str) -> DiscussionSessionResponse:
        """Read complete durable and active state for one Discussion session.

        Args:
            session_id: Target Discussion session identifier.
        Return:
            DiscussionSessionResponse snapshot.
        """
        segment = validate_discussion_session_segment(session_id=session_id)
        result = await forward_orchestration_json(
            calling=self._calling,
            method="GET",
            path=f"/v1/discussions/{segment}",
            model=DiscussionSessionResponse,
            expected_statuses=(status.HTTP_200_OK,),
            normalizer=lambda payload: normalize_discussion_session_payload(payload=payload),
        )
        return result

    async def update_session(
        self,
        *,
        session_id: str,
        request: UpdateDiscussionRequest,
    ) -> DiscussionSessionResponse:
        """Update title, favorite status, or ADR receipt on an Orchestration Discussion session.

        Args:
            session_id: Target Discussion session identifier.
            request: Validated partial metadata update payload.
        Return:
            Updated DiscussionSessionResponse.
        """
        segment = validate_discussion_session_segment(session_id=session_id)
        body: dict[str, JsonValue] = dict(
            request.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        result = await forward_orchestration_json(
            calling=self._calling,
            method="PATCH",
            path=f"/v1/discussions/{segment}",
            model=DiscussionSessionResponse,
            expected_statuses=(status.HTTP_200_OK,),
            body=body,
            normalizer=lambda payload: normalize_discussion_session_payload(payload=payload),
        )
        return result

    async def delete_session(self, *, session_id: str) -> DiscussionDeleteResponse:
        """Delete one Discussion session and cancel it upstream if active.

        Args:
            session_id: Target Discussion session identifier.
        Return:
            DiscussionDeleteResponse confirming deletion.
        """
        segment = validate_discussion_session_segment(session_id=session_id)
        result = await forward_orchestration_json(
            calling=self._calling,
            method="DELETE",
            path=f"/v1/discussions/{segment}",
            model=DiscussionDeleteResponse,
            expected_statuses=(status.HTTP_200_OK,),
        )
        return result

    async def submit_intervention(
        self,
        *,
        session_id: str,
        request: DiscussionInterventionRequest,
    ) -> DiscussionSessionResponse:
        """Submit mid-run human steering or post-conclusion follow-up to Orchestration.

        Args:
            session_id: Target Discussion session identifier.
            request: Validated intervention text payload.
        Return:
            Updated DiscussionSessionResponse.
        """
        segment = validate_discussion_session_segment(session_id=session_id)
        body: dict[str, JsonValue] = dict(
            request.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        if not request.image_paths:
            body.pop("imagePaths", None)
        result = await forward_orchestration_json(
            calling=self._calling,
            method="POST",
            path=f"/v1/discussions/{segment}/interventions",
            model=DiscussionSessionResponse,
            expected_statuses=(status.HTTP_200_OK, status.HTTP_202_ACCEPTED),
            body=body,
            normalizer=lambda payload: normalize_discussion_session_payload(payload=payload),
        )
        return result

    async def stop_session(self, *, session_id: str) -> DiscussionSessionResponse:
        """Explicitly cancel a running Orchestration Discussion session.

        Args:
            session_id: Target Discussion session identifier.
        Return:
            Finalized DiscussionSessionResponse after cancellation.
        """
        segment = validate_discussion_session_segment(session_id=session_id)
        result = await forward_orchestration_json(
            calling=self._calling,
            method="POST",
            path=f"/v1/discussions/{segment}/stop",
            model=DiscussionSessionResponse,
            expected_statuses=(status.HTTP_200_OK,),
            body={},
            normalizer=lambda payload: normalize_discussion_session_payload(payload=payload),
        )
        return result
