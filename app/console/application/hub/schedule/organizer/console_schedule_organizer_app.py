"""Strict fail-closed schedule organizer resolution with zero default or fallback models."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_model_catalog_app import ConsoleModelCatalogApplication
from app.console.application.hub.schedule.console_schedule_continuity_app import (
    parse_canonical_non_nil_uuid,
)
from app.console.application.hub.schedule.console_schedule_dag_scope_app import (
    ScheduleBlockedPreflightError,
)
from app.console.application.hub.schedule.console_schedule_team_app import (
    ResolvedMemberModel,
    fetch_profiles_by_id,
    rebuild_discussion_request,
)
from app.console.application.runtime.console_runtime_settings_app import load_cli_enabled_map
from app.console.exceptions.console_exceptions import console_conflict_error, console_invalid_error
from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from app.console.schema.discussion.console_discussion_request_schema import (
    DiscussionModelsInputSchema,
    DiscussionSeatSpecInputSchema,
)
from app.console.schema.hub.console_schedule_schema import (
    ScheduledAction,
    ScheduledChatAction,
    ScheduledDagAction,
    ScheduledDagRequest,
    ScheduledDiscussionAction,
)
from app.orchestration.application.dag_run.dag_run_run_app import (
    DagRunApplication,
)
from app.orchestration.application.inner_dto.types.organization.organization_native_types import (
    OrganizationLedgerResponseDict,
    OrganizationTeamDict,
)
from app.orchestration.application.organization.organization_native_app import (
    OrganizationNativeApplication,
)
from app.orchestration.schema.profile.orchestration_profile_schema import ProfileResponse
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept
from app.shared.exception.base_exception import BaseExcept
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleCliProviderEnum
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    DiscussionSeatProviderEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationTeamLeadershipStateEnum,
    TeamStateEnum,
)
from app.shared.ingredient_element.orchestration.profile_enums import ProfileLifecycleStateEnum
from app.shared.utils.model_policy import is_retired_model, is_valid_effect_key

_LOGGER = logging.getLogger(__name__)

_VALID_CLI_PROVIDERS = {item.value for item in ConsoleCliProviderEnum}


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedScheduleOrganizer:
    """Verified schedule organizer (주최자) identity and active execution model specification."""

    profile_id: UUID
    display_name: str
    role: str
    provider: str
    model_id: str
    effect: str


def _infer_strict_cli_provider(*, model_id: str, provider_family: str) -> str | None:
    """Infer a CLI provider only from unambiguous model or family prefixes without fallbacks.

    Args:
        model_id: Trimmed canonical model identifier from an Agent Profile.
        provider_family: Provider family label from Orchestration ProfileResponse.
    Return:
        Canonical CLI provider slug ('codex', 'agy', 'claude') or None when ambiguous.
    """
    lowered = model_id.strip().lower()
    family = provider_family.strip().lower()
    if lowered.startswith(("agy/", "gemini-")) or family == "google":
        return ConsoleCliProviderEnum.AGY.value
    if lowered.startswith("claude-") or family == "anthropic":
        return ConsoleCliProviderEnum.CLAUDE.value
    if lowered.startswith(("gpt-", "o1", "o3", "o4")) or family in {"openai", "chatgpt"}:
        return ConsoleCliProviderEnum.CODEX.value
    return None


def extract_strict_profile_model(*, profile: ProfileResponse | None) -> ResolvedMemberModel | None:
    """Extract an active model specification from an Agent Profile without any fallback model.

    Args:
        profile: Optional Orchestration Agent Profile snapshot.
    Return:
        Validated ResolvedMemberModel when active and unambiguous, else None.
    """
    if profile is None or str(profile.lifecycle_state) != ProfileLifecycleStateEnum.ACTIVE.value:
        return None
    pref = profile.execution_preference
    raw_model = pref.preferred_model if pref is not None else profile.preferred_model
    if raw_model is None or not raw_model.strip() or is_retired_model(model=raw_model):
        return None
    cleaned_model = raw_model.strip()
    if pref is not None and str(pref.cli_engine) in _VALID_CLI_PROVIDERS:
        provider: str | None = str(pref.cli_engine)
    else:
        provider = _infer_strict_cli_provider(
            model_id=cleaned_model,
            provider_family=str(profile.provider_family),
        )
    if provider is None:
        return None
    raw_eff = (
        pref.preferred_reasoning
        if pref is not None and pref.preferred_reasoning is not None
        else profile.preferred_reasoning
    )
    if raw_eff is None or not is_valid_effect_key(effect=raw_eff.strip().lower()):
        return None
    cleaned_effect = raw_eff.strip().lower()
    label = profile.display_name.strip() or profile.stable_name.strip() or cleaned_model
    return ResolvedMemberModel(
        provider=provider,
        model_id=cleaned_model,
        effect=cleaned_effect,
        display_name=label,
    )


def _raise_organizer_failure(*, code: str, detail: str, for_preflight: bool) -> HTTPException:
    """Build or raise the appropriate preflight or API validation failure for organizer errors.

    Args:
        code: Stable blocked_<reason> diagnostic prefix.
        detail: Human-readable explanation of the failure.
        for_preflight: When True, raise ScheduleBlockedPreflightError directly.
    Return:
        HTTPException conflict error for API/MCP callers when for_preflight is False.
    """
    full_message = f"{code}: {detail}"
    if for_preflight:
        raise ScheduleBlockedPreflightError(full_message)
    return console_conflict_error(message=full_message)


def _find_ledger_organizer_seat(
    *,
    ledger: OrganizationLedgerResponseDict,
    target_team: OrganizationTeamDict,
    requested_profile_id: UUID | None,
    for_preflight: bool,
) -> tuple[UUID, str | None, str]:
    """Locate the organizer seat (CEO, team leader, or calling member) in an Organization ledger.

    Args:
        ledger: Loaded NativeOrganizationLedgerWire from Orchestration.
        target_team: Validated active target NativeTeamViewWire for the schedule.
        requested_profile_id: Optional explicit organizer Agent Profile UUID.
        for_preflight: Whether failures should raise ScheduleBlockedPreflightError.
    Return:
        Tuple of (profile_id, ledger_display_name, role_label).
    """
    orchestrator = ledger["organization"]["orchestrator"]
    orch_uuid = UUID(orchestrator["profileId"])
    if requested_profile_id is not None:
        if requested_profile_id == orch_uuid:
            return (orch_uuid, orchestrator["displayName"], "CEO · 오케스트레이터")
        ordered_teams = (
            target_team,
            *(
                entry
                for entry in ledger["teams"]
                if entry["team"]["teamId"] != target_team["team"]["teamId"]
                and entry["team"]["state"] == TeamStateEnum.ACTIVE.value
            ),
        )
        for team_view in ordered_teams:
            t_name = team_view["team"]["name"]
            lead = team_view["leadership"]
            active_leader_pid = (
                lead["leaderProfileId"]
                if lead["state"] == OrganizationTeamLeadershipStateEnum.ACTIVE.value
                else None
            )
            for member in team_view["members"]:
                if member["profileId"] == str(requested_profile_id):
                    raw_role = (member["role"] or "").strip()
                    if active_leader_pid == str(requested_profile_id):
                        role_label = f"{t_name} 리더 · {raw_role}" if raw_role else f"{t_name} 리더"
                    else:
                        role_label = raw_role or f"{t_name} 구성원"
                    return (requested_profile_id, member["displayName"], role_label[:128])
        raise _raise_organizer_failure(
            code="blocked_organizer_not_in_org",
            detail=(
                f"Organizer profile '{requested_profile_id}' is neither the CEO Orchestrator nor "
                f"an active member of Organization '{ledger['organization']['displayName']}'"
            ),
            for_preflight=for_preflight,
        )

    t_name = target_team["team"]["name"]
    leadership = target_team["leadership"]
    if leadership["state"] == OrganizationTeamLeadershipStateEnum.ACTIVE.value:
        leader_pid = leadership["leaderProfileId"]
        if leader_pid is not None:
            matched_leader = next(
                (item for item in target_team["members"] if item["profileId"] == leader_pid),
                None,
            )
            if matched_leader is None:
                raise _raise_organizer_failure(
                    code="blocked_team_leader_unresolved",
                    detail=f"Native team '{t_name}' leader is not a joined member",
                    for_preflight=for_preflight,
                )
            raw_role = (matched_leader["role"] or "").strip()
            role_label = f"{t_name} 리더 · {raw_role}" if raw_role else f"{t_name} 리더"
            return (UUID(leader_pid), matched_leader["displayName"], role_label[:128])
    return (orch_uuid, orchestrator["displayName"], "CEO · 오케스트레이터")


async def resolve_dag_caller_profile_id(
    *,
    calling: OrchestrationCalling,
    workspace_id: str | None,
    caller_dag_run_id: str | None,
    caller_dag_member_id: str | None,
) -> UUID | None:
    """Resolve an active DAG member's Agent Profile UUID when a DAG participant places a schedule.

    Args:
        calling: Authenticated Orchestration caller.
        workspace_id: Candidate workspace UUID string owning the DAG run.
        caller_dag_run_id: Optional DAG run UUID string from the calling agent.
        caller_dag_member_id: Optional DAG member UUID or rosterName (e.g. 'coordinator', 'worker-1').
    Return:
        Matched member's Agent Profile UUID when found, else None.
    """
    ws_uuid = parse_canonical_non_nil_uuid(raw_value=workspace_id)
    run_uuid = parse_canonical_non_nil_uuid(raw_value=caller_dag_run_id)
    member_selector = caller_dag_member_id.strip() if caller_dag_member_id else ""
    if ws_uuid is None or run_uuid is None or not member_selector:
        return None
    try:
        outcome = await DagRunApplication(calling=calling).inspect_dag_run(
            workspace_id=ws_uuid,
            dag_run_id=run_uuid,
        )
    except (OrchestrationExcept, BaseExcept) as error:
        _LOGGER.warning(
            "Failed to inspect DAG run %s while resolving schedule caller profile: %s",
            run_uuid,
            error.code,
        )
        return None
    if outcome.body_kind is not UpstreamReplyKind.RESULT or "members" not in outcome.response:
        return None
    lowered_selector = member_selector.lower().lstrip("@")
    for member in outcome.response["members"]:
        member_id = str(member["memberId"]).strip().lower()
        roster_name = member["rosterName"].strip().lower().lstrip("@")
        if member_id == lowered_selector or roster_name == lowered_selector:
            profile_uuid = member["identity"]["profileId"]
            if profile_uuid.int != 0:
                return profile_uuid
    return None


async def resolve_organization_schedule_organizer(
    *,
    calling: OrchestrationCalling,
    organization_id: UUID,
    team_id: UUID,
    requested_organizer_profile_id: str | None,
    enabled_map: dict[str, bool],
    for_preflight: bool,
) -> ResolvedScheduleOrganizer:
    """Resolve and verify the exact Organization party hosting a schedule with zero model fallbacks.

    Args:
        calling: Authenticated Orchestration caller.
        organization_id: Canonical native Organization UUID.
        team_id: Canonical target Team UUID within the Organization.
        requested_organizer_profile_id: Optional explicit organizer Agent Profile UUID string.
        enabled_map: Per-CLI enabled map rejecting disabled providers.
        for_preflight: When True, raise ScheduleBlockedPreflightError on failure.
    Return:
        Verified ResolvedScheduleOrganizer with active model and enabled CLI provider.
    """
    parsed_req: UUID | None = None
    if requested_organizer_profile_id is not None and requested_organizer_profile_id.strip():
        parsed_req = parse_canonical_non_nil_uuid(raw_value=requested_organizer_profile_id)
        if parsed_req is None:
            if for_preflight:
                raise ScheduleBlockedPreflightError(
                    "blocked_organizer_invalid: organizer_profile_id is not a canonical non-nil UUID"
                )
            raise console_invalid_error(
                message="organizer_profile_id must be a canonical lowercase non-nil UUID"
            )

    try:
        outcome = await OrganizationNativeApplication(calling=calling).fetch_ledger(
            organization_id=organization_id
        )
    except BaseExcept as error:
        raise _raise_organizer_failure(
            code="blocked_org_ledger",
            detail=f"Organization ledger read failed ({error.status_code})",
            for_preflight=for_preflight,
        ) from error
    ledger = outcome.response
    if outcome.body_kind is not UpstreamReplyKind.RESULT or "teams" not in ledger:
        code = ledger["code"] if "code" in ledger else "unknown"
        raise _raise_organizer_failure(
            code="blocked_org_ledger",
            detail=f"Orchestration rejected Organization ledger ({outcome.status_code} {code})",
            for_preflight=for_preflight,
        )

    target_team = next(
        (item for item in ledger["teams"] if item["team"]["teamId"] == str(team_id)),
        None,
    )
    if target_team is None:
        raise _raise_organizer_failure(
            code="blocked_team_missing",
            detail=f"Native team '{team_id}' was not found in Organization ledger",
            for_preflight=for_preflight,
        )
    team_name = target_team["team"]["name"]
    if target_team["team"]["state"] != TeamStateEnum.ACTIVE.value:
        raise _raise_organizer_failure(
            code="blocked_team_retired",
            detail=f"Native team '{team_name}' is {target_team['team']['state']}",
            for_preflight=for_preflight,
        )

    seat_pid, ledger_name, role_label = _find_ledger_organizer_seat(
        ledger=ledger,
        target_team=target_team,
        requested_profile_id=parsed_req,
        for_preflight=for_preflight,
    )
    profiles = await fetch_profiles_by_id(calling=calling, profile_ids={seat_pid})
    resolved_model = extract_strict_profile_model(profile=profiles.get(seat_pid))
    if resolved_model is None:
        raise _raise_organizer_failure(
            code="blocked_organizer_profile_unresolved",
            detail=(
                f"Organizer Agent Profile '{seat_pid}' has no active model/provider/effect "
                "configured (no default model fallback is permitted)"
            ),
            for_preflight=for_preflight,
        )
    if not enabled_map.get(resolved_model.provider, True):
        raise _raise_organizer_failure(
            code="blocked_organizer_cli_disabled",
            detail=(
                f"Organizer '{ledger_name or resolved_model.display_name}' uses CLI provider "
                f"'{resolved_model.provider}' ({resolved_model.model_id}), which is disabled"
            ),
            for_preflight=for_preflight,
        )
    final_name = (
        ledger_name.strip()
        if ledger_name is not None and ledger_name.strip()
        else resolved_model.display_name
    )
    return ResolvedScheduleOrganizer(
        profile_id=seat_pid,
        display_name=final_name[:255],
        role=role_label[:128],
        provider=resolved_model.provider,
        model_id=resolved_model.model_id,
        effect=resolved_model.effect,
    )


async def resolve_standalone_schedule_organizer(
    *,
    calling: OrchestrationCalling,
    requested_organizer_profile_id: str | None,
    explicit_provider: str | None,
    explicit_model_id: str | None,
    explicit_effect: str | None,
    enabled_map: dict[str, bool],
) -> tuple[tuple[str, str, str], ResolvedScheduleOrganizer | None]:
    """Validate an explicit profile or explicit model spec for non-organization schedules.

    No default or fallback model is ever invented; missing both profile and model fails closed.

    Args:
        calling: Authenticated Orchestration caller.
        requested_organizer_profile_id: Optional explicit Agent Profile UUID string.
        explicit_provider: Optional explicit CLI provider ('codex', 'agy', 'claude').
        explicit_model_id: Optional explicit active model identifier.
        explicit_effect: Optional explicit reasoning effect slug.
        enabled_map: Per-CLI enabled map rejecting disabled providers.
    Return:
        Tuple of ((provider, model_id, effect), optional ResolvedScheduleOrganizer).
    """
    if requested_organizer_profile_id is not None and requested_organizer_profile_id.strip():
        profile_uuid = parse_canonical_non_nil_uuid(raw_value=requested_organizer_profile_id)
        if profile_uuid is None:
            raise console_invalid_error(
                message="organizer_profile_id must be a canonical lowercase non-nil UUID"
            )
        profiles = await fetch_profiles_by_id(calling=calling, profile_ids={profile_uuid})
        resolved_model = extract_strict_profile_model(profile=profiles.get(profile_uuid))
        if resolved_model is None:
            raise console_conflict_error(
                message=(
                    f"blocked_organizer_profile_unresolved: Organizer Agent Profile "
                    f"'{profile_uuid}' was not found or has no active model configured"
                )
            )
        if not enabled_map.get(resolved_model.provider, True):
            raise console_conflict_error(
                message=(
                    f"blocked_organizer_cli_disabled: CLI provider '{resolved_model.provider}' for "
                    f"organizer '{resolved_model.display_name}' is disabled"
                )
            )
        organizer = ResolvedScheduleOrganizer(
            profile_id=profile_uuid,
            display_name=resolved_model.display_name[:255],
            role="예약 주최자",
            provider=resolved_model.provider,
            model_id=resolved_model.model_id,
            effect=resolved_model.effect,
        )
        return ((organizer.provider, organizer.model_id, organizer.effect), organizer)

    cleaned_provider = explicit_provider.strip().lower() if explicit_provider else ""
    cleaned_model = explicit_model_id.strip() if explicit_model_id else ""
    if not cleaned_provider or not cleaned_model:
        raise console_invalid_error(
            message=(
                "기본 모델이 없습니다. 조직 외부 스케줄은 organizer_profile_id 또는 "
                "명시적인 provider·model_id를 반드시 지정해야 합니다."
            )
        )
    if cleaned_provider not in _VALID_CLI_PROVIDERS:
        raise console_invalid_error(
            message=f"provider must be one of {sorted(_VALID_CLI_PROVIDERS)}"
        )
    if is_retired_model(model=cleaned_model):
        raise console_invalid_error(message=f"Model '{cleaned_model}' is retired and unavailable")
    if not enabled_map.get(cleaned_provider, True):
        raise console_conflict_error(
            message=f"CLI provider '{cleaned_provider}' is currently disabled"
        )
    cleaned_effect = explicit_effect.strip().lower() if explicit_effect else ""
    if not cleaned_effect:
        try:
            catalog = await ConsoleModelCatalogApplication(
                orchestration_calling=calling
            ).read_catalog()
            matched = next((item for item in catalog.models if item.id == cleaned_model), None)
            if matched is not None and matched.default_effect:
                cleaned_effect = matched.default_effect.strip().lower()
        except BaseExcept, RuntimeError, ValueError, ValidationError:
            cleaned_effect = ""
    if not cleaned_effect or not is_valid_effect_key(effect=cleaned_effect):
        raise console_invalid_error(
            message="Explicit valid reasoning 'effect' is required when catalog default_effect is unavailable"
        )
    return ((cleaned_provider, cleaned_model, cleaned_effect), None)


def bind_organizer_model_onto_action(
    *,
    action: ScheduledAction,
    organizer: ResolvedScheduleOrganizer,
) -> ScheduledAction:
    """Stamp the verified organizer's model onto a Chat, Discussion moderator, or DAG action.

    Args:
        action: Validated incoming ScheduledAction payload.
        organizer: Verified schedule organizer and active model specification.
    Return:
        Updated ScheduledAction whose primary/coordinator/moderator seat uses organizer's model.
    """
    if isinstance(action, ScheduledChatAction):
        chat_req = action.request
        return ScheduledChatAction(
            kind="chat",
            request=ConsoleChatRequest(
                thread_id=chat_req.thread_id,
                workspace_id=chat_req.workspace_id,
                workspace_name=chat_req.workspace_name,
                workspace_path=chat_req.workspace_path,
                message=chat_req.message,
                model_id=organizer.model_id,
                provider=ConsoleCliProviderEnum(organizer.provider),
                effect=organizer.effect,
                fast_mode=chat_req.fast_mode,
                enable_web_search=chat_req.enable_web_search,
                approval_mode=chat_req.approval_mode,
                attached_skills=chat_req.attached_skills,
                image_paths=chat_req.image_paths,
            ),
        )
    if isinstance(action, ScheduledDagAction):
        dag_req = action.request
        return ScheduledDagAction(
            kind="dag",
            request=ScheduledDagRequest(
                scope=dag_req.scope,
                authority=dag_req.authority,
                count=dag_req.count,
                provider=ConsoleCliProviderEnum(organizer.provider),
                model_id=organizer.model_id,
                effect=organizer.effect,
                prompt=dag_req.prompt,
                approval_mode=dag_req.approval_mode,
                agent_slots=list(dag_req.agent_slots),
                excluded_model_ids=list(dag_req.excluded_model_ids),
                workspace_host_path=dag_req.workspace_host_path,
                staged_dag_waves=dag_req.staged_dag_waves,
                autonomous_coordinator=dag_req.autonomous_coordinator,
                settlement_mode=dag_req.settlement_mode,
                ceo_full_delegation=dag_req.ceo_full_delegation,
                allow_degraded_ceo_settlement=dag_req.allow_degraded_ceo_settlement,
            ),
        )
    disc_req = action.request
    if disc_req.models is not None:
        mod = disc_req.models.moderator
        updated_mod = DiscussionSeatSpecInputSchema(
            id=organizer.model_id,
            label=f"{organizer.display_name} · {organizer.role}"[:120],
            provider=DiscussionSeatProviderEnum(organizer.provider),
            modelId=organizer.model_id,
            effect=organizer.effect,
            assistantCount=mod.assistant_count,
            assistant=mod.assistant,
            attachedSkills=list(mod.attached_skills),
        )
        updated_models = DiscussionModelsInputSchema(
            a=disc_req.models.a,
            moderator=updated_mod,
            b=disc_req.models.b,
            c=disc_req.models.c,
            d=disc_req.models.d,
            e=disc_req.models.e,
        )
        return ScheduledDiscussionAction(
            kind="discussion",
            request=rebuild_discussion_request(
                request=disc_req,
                models=updated_models,
                participants=disc_req.participants,
            ),
        )
    return action


async def bind_requested_schedule_organizer(
    *,
    session: AsyncSession,
    calling: OrchestrationCalling,
    action: ScheduledAction,
    organization_id: str | None,
    team_id: str | None,
    organizer_profile_id: str,
) -> tuple[ScheduledAction, ResolvedScheduleOrganizer | None]:
    """Resolve the operator-chosen organizer and put its model on the schedule action.

    An organization team resolves the organizer from its roster; otherwise the profile stands alone.
    """
    enabled_map = await load_cli_enabled_map(session=session)
    organizer: ResolvedScheduleOrganizer | None
    if organization_id is not None and team_id is not None:
        organizer = await resolve_organization_schedule_organizer(
            calling=calling,
            organization_id=UUID(organization_id),
            team_id=UUID(team_id),
            requested_organizer_profile_id=organizer_profile_id,
            enabled_map=enabled_map,
            for_preflight=False,
        )
    else:
        _, organizer = await resolve_standalone_schedule_organizer(
            calling=calling,
            requested_organizer_profile_id=organizer_profile_id,
            explicit_provider=None,
            explicit_model_id=None,
            explicit_effect=None,
            enabled_map=enabled_map,
        )
    if organizer is None:
        return action, None
    return bind_organizer_model_onto_action(action=action, organizer=organizer), organizer
