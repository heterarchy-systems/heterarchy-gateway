"""Native Organization Team roster and coordinator resolution from the Organization ledger."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from app.console.application.hub.schedule.console_schedule_continuity_app import (
    parse_canonical_non_nil_uuid,
)
from app.console.application.hub.schedule.console_schedule_dag_scope_app import (
    ScheduleBlockedPreflightError,
)
from app.console.application.hub.schedule.console_schedule_team_app import (
    configured_discussion_seats,
    discussion_request_with_seats,
    extract_profile_model,
    fetch_profiles_by_id,
)
from app.console.schema.discussion.console_discussion_schema import (
    CreateDiscussionRequest,
    DiscussionSeatSpecInputSchema,
)
from app.orchestration.application.organization.organization_native_app import (
    OrganizationNativeApplication,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception.base_exception import BaseExcept
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    DiscussionSeatProviderEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationTeamLeadershipStateEnum,
    TeamStateEnum,
)

_SEAT_LABEL_MAX_CHARS = 120


@dataclass(frozen=True, slots=True, kw_only=True)
class NativeTeamSeat:
    """One ledger-owned Agent Profile seat with its ledger display name and role label."""

    profile_id: UUID
    display_name: str | None
    role: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class NativeTeamRoster:
    """Ledger-resolved coordinator and the remaining JOINED members of one native Team."""

    team_name: str
    coordinator: NativeTeamSeat
    members: tuple[NativeTeamSeat, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class NativeTeamTarget:
    """Canonical native Organization and Team identities bound on one schedule."""

    organization_id: UUID
    team_id: UUID


def parse_native_team_target(
    *, organization_id: str | None, team_id: str | None
) -> NativeTeamTarget | None:
    """Parse a schedule's native team target; None selects the legacy or team-less path.

    Args:
        organization_id: Persisted schedules.organization_id value.
        team_id: Persisted schedules.team_id value.
    Return:
        NativeTeamTarget when organization_id is bound, else None.
    """
    if organization_id is None:
        return None
    org_uuid = parse_canonical_non_nil_uuid(raw_value=organization_id)
    team_uuid = parse_canonical_non_nil_uuid(raw_value=team_id)
    if org_uuid is None or team_uuid is None:
        raise ScheduleBlockedPreflightError(
            "blocked_team_target_invalid: native Organization team target is not canonical"
        )
    result = NativeTeamTarget(organization_id=org_uuid, team_id=team_uuid)
    return result


def _parse_profile_id(*, raw_value: str | None, team_name: str) -> UUID:
    """Parse a ledger profile identity, rejecting the absent profile of a non-profile member.

    Args:
        raw_value: Ledger profileId value.
        team_name: Team display name for the failure reason.
    Return:
        Parsed profile UUID.
    """
    if raw_value is None:
        raise ScheduleBlockedPreflightError(
            f"blocked_team_member_profile: native team '{team_name}' has a member without a profile"
        )
    result = UUID(raw_value)
    return result


async def resolve_native_team_roster(
    *,
    calling: OrchestrationCalling,
    target: NativeTeamTarget,
) -> NativeTeamRoster:
    """Read the Organization ledger and resolve one active native Team's roster and coordinator.

    The ledger is the only authority: no workspace-scoped lookups and no fallback seats.

    Args:
        calling: Authenticated Orchestration caller.
        target: Native Organization and Team bound on the schedule.
    Return:
        NativeTeamRoster whose coordinator is the ACTIVE leader, else the Orchestrator.
    """
    try:
        outcome = await OrganizationNativeApplication(calling=calling).fetch_ledger(
            organization_id=target.organization_id
        )
    except BaseExcept as error:
        raise ScheduleBlockedPreflightError(
            f"blocked_org_ledger: Organization ledger read failed ({error.status_code})"
        ) from error
    ledger = outcome.response
    if outcome.body_kind is not UpstreamReplyKind.RESULT or "teams" not in ledger:
        code = ledger["code"] if "code" in ledger else "unknown"
        raise ScheduleBlockedPreflightError(
            f"blocked_org_ledger: Orchestration rejected Organization ledger "
            f"({outcome.status_code} {code})"
        )
    team = next(
        (item for item in ledger["teams"] if item["team"]["teamId"] == str(target.team_id)), None
    )
    if team is None:
        raise ScheduleBlockedPreflightError(
            f"blocked_team_missing: native team '{target.team_id}' was not found in Organization ledger"
        )
    team_name = team["team"]["name"]
    if team["team"]["state"] != TeamStateEnum.ACTIVE.value:
        raise ScheduleBlockedPreflightError(
            f"blocked_team_retired: native team '{team_name}' is {team['team']['state']}"
        )
    members = tuple(
        NativeTeamSeat(
            profile_id=_parse_profile_id(raw_value=member["profileId"], team_name=team_name),
            display_name=member["displayName"],
            role=member["role"],
        )
        for member in team["members"]
    )
    if not members:
        raise ScheduleBlockedPreflightError(
            f"blocked_team_empty: native team '{team_name}' has 0 joined members"
        )
    leadership = team["leadership"]
    if leadership["state"] != OrganizationTeamLeadershipStateEnum.ACTIVE.value:
        orchestrator = ledger["organization"]["orchestrator"]
        result = NativeTeamRoster(
            team_name=team_name,
            coordinator=NativeTeamSeat(
                profile_id=UUID(orchestrator["profileId"]),
                display_name=orchestrator["displayName"],
                role="Orchestrator",
            ),
            members=members,
        )
        return result
    leader_profile = leadership["leaderProfileId"]
    leader = next(
        (
            seat
            for seat in members
            if leader_profile is not None and str(seat.profile_id) == leader_profile
        ),
        None,
    )
    if leader is None:
        raise ScheduleBlockedPreflightError(
            f"blocked_team_leader_unresolved: native team '{team_name}' leader is not a joined member"
        )
    result = NativeTeamRoster(
        team_name=team_name,
        coordinator=leader,
        members=tuple(seat for seat in members if seat is not leader),
    )
    return result


def _seat_label(*, seat: NativeTeamSeat, profile_label: str) -> str:
    """Compose a bounded seat label from the ledger display name and role label.

    Args:
        seat: Ledger seat.
        profile_label: Agent Profile display label used when the ledger has no display name.
    Return:
        Display label of at most 120 characters.
    """
    name = seat.display_name.strip() if seat.display_name and seat.display_name.strip() else None
    base = name or profile_label
    label = f"{base} · {seat.role.strip()}" if seat.role and seat.role.strip() else base
    return label[:_SEAT_LABEL_MAX_CHARS]


async def apply_native_team_roster_to_discussion_request(
    *,
    request: CreateDiscussionRequest,
    target: NativeTeamTarget,
    orchestration_calling: OrchestrationCalling,
) -> CreateDiscussionRequest:
    """Seat the native Team coordinator as Moderator and its other JOINED members as debaters.

    Args:
        request: Base CreateDiscussionRequest configured on the schedule.
        target: Native Organization and Team bound on the schedule.
        orchestration_calling: Authenticated Orchestration caller.
    Return:
        CreateDiscussionRequest staffed exclusively from the Organization ledger roster.
    """
    roster = await resolve_native_team_roster(calling=orchestration_calling, target=target)
    if len(roster.members) < 2:
        raise ScheduleBlockedPreflightError(
            f"blocked_team_roster_insufficient: native team '{roster.team_name}' has "
            f"{len(roster.members)} debater(s) besides its coordinator; a Discussion needs 2"
        )
    seats = (roster.coordinator, *roster.members)
    profiles = await fetch_profiles_by_id(
        calling=orchestration_calling, profile_ids={seat.profile_id for seat in seats}
    )
    configured_moderator, _ = configured_discussion_seats(request=request)
    resolved_seats: list[DiscussionSeatSpecInputSchema] = []
    for seat in seats:
        resolved = extract_profile_model(
            profile=profiles.get(seat.profile_id),
            fallback_provider=str(configured_moderator.provider),
            fallback_effect=configured_moderator.effect,
        )
        if resolved is None:
            raise ScheduleBlockedPreflightError(
                f"blocked_team_profile_unresolved: Agent Profile '{seat.profile_id}' of native "
                f"team '{roster.team_name}' has no active model"
            )
        resolved_seats.append(
            DiscussionSeatSpecInputSchema(
                id=resolved.model_id,
                label=_seat_label(seat=seat, profile_label=resolved.display_name),
                provider=DiscussionSeatProviderEnum(resolved.provider),
                modelId=resolved.model_id,
                effect=resolved.effect,
                assistantCount=0,
                assistant=None,
                attachedSkills=[],
            )
        )
    result = discussion_request_with_seats(
        request=request, moderator_seat=resolved_seats[0], debater_seats=resolved_seats[1:]
    )
    return result
