"""Native Organization Team roster and coordinator resolution from the Organization ledger."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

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
    discussion_request_with_seats,
    fetch_profiles_by_id,
)
from app.console.application.hub.schedule.organizer.console_schedule_organizer_app import (
    extract_strict_profile_model,
    resolve_organization_schedule_organizer,
)
from app.console.application.runtime.console_runtime_settings_app import load_cli_enabled_map
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.discussion.console_discussion_request_schema import (
    CreateDiscussionRequest,
    DiscussionSeatSpecInputSchema,
)
from app.console.schema.hub.console_schedule_schema import ScheduledDagRequest
from app.orchestration.application.inner_dto.types.organization.organization_native_types import (
    OrganizationLedgerResponseDict,
    OrganizationTeamDict,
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
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.utils.model_policy import is_retired_model

_SEAT_LABEL_MAX_CHARS = 120


@dataclass(frozen=True, slots=True, kw_only=True)
class NativeTeamSeat:
    """One ledger-owned Agent Profile seat with its ledger display name, role label and persona."""

    profile_id: UUID
    display_name: str | None
    role: str | None
    persona_skill_id: str | None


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


def _orchestrator_seat(*, ledger: OrganizationLedgerResponseDict, role: str) -> NativeTeamSeat:
    """Build the seat of the Organization's CEO orchestrator."""
    orchestrator = ledger["organization"]["orchestrator"]
    return NativeTeamSeat(
        profile_id=UUID(orchestrator["profileId"]),
        display_name=orchestrator["displayName"],
        role=role,
        persona_skill_id=None,
    )


def _bound_organizer_seat(
    *,
    ledger: OrganizationLedgerResponseDict,
    members: tuple[NativeTeamSeat, ...],
    organizer_profile_id: str,
) -> NativeTeamSeat:
    """Find the bound organizer as the CEO, a member of this team, or of another active team."""
    organizer_id = parse_canonical_non_nil_uuid(raw_value=organizer_profile_id)
    if organizer_id is None:
        raise ScheduleBlockedPreflightError(
            "blocked_organizer_invalid: bound organizer_profile_id is not a canonical UUID"
        )
    ceo = _orchestrator_seat(ledger=ledger, role="CEO · 오케스트레이터")
    for seat in (ceo, *members):
        if seat.profile_id == organizer_id:
            return seat
    for team in ledger["teams"]:
        if team["team"]["state"] != TeamStateEnum.ACTIVE.value:
            continue
        for member in team["members"]:
            if member["profileId"] == str(organizer_id):
                return NativeTeamSeat(
                    profile_id=organizer_id,
                    display_name=member["displayName"],
                    role=member["role"] or team["team"]["name"],
                    persona_skill_id=member["personaSkillId"],
                )
    raise ScheduleBlockedPreflightError(
        f"blocked_organizer_not_in_org: scheduled organizer '{organizer_id}' is no longer in "
        f"Organization '{ledger['organization']['displayName']}'"
    )


def _default_coordinator_seat(
    *,
    ledger: OrganizationLedgerResponseDict,
    team: OrganizationTeamDict,
    members: tuple[NativeTeamSeat, ...],
) -> NativeTeamSeat:
    """Return the ACTIVE team leader, or the CEO while the team has no active leader."""
    leadership = team["leadership"]
    if leadership["state"] != OrganizationTeamLeadershipStateEnum.ACTIVE.value:
        return _orchestrator_seat(ledger=ledger, role="Orchestrator")
    for seat in members:
        if str(seat.profile_id) == leadership["leaderProfileId"]:
            return seat
    raise ScheduleBlockedPreflightError(
        f"blocked_team_leader_unresolved: native team '{team['team']['name']}' "
        "leader is not a joined member"
    )


async def resolve_native_team_roster(
    *,
    calling: OrchestrationCalling,
    target: NativeTeamTarget,
    organizer_profile_id: str | None,
) -> NativeTeamRoster:
    """Read the Organization ledger and resolve one active native Team's roster and organizer.

    The ledger is the only authority: no workspace-scoped lookups and no fallback seats.

    Args:
        calling: Authenticated Orchestration caller.
        target: Native Organization and Team bound on the schedule.
        organizer_profile_id: Optional bound organizer Agent Profile UUID hosting this schedule.
    Return:
        NativeTeamRoster whose coordinator is the bound organizer, else ACTIVE leader, else CEO.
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
            persona_skill_id=member["personaSkillId"],
        )
        for member in team["members"]
    )
    if not members:
        raise ScheduleBlockedPreflightError(
            f"blocked_team_empty: native team '{team_name}' has 0 joined members"
        )
    if organizer_profile_id is not None and organizer_profile_id.strip():
        coordinator = _bound_organizer_seat(
            ledger=ledger, members=members, organizer_profile_id=organizer_profile_id
        )
    else:
        coordinator = _default_coordinator_seat(ledger=ledger, team=team, members=members)
    return NativeTeamRoster(
        team_name=team_name,
        coordinator=coordinator,
        members=tuple(seat for seat in members if seat is not coordinator),
    )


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
    database: ConsoleDatabase,
    organizer_profile_id: str | None,
) -> CreateDiscussionRequest:
    """Seat the bound schedule organizer (or team leader/CEO) as Moderator and members as debaters.

    Args:
        request: Base CreateDiscussionRequest configured on the schedule.
        target: Native Organization and Team bound on the schedule.
        orchestration_calling: Authenticated Orchestration caller.
        database: ConsoleDatabase owner for CLI enabled check.
        organizer_profile_id: Optional bound organizer Agent Profile UUID hosting this schedule.
    Return:
        CreateDiscussionRequest staffed exclusively from the Organization ledger without fallbacks.
    """
    async with database.create_session() as db_session:
        enabled_map = await load_cli_enabled_map(session=db_session)
    roster = await resolve_native_team_roster(
        calling=orchestration_calling,
        target=target,
        organizer_profile_id=organizer_profile_id,
    )
    if len(roster.members) < 2:
        raise ScheduleBlockedPreflightError(
            f"blocked_team_roster_insufficient: native team '{roster.team_name}' has "
            f"{len(roster.members)} debater(s) besides its organizer; a Discussion needs 2"
        )
    seats = (roster.coordinator, *roster.members)
    profiles = await fetch_profiles_by_id(
        calling=orchestration_calling, profile_ids={seat.profile_id for seat in seats}
    )
    resolved_seats: list[DiscussionSeatSpecInputSchema] = []
    for seat in seats:
        profile = profiles.get(seat.profile_id)
        resolved = extract_strict_profile_model(profile=profile)
        if profile is None or resolved is None:
            raise ScheduleBlockedPreflightError(
                f"blocked_team_profile_unresolved: Agent Profile '{seat.profile_id}' of native "
                f"team '{roster.team_name}' has no active model"
            )
        if not enabled_map.get(resolved.provider, True):
            raise ScheduleBlockedPreflightError(
                f"blocked_organizer_cli_disabled: Agent Profile '{resolved.display_name}' uses "
                f"disabled CLI provider '{resolved.provider}'"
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
                # The ledger holds no persona for the CEO; his comes from his profile.
                personaSkillId=seat.persona_skill_id or profile.persona_skill_id,
            )
        )
    result = discussion_request_with_seats(
        request=request, moderator_seat=resolved_seats[0], debater_seats=resolved_seats[1:]
    )
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedScheduledDagLaunchModelConfig:
    """Resolved coordinator model specification and merged excluded models for a scheduled DAG."""

    coordinator_provider: CliEngineEnum
    coordinator_model_id: str
    coordinator_effect: str
    excluded_models: list[str] | None


async def _collect_disabled_cli_model_ids(
    *,
    orchestration_calling: OrchestrationCalling,
    enabled_map: dict[str, bool],
) -> tuple[dict[str, bool], tuple[str, ...]]:
    """Collect active catalog model IDs belonging to disabled CLI providers.

    Args:
        orchestration_calling: Authenticated Orchestration caller for model catalog lookup.
        enabled_map: Loaded per-CLI enabled flags keyed by provider name.
    Return:
        Tuple of ``(enabled_map, disabled_model_ids)``.
    """
    if all(enabled_map.values()):
        return (enabled_map, ())
    try:
        catalog = await ConsoleModelCatalogApplication(
            orchestration_calling=orchestration_calling
        ).read_catalog()
    except BaseExcept, RuntimeError, ValueError, ValidationError:
        return (enabled_map, ())
    disabled_ids = tuple(
        dict.fromkeys(
            entry.id
            for entry in catalog.models
            if not enabled_map.get(str(entry.provider), True)
            and not is_retired_model(model=entry.id)
        )
    )
    return (enabled_map, disabled_ids)


async def resolve_disabled_cli_model_ids(
    *,
    orchestration_calling: OrchestrationCalling,
    session: AsyncSession,
) -> tuple[dict[str, bool], tuple[str, ...]]:
    """Load CLI enabled flags from ``session`` and collect active catalog IDs for disabled CLIs.

    Args:
        orchestration_calling: Authenticated Orchestration caller for model catalog lookup.
        session: Open async console database session.
    Return:
        Tuple of ``(enabled_map, disabled_model_ids)``.
    """
    enabled_map = await load_cli_enabled_map(session=session)
    result = await _collect_disabled_cli_model_ids(
        orchestration_calling=orchestration_calling,
        enabled_map=enabled_map,
    )
    return result


async def resolve_scheduled_dag_launch_model_config(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    request: ScheduledDagRequest,
    organization_id: UUID | None,
    team_id: UUID | None,
    organizer_profile_id: str | None,
) -> ResolvedScheduledDagLaunchModelConfig:
    """Resolve the bound organizer's live coordinator model for a scheduled DAG without fallbacks.

    If the bound organizer or configured model uses a disabled CLI provider, execution fails closed
    with ScheduleBlockedPreflightError instead of silently substituting another model.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        orchestration_calling: Authenticated Orchestration caller.
        request: Stored ScheduledDagRequest snapshot.
        organization_id: Optional Native Organization UUID owning the scheduled team.
        team_id: Optional Native Organization Team UUID bound on the schedule.
        organizer_profile_id: Optional Agent Profile UUID of the party who placed/hosts the schedule.
    Return:
        ResolvedScheduledDagLaunchModelConfig with verified coordinator and merged exclusions.
    """
    async with database.create_session() as db_session:
        loaded_enabled_map = await load_cli_enabled_map(session=db_session)
    enabled_map, disabled_models = await _collect_disabled_cli_model_ids(
        orchestration_calling=orchestration_calling,
        enabled_map=loaded_enabled_map,
    )
    provider = str(request.provider)
    model_id = request.model_id
    effect = request.effect

    if organization_id is not None and team_id is not None:
        organizer = await resolve_organization_schedule_organizer(
            calling=orchestration_calling,
            organization_id=organization_id,
            team_id=team_id,
            requested_organizer_profile_id=organizer_profile_id,
            enabled_map=enabled_map,
            for_preflight=True,
        )
        provider = organizer.provider
        model_id = organizer.model_id
        effect = organizer.effect
    elif organizer_profile_id is not None and organizer_profile_id.strip():
        org_pid = parse_canonical_non_nil_uuid(raw_value=organizer_profile_id)
        if org_pid is None:
            raise ScheduleBlockedPreflightError(
                "blocked_organizer_invalid: scheduled organizer_profile_id is not a canonical UUID"
            )
        profiles = await fetch_profiles_by_id(calling=orchestration_calling, profile_ids={org_pid})
        strict_model = extract_strict_profile_model(profile=profiles.get(org_pid))
        if strict_model is None:
            raise ScheduleBlockedPreflightError(
                f"blocked_organizer_profile_unresolved: Organizer Agent Profile '{org_pid}' has "
                "no active model configured"
            )
        provider = strict_model.provider
        model_id = strict_model.model_id
        effect = strict_model.effect

    if is_retired_model(model=model_id):
        raise ScheduleBlockedPreflightError(
            f"blocked_organizer_model_retired: Scheduled model '{model_id}' is retired"
        )
    if not enabled_map.get(provider, True):
        raise ScheduleBlockedPreflightError(
            f"blocked_organizer_cli_disabled: CLI provider '{provider}' for scheduled organizer "
            f"model '{model_id}' is disabled"
        )

    merged_excluded = [
        item
        for item in dict.fromkeys((*request.excluded_model_ids, *disabled_models))
        if item != model_id
    ]
    return ResolvedScheduledDagLaunchModelConfig(
        coordinator_provider=CliEngineEnum(provider),
        coordinator_model_id=model_id,
        coordinator_effect=effect,
        excluded_models=merged_excluded or None,
    )
