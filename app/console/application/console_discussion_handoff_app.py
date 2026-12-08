"""Application service handling Discussion v2 resume, fork, plan-handoff, and ADR routes."""

import asyncio

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.runtime.console_runtime_settings_app import (
    assert_cli_providers_enabled,
)
from app.console.exceptions.console_exceptions import (
    console_bad_request_error,
    console_invalid_error,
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
    ResumeDiscussionRequest,
    ScheduleDiscussionHandoffRequest,
)
from app.console.schema.discussion.console_discussion_schema import (
    DiscussionAdrReceiptSchema,
    DiscussionSessionResponse,
)
from app.console.utils.discussion_payload_utils import (
    DISCUSSION_DEFAULT_EXCHANGE_POLICY,
    DISCUSSION_SYNTHESIS_EXCHANGE_POLICY,
    collect_discussion_providers,
    forward_orchestration_json,
    normalize_adr_vault_path,
    normalize_discussion_session_payload,
    upstream_error_from_exchange,
    validate_and_serialize_discussion_models,
    validate_and_serialize_discussion_participants,
    validate_discussion_path_segment,
    validate_discussion_response_model,
)
from app.console.utils.discussion_skill_utils import (
    collect_fork_workspace_ids,
    fork_requires_skill_or_scope_check,
    preload_console_project_paths,
    resolve_fork_discussion_skills_sync,
)
from app.console.utils.json_field_utils import as_json_object, optional_non_empty_str
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionBudgetEnum
from app.shared.types.base_types import JsonValue
from app.shared.types.upstream_exchange import UpstreamJsonExchange
from app.shared.utils.model_policy import is_retired_model


def _alexandria_error_from_exchange(*, exchange: UpstreamJsonExchange) -> BaseExcept:
    """Translate an unexpected Alexandria HTTP error into a sanitized BaseExcept.

    Args:
        exchange: Captured upstream HTTP status code and decoded JSON body.
    Return:
        Structured BaseExcept preserving Alexandria status and diagnostic message.
    """
    obj = as_json_object(value=exchange.payload) or {}
    code = optional_non_empty_str(value=obj.get("code")) or "ALEXANDRIA_REQUEST_FAILED"
    message = (
        optional_non_empty_str(value=obj.get("message"))
        or optional_non_empty_str(value=obj.get("detail"))
        or f"Alexandria ADR upsert failed with HTTP {exchange.status_code}"
    )
    retryable = exchange.status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR
    result = BaseExcept(
        status_code=exchange.status_code,
        code=code,
        message=message,
        retryable=retryable,
    )
    return result


def _extract_alexandria_adr_receipt(*, payload: JsonValue) -> DiscussionAdrReceiptSchema:
    """Extract and validate receipt fields from Alexandria ObsidianNoteWriteResponse.

    Args:
        payload: Decoded JSON response from POST /obsidian/notes/upsert.
    Return:
        Validated DiscussionAdrReceiptSchema recording persisted note metadata.
    """
    root = as_json_object(value=payload)
    note = as_json_object(value=root.get("note")) if root is not None else None
    if note is None:
        raise BaseExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="ALEXANDRIA_INVALID_PAYLOAD",
            message="Alexandria ADR upsert response did not include note metadata",
            retryable=False,
        )
    note_id = optional_non_empty_str(value=note.get("id"))
    note_path = optional_non_empty_str(value=note.get("path"))
    content_hash = optional_non_empty_str(value=note.get("content_hash"))
    wikilink = optional_non_empty_str(value=note.get("wikilink"))
    if note_id is None or note_path is None or content_hash is None or wikilink is None:
        raise BaseExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="ALEXANDRIA_INVALID_PAYLOAD",
            message="Alexandria ADR upsert response omitted required receipt fields",
            retryable=False,
        )
    result = DiscussionAdrReceiptSchema(
        noteId=note_id,
        path=note_path,
        contentHash=content_hash,
        wikilink=wikilink,
        savedAtMs=now_epoch_ms(),
    )
    return result


def _build_alexandria_upsert_body(
    *,
    session_id: str,
    request: CommitDiscussionAdrRequest,
) -> dict[str, JsonValue]:
    """Validate approved ADR inputs and construct the Alexandria upsert JSON body.

    Args:
        session_id: Validated raw Discussion session identifier.
        request: Human-approved ADR commit request payload.
    Return:
        JSON payload dictionary matching Alexandria POST /obsidian/notes/upsert.
    """
    if not request.human_approved or not request.approval_token.strip():
        raise console_bad_request_error(
            "Human approval is required before committing ADR to Alexandria"
        )
    clean_title = request.title.strip()
    clean_body = request.markdown_body.strip()
    if not clean_title or not clean_body:
        raise console_bad_request_error("ADR title and markdownBody must be non-empty")
    normalized_md_path = normalize_adr_vault_path(raw_path=request.path)
    clean_project = (
        request.project.strip() if request.project is not None and request.project.strip() else None
    )
    clean_tags: list[JsonValue] = [tag.strip() for tag in request.tags if tag.strip()]
    clean_token = request.approval_token.strip()
    return {
        "title": clean_title,
        "body": clean_body,
        "alexandria_type": "implementation_history",
        "match_by": "path",
        "path": normalized_md_path,
        "project": clean_project,
        "tags": clean_tags,
        "status": "active",
        "source": "agent",
        "idempotency_key": f"discussion-adr:{session_id}:{clean_token}",
    }


def _build_resume_discussion_body(*, request: ResumeDiscussionRequest) -> dict[str, JsonValue]:
    """Validate seat models and swaps and construct the Orchestration resume JSON body.

    Args:
        request: Validated resume request payload.
    Return:
        Canonical JSON body ready for Orchestration POST /v1/discussions/{id}/resume.
    """
    validated_models = (
        validate_and_serialize_discussion_models(models=request.models)
        if request.models is not None
        else None
    )
    for swap in request.participant_model_swaps:
        if is_retired_model(model=swap.model_id):
            raise console_invalid_error(
                message=f"replacement model '{swap.model_id}' for '{swap.participant_id}' is retired"
            )
    body: dict[str, JsonValue] = dict(
        request.model_dump(mode="json", by_alias=True, exclude_none=True)
    )
    if validated_models is not None:
        body["models"] = validated_models
    if not request.participant_model_swaps:
        body.pop("participantModelSwaps", None)
    return body


async def _read_parent_session_for_fork(
    *,
    calling: OrchestrationCalling,
    segment: str,
) -> DiscussionSessionResponse | None:
    """Fetch parent DiscussionSessionResponse read-only to detect unchanged Fork skill scopes.

    Args:
        calling: Request-scoped Orchestration HTTP caller.
        segment: URL-escaped parent session identifier.
    Return:
        Parent DiscussionSessionResponse when found, else None.
    """
    exchange = await calling.execute_json_exchange(
        method="GET",
        path=f"/v1/discussions/{segment}",
        body=None,
        params=None,
        policy=DISCUSSION_DEFAULT_EXCHANGE_POLICY,
    )
    if exchange.status_code == status.HTTP_404_NOT_FOUND:
        return None
    if exchange.status_code != status.HTTP_200_OK:
        raise upstream_error_from_exchange(exchange=exchange)
    return validate_discussion_response_model(
        model=DiscussionSessionResponse,
        payload=normalize_discussion_session_payload(payload=exchange.payload),
    )


async def _build_fork_discussion_body(
    *,
    calling: OrchestrationCalling,
    segment: str,
    request: ForkDiscussionRequest,
    global_skill_roots: tuple[str, ...],
    plugin_skill_roots: tuple[str, ...],
    session: AsyncSession | None,
) -> dict[str, JsonValue]:
    """Validate Fork inputs and resolve changed per-seat/room skills before upstream Fork mutation.

    Args:
        calling: Request-scoped Orchestration HTTP caller.
        segment: URL-escaped parent session identifier.
        request: Validated ForkDiscussionRequest payload.
        global_skill_roots: Configured global skill directories from GatewayRuntimeSettings.
        plugin_skill_roots: Configured plugin skill directories from GatewayRuntimeSettings.
        session: Optional request-scoped Console DB session for workspaceId lookup.
    Return:
        Canonical JSON body ready for Orchestration POST /v1/discussions/{id}/fork.
    """
    if request.up_to_turn_seq == 0 and (
        request.up_to_phase_id is None or not request.up_to_phase_id.strip()
    ):
        raise console_invalid_error(
            message="Fork upToTurnSeq must be at least 1 unless upToPhaseId is specified."
        )
    if session is not None:
        await assert_cli_providers_enabled(
            session=session,
            providers=collect_discussion_providers(
                models=request.models,
                participants=request.participants,
            ),
        )
    validated_models = (
        validate_and_serialize_discussion_models(models=request.models)
        if request.models is not None
        else None
    )
    validated_participants = (
        validate_and_serialize_discussion_participants(participants=request.participants)
        if request.participants is not None
        else None
    )
    body: dict[str, JsonValue] = dict(
        request.model_dump(mode="json", by_alias=True, exclude_none=True)
    )
    if validated_models is not None:
        body["models"] = validated_models
    if validated_participants is not None:
        body["participants"] = validated_participants

    if fork_requires_skill_or_scope_check(request=request):
        parent = await _read_parent_session_for_fork(calling=calling, segment=segment)
        console_project_paths = await preload_console_project_paths(
            session=session,
            workspace_ids=collect_fork_workspace_ids(request=request, parent=parent),
        )
        fork_skills = await asyncio.to_thread(
            resolve_fork_discussion_skills_sync,
            request=request,
            parent=parent,
            global_skill_roots=global_skill_roots,
            plugin_skill_roots=plugin_skill_roots,
            console_project_paths=console_project_paths,
        )
        if fork_skills.room_attached_skills is not None:
            body["attachedSkills"] = fork_skills.room_attached_skills
        if fork_skills.skill_instructions is not None:
            body["skillInstructions"] = fork_skills.skill_instructions
    return body


class ConsoleDiscussionHandoffApplication:
    """BFF application handling Discussion resume, fork, planning handoff, and ADR commits."""

    def __init__(self, *, orchestration_calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            orchestration_calling: Pooled caller carrying forwarded operator authorization.
        Return:
            None.
        """
        self._calling = orchestration_calling

    async def resume_session(
        self,
        *,
        session_id: str,
        request: ResumeDiscussionRequest,
        session: AsyncSession | None = None,
    ) -> DiscussionSessionResponse:
        """Resume a halted or partial Discussion session with optional seat model swap.

        Args:
            session_id: Target Discussion session identifier.
            request: Optional replacement three-seat models payload.
            session: Optional request-scoped Console DB session for CLI enabled checks.
        Return:
            Resumed DiscussionSessionResponse snapshot from Orchestration.
        """
        segment = validate_discussion_path_segment(raw_id=session_id, label="session")
        if session is not None:
            await assert_cli_providers_enabled(
                session=session,
                providers=collect_discussion_providers(
                    models=request.models,
                    participant_model_swaps=request.participant_model_swaps,
                ),
            )
        body = _build_resume_discussion_body(request=request)
        result = await forward_orchestration_json(
            calling=self._calling,
            method="POST",
            path=f"/v1/discussions/{segment}/resume",
            model=DiscussionSessionResponse,
            expected_statuses=(status.HTTP_200_OK,),
            body=body,
            normalizer=lambda payload: normalize_discussion_session_payload(payload=payload),
        )
        return result

    async def fork_session(
        self,
        *,
        session_id: str,
        request: ForkDiscussionRequest,
        global_skill_roots: tuple[str, ...] = (),
        plugin_skill_roots: tuple[str, ...] = (),
        session: AsyncSession | None = None,
    ) -> DiscussionSessionResponse:
        """Fork an existing Discussion session up to an inclusive turn into a branch.

        Args:
            session_id: Parent Discussion session identifier.
            request: Validated fork branch label, cutoff turn, and optional overrides.
            global_skill_roots: Configured global skill directories from GatewayRuntimeSettings.
            plugin_skill_roots: Configured plugin skill directories from GatewayRuntimeSettings.
            session: Optional request-scoped Console DB session for workspaceId lookup.
        Return:
            Created child DiscussionSessionResponse snapshot from Orchestration.
        """
        segment = validate_discussion_path_segment(raw_id=session_id, label="session")
        body = await _build_fork_discussion_body(
            calling=self._calling,
            segment=segment,
            request=request,
            global_skill_roots=global_skill_roots,
            plugin_skill_roots=plugin_skill_roots,
            session=session,
        )
        result = await forward_orchestration_json(
            calling=self._calling,
            method="POST",
            path=f"/v1/discussions/{segment}/fork",
            model=DiscussionSessionResponse,
            expected_statuses=(status.HTTP_201_CREATED, status.HTTP_200_OK),
            body=body,
            normalizer=lambda payload: normalize_discussion_session_payload(payload=payload),
        )
        return result

    async def plan_handoff(
        self,
        *,
        session_id: str,
        request: PlanDiscussionHandoffRequest,
    ) -> DiscussionPlanHandoffResponse:
        """Run Moderator synthesis to generate a structured Planning implementation prompt.

        Args:
            session_id: Completed or concluded Discussion session identifier.
            request: Optional additional instructions for plan synthesis.
        Return:
            DiscussionPlanHandoffResponse generated by Orchestration Moderator.
        """
        segment = validate_discussion_path_segment(raw_id=session_id, label="session")
        body: dict[str, JsonValue] = dict(
            request.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        result = await forward_orchestration_json(
            calling=self._calling,
            method="POST",
            path=f"/v1/discussions/{segment}/plan-handoff",
            model=DiscussionPlanHandoffResponse,
            expected_statuses=(status.HTTP_200_OK,),
            policy=DISCUSSION_SYNTHESIS_EXCHANGE_POLICY,
            body=body,
            normalizer=lambda payload: (
                {"planId": None, **payload} if isinstance(payload, dict) else payload
            ),
        )
        return result

    async def create_adr_draft(
        self,
        *,
        session_id: str,
        request: CreateDiscussionAdrDraftRequest,
    ) -> DiscussionAdrDraftResponse:
        """Run Moderator synthesis to author a reviewable ADR Markdown draft.

        Args:
            session_id: Target Discussion session identifier.
            request: Optional project slug hint for ADR path suggestion.
        Return:
            DiscussionAdrDraftResponse awaiting explicit human approval before commit.
        """
        segment = validate_discussion_path_segment(raw_id=session_id, label="session")
        body: dict[str, JsonValue] = dict(
            request.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        result = await forward_orchestration_json(
            calling=self._calling,
            method="POST",
            path=f"/v1/discussions/{segment}/adr-draft",
            model=DiscussionAdrDraftResponse,
            expected_statuses=(status.HTTP_200_OK,),
            policy=DISCUSSION_SYNTHESIS_EXCHANGE_POLICY,
            body=body,
        )
        return result

    async def commit_adr(
        self,
        *,
        session_id: str,
        request: CommitDiscussionAdrRequest,
        alexandria_calling: AlexandriaCalling,
    ) -> CommitDiscussionAdrResponse:
        """Persist a human-approved ADR to Alexandria and record its receipt in Orchestration.

        Args:
            session_id: Target Discussion session identifier.
            request: Human-reviewed ADR commit request carrying approvalToken and humanApproved.
            alexandria_calling: Pooled caller targeting Alexandria HTTP API.
        Return:
            CommitDiscussionAdrResponse containing the persisted Alexandria note receipt.
        """
        segment = validate_discussion_path_segment(raw_id=session_id, label="session")
        alexandria_body = _build_alexandria_upsert_body(
            session_id=session_id.strip(),
            request=request,
        )
        exchange = await alexandria_calling.upsert_obsidian_note(
            body=alexandria_body,
            timeout_seconds=float(DiscussionBudgetEnum.ALEXANDRIA_EXCHANGE_TIMEOUT_SECONDS),
            max_response_bytes=int(DiscussionBudgetEnum.ALEXANDRIA_MAX_RESPONSE_BYTES),
        )
        if exchange.status_code not in (status.HTTP_200_OK, status.HTTP_201_CREATED):
            raise _alexandria_error_from_exchange(exchange=exchange)
        receipt = _extract_alexandria_adr_receipt(payload=exchange.payload)
        persisted = await forward_orchestration_json(
            calling=self._calling,
            method="PATCH",
            path=f"/v1/discussions/{segment}",
            model=DiscussionSessionResponse,
            expected_statuses=(status.HTTP_200_OK,),
            body={"adrReceipt": receipt.model_dump(mode="json", by_alias=True)},
            normalizer=lambda payload: normalize_discussion_session_payload(payload=payload),
        )
        result = CommitDiscussionAdrResponse(
            sessionId=persisted.session_id,
            receipt=receipt,
        )
        return result

    async def create_compaction(
        self,
        *,
        session_id: str,
        request: CreateDiscussionCompactionRequest,
    ) -> DiscussionSessionResponse:
        """Run Moderator compaction synthesis across turns and return updated session state.

        Args:
            session_id: Target Discussion session identifier.
            request: Optional focus note guiding Moderator compaction synthesis.
        Return:
            Updated DiscussionSessionResponse snapshot including persisted compactions.
        """
        segment = validate_discussion_path_segment(raw_id=session_id, label="session")
        body: dict[str, JsonValue] = dict(
            request.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        result = await forward_orchestration_json(
            calling=self._calling,
            method="POST",
            path=f"/v1/discussions/{segment}/compactions",
            model=DiscussionSessionResponse,
            expected_statuses=(status.HTTP_200_OK,),
            policy=DISCUSSION_SYNTHESIS_EXCHANGE_POLICY,
            body=body,
            normalizer=lambda payload: normalize_discussion_session_payload(payload=payload),
        )
        return result


async def submit_discussion_extension_decision(
    *,
    calling: OrchestrationCalling,
    session_id: str,
    request: DiscussionExtensionDecisionRequest,
) -> DiscussionSessionResponse:
    """Approve or decline extending Discussion maxRounds after hitting an unresolved cap.

    Args:
        calling: Request-scoped Orchestration HTTP client.
        session_id: Target Discussion session identifier.
        request: Extension approval boolean and optional extra round count.
    Return:
        Updated DiscussionSessionResponse snapshot reflecting approved resume or finalized epoch.
    """
    segment = validate_discussion_path_segment(raw_id=session_id, label="session")
    body: dict[str, JsonValue] = dict(
        request.model_dump(mode="json", by_alias=True, exclude_none=True)
    )
    result = await forward_orchestration_json(
        calling=calling,
        method="POST",
        path=f"/v1/discussions/{segment}/extension-decision",
        model=DiscussionSessionResponse,
        expected_statuses=(status.HTTP_200_OK,),
        body=body,
        normalizer=lambda payload: normalize_discussion_session_payload(payload=payload),
    )
    return result


async def submit_discussion_schedule_handoff(
    *, calling: OrchestrationCalling, session_id: str, request: ScheduleDiscussionHandoffRequest
) -> DiscussionScheduleHandoffResponse:
    """Run Moderator synthesis to produce an autonomous recurring or follow-up schedule draft.

    Args:
        calling: Request-scoped Orchestration HTTP client.
        session_id: Completed or concluded Discussion session identifier.
        request: Optional additional instructions guiding Moderator schedule synthesis.
    Return:
        DiscussionScheduleHandoffResponse generated by Orchestration Moderator.
    """
    segment = validate_discussion_path_segment(raw_id=session_id, label="session")
    body: dict[str, JsonValue] = dict(
        request.model_dump(mode="json", by_alias=True, exclude_none=True)
    )
    return await forward_orchestration_json(
        calling=calling,
        method="POST",
        path=f"/v1/discussions/{segment}/schedule-handoff",
        model=DiscussionScheduleHandoffResponse,
        expected_statuses=(status.HTTP_200_OK,),
        policy=DISCUSSION_SYNTHESIS_EXCHANGE_POLICY,
        body=body,
    )
