"""5-minute SLA leader election workflows for Console organization governance."""

from collections.abc import Callable
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.governance.console_governance_seed_store import (
    commit_election_resolution,
    expire_overdue_elections,
    open_election,
)
from app.console.application.governance.console_governance_store import (
    build_governance_snapshot,
    find_election,
    find_team,
    load_elections,
    save_election,
    save_team,
)
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
    console_forbidden_error,
    console_invalid_error,
)
from app.console.schema.governance.console_governance_schema import (
    CastElectionBallotRequest,
    ElectionBallotItem,
    LeaderElectionItem,
    OrganizationGovernanceResponse,
    OrgTeamItem,
    OrgTeamMemberItem,
    SimulateElectionRequest,
    StartLeaderElectionRequest,
)
from app.console.utils.governance_utils import (
    resolve_election,
    strongest_candidate,
    with_election_tallies,
    with_team_status,
)
from app.console.utils.time_utils import next_monotonic_epoch_ms, now_epoch_ms
from app.shared.ingredient_element.gateway.console_governance_enums import (
    BallotChoiceEnum,
    ElectionStateEnum,
    TeamStatusEnum,
)


async def start_election(
    *,
    session: AsyncSession,
    request: StartLeaderElectionRequest,
    clock_ms: Callable[[], int] = now_epoch_ms,
) -> OrganizationGovernanceResponse:
    """Open a fresh 5-minute SLA leader election on a team.

    Args:
        session: Open async console database session.
        request: Election start request.
        clock_ms: Epoch millisecond clock source.
    Return:
        Updated OrganizationGovernanceResponse.
    """
    base_ms = clock_ms()
    await expire_overdue_elections(
        session=session, workspace_id=request.workspace_id, now_ms=base_ms
    )
    team = await find_team(
        session=session, workspace_id=request.workspace_id, team_id=request.team_id
    )
    existing_elections = await load_elections(session=session, workspace_id=request.workspace_id)
    already_open = any(
        e.team_id == team.team_id and e.state == ElectionStateEnum.OPEN.value
        for e in existing_elections
    )
    if already_open:
        raise console_conflict_error(
            message=f"team '{team.team_id}' already has an OPEN leader election"
        )
    election_ms = next_monotonic_epoch_ms(
        base_ms=base_ms,
        existing_timestamps=[item.opened_at_ms for item in existing_elections],
    )
    await save_election(
        session=session,
        election=open_election(team=team, candidate_ids=request.candidate_ids, now_ms=election_ms),
    )
    await save_team(
        session=session,
        team=with_team_status(
            team=team,
            team_status=TeamStatusEnum.ELECTING_LEADER,
            updated_at_ms=election_ms,
        ),
    )
    snapshot = await build_governance_snapshot(session=session, workspace_id=request.workspace_id)
    await session.commit()
    return snapshot


async def _record_ballot(
    *,
    session: AsyncSession,
    election: LeaderElectionItem,
    voter: OrgTeamMemberItem,
    candidate_id: str,
    choice: str,
    rationale: str,
    now_ms: int,
) -> LeaderElectionItem:
    """Record (or replace) one voter's ballot, then elect a leader on quorum.

    Args:
        session: Open async console database session.
        election: OPEN election.
        voter: Eligible voter.
        candidate_id: Candidate the ballot refers to.
        choice: YES, NO or ABSTAIN.
        rationale: Ballot rationale.
        now_ms: Current epoch ms.
    Return:
        Updated (possibly ELECTED) election, flushed to session.
    """
    ballot = ElectionBallotItem(
        ballot_id=f"ballot-{uuid4().hex[:12]}",
        voter_id=voter.agent_id,
        voter_name=voter.display_name,
        candidate_id=candidate_id,
        choice=choice,
        rationale=rationale,
        cast_at_ms=now_ms,
    )
    ballots = [b for b in election.ballots if b.voter_id != voter.agent_id] + [ballot]
    updated = with_election_tallies(election=election, ballots=ballots)
    reached = [c for c in updated.candidates if c.yes_votes >= updated.quorum_required]
    if reached:
        resolved = resolve_election(
            election=updated,
            winner=reached[0],
            state=ElectionStateEnum.ELECTED,
            now_ms=now_ms,
        )
        await commit_election_resolution(session=session, election=resolved, now_ms=now_ms)
        return resolved
    await save_election(session=session, election=updated)
    return updated


async def _open_election_and_team(
    *,
    session: AsyncSession,
    workspace_id: str,
    election_id: str,
    now_ms: int,
) -> tuple[LeaderElectionItem, OrgTeamItem]:
    """Load an election that must still be OPEN and its team.

    Args:
        session: Open async console database session.
        workspace_id: Workspace identifier.
        election_id: Election identifier.
        now_ms: Current epoch ms.
    Return:
        Tuple of the OPEN election and its team.
    """
    await expire_overdue_elections(session=session, workspace_id=workspace_id, now_ms=now_ms)
    election = await find_election(
        session=session,
        workspace_id=workspace_id,
        election_id=election_id,
    )
    if election.state != ElectionStateEnum.OPEN.value:
        await session.commit()
        raise console_conflict_error(
            message=f"election '{election_id}' is already {election.state}"
        )
    team = await find_team(session=session, workspace_id=workspace_id, team_id=election.team_id)
    result = (election, team)
    return result


async def cast_election_ballot(
    *,
    session: AsyncSession,
    election_id: str,
    request: CastElectionBallotRequest,
    clock_ms: Callable[[], int] = now_epoch_ms,
) -> OrganizationGovernanceResponse:
    """Validate voter eligibility, record a ballot and elect on quorum.

    Args:
        session: Open async console database session.
        election_id: Election identifier.
        request: Ballot request.
        clock_ms: Epoch millisecond clock source.
    Return:
        Updated OrganizationGovernanceResponse.
    """
    choice = request.choice.strip().upper()
    if choice not in {c.value for c in BallotChoiceEnum}:
        raise console_invalid_error(message="choice must be YES, NO or ABSTAIN")
    now_ms = clock_ms()
    election, team = await _open_election_and_team(
        session=session,
        workspace_id=request.workspace_id,
        election_id=election_id,
        now_ms=now_ms,
    )
    voter = next((m for m in team.members if m.agent_id == request.voter_id), None)
    if voter is None or not voter.voter_eligible:
        reason = voter.eligibility_reason if voter is not None else "not a team member"
        raise console_forbidden_error(
            message=f"voter '{request.voter_id}' is not eligible: {reason}"
        )
    if request.candidate_id not in {c.candidate_id for c in election.candidates}:
        raise console_invalid_error(
            message=f"candidate '{request.candidate_id}' is not on this ballot"
        )
    await _record_ballot(
        session=session,
        election=election,
        voter=voter,
        candidate_id=request.candidate_id,
        choice=choice,
        rationale=request.rationale,
        now_ms=now_ms,
    )
    snapshot = await build_governance_snapshot(session=session, workspace_id=request.workspace_id)
    await session.commit()
    return snapshot


async def auto_simulate_election(
    *,
    session: AsyncSession,
    election_id: str,
    request: SimulateElectionRequest,
    clock_ms: Callable[[], int] = now_epoch_ms,
) -> OrganizationGovernanceResponse:
    """Cast ballots for every remaining eligible voter and resolve within the SLA.

    Args:
        session: Open async console database session.
        election_id: Election identifier.
        request: Simulation request.
        clock_ms: Epoch millisecond clock source.
    Return:
        Updated OrganizationGovernanceResponse.
    """
    now_ms = clock_ms()
    election, team = await _open_election_and_team(
        session=session,
        workspace_id=request.workspace_id,
        election_id=election_id,
        now_ms=now_ms,
    )
    voted = {b.voter_id for b in election.ballots}
    for voter in (m for m in team.members if m.voter_eligible and m.agent_id not in voted):
        if election.state != ElectionStateEnum.OPEN.value:
            break
        pick = strongest_candidate(candidates=election.candidates)
        rationale = (
            f"Auto-simulated: {pick.display_name} leads with {pick.performance_pct}% "
            f"performance and {pick.tenure_minutes}m tenure."
        )
        election = await _record_ballot(
            session=session,
            election=election,
            voter=voter,
            candidate_id=pick.candidate_id,
            choice=BallotChoiceEnum.YES.value,
            rationale=rationale,
            now_ms=now_ms,
        )
    if election.state == ElectionStateEnum.OPEN.value:
        leader = max(election.candidates, key=lambda c: (c.yes_votes, c.performance_pct))
        await commit_election_resolution(
            session=session,
            election=resolve_election(
                election=election,
                winner=leader,
                state=ElectionStateEnum.ELECTED,
                now_ms=now_ms,
            ),
            now_ms=now_ms,
        )
    snapshot = await build_governance_snapshot(session=session, workspace_id=request.workspace_id)
    await session.commit()
    return snapshot


class ConsoleGovernanceElectionApplication:
    """Coordinate 5-minute SLA leader election start, voting, and simulation."""

    def __init__(self, *, session: AsyncSession) -> None:
        """Bind the request-scoped database session.

        Args:
            session: Open async console database session.
        Return:
            None.
        """
        self._session = session

    async def start(
        self,
        *,
        request: StartLeaderElectionRequest,
    ) -> OrganizationGovernanceResponse:
        """Open a fresh 5-minute SLA leader election on a team.

        Args:
            request: Validated election start request.
        Return:
            Updated OrganizationGovernanceResponse.
        """
        result = await start_election(session=self._session, request=request)
        return result

    async def cast_ballot(
        self,
        *,
        election_id: str,
        request: CastElectionBallotRequest,
    ) -> OrganizationGovernanceResponse:
        """Validate voter eligibility, record a ballot, and elect on quorum.

        Args:
            election_id: Target election identifier.
            request: Validated election ballot request.
        Return:
            Updated OrganizationGovernanceResponse.
        """
        result = await cast_election_ballot(
            session=self._session,
            election_id=election_id,
            request=request,
        )
        return result

    async def auto_simulate(
        self,
        *,
        election_id: str,
        request: SimulateElectionRequest,
    ) -> OrganizationGovernanceResponse:
        """Auto-cast ballots for all remaining eligible voters and resolve inside the SLA.

        Args:
            election_id: Target election identifier.
            request: Validated election simulation request.
        Return:
            Updated OrganizationGovernanceResponse.
        """
        result = await auto_simulate_election(
            session=self._session,
            election_id=election_id,
            request=request,
        )
        return result
