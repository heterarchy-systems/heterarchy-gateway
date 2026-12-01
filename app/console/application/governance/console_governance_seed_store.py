"""Election resolution, deadline expiration, and workspace seeding for console governance."""

from collections.abc import Sequence
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.governance.console_governance_store import (
    load_elections,
    load_teams,
    save_election,
    save_proposal,
    save_team,
)
from app.console.database.console_db_engine import read_meta_flag, save_meta_flag
from app.console.exceptions.console_exceptions import console_invalid_error
from app.console.schema.governance.console_governance_schema import (
    ElectionCandidateItem,
    GovernanceProposalItem,
    LeaderElectionItem,
    OrgTeamItem,
)
from app.console.utils.governance_utils import (
    TEAM_SCOPE_KIND,
    build_team_member,
    candidate_manifesto,
    compute_team_quorum,
    electorate_digest,
    install_leader,
    resolve_election,
    strongest_candidate,
    voter_eligibility,
)
from app.shared.ingredient_element.gateway.console_governance_enums import (
    ConsoleGovernanceBudgetEnum,
    ElectionStateEnum,
    ProposalStateEnum,
    TeamMemberRoleEnum,
    TeamStatusEnum,
)


def _try_build_election(
    *,
    team: OrgTeamItem,
    candidate_ids: Sequence[str],
    now_ms: int,
) -> tuple[LeaderElectionItem | None, str | None]:
    """Validate candidates and voters and construct an OPEN election without HTTPException.

    Args:
        team: Team holding the election.
        candidate_ids: Optional explicit candidates; defaults to every non-orchestrator member.
        now_ms: Current monotonic epoch ms.
    Return:
        Tuple of (OPEN LeaderElectionItem or None, validation error message or None).
    """
    pool = [m for m in team.members if m.role != TeamMemberRoleEnum.ORCHESTRATOR.value]
    wanted = {cid.strip() for cid in candidate_ids if cid.strip()}
    unknown = wanted - {m.agent_id for m in pool}
    if unknown:
        return (None, f"unknown candidate ids: {', '.join(sorted(unknown))}")
    candidates = [m for m in pool if not wanted or m.agent_id in wanted]
    voters = [
        m
        for m in team.members
        if voter_eligibility(tenure_minutes=m.tenure_minutes, performance_pct=m.performance_pct)[0]
    ]
    if not candidates:
        return (None, "a leader election needs at least one non-orchestrator candidate")
    if not voters:
        return (None, "a leader election needs at least one eligible voter")
    sla_ms = int(ConsoleGovernanceBudgetEnum.ELECTION_SLA_MS)
    election = LeaderElectionItem(
        election_id=f"elect-{uuid4().hex[:12]}",
        team_id=team.team_id,
        team_name=team.name,
        workspace_id=team.workspace_id,
        scope_kind=TEAM_SCOPE_KIND,
        state=ElectionStateEnum.OPEN.value,
        opened_at_ms=now_ms,
        deadline_ms=now_ms + sla_ms,
        resolved_at_ms=None,
        sla_within_5m_met=False,
        electorate_digest_sha256=electorate_digest(team_id=team.team_id, voters=voters),
        electorate_size=len(voters),
        quorum_required=compute_team_quorum(electorate_size=len(voters)),
        candidates=[
            ElectionCandidateItem(
                candidate_id=m.agent_id,
                display_name=m.display_name,
                model=m.model,
                manifesto=candidate_manifesto(member=m),
                tenure_minutes=m.tenure_minutes,
                performance_pct=m.performance_pct,
                yes_votes=0,
                no_votes=0,
                abstain_votes=0,
            )
            for m in candidates
        ],
        ballots=[],
        winner_agent_id=None,
        winner_agent_name=None,
    )
    result = (election, None)
    return result


def open_election(
    *,
    team: OrgTeamItem,
    candidate_ids: Sequence[str],
    now_ms: int,
) -> LeaderElectionItem:
    """Open a 5-minute SLA leader election with a frozen electorate.

    Args:
        team: Team holding the election.
        candidate_ids: Optional explicit candidates; defaults to every non-orchestrator member.
        now_ms: Current monotonic epoch ms.
    Return:
        New OPEN LeaderElectionItem.
    """
    election, error_message = _try_build_election(
        team=team,
        candidate_ids=candidate_ids,
        now_ms=now_ms,
    )
    if election is None:
        raise console_invalid_error(message=error_message or "cannot open leader election for team")
    return election


def try_open_election(*, team: OrgTeamItem, now_ms: int) -> LeaderElectionItem | None:
    """Open an automatic election when the team has candidates and eligible voters.

    Args:
        team: Newly formed team.
        now_ms: Current monotonic epoch ms.
    Return:
        OPEN election, or None when nobody can run or vote yet (team stays STANDBY).
    """
    election, _error_message = _try_build_election(
        team=team,
        candidate_ids=[],
        now_ms=now_ms,
    )
    return election


async def commit_election_resolution(
    *,
    session: AsyncSession,
    election: LeaderElectionItem,
    now_ms: int,
) -> None:
    """Persist a resolved election and install its winner as team leader.

    Args:
        session: Open async console database session.
        election: Resolved election.
        now_ms: Current epoch ms.
    Return:
        None.
    """
    await save_election(session=session, election=election)
    teams = {
        team.team_id: team
        for team in await load_teams(session=session, workspace_id=election.workspace_id)
    }
    team = teams.get(election.team_id)
    if team is not None:
        await save_team(
            session=session,
            team=install_leader(team=team, election=election, now_ms=now_ms),
        )


async def expire_overdue_elections(
    *, session: AsyncSession, workspace_id: str, now_ms: int
) -> None:
    """Resolve OPEN elections past their deadline as EXPIRED_FALLBACK.

    Args:
        session: Open async console database session.
        workspace_id: Workspace identifier.
        now_ms: Current epoch ms.
    Return:
        None.
    """
    for election in await load_elections(session=session, workspace_id=workspace_id):
        overdue = election.state == ElectionStateEnum.OPEN.value and now_ms > election.deadline_ms
        if overdue and election.candidates:
            winner = strongest_candidate(candidates=election.candidates)
            resolved = resolve_election(
                election=election,
                winner=winner,
                state=ElectionStateEnum.EXPIRED_FALLBACK,
                now_ms=now_ms,
            )
            await commit_election_resolution(session=session, election=resolved, now_ms=now_ms)


async def seed_workspace_governance(
    *, session: AsyncSession, workspace_id: str, now_ms: int
) -> None:
    """Seed one realistic team, open election and open proposal for a new workspace.

    Args:
        session: Open async console database session.
        workspace_id: Workspace identifier.
        now_ms: Current epoch ms.
    Return:
        None.
    """
    marker = f"governance_seeded_v1:{workspace_id}"
    if await read_meta_flag(session=session, key=marker) or await load_teams(
        session=session, workspace_id=workspace_id
    ):
        return
    team_id = f"team-{uuid4().hex[:12]}"
    orchestrator_id = f"agent-opus-{uuid4().hex[:6]}"
    team = OrgTeamItem(
        team_id=team_id,
        workspace_id=workspace_id,
        name="Core Autonomous Team",
        mission=(
            "Deliver contract-safe Heterarchy changes end to end: plan, build, verify and "
            "settle every Goal with an elected leader inside the 5-minute SLA."
        ),
        auto_form_threshold_n=int(ConsoleGovernanceBudgetEnum.DEFAULT_AUTO_FORM_THRESHOLD_N),
        orchestration_agent_id=orchestrator_id,
        orchestration_agent_name="Opus Orchestrator",
        leader_agent_id=None,
        leader_agent_name=None,
        leader_elected_at_ms=None,
        status=TeamStatusEnum.ELECTING_LEADER.value,
        members=[
            build_team_member(
                agent_id=orchestrator_id,
                display_name="Opus Orchestrator",
                model="claude-opus-5-5",
                role=TeamMemberRoleEnum.ORCHESTRATOR.value,
                tenure_minutes=240,
                performance_pct=94,
            ),
            build_team_member(
                agent_id=f"agent-hydrogen-{uuid4().hex[:6]}",
                display_name="Hydrogen Reviewer",
                model="gemini-4-hydrogen",
                role=TeamMemberRoleEnum.VERIFIER.value,
                tenure_minutes=180,
                performance_pct=88,
            ),
            build_team_member(
                agent_id=f"agent-sonnet-{uuid4().hex[:6]}",
                display_name="Sonnet Builder",
                model="claude-sonnet-5-5",
                role=TeamMemberRoleEnum.WORKER.value,
                tenure_minutes=95,
                performance_pct=76,
            ),
            build_team_member(
                agent_id=f"agent-carbon-{uuid4().hex[:6]}",
                display_name="Carbon Analyst",
                model="gemini-4-carbon",
                role=TeamMemberRoleEnum.WORKER.value,
                tenure_minutes=42,
                performance_pct=64,
            ),
            build_team_member(
                agent_id=f"agent-argon-{uuid4().hex[:6]}",
                display_name="Argon Scout",
                model="gemini-4-argon",
                role=TeamMemberRoleEnum.WORKER.value,
                tenure_minutes=18,
                performance_pct=22,
            ),
        ],
        created_at_ms=now_ms,
        updated_at_ms=now_ms,
    )
    await save_team(session=session, team=team)
    await save_election(
        session=session,
        election=open_election(team=team, candidate_ids=[], now_ms=now_ms),
    )
    await save_proposal(
        session=session,
        proposal=GovernanceProposalItem(
            proposal_id=f"prop-{uuid4().hex[:12]}",
            workspace_id=workspace_id,
            team_id=team_id,
            title="Architecture Review Council: fenced quorum for Broker cluster mode",
            description=(
                "Adopt a 3-node Broker cluster with quorum 2 and a monotonically increasing "
                "fencing epoch so a stale leader can never commit after a failover."
            ),
            category="ARCHITECTURE",
            state=ProposalStateEnum.OPEN.value,
            quorum_required=int(ConsoleGovernanceBudgetEnum.DEFAULT_PROPOSAL_QUORUM),
            pass_count=0,
            warn_count=0,
            block_count=0,
            votes=[],
            created_at_ms=now_ms,
        ),
    )
    await save_meta_flag(session=session, key=marker)
