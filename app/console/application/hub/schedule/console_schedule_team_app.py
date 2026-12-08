"""Dynamic Organization Team and Leadership roster resolution for scheduled executions."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from pydantic import ValidationError

from app.console.application.hub.schedule.console_schedule_continuity_app import (
    parse_canonical_non_nil_uuid,
)
from app.console.application.hub.schedule.console_schedule_dag_scope_app import (
    ScheduleBlockedPreflightError,
)
from app.console.schema.chat.console_chat_schema import ConsoleChatRequest
from app.console.schema.discussion.console_discussion_multiparty_schema import (
    DiscussionParticipantSpecInputSchema,
)
from app.console.schema.discussion.console_discussion_schema import (
    CreateDiscussionRequest,
    DiscussionModelsInputSchema,
    DiscussionSeatSpecInputSchema,
)
from app.orchestration.application.organization.organization_leadership_app import (
    OrganizationLeadershipApplication,
)
from app.orchestration.application.organization.organization_team_app import (
    OrganizationTeamApplication,
)
from app.orchestration.application.profile_app import ProfileApplication
from app.orchestration.schema.organization.orchestration_leadership_schema import (
    LeadershipSummarySchema,
    LeadershipViewResponse,
)
from app.orchestration.schema.organization.orchestration_team_schema import (
    TeamMemberPageResponse,
    TeamMemberSummarySchema,
    TeamPageResponse,
)
from app.orchestration.schema.profile.orchestration_profile_schema import ProfileResponse
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.filter_module.organization_filter import (
    LeadershipViewFilter,
    TeamListFilter,
    TeamMemberListFilter,
)
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleCliProviderEnum
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    DiscussionSeatProviderEnum,
    DiscussionSeatRoleEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.organization_enums import (
    LeadershipStateEnum,
    TeamMembershipStateEnum,
    TeamStateEnum,
)
from app.shared.ingredient_element.orchestration.profile_enums import ProfileLifecycleStateEnum
from app.shared.utils.model_policy import is_retired_model, is_valid_effect_key

_CONFIRMED_LEADERSHIP_STATES = {
    LeadershipStateEnum.ACTIVE.value,
    LeadershipStateEnum.STABILIZING.value,
}
_LEADER_ROLE_HINTS = {"leader", "moderator", "coordinator", "lead"}
_VALID_CLI_PROVIDERS = {item.value for item in ConsoleCliProviderEnum}


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedMemberModel:
    """Validated CLI provider, model identifier, effect, and display label from an Agent Profile."""

    provider: str
    model_id: str
    effect: str
    display_name: str


def _infer_cli_provider(*, model_id: str, provider_family: str, fallback: str) -> str:
    """Infer a valid local CLI provider ('codex', 'agy', 'claude') for a profile model.

    Args:
        model_id: Canonical model identifier from an Agent Profile.
        provider_family: Provider family label from Orchestration ProfileResponse.
        fallback: Fallback CLI provider value when no family prefix matches.
    Return:
        Resolved CLI provider string.
    """
    lowered = model_id.strip().lower()
    family = provider_family.strip().lower()
    if lowered.startswith(("agy/", "gemini-")) or family == "google":
        return ConsoleCliProviderEnum.AGY.value
    if lowered.startswith("claude-") or family == "anthropic":
        return ConsoleCliProviderEnum.CLAUDE.value
    if lowered.startswith(("gpt-", "o1", "o3", "o4")) or family == "openai":
        return ConsoleCliProviderEnum.CODEX.value
    return fallback


def extract_profile_model(
    *,
    profile: ProfileResponse | None,
    fallback_provider: str,
    fallback_effect: str,
) -> ResolvedMemberModel | None:
    """Extract a validated active model specification from an Orchestration ProfileResponse.

    Args:
        profile: Optional Orchestration Agent Profile snapshot.
        fallback_provider: Fallback CLI provider string.
        fallback_effect: Fallback reasoning effect slug.
    Return:
        Validated ResolvedMemberModel when the profile is active and has an active model, else None.
    """
    if profile is None or str(profile.lifecycle_state) != ProfileLifecycleStateEnum.ACTIVE.value:
        return None
    pref = profile.execution_preference
    raw_model = pref.preferred_model if pref is not None else profile.preferred_model
    if raw_model is None or not raw_model.strip() or is_retired_model(model=raw_model):
        return None
    cleaned_model = raw_model.strip()
    if pref is not None and str(pref.cli_engine) in _VALID_CLI_PROVIDERS:
        provider = str(pref.cli_engine)
    else:
        provider = _infer_cli_provider(
            model_id=cleaned_model,
            provider_family=str(profile.provider_family),
            fallback=fallback_provider,
        )
    raw_eff = (
        pref.preferred_reasoning
        if pref is not None and pref.preferred_reasoning is not None
        else profile.preferred_reasoning
    )
    cleaned_effect = (
        raw_eff.strip().lower()
        if raw_eff is not None and is_valid_effect_key(effect=raw_eff.strip().lower())
        else fallback_effect
    )
    label = profile.display_name.strip() or profile.stable_name.strip() or cleaned_model
    return ResolvedMemberModel(
        provider=provider,
        model_id=cleaned_model,
        effect=cleaned_effect,
        display_name=label,
    )


async def _fetch_confirmed_leadership(
    *,
    calling: OrchestrationCalling,
    workspace_id: UUID,
    team_id: UUID,
) -> LeadershipSummarySchema | None:
    """Query team-scoped then workspace-scoped leadership for an active/stabilizing leader.

    Args:
        calling: Authenticated Orchestration caller.
        workspace_id: Target workspace UUID.
        team_id: Target Organization Team UUID.
    Return:
        Active or stabilizing LeadershipSummarySchema when confirmed, else None.
    """
    app = OrganizationLeadershipApplication(calling=calling)
    team_filter = LeadershipViewFilter.model_validate({"teamId": str(team_id)})
    for filters in (team_filter, LeadershipViewFilter()):
        try:
            outcome = await app.fetch_leadership(workspace_id=workspace_id, filters=filters)
        except BaseExcept, RuntimeError, ValueError:
            continue
        if outcome.body_kind is not UpstreamReplyKind.RESULT:
            continue
        lead = LeadershipViewResponse.model_validate(outcome.response).leadership
        if (
            lead is not None
            and str(lead.state) in _CONFIRMED_LEADERSHIP_STATES
            and (lead.leader_participation_id is not None or lead.leader_profile_id is not None)
        ):
            return lead
    return None


async def fetch_profiles_by_id(
    *,
    calling: OrchestrationCalling,
    profile_ids: set[UUID],
) -> dict[UUID, ProfileResponse]:
    """Fetch active Agent Profiles for the distinct profile UUIDs referenced by a team.

    Args:
        calling: Authenticated Orchestration caller.
        profile_ids: Set of distinct profile UUIDs to inspect.
    Return:
        Mapping from profile UUID to validated ProfileResponse.
    """
    profile_app = ProfileApplication(orchestration_calling=calling)
    resolved: dict[UUID, ProfileResponse] = {}
    for profile_id in profile_ids:
        try:
            outcome = await profile_app.fetch_profile(profile_id=profile_id)
            if outcome.body_kind is UpstreamReplyKind.RESULT:
                resolved[profile_id] = ProfileResponse.model_validate(outcome.response)
        except BaseExcept, RuntimeError, ValueError, ValidationError:
            continue
    return resolved


async def apply_live_team_leader_to_chat_request(
    *,
    request: ConsoleChatRequest,
    workspace_id: str | None,
    team_id: str | None,
    orchestration_calling: OrchestrationCalling | None,
) -> ConsoleChatRequest:
    """Prefer the live team/workspace leader's preferred_model and cli_engine for scheduled chat.

    Args:
        request: Base ConsoleChatRequest configured on the schedule.
        workspace_id: Optional workspace UUID string.
        team_id: Optional assigned Organization Team UUID string.
        orchestration_calling: Optional Orchestration caller for live leadership lookup.
    Return:
        Updated ConsoleChatRequest using the live leader model when resolved, else original request.
    """
    ws_uuid = parse_canonical_non_nil_uuid(raw_value=workspace_id)
    team_uuid = parse_canonical_non_nil_uuid(raw_value=team_id)
    if ws_uuid is None or team_uuid is None or orchestration_calling is None:
        return request
    leadership = await _fetch_confirmed_leadership(
        calling=orchestration_calling,
        workspace_id=ws_uuid,
        team_id=team_uuid,
    )
    leader_profile_id = leadership.leader_profile_id if leadership is not None else None
    if leader_profile_id is None and leadership is not None and leadership.leader_participation_id:
        try:
            team_app = OrganizationTeamApplication(calling=orchestration_calling)
            m_out = await team_app.list_team_members(
                workspace_id=ws_uuid, team_id=team_uuid, filters=TeamMemberListFilter()
            )
            if m_out.body_kind is UpstreamReplyKind.RESULT:
                items = TeamMemberPageResponse.model_validate(m_out.response).items
                target_pid = leadership.leader_participation_id
                leader_profile_id = next(
                    (it.profile_id for it in items if it.participation_id == target_pid), None
                )
        except BaseExcept, RuntimeError, ValueError, ValidationError:
            leader_profile_id = None
    if leader_profile_id is None:
        return request
    profiles = await fetch_profiles_by_id(
        calling=orchestration_calling, profile_ids={leader_profile_id}
    )
    resolved = extract_profile_model(
        profile=profiles.get(leader_profile_id),
        fallback_provider=request.provider.value,
        fallback_effect=request.effect,
    )
    if resolved is None:
        return request
    updates = {
        "model_id": resolved.model_id,
        "provider": ConsoleCliProviderEnum(resolved.provider),
        "effect": resolved.effect,
    }
    return request.model_copy(update=updates)


def _default_codex_seat(*, model_id: str) -> DiscussionSeatSpecInputSchema:
    """Build a high-effort Codex seat fallback specification.

    Args:
        model_id: Active Codex model identifier.
    Return:
        DiscussionSeatSpecInputSchema configured on Codex high effort.
    """
    return DiscussionSeatSpecInputSchema(
        id=model_id,
        provider=DiscussionSeatProviderEnum.CODEX,
        modelId=model_id,
        effect="high",
    )


def configured_discussion_seats(
    *,
    request: CreateDiscussionRequest,
) -> tuple[DiscussionSeatSpecInputSchema, tuple[DiscussionSeatSpecInputSchema, ...]]:
    """Extract fallback moderator and debater seat models from saved CreateDiscussionRequest.

    Args:
        request: Saved CreateDiscussionRequest snapshot.
    Return:
        Tuple of fallback moderator seat and non-empty tuple of fallback debater seats.
    """
    if request.models is not None:
        m = request.models
        debaters = tuple(s for s in (m.a, m.b, m.c, m.d, m.e) if s is not None)
        return (m.moderator, debaters)
    if request.participants:
        mod_p = next(
            (p for p in request.participants if str(p.role) == DiscussionSeatRoleEnum.MODERATOR),
            None,
        )
        deb_specs = tuple(
            DiscussionSeatSpecInputSchema(
                id=p.model_id,
                label=p.display_name,
                provider=DiscussionSeatProviderEnum(str(p.provider)),
                modelId=p.model_id,
                effect=p.effect,
            )
            for p in request.participants
            if str(p.role) == DiscussionSeatRoleEnum.DEBATER
        )
        if mod_p is not None and deb_specs:
            mod_seat = DiscussionSeatSpecInputSchema(
                id=mod_p.model_id,
                label=mod_p.display_name,
                provider=DiscussionSeatProviderEnum(str(mod_p.provider)),
                modelId=mod_p.model_id,
                effect=mod_p.effect,
            )
            return (mod_seat, deb_specs)
    return (
        _default_codex_seat(model_id="gpt-6.2-astra"),
        (
            _default_codex_seat(model_id="gpt-6.2-sol"),
            _default_codex_seat(model_id="gpt-6.1-terra"),
        ),
    )


def _seat_from_profile_or_fallback(
    *,
    profile: ProfileResponse | None,
    fallback: DiscussionSeatSpecInputSchema,
    role_label: str | None,
    is_moderator: bool,
) -> DiscussionSeatSpecInputSchema:
    """Build a DiscussionSeatSpecInputSchema from an active Profile or fallback seat model.

    Args:
        profile: Optional resolved Orchestration ProfileResponse.
        fallback: Saved fallback seat specification.
        role_label: Optional role or leader display label.
        is_moderator: True when building the Moderator seat.
    Return:
        Validated DiscussionSeatSpecInputSchema.
    """
    resolved = extract_profile_model(
        profile=profile,
        fallback_provider=str(fallback.provider),
        fallback_effect=fallback.effect,
    )
    if resolved is None:
        if is_moderator and fallback.label is None and role_label:
            return fallback.model_copy(update={"label": role_label})
        return fallback
    return DiscussionSeatSpecInputSchema(
        id=resolved.model_id,
        label=resolved.display_name,
        provider=DiscussionSeatProviderEnum(resolved.provider),
        modelId=resolved.model_id,
        effect=resolved.effect,
        assistantCount=0,
        assistant=None,
        attachedSkills=list(fallback.attached_skills),
    )


def _select_leader_and_debaters(
    *,
    active_members: list[TeamMemberSummarySchema],
    leadership: LeadershipSummarySchema | None,
) -> tuple[UUID | None, list[TeamMemberSummarySchema]]:
    """Partition active team members into moderator profile_id and ordered debater members.

    Args:
        active_members: Active joined members of the Organization Team.
        leadership: Optional confirmed team or workspace LeadershipSummarySchema.
    Return:
        Tuple of moderator profile UUID (if known) and remaining debater member summaries.
    """
    if leadership is not None:
        l_part, l_prof = leadership.leader_participation_id, leadership.leader_profile_id
        matched = next(
            (
                m
                for m in active_members
                if (l_part is not None and m.participation_id == l_part)
                or (l_prof is not None and m.profile_id == l_prof)
            ),
            None,
        )
        if matched is not None:
            others = [m for m in active_members if m.participation_id != matched.participation_id]
            return (matched.profile_id or l_prof, others)
        if l_prof is not None:
            return (l_prof, list(active_members))

    hinted = next(
        (
            m
            for m in active_members
            if m.role is not None and m.role.strip().lower() in _LEADER_ROLE_HINTS
        ),
        None,
    )
    if hinted is not None:
        others = [m for m in active_members if m.participation_id != hinted.participation_id]
        return (hinted.profile_id, others)
    if len(active_members) >= 3:
        return (active_members[0].profile_id, list(active_members[1:]))
    return (None, list(active_members))


async def apply_live_team_roster_to_discussion_request(
    *,
    request: CreateDiscussionRequest,
    workspace_id: str | None,
    team_id: str | None,
    orchestration_calling: OrchestrationCalling,
) -> CreateDiscussionRequest:
    """Dynamically resolve live Orchestration Team leader and active members into Discussion seats.

    Args:
        request: Base CreateDiscussionRequest configured on the schedule.
        workspace_id: Optional workspace UUID string.
        team_id: Optional assigned Organization Team UUID string.
        orchestration_calling: Authenticated Orchestration caller.
    Return:
        CreateDiscussionRequest populated with the live Team's Moderator and debater seats.
    """
    ws_uuid = parse_canonical_non_nil_uuid(raw_value=workspace_id)
    team_uuid = parse_canonical_non_nil_uuid(raw_value=team_id)
    if ws_uuid is None or team_uuid is None:
        return request

    team_app = OrganizationTeamApplication(calling=orchestration_calling)
    teams_out = await team_app.list_teams(workspace_id=ws_uuid, filters=TeamListFilter())
    if teams_out.body_kind is not UpstreamReplyKind.RESULT:
        raise ScheduleBlockedPreflightError(
            f"blocked_team_lookup: Orchestration rejected team list ({teams_out.status_code})"
        )
    team_page = TeamPageResponse.model_validate(teams_out.response)
    team = next((item for item in team_page.items if item.team_id == team_uuid), None)
    if team is None:
        raise ScheduleBlockedPreflightError(
            f"blocked_team_missing: assigned team '{team_uuid}' was not found in workspace"
        )
    if str(team.state) == TeamStateEnum.RETIRED.value:
        raise ScheduleBlockedPreflightError(
            f"blocked_team_retired: assigned team '{team.name}' is retired"
        )

    members_out = await team_app.list_team_members(
        workspace_id=ws_uuid, team_id=team_uuid, filters=TeamMemberListFilter()
    )
    if members_out.body_kind is not UpstreamReplyKind.RESULT:
        raise ScheduleBlockedPreflightError(
            f"blocked_team_members: Orchestration rejected member list ({members_out.status_code})"
        )
    members_page = TeamMemberPageResponse.model_validate(members_out.response)
    active_members = [
        m
        for m in members_page.items
        if str(m.state) == TeamMembershipStateEnum.JOINED.value and m.left_at_ms is None
    ]
    if not active_members:
        raise ScheduleBlockedPreflightError(
            f"blocked_team_empty: assigned team '{team.name}' has 0 active members"
        )

    leadership = await _fetch_confirmed_leadership(
        calling=orchestration_calling, workspace_id=ws_uuid, team_id=team_uuid
    )
    leader_pid, debater_members = _select_leader_and_debaters(
        active_members=active_members, leadership=leadership
    )
    profile_ids = {m.profile_id for m in active_members if m.profile_id is not None}
    if leader_pid is not None:
        profile_ids.add(leader_pid)
    profiles = await fetch_profiles_by_id(calling=orchestration_calling, profile_ids=profile_ids)

    fallback_mod, fallback_debaters = configured_discussion_seats(request=request)
    leader_label = (
        leadership.leader_display_name
        if leadership is not None and leadership.leader_display_name
        else "Team Leader"
    )
    moderator_seat = _seat_from_profile_or_fallback(
        profile=profiles.get(leader_pid) if leader_pid is not None else None,
        fallback=fallback_mod,
        role_label=leader_label,
        is_moderator=True,
    )
    debater_seats = [
        _seat_from_profile_or_fallback(
            profile=profiles.get(m.profile_id) if m.profile_id is not None else None,
            fallback=fallback_debaters[idx % len(fallback_debaters)],
            role_label=m.role,
            is_moderator=False,
        )
        for idx, m in enumerate(debater_members[:8])
    ]
    while len(debater_seats) < 2:
        debater_seats.append(fallback_debaters[len(debater_seats) % len(fallback_debaters)])
    result = discussion_request_with_seats(
        request=request, moderator_seat=moderator_seat, debater_seats=debater_seats
    )
    return result


def discussion_request_with_seats(
    *,
    request: CreateDiscussionRequest,
    moderator_seat: DiscussionSeatSpecInputSchema,
    debater_seats: list[DiscussionSeatSpecInputSchema],
) -> CreateDiscussionRequest:
    """Lay out one Moderator and at least two debater seats as models or multiparty participants.

    Args:
        request: Base CreateDiscussionRequest configured on the schedule.
        moderator_seat: Resolved Moderator seat.
        debater_seats: Resolved debater seats (two or more).
    Return:
        CreateDiscussionRequest using the five-seat models layout, or participants beyond five.
    """
    if len(debater_seats) <= 5:
        padded = [*debater_seats, None, None, None]
        resolved_models = DiscussionModelsInputSchema(
            a=debater_seats[0],
            moderator=moderator_seat,
            b=debater_seats[1],
            c=padded[2],
            d=padded[3],
            e=padded[4],
        )
        return request.model_copy(update={"models": resolved_models, "participants": None})
    resolved_participants = [
        DiscussionParticipantSpecInputSchema(
            participantId="moderator",
            displayName=moderator_seat.label or "Moderator",
            role=DiscussionSeatRoleEnum.MODERATOR,
            provider=moderator_seat.provider,
            modelId=moderator_seat.model_id,
            effect=moderator_seat.effect,
            moderatorSystemPromptId=request.moderator_system_prompt_id,
            attachedSkills=list(moderator_seat.attached_skills),
            assistantCount=0,
        ),
        *[
            DiscussionParticipantSpecInputSchema(
                participantId=f"debater-{idx + 1}",
                displayName=seat.label or f"Debater {idx + 1}",
                role=DiscussionSeatRoleEnum.DEBATER,
                provider=seat.provider,
                modelId=seat.model_id,
                effect=seat.effect,
                attachedSkills=list(seat.attached_skills),
                assistantCount=0,
            )
            for idx, seat in enumerate(debater_seats)
        ],
    ]
    return request.model_copy(update={"models": None, "participants": resolved_participants})
