"""Console Hub persistence and 1-click full-organization deployment for Organization Presets."""

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.organization.console_org_control_app import (
    cascade_delete_organization_team,
)
from app.console.application.organization.console_team_preset_app import (
    _collect_occupied_org_profile_ids,
    _provision_profile_for_slot,
    _select_reusable_profile,
)
from app.console.database.console_hub_orm import OrganizationPresetORM
from app.console.exceptions.console_exceptions import (
    console_bad_request_error,
    console_not_found_error,
)
from app.console.schema.hub.console_org_preset_schema import (
    ApplyOrganizationPresetRequest,
    ApplyOrganizationPresetResponse,
    OrganizationPresetItem,
    OrganizationPresetsResponse,
    OrganizationPresetTeamSpec,
    UpsertOrganizationPresetRequest,
)
from app.console.schema.hub.console_team_preset_schema import (
    TeamPresetMemberSpec,
    normalize_team_preset_id,
)
from app.console.utils.time_utils import next_monotonic_epoch_ms, now_epoch_ms
from app.orchestration.application.organization.organization_native_app import (
    OrganizationNativeApplication,
)
from app.orchestration.application.profile_app import ProfileApplication
from app.orchestration.schema.organization.orchestration_native_organization_request_schema import (
    OrganizationCreateRequest,
    OrganizationTeamCreateRequest,
    OrganizationTeamDeleteRequest,
)
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationCreateResponse,
    OrganizationLedgerResponse,
    OrganizationTeamMutationResponse,
    WorkspaceOrganizationsResponse,
)
from app.orchestration.schema.profile.orchestration_profile_schema import (
    ProfileListResponse,
    ProfileResponse,
    UpdateProfileConfigRequest,
)
from app.orchestration.utils.orchestration_route_utils import (
    raise_on_orchestration_rejection as _raise_on_upstream_rejection,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.orchestration_filter import ProfileListFilter
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationStateEnum,
    TeamStateEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue


def _row_to_org_preset_item(*, row: OrganizationPresetORM) -> OrganizationPresetItem:
    """Convert one OrganizationPresetORM row into a validated OrganizationPresetItem.

    Args:
        row: Persisted OrganizationPresetORM entity.
    Return:
        Validated OrganizationPresetItem.
    """
    orchestrator = TeamPresetMemberSpec.model_validate(row.orchestrator_json)
    teams = [OrganizationPresetTeamSpec.model_validate(raw) for raw in row.teams_json]
    return OrganizationPresetItem(
        preset_id=row.preset_id,
        display_name=row.display_name,
        description=row.description,
        organization_purpose=row.organization_purpose,
        orchestrator=orchestrator,
        teams=teams,
        updated_at_ms=row.updated_at_ms,
    )


async def load_organization_presets(*, session: AsyncSession) -> list[OrganizationPresetItem]:
    """Load all persisted Organization Presets ordered by updated_at_ms DESC.

    Args:
        session: Open async console database session.
    Return:
        Ordered list of OrganizationPresetItem entries.
    """
    stmt = select(OrganizationPresetORM).order_by(
        OrganizationPresetORM.updated_at_ms.desc(),
        OrganizationPresetORM.preset_id.asc(),
    )
    rows = await session.scalars(stmt)
    return [_row_to_org_preset_item(row=row) for row in rows]


async def list_organization_presets_response(
    *,
    session: AsyncSession,
) -> OrganizationPresetsResponse:
    """Return the full OrganizationPresetsResponse inventory.

    Args:
        session: Open async console database session.
    Return:
        OrganizationPresetsResponse containing all saved organization presets.
    """
    presets = await load_organization_presets(session=session)
    return OrganizationPresetsResponse(presets=presets)


async def upsert_organization_preset_from_request(
    *,
    session: AsyncSession,
    payload: UpsertOrganizationPresetRequest,
) -> OrganizationPresetsResponse:
    """Insert or update one Organization Preset in PostgreSQL and return refreshed presets.

    Args:
        session: Open async console database session.
        payload: Validated UpsertOrganizationPresetRequest.
    Return:
        Updated OrganizationPresetsResponse.
    """
    existing_all = await load_organization_presets(session=session)
    updated_at_ms = next_monotonic_epoch_ms(
        base_ms=now_epoch_ms(),
        existing_timestamps=[
            item.updated_at_ms for item in existing_all if item.preset_id != payload.preset_id
        ],
    )
    orchestrator_serialized: JsonObject = payload.orchestrator.model_dump(mode="json")
    teams_serialized: list[JsonObject] = [team.model_dump(mode="json") for team in payload.teams]
    existing_row = await session.get(OrganizationPresetORM, payload.preset_id)
    if existing_row is None:
        session.add(
            OrganizationPresetORM(
                preset_id=payload.preset_id,
                display_name=payload.display_name,
                description=payload.description,
                organization_purpose=payload.organization_purpose,
                orchestrator_json=orchestrator_serialized,
                teams_json=teams_serialized,
                updated_at_ms=updated_at_ms,
            )
        )
    else:
        existing_row.display_name = payload.display_name
        existing_row.description = payload.description
        existing_row.organization_purpose = payload.organization_purpose
        existing_row.orchestrator_json = orchestrator_serialized
        existing_row.teams_json = teams_serialized
        existing_row.updated_at_ms = updated_at_ms
    await session.commit()
    return await list_organization_presets_response(session=session)


async def delete_organization_preset_and_list(
    *,
    session: AsyncSession,
    preset_id: str,
) -> OrganizationPresetsResponse:
    """Delete an Organization Preset by slug and return remaining presets.

    Args:
        session: Open async console database session.
        preset_id: Target preset identifier slug.
    Return:
        Updated OrganizationPresetsResponse.
    """
    cleaned = preset_id.strip().lstrip("$").lstrip("/").replace(" ", "-").lower()
    existing_row = await session.get(OrganizationPresetORM, cleaned)
    if existing_row is not None:
        await session.delete(existing_row)
        await session.commit()
    return await list_organization_presets_response(session=session)


async def _update_existing_ceo_profile(
    *,
    profile_app: ProfileApplication,
    orchestrator_profile_id: UUID,
    spec: TeamPresetMemberSpec,
) -> None:
    """Update an existing CEO Orchestrator profile to match the preset's orchestrator config.

    Args:
        profile_app: Request-scoped ProfileApplication.
        orchestrator_profile_id: Existing CEO Agent Profile UUID.
        spec: Desired TeamPresetMemberSpec for the CEO Orchestrator.
    """
    read_outcome = await profile_app.fetch_profile(profile_id=orchestrator_profile_id)
    _raise_on_upstream_rejection(outcome=read_outcome)
    current = ProfileResponse.model_validate(read_outcome.response)
    capabilities_wire: list[JsonValue] = list(spec.base_capabilities)
    wire_payload: JsonObject = {
        "requestId": str(uuid4()),
        "expectedRevision": current.revision,
        "displayName": spec.display_name,
        "preferredModel": spec.model_id,
        "preferredReasoning": spec.reasoning_effort,
        "personaSkillId": spec.persona_skill_id,
        "baseCapabilities": capabilities_wire,
        "executionPreference": {
            "cliEngine": spec.cli_engine,
            "preferredModel": spec.model_id,
            "preferredReasoning": spec.reasoning_effort,
            "capabilities": capabilities_wire,
            "rolePromptDigestHex": None,
        },
    }
    update_req = UpdateProfileConfigRequest.model_validate(wire_payload)
    update_outcome = await profile_app.update_profile_config(
        profile_id=orchestrator_profile_id,
        request=update_req,
    )
    _raise_on_upstream_rejection(outcome=update_outcome)


async def _resolve_or_provision_slot(
    *,
    profile_app: ProfileApplication,
    profiles: list[ProfileResponse],
    occupied_ids: set[str],
    slot: TeamPresetMemberSpec,
    reuse_idle_profiles: bool,
    reused_profile_ids: list[str],
    created_profile_ids: list[str],
) -> str:
    """Reuse an idle matching profile or provision a fresh profile for one preset slot.

    Args:
        profile_app: Request-scoped ProfileApplication.
        profiles: Fetched global active profiles.
        occupied_ids: Set of profile UUID strings already bound in this Organization.
        slot: Target preset slot specification.
        reuse_idle_profiles: Whether idle profile reuse is enabled.
        reused_profile_ids: Accumulator list of reused profile UUID strings.
        created_profile_ids: Accumulator list of newly created profile UUID strings.
    Return:
        Resolved canonical profile UUID string.
    """
    reusable = (
        _select_reusable_profile(profiles=profiles, occupied_ids=occupied_ids, slot=slot)
        if reuse_idle_profiles
        else None
    )
    if reusable is not None:
        resolved_id = str(reusable.profile_id)
        occupied_ids.add(resolved_id)
        reused_profile_ids.append(resolved_id)
        return resolved_id
    resolved_id = await _provision_profile_for_slot(profile_app=profile_app, slot=slot)
    occupied_ids.add(resolved_id)
    created_profile_ids.append(resolved_id)
    return resolved_id


async def _find_reusable_organization_id(
    *,
    org_app: OrganizationNativeApplication,
    workspace_id: UUID,
    requested_organization_id: str | None,
) -> UUID | None:
    """Return the requested active Organization, or the first active one of the workspace."""
    outcome = await org_app.fetch_workspace_organizations(workspace_id=workspace_id)
    active_ids: list[UUID] = []
    if outcome.body_kind is UpstreamReplyKind.RESULT:
        listing = WorkspaceOrganizationsResponse.model_validate(outcome.response)
        active_ids = [
            entry.organization.organization_id
            for entry in listing.organizations
            if entry.organization.state == OrganizationStateEnum.ACTIVE
        ]
    if requested_organization_id is None:
        return active_ids[0] if active_ids else None
    requested_id = UUID(requested_organization_id)
    if requested_id not in active_ids:
        raise console_not_found_error(
            message=(
                f"Active Organization '{requested_organization_id}' was not found "
                f"in workspace '{workspace_id}'"
            )
        )
    return requested_id


async def _delete_active_teams(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    org_app: OrganizationNativeApplication,
    organization_id: UUID,
    ledger: OrganizationLedgerResponse,
) -> OrganizationLedgerResponse:
    """Delete every team that is not retired and return the refreshed ledger."""
    for entry in ledger.teams:
        if entry.team.state == TeamStateEnum.RETIRED:
            continue
        outcome = await cascade_delete_organization_team(
            session=session,
            orchestration_calling=orchestration_calling,
            organization_id=organization_id,
            team_id=entry.team.team_id,
            request=OrganizationTeamDeleteRequest.model_validate(
                {"requestId": str(uuid4()), "expectedTeamRevision": entry.team.revision}
            ),
        )
        _raise_on_upstream_rejection(outcome=outcome)
    refreshed = await org_app.fetch_ledger(organization_id=organization_id)
    _raise_on_upstream_rejection(outcome=refreshed)
    return OrganizationLedgerResponse.model_validate(refreshed.response)


async def apply_organization_preset(
    *,
    session: AsyncSession,
    preset_id: str,
    payload: ApplyOrganizationPresetRequest,
    orchestration_calling: OrchestrationCalling,
) -> ApplyOrganizationPresetResponse:
    """Provision or reconfigure an Organization (CEO + Teams) in one click from a saved preset.

    Args:
        session: Open async console database session.
        preset_id: Saved Organization Preset identifier slug.
        payload: Validated ApplyOrganizationPresetRequest carrying workspace_id and options.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        ApplyOrganizationPresetResponse summarizing org, CEO, teams, and profiles.
    """
    normalized_id = normalize_team_preset_id(raw_id=preset_id)
    row = await session.get(OrganizationPresetORM, normalized_id)
    if row is None:
        raise console_not_found_error(f"Organization preset '{normalized_id}' was not found")
    preset = _row_to_org_preset_item(row=row)

    workspace_uuid = UUID(payload.workspace_id)
    org_app = OrganizationNativeApplication(calling=orchestration_calling)
    profile_app = ProfileApplication(orchestration_calling=orchestration_calling)

    profiles: list[ProfileResponse] = []
    if payload.reuse_idle_profiles:
        profiles_outcome = await profile_app.fetch_profiles(filters=ProfileListFilter(limit=64))
        _raise_on_upstream_rejection(outcome=profiles_outcome)
        profiles = list(ProfileListResponse.model_validate(profiles_outcome.response).root)

    if payload.create_new and payload.organization_id is not None:
        raise console_bad_request_error(
            message="create_new and organization_id cannot both be specified"
        )
    existing_org_id = (
        None
        if payload.create_new
        else await _find_reusable_organization_id(
            org_app=org_app,
            workspace_id=workspace_uuid,
            requested_organization_id=payload.organization_id,
        )
    )

    reused_profile_ids: list[str] = []
    created_profile_ids: list[str] = []
    occupied_ids: set[str] = set()

    if existing_org_id is not None:
        ledger_outcome = await org_app.fetch_ledger(organization_id=existing_org_id)
        _raise_on_upstream_rejection(outcome=ledger_outcome)
        ledger = OrganizationLedgerResponse.model_validate(ledger_outcome.response)
        orchestrator_uuid = ledger.organization.orchestrator.profile_id
        orchestrator_profile_id = str(orchestrator_uuid)
        await _update_existing_ceo_profile(
            profile_app=profile_app,
            orchestrator_profile_id=orchestrator_uuid,
            spec=preset.orchestrator,
        )
        reused_profile_ids.append(orchestrator_profile_id)
        if payload.replace_existing_teams:
            ledger = await _delete_active_teams(
                session=session,
                orchestration_calling=orchestration_calling,
                org_app=org_app,
                organization_id=existing_org_id,
                ledger=ledger,
            )
        occupied_ids = _collect_occupied_org_profile_ids(ledger=ledger)
        organization_uuid = existing_org_id
    else:
        orchestrator_profile_id = await _resolve_or_provision_slot(
            profile_app=profile_app,
            profiles=profiles,
            occupied_ids=occupied_ids,
            slot=preset.orchestrator,
            reuse_idle_profiles=payload.reuse_idle_profiles,
            reused_profile_ids=reused_profile_ids,
            created_profile_ids=created_profile_ids,
        )
        org_name = payload.organization_name or preset.display_name
        create_org_req = OrganizationCreateRequest.model_validate(
            {
                "requestId": str(uuid4()),
                "organizationId": str(uuid4()),
                "displayName": org_name,
                "purpose": preset.organization_purpose or preset.description,
                "orchestratorProfileId": orchestrator_profile_id,
            }
        )
        create_org_outcome = await org_app.create_organization(
            request=create_org_req,
            workspace_id=workspace_uuid,
        )
        _raise_on_upstream_rejection(outcome=create_org_outcome)
        created_org = OrganizationCreateResponse.model_validate(create_org_outcome.response)
        organization_uuid = created_org.organization.organization_id

    created_team_ids: list[str] = []
    for team_spec in preset.teams:
        members_wire: list[JsonValue] = []
        for slot in team_spec.members:
            resolved_member_id = await _resolve_or_provision_slot(
                profile_app=profile_app,
                profiles=profiles,
                occupied_ids=occupied_ids,
                slot=slot,
                reuse_idle_profiles=payload.reuse_idle_profiles,
                reused_profile_ids=reused_profile_ids,
                created_profile_ids=created_profile_ids,
            )
            members_wire.append(
                {
                    "profileId": resolved_member_id,
                    "role": slot.role_label,
                    "personaSkillId": slot.persona_skill_id,
                }
            )
        team_req = OrganizationTeamCreateRequest.model_validate(
            {
                "requestId": str(uuid4()),
                "teamId": str(uuid4()),
                "name": team_spec.team_name,
                "purpose": team_spec.purpose,
                "maxMembers": max(2, len(members_wire)),
                "members": members_wire,
            }
        )
        team_outcome = await org_app.create_team(
            organization_id=organization_uuid,
            request=team_req,
        )
        _raise_on_upstream_rejection(outcome=team_outcome)
        team_mutation = OrganizationTeamMutationResponse.model_validate(team_outcome.response)
        created_team_ids.append(str(team_mutation.team.team.team_id))

    return ApplyOrganizationPresetResponse(
        preset_id=preset.preset_id,
        organization_id=str(organization_uuid),
        orchestrator_profile_id=orchestrator_profile_id,
        created_team_ids=created_team_ids,
        created_profile_ids=created_profile_ids,
        reused_profile_ids=reused_profile_ids,
    )
