"""Heterarchy organization governance: teams, 5-minute SLA leader elections and proposals."""

from uuid import uuid4

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.governance.console_governance_seed_store import (
    expire_overdue_elections,
    seed_workspace_governance,
    try_open_election,
)
from app.console.application.governance.console_governance_store import (
    build_governance_snapshot,
    find_team,
    load_elections,
    load_proposals,
    load_teams,
    resolve_team_member_models,
    save_election,
    save_proposal,
    save_team,
)
from app.console.database.console_db_engine import save_meta_flag
from app.console.database.console_governance_orm import LeaderElectionORM, OrgTeamORM
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
    console_invalid_error,
    console_not_found_error,
)
from app.console.schema.governance.console_governance_schema import (
    CastProposalVoteRequest,
    CreateGovernanceProposalRequest,
    CreateOrgTeamRequest,
    GovernanceProposalItem,
    OrganizationGovernanceResponse,
    OrgTeamItem,
    ProposalVoteItem,
)
from app.console.utils.governance_utils import (
    build_team_member,
    with_proposal_vote_update,
    with_team_status,
)
from app.console.utils.time_utils import next_monotonic_epoch_ms, now_epoch_ms
from app.shared.ingredient_element.gateway.console_governance_enums import (
    ConsoleGovernanceBudgetEnum,
    ProposalStateEnum,
    ProposalVerdictEnum,
    TeamMemberRoleEnum,
    TeamStatusEnum,
)

_MAX_TEAMS_PER_WORKSPACE = int(ConsoleGovernanceBudgetEnum.MAX_TEAMS_PER_WORKSPACE)
_MAX_TEAM_MEMBERS = int(ConsoleGovernanceBudgetEnum.MAX_TEAM_MEMBERS)


async def load_governance(
    *,
    session: AsyncSession,
    workspace_id: str,
    seed: bool = True,
) -> OrganizationGovernanceResponse:
    """Load governance state, seeding new workspaces and expiring overdue elections.

    Args:
        session: Open async console database session.
        workspace_id: Workspace identifier.
        seed: Whether to seed a workspace that never had teams.
    Return:
        OrganizationGovernanceResponse.
    """
    now_ms = now_epoch_ms()
    if seed:
        await seed_workspace_governance(session=session, workspace_id=workspace_id, now_ms=now_ms)
    await expire_overdue_elections(session=session, workspace_id=workspace_id, now_ms=now_ms)
    snapshot = await build_governance_snapshot(session=session, workspace_id=workspace_id)
    await session.commit()
    return snapshot


async def create_team(
    *,
    session: AsyncSession,
    request: CreateOrgTeamRequest,
) -> OrganizationGovernanceResponse:
    """Create a team and auto-open a 5-minute leader election when it reaches N members.

    Args:
        session: Open async console database session.
        request: Team creation request.
    Return:
        Updated OrganizationGovernanceResponse.
    """
    total_member_count = len(request.member_specs) + 1
    if total_member_count > _MAX_TEAM_MEMBERS:
        raise console_invalid_error(
            message=(
                f"team member count including orchestrator ({total_member_count}) exceeds "
                f"MAX_TEAM_MEMBERS ({_MAX_TEAM_MEMBERS})"
            )
        )
    valid_roles = {role.value for role in TeamMemberRoleEnum}
    bad_roles = sorted({spec.role for spec in request.member_specs} - valid_roles)
    if bad_roles:
        raise console_invalid_error(message=f"invalid member roles: {', '.join(bad_roles)}")
    orchestrator_model, worker_models = resolve_team_member_models(request=request)
    existing_teams = await load_teams(session=session, workspace_id=request.workspace_id)
    if len(existing_teams) >= _MAX_TEAMS_PER_WORKSPACE:
        raise console_conflict_error(
            message=(
                f"workspace '{request.workspace_id}' already has {len(existing_teams)} teams "
                f"(MAX_TEAMS_PER_WORKSPACE={_MAX_TEAMS_PER_WORKSPACE})"
            )
        )
    existing_elections = await load_elections(session=session, workspace_id=request.workspace_id)
    team_now_ms = next_monotonic_epoch_ms(
        base_ms=now_epoch_ms(),
        existing_timestamps=[team.created_at_ms for team in existing_teams],
    )
    election_now_ms = next_monotonic_epoch_ms(
        base_ms=team_now_ms,
        existing_timestamps=[item.opened_at_ms for item in existing_elections],
    )
    orchestrator_id = f"agent-orch-{uuid4().hex[:8]}"
    members = [
        build_team_member(
            agent_id=orchestrator_id,
            display_name=request.orchestration_agent_name,
            model=orchestrator_model,
            role=TeamMemberRoleEnum.ORCHESTRATOR.value,
            tenure_minutes=0,
            performance_pct=0,
        ),
        *(
            build_team_member(
                agent_id=spec.agent_id.strip() or f"agent-{uuid4().hex[:10]}",
                display_name=spec.display_name.strip(),
                model=resolved_model,
                role=spec.role,
                tenure_minutes=spec.tenure_minutes,
                performance_pct=spec.performance_pct,
            )
            for spec, resolved_model in zip(request.member_specs, worker_models, strict=True)
        ),
    ]
    if len({m.agent_id for m in members}) != len(members):
        raise console_invalid_error(message="member agent_id values must be unique")
    auto_elect = (
        request.trigger_leader_election
        and len(request.member_specs) >= request.auto_form_threshold_n
    )
    team = OrgTeamItem(
        team_id=f"team-{uuid4().hex[:12]}",
        workspace_id=request.workspace_id,
        name=request.name.strip(),
        mission=request.mission.strip(),
        auto_form_threshold_n=request.auto_form_threshold_n,
        orchestration_agent_id=orchestrator_id,
        orchestration_agent_name=request.orchestration_agent_name,
        leader_agent_id=None,
        leader_agent_name=None,
        leader_elected_at_ms=None,
        status=TeamStatusEnum.STANDBY.value,
        members=members,
        created_at_ms=team_now_ms,
        updated_at_ms=team_now_ms,
    )
    election = try_open_election(team=team, now_ms=election_now_ms) if auto_elect else None
    if election is not None:
        team = with_team_status(
            team=team,
            team_status=TeamStatusEnum.ELECTING_LEADER,
            updated_at_ms=team_now_ms,
        )
    await save_meta_flag(session=session, key=f"governance_seeded_v1:{request.workspace_id}")
    await save_team(session=session, team=team)
    if election is not None:
        await save_election(session=session, election=election)
    snapshot = await build_governance_snapshot(session=session, workspace_id=request.workspace_id)
    await session.commit()
    return snapshot


async def delete_team(
    *,
    session: AsyncSession,
    workspace_id: str,
    team_id: str,
) -> OrganizationGovernanceResponse:
    """Delete a team and its elections.

    Args:
        session: Open async console database session.
        workspace_id: Workspace identifier.
        team_id: Team identifier.
    Return:
        Updated OrganizationGovernanceResponse.
    """
    await find_team(session=session, workspace_id=workspace_id, team_id=team_id)
    await session.execute(
        delete(LeaderElectionORM).where(
            LeaderElectionORM.workspace_id == workspace_id,
            LeaderElectionORM.team_id == team_id,
        )
    )
    await session.execute(
        delete(OrgTeamORM).where(
            OrgTeamORM.workspace_id == workspace_id,
            OrgTeamORM.team_id == team_id,
        )
    )
    snapshot = await build_governance_snapshot(session=session, workspace_id=workspace_id)
    await session.commit()
    return snapshot


async def create_proposal(
    *,
    session: AsyncSession,
    request: CreateGovernanceProposalRequest,
) -> OrganizationGovernanceResponse:
    """Create an OPEN governance proposal.

    Args:
        session: Open async console database session.
        request: Proposal creation request.
    Return:
        Updated OrganizationGovernanceResponse.
    """
    team_id = (request.team_id or "").strip() or None
    if team_id is not None:
        await find_team(session=session, workspace_id=request.workspace_id, team_id=team_id)
    existing_proposals = await load_proposals(session=session, workspace_id=request.workspace_id)
    now_ms = next_monotonic_epoch_ms(
        base_ms=now_epoch_ms(),
        existing_timestamps=[item.created_at_ms for item in existing_proposals],
    )
    await save_proposal(
        session=session,
        proposal=GovernanceProposalItem(
            proposal_id=f"prop-{uuid4().hex[:12]}",
            workspace_id=request.workspace_id,
            team_id=team_id,
            title=request.title.strip(),
            description=request.description.strip(),
            category=request.category.strip().upper(),
            state=ProposalStateEnum.OPEN.value,
            quorum_required=request.quorum_required,
            pass_count=0,
            warn_count=0,
            block_count=0,
            votes=[],
            created_at_ms=now_ms,
        ),
    )
    snapshot = await build_governance_snapshot(session=session, workspace_id=request.workspace_id)
    await session.commit()
    return snapshot


async def cast_proposal_vote(
    *,
    session: AsyncSession,
    proposal_id: str,
    request: CastProposalVoteRequest,
) -> OrganizationGovernanceResponse:
    """Record a PASS/WARN/BLOCK vote and settle the proposal.

    Args:
        session: Open async console database session.
        proposal_id: Proposal identifier.
        request: Vote request.
    Return:
        Updated OrganizationGovernanceResponse.
    """
    verdict = request.verdict.strip().upper()
    if verdict not in {v.value for v in ProposalVerdictEnum}:
        raise console_invalid_error(message="verdict must be PASS, WARN or BLOCK")
    now_ms = now_epoch_ms()
    proposal = next(
        (
            p
            for p in await load_proposals(session=session, workspace_id=request.workspace_id)
            if p.proposal_id == proposal_id
        ),
        None,
    )
    if proposal is None:
        raise console_not_found_error(message=f"proposal '{proposal_id}' not found")
    if proposal.state != ProposalStateEnum.OPEN.value:
        raise console_conflict_error(
            message=f"proposal '{proposal_id}' is already {proposal.state}"
        )
    vote = ProposalVoteItem(
        vote_id=f"vote-{uuid4().hex[:12]}",
        voter_id=request.voter_id,
        voter_name=request.voter_name.strip() or request.voter_id,
        verdict=verdict,
        rationale=request.rationale,
        cast_at_ms=now_ms,
    )
    updated_proposal = with_proposal_vote_update(
        proposal=proposal,
        vote=vote,
        voter_id=request.voter_id,
    )
    await save_proposal(session=session, proposal=updated_proposal)
    snapshot = await build_governance_snapshot(session=session, workspace_id=request.workspace_id)
    await session.commit()
    return snapshot


class ConsoleGovernanceApplication:
    """Coordinate organization team lifecycle and architecture proposal voting."""

    def __init__(self, *, session: AsyncSession) -> None:
        """Bind the request-scoped database session.

        Args:
            session: Open async console database session.
        Return:
            None.
        """
        self._session = session

    async def read_governance(
        self,
        *,
        workspace_id: str,
    ) -> OrganizationGovernanceResponse:
        """Load governance state, seeding new workspaces and expiring overdue elections.

        Args:
            workspace_id: Target workspace identifier.
        Return:
            OrganizationGovernanceResponse.
        """
        result = await load_governance(session=self._session, workspace_id=workspace_id)
        return result

    async def create_team(
        self,
        *,
        request: CreateOrgTeamRequest,
    ) -> OrganizationGovernanceResponse:
        """Create an organization team and optionally open an automatic leader election.

        Args:
            request: Validated team creation request.
        Return:
            Updated OrganizationGovernanceResponse.
        """
        result = await create_team(session=self._session, request=request)
        return result

    async def delete_team(
        self,
        *,
        workspace_id: str,
        team_id: str,
    ) -> OrganizationGovernanceResponse:
        """Delete an organization team and its associated elections.

        Args:
            workspace_id: Target workspace identifier.
            team_id: Target team identifier.
        Return:
            Updated OrganizationGovernanceResponse.
        """
        result = await delete_team(
            session=self._session,
            workspace_id=workspace_id,
            team_id=team_id,
        )
        return result

    async def create_proposal(
        self,
        *,
        request: CreateGovernanceProposalRequest,
    ) -> OrganizationGovernanceResponse:
        """Create an OPEN governance proposal.

        Args:
            request: Validated proposal creation request.
        Return:
            Updated OrganizationGovernanceResponse.
        """
        result = await create_proposal(session=self._session, request=request)
        return result

    async def cast_proposal_vote(
        self,
        *,
        proposal_id: str,
        request: CastProposalVoteRequest,
    ) -> OrganizationGovernanceResponse:
        """Record a PASS/WARN/BLOCK vote and settle the proposal.

        Args:
            proposal_id: Target proposal identifier.
            request: Validated proposal vote request.
        Return:
            Updated OrganizationGovernanceResponse.
        """
        result = await cast_proposal_vote(
            session=self._session,
            proposal_id=proposal_id,
            request=request,
        )
        return result
