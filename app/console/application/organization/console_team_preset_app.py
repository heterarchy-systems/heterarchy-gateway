"""Console Hub persistence and 1-click Organization deployment for Team Profile Presets."""

import re
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.database.console_hub_orm import TeamPresetORM
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
    console_not_found_error,
)
from app.console.schema.hub.console_team_preset_schema import (
    ApplyTeamPresetRequest,
    ApplyTeamPresetResponse,
    TeamPresetItem,
    TeamPresetMemberSpec,
    TeamPresetsResponse,
    UpsertTeamPresetRequest,
    normalize_team_preset_id,
)
from app.console.utils.time_utils import next_monotonic_epoch_ms, now_epoch_ms
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.organization.organization_native_app import (
    OrganizationNativeApplication,
)
from app.orchestration.application.profile_app import ProfileApplication
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.organization.orchestration_native_organization_request_schema import (
    OrganizationTeamCreateRequest,
)
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationLedgerResponse,
    OrganizationTeamMutationResponse,
)
from app.orchestration.schema.profile.orchestration_profile_schema import (
    CreateProfileRequest,
    ProfileCreateResponse,
    ProfileListResponse,
    ProfileResponse,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept
from app.shared.filter_module.orchestration_filter import ProfileListFilter
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationStateEnum,
    TeamMembershipStateEnum,
    TeamStateEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue

_NON_ASCII_SLUG_RE = re.compile(r"[^a-z0-9-]+")


def _raise_on_upstream_rejection[ResultDictT](
    *,
    outcome: OrchestrationOutcomeDto[ResultDictT],
) -> None:
    """Re-raise an Orchestration rejection with its original status code and domain code.

    Args:
        outcome: Typed Orchestration outcome from an upstream call.
    Return:
        None when the call succeeded.
    Raises:
        OrchestrationExcept: Upstream call returned a domain rejection.
    """
    if outcome.body_kind is UpstreamReplyKind.ERROR:
        rejection = OrchestrationBackendErrorResponse.model_validate(outcome.response)
        raise OrchestrationExcept(
            status_code=outcome.status_code,
            code=rejection.code,
            message=rejection.message,
            retryable=rejection.retryable,
        )


def _build_stable_name(*, display_name: str, request_id: UUID) -> str:
    """Build a valid ASCII profile stableName from display_name and request_id suffix.

    Args:
        display_name: Human-readable profile display name.
        request_id: Non-nil request UUID used for collision-free suffixing.
    Return:
        Lowercase ASCII slug suitable for CreateProfileRequest.stableName.
    """
    lowered = display_name.strip().lower().replace("_", "-").replace(" ", "-")
    slug = _NON_ASCII_SLUG_RE.sub("-", lowered).strip("-")
    suffix = str(request_id).split("-", 1)[0]
    base = slug[:40].rstrip("-") if slug else "preset-agent"
    return f"{base}-{suffix}"


def _row_to_team_preset_item(*, row: TeamPresetORM) -> TeamPresetItem:
    """Convert one TeamPresetORM database row into a validated TeamPresetItem.

    Args:
        row: Persisted TeamPresetORM entity.
    Return:
        Validated TeamPresetItem.
    """
    members = [TeamPresetMemberSpec.model_validate(raw) for raw in row.members_json]
    return TeamPresetItem(
        preset_id=row.preset_id,
        display_name=row.display_name,
        description=row.description,
        members=members,
        updated_at_ms=row.updated_at_ms,
    )


async def load_team_presets(*, session: AsyncSession) -> list[TeamPresetItem]:
    """Load all persisted Team Profile Presets ordered by updated_at_ms DESC.

    Args:
        session: Open async console database session.
    Return:
        Ordered list of TeamPresetItem entries.
    """
    stmt = select(TeamPresetORM).order_by(
        TeamPresetORM.updated_at_ms.desc(),
        TeamPresetORM.preset_id.asc(),
    )
    rows = await session.scalars(stmt)
    return [_row_to_team_preset_item(row=row) for row in rows]


async def list_team_presets_response(*, session: AsyncSession) -> TeamPresetsResponse:
    """Return the full TeamPresetsResponse inventory.

    Args:
        session: Open async console database session.
    Return:
        TeamPresetsResponse containing all saved presets.
    """
    presets = await load_team_presets(session=session)
    return TeamPresetsResponse(presets=presets)


async def upsert_team_preset_from_request(
    *,
    session: AsyncSession,
    payload: UpsertTeamPresetRequest,
) -> TeamPresetsResponse:
    """Insert or update one Team Profile Preset in PostgreSQL and return refreshed presets.

    Args:
        session: Open async console database session.
        payload: Validated UpsertTeamPresetRequest.
    Return:
        Updated TeamPresetsResponse.
    """
    existing_all = await load_team_presets(session=session)
    updated_at_ms = next_monotonic_epoch_ms(
        base_ms=now_epoch_ms(),
        existing_timestamps=[
            item.updated_at_ms for item in existing_all if item.preset_id != payload.preset_id
        ],
    )
    members_serialized: list[JsonObject] = [
        member.model_dump(mode="json") for member in payload.members
    ]
    existing_row = await session.get(TeamPresetORM, payload.preset_id)
    if existing_row is None:
        session.add(
            TeamPresetORM(
                preset_id=payload.preset_id,
                display_name=payload.display_name,
                description=payload.description,
                members_json=members_serialized,
                updated_at_ms=updated_at_ms,
            )
        )
    else:
        existing_row.display_name = payload.display_name
        existing_row.description = payload.description
        existing_row.members_json = members_serialized
        existing_row.updated_at_ms = updated_at_ms
    await session.commit()
    return await list_team_presets_response(session=session)


async def delete_team_preset_and_list(
    *,
    session: AsyncSession,
    preset_id: str,
) -> TeamPresetsResponse:
    """Delete a Team Profile Preset by slug and return remaining presets.

    Args:
        session: Open async console database session.
        preset_id: Target preset identifier slug.
    Return:
        Updated TeamPresetsResponse.
    """
    cleaned = preset_id.strip().lstrip("$").lstrip("/").replace(" ", "-").lower()
    existing_row = await session.get(TeamPresetORM, cleaned)
    if existing_row is not None:
        await session.delete(existing_row)
        await session.commit()
    return await list_team_presets_response(session=session)


def _collect_occupied_org_profile_ids(*, ledger: OrganizationLedgerResponse) -> set[str]:
    """Collect all Agent Profile UUIDs already bound to the Organization Orchestrator or active Teams.

    Args:
        ledger: Validated OrganizationLedgerResponse for the target Organization.
    Return:
        Set of lowercase hyphenated profile UUID strings currently occupied in the Organization.
    """
    occupied: set[str] = {str(ledger.organization.orchestrator.profile_id)}
    for team_entry in ledger.teams:
        if team_entry.team.state == TeamStateEnum.RETIRED:
            continue
        for member in team_entry.members:
            if member.state == TeamMembershipStateEnum.JOINED and member.profile_id is not None:
                occupied.add(str(member.profile_id))
    return occupied


def _profile_matches_slot(*, profile: ProfileResponse, slot: TeamPresetMemberSpec) -> bool:
    """Check whether an active idle Agent Profile matches a Team Preset member slot configuration.

    Args:
        profile: Candidate active global Agent Profile.
        slot: Declarative TeamPresetMemberSpec from the preset.
    Return:
        True when engine, model, reasoning effort, and persona skill match.
    """
    if str(profile.lifecycle_state).lower() != "active":
        return False
    pref = profile.execution_preference
    engine = str(pref.cli_engine).lower() if pref is not None else ""
    model = (pref.preferred_model if pref is not None else profile.preferred_model) or ""
    effort = (pref.preferred_reasoning if pref is not None else profile.preferred_reasoning) or ""
    persona = profile.persona_skill_id or None
    expected_persona = slot.persona_skill_id or None
    return (
        engine == slot.cli_engine.lower()
        and model == slot.model_id
        and effort.lower() == slot.reasoning_effort.lower()
        and persona == expected_persona
    )


def _select_reusable_profile(
    *,
    profiles: list[ProfileResponse],
    occupied_ids: set[str],
    slot: TeamPresetMemberSpec,
) -> ProfileResponse | None:
    """Select the best matching unassigned active Agent Profile for one preset slot.

    Args:
        profiles: All fetched global Agent Profiles.
        occupied_ids: Profile UUIDs already occupied in the Organization or earlier slots.
        slot: Target preset member specification.
    Return:
        Matching unassigned ProfileResponse, preferring exact display_name match, or None.
    """
    candidates = [
        item
        for item in profiles
        if str(item.profile_id) not in occupied_ids
        and _profile_matches_slot(profile=item, slot=slot)
    ]
    for candidate in candidates:
        if candidate.display_name.strip() == slot.display_name.strip():
            return candidate
    return candidates[0] if candidates else None


async def _provision_profile_for_slot(
    *,
    profile_app: ProfileApplication,
    slot: TeamPresetMemberSpec,
) -> str:
    """Create a fresh global Agent Profile configured exactly for one preset member slot.

    Args:
        profile_app: Request-scoped ProfileApplication.
        slot: Declarative TeamPresetMemberSpec to provision.
    Return:
        Newly created canonical Agent Profile UUID string.
    """
    request_id = uuid4()
    capabilities_wire: list[JsonValue] = list(slot.base_capabilities)
    wire_payload: JsonObject = {
        "requestId": str(request_id),
        "stableName": _build_stable_name(display_name=slot.display_name, request_id=request_id),
        "displayName": slot.display_name,
        "preferredModel": slot.model_id,
        "preferredReasoning": slot.reasoning_effort,
        "personaSkillId": slot.persona_skill_id,
        "baseCapabilities": capabilities_wire,
        "executionPreference": {
            "cliEngine": slot.cli_engine,
            "preferredModel": slot.model_id,
            "preferredReasoning": slot.reasoning_effort,
            "capabilities": capabilities_wire,
            "rolePromptDigestHex": None,
        },
    }
    create_req = CreateProfileRequest.model_validate(wire_payload)
    outcome = await profile_app.create_profile(request=create_req)
    _raise_on_upstream_rejection(outcome=outcome)
    created = ProfileCreateResponse.model_validate(outcome.response)
    return str(created.profile.profile_id)


async def apply_team_preset(
    *,
    session: AsyncSession,
    preset_id: str,
    payload: ApplyTeamPresetRequest,
    orchestration_calling: OrchestrationCalling,
) -> ApplyTeamPresetResponse:
    """Provision or reuse Agent Profiles and create a Native Organization Team from a saved preset.

    Args:
        session: Open async console database session.
        preset_id: Saved Team Preset identifier slug.
        payload: Validated ApplyTeamPresetRequest carrying target organization_id.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        ApplyTeamPresetResponse receipt with team mutation and reused/created profile IDs.
    Raises:
        HTTPException: Preset does not exist or target Organization is archived.
        OrchestrationExcept: Upstream Orchestration rejected profile or team creation.
    """
    normalized_id = normalize_team_preset_id(raw_id=preset_id)
    row = await session.get(TeamPresetORM, normalized_id)
    if row is None:
        raise console_not_found_error(f"Team preset '{normalized_id}' was not found")
    preset = _row_to_team_preset_item(row=row)

    organization_uuid = UUID(payload.organization_id)
    org_app = OrganizationNativeApplication(calling=orchestration_calling)
    ledger_outcome = await org_app.fetch_ledger(organization_id=organization_uuid)
    _raise_on_upstream_rejection(outcome=ledger_outcome)
    ledger = OrganizationLedgerResponse.model_validate(ledger_outcome.response)
    if ledger.organization.state != OrganizationStateEnum.ACTIVE:
        raise console_conflict_error(
            f"Organization '{payload.organization_id}' is not ACTIVE and cannot add teams"
        )

    occupied_ids = _collect_occupied_org_profile_ids(ledger=ledger)
    profile_app = ProfileApplication(orchestration_calling=orchestration_calling)
    profiles: list[ProfileResponse] = []
    if payload.reuse_idle_profiles:
        profiles_outcome = await profile_app.fetch_profiles(filters=ProfileListFilter(limit=64))
        _raise_on_upstream_rejection(outcome=profiles_outcome)
        profiles = list(ProfileListResponse.model_validate(profiles_outcome.response).root)

    reused_profile_ids: list[str] = []
    created_profile_ids: list[str] = []
    members_wire: list[JsonValue] = []
    for slot in preset.members:
        reusable = (
            _select_reusable_profile(profiles=profiles, occupied_ids=occupied_ids, slot=slot)
            if payload.reuse_idle_profiles
            else None
        )
        if reusable is not None:
            resolved_id = str(reusable.profile_id)
            occupied_ids.add(resolved_id)
            reused_profile_ids.append(resolved_id)
        else:
            resolved_id = await _provision_profile_for_slot(profile_app=profile_app, slot=slot)
            occupied_ids.add(resolved_id)
            created_profile_ids.append(resolved_id)
        members_wire.append(
            {
                "profileId": resolved_id,
                "role": slot.role_label,
                "personaSkillId": slot.persona_skill_id,
            }
        )

    team_name = payload.team_name if payload.team_name is not None else preset.display_name
    team_purpose = payload.purpose if payload.purpose is not None else preset.description
    team_request = OrganizationTeamCreateRequest.model_validate(
        {
            "requestId": str(uuid4()),
            "teamId": str(uuid4()),
            "name": team_name,
            "purpose": team_purpose,
            "maxMembers": max(2, len(members_wire)),
            "members": members_wire,
        }
    )
    team_outcome = await org_app.create_team(
        organization_id=organization_uuid,
        request=team_request,
    )
    _raise_on_upstream_rejection(outcome=team_outcome)
    team_mutation = OrganizationTeamMutationResponse.model_validate(team_outcome.response)
    return ApplyTeamPresetResponse(
        preset=preset,
        team_mutation=team_mutation,
        reused_profile_ids=reused_profile_ids,
        created_profile_ids=created_profile_ids,
    )
