"""Quorum math, voter eligibility, and immutable Pydantic projection helpers for governance."""

import hashlib
import json

from app.console.application.inner_dto.types.console_wire_types import ElectorateDigestWireDict
from app.console.schema.governance.console_governance_schema import (
    ElectionBallotItem,
    ElectionCandidateItem,
    GovernanceProposalItem,
    LeaderElectionItem,
    OrgTeamItem,
    OrgTeamMemberItem,
    ProposalVoteItem,
)
from app.shared.ingredient_element.gateway.console_governance_enums import (
    BallotChoiceEnum,
    ConsoleGovernanceBudgetEnum,
    ElectionStateEnum,
    ProposalStateEnum,
    ProposalVerdictEnum,
    TeamMemberRoleEnum,
    TeamStatusEnum,
)

TEAM_SCOPE_KIND = "TEAM"


def voter_eligibility(tenure_minutes: int, performance_pct: int) -> tuple[bool, str]:
    """Apply the Alexandria Phase 3 voter rule: tenure >= 60 minutes or performance > 30%.

    Args:
        tenure_minutes: Agent tenure in minutes.
        performance_pct: Agent performance percentage.
    Return:
        Tuple of eligibility and a human-readable reason.
    """
    tenure_threshold_minutes = int(ConsoleGovernanceBudgetEnum.VOTER_TENURE_THRESHOLD_MS) // 60_000
    perf_threshold = int(ConsoleGovernanceBudgetEnum.VOTER_PERFORMANCE_THRESHOLD_PCT)
    if tenure_minutes >= tenure_threshold_minutes:
        return (True, f"tenure {tenure_minutes}m >= {tenure_threshold_minutes}m")
    if performance_pct > perf_threshold:
        return (True, f"performance {performance_pct}% > {perf_threshold}%")
    result = (
        False,
        (
            f"ineligible: tenure {tenure_minutes}m < {tenure_threshold_minutes}m and "
            f"performance {performance_pct}% <= {perf_threshold}%"
        ),
    )
    return result


def compute_team_quorum(electorate_size: int) -> int:
    """Compute the Alexandria Phase 3 Team quorum formula ceil(2E / 3).

    Args:
        electorate_size: Count of eligible voters in the frozen electorate.
    Return:
        Required quorum count (at least 1).
    """
    if electorate_size <= 0:
        return 1
    result = max(1, (2 * electorate_size + 2) // 3)
    return result


def build_team_member(
    *,
    agent_id: str,
    display_name: str,
    model: str,
    role: str,
    tenure_minutes: int,
    performance_pct: int,
) -> OrgTeamMemberItem:
    """Build a team member with derived voter eligibility.

    Args:
        agent_id: Agent identifier.
        display_name: Agent name.
        model: Backing model.
        role: Organization role.
        tenure_minutes: Tenure in minutes.
        performance_pct: Performance percentage.
    Return:
        OrgTeamMemberItem.
    """
    eligible, reason = voter_eligibility(
        tenure_minutes=tenure_minutes,
        performance_pct=performance_pct,
    )
    result = OrgTeamMemberItem(
        agent_id=agent_id,
        display_name=display_name,
        model=model,
        role=role,
        tenure_minutes=tenure_minutes,
        performance_pct=performance_pct,
        voter_eligible=eligible,
        eligibility_reason=reason,
    )
    return result


def electorate_digest(*, team_id: str, voters: list[OrgTeamMemberItem]) -> str:
    """Freeze the electorate as a canonical SHA-256 digest.

    Args:
        team_id: Team identifier.
        voters: Eligible voters at election open.
    Return:
        Hex SHA-256 digest.
    """
    canonical = json.dumps(
        ElectorateDigestWireDict(
            scope_kind=TEAM_SCOPE_KIND,
            team_id=team_id,
            voters=sorted(
                [voter.agent_id, voter.tenure_minutes, voter.performance_pct] for voter in voters
            ),
        ),
        sort_keys=True,
        separators=(",", ":"),
    )
    result = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return result


def candidate_manifesto(*, member: OrgTeamMemberItem) -> str:
    """Write a short candidate statement from the member profile.

    Args:
        member: Candidate member.
    Return:
        Manifesto text.
    """
    focus = {
        TeamMemberRoleEnum.VERIFIER.value: "contract-first reviews and zero-regression gates",
        TeamMemberRoleEnum.LEADER.value: "steady delivery cadence and clear ownership",
        TeamMemberRoleEnum.WORKER.value: "fast, well-tested increments and clean handoffs",
    }.get(member.role, "coordinated autonomy across the team")
    result = (
        f"{member.display_name} ({member.model}) commits to {focus}; "
        f"{member.tenure_minutes}m tenure at {member.performance_pct}% performance."
    )
    return result


def with_election_tallies(
    *,
    election: LeaderElectionItem,
    ballots: list[ElectionBallotItem],
) -> LeaderElectionItem:
    """Recompute candidate tallies from ballots via full strict model reconstruction.

    Args:
        election: Election to update.
        ballots: Complete ballot list.
    Return:
        New LeaderElectionItem with ballots and recomputed tallies.
    """
    candidates = [
        ElectionCandidateItem(
            candidate_id=candidate.candidate_id,
            display_name=candidate.display_name,
            model=candidate.model,
            manifesto=candidate.manifesto,
            tenure_minutes=candidate.tenure_minutes,
            performance_pct=candidate.performance_pct,
            yes_votes=sum(
                1
                for ballot in ballots
                if ballot.candidate_id == candidate.candidate_id
                and ballot.choice == BallotChoiceEnum.YES.value
            ),
            no_votes=sum(
                1
                for ballot in ballots
                if ballot.candidate_id == candidate.candidate_id
                and ballot.choice == BallotChoiceEnum.NO.value
            ),
            abstain_votes=sum(
                1
                for ballot in ballots
                if ballot.candidate_id == candidate.candidate_id
                and ballot.choice == BallotChoiceEnum.ABSTAIN.value
            ),
        )
        for candidate in election.candidates
    ]
    result = LeaderElectionItem(
        election_id=election.election_id,
        team_id=election.team_id,
        team_name=election.team_name,
        workspace_id=election.workspace_id,
        scope_kind=election.scope_kind,
        state=election.state,
        opened_at_ms=election.opened_at_ms,
        deadline_ms=election.deadline_ms,
        resolved_at_ms=election.resolved_at_ms,
        sla_within_5m_met=election.sla_within_5m_met,
        electorate_digest_sha256=election.electorate_digest_sha256,
        electorate_size=election.electorate_size,
        quorum_required=election.quorum_required,
        candidates=candidates,
        ballots=ballots,
        winner_agent_id=election.winner_agent_id,
        winner_agent_name=election.winner_agent_name,
    )
    return result


def resolve_election(
    *,
    election: LeaderElectionItem,
    winner: ElectionCandidateItem,
    state: ElectionStateEnum,
    now_ms: int,
) -> LeaderElectionItem:
    """Close an election with a winner using explicit strict reconstruction.

    Args:
        election: Election to resolve.
        winner: Winning candidate.
        state: ELECTED or EXPIRED_FALLBACK.
        now_ms: Current epoch ms.
    Return:
        Resolved LeaderElectionItem.
    """
    met = state == ElectionStateEnum.ELECTED and now_ms <= election.deadline_ms
    result = LeaderElectionItem(
        election_id=election.election_id,
        team_id=election.team_id,
        team_name=election.team_name,
        workspace_id=election.workspace_id,
        scope_kind=election.scope_kind,
        state=state.value,
        opened_at_ms=election.opened_at_ms,
        deadline_ms=election.deadline_ms,
        resolved_at_ms=now_ms,
        sla_within_5m_met=met,
        electorate_digest_sha256=election.electorate_digest_sha256,
        electorate_size=election.electorate_size,
        quorum_required=election.quorum_required,
        candidates=list(election.candidates),
        ballots=list(election.ballots),
        winner_agent_id=winner.candidate_id,
        winner_agent_name=winner.display_name,
    )
    return result


def _leader_role(*, member: OrgTeamMemberItem, winner_id: str | None) -> str:
    """Compute a member's role after a leader is installed.

    Args:
        member: Team member.
        winner_id: Newly elected leader id.
    Return:
        Updated role.
    """
    if member.agent_id == winner_id:
        return TeamMemberRoleEnum.LEADER.value
    if member.role == TeamMemberRoleEnum.LEADER.value:
        return TeamMemberRoleEnum.WORKER.value
    return member.role


def install_leader(
    *,
    team: OrgTeamItem,
    election: LeaderElectionItem,
    now_ms: int,
) -> OrgTeamItem:
    """Make the election winner the team leader using explicit strict reconstruction.

    Args:
        team: Team to update.
        election: Resolved election.
        now_ms: Current epoch ms.
    Return:
        Updated OrgTeamItem with LEADER role reassigned.
    """
    members = [
        build_team_member(
            agent_id=member.agent_id,
            display_name=member.display_name,
            model=member.model,
            role=_leader_role(member=member, winner_id=election.winner_agent_id),
            tenure_minutes=member.tenure_minutes,
            performance_pct=member.performance_pct,
        )
        for member in team.members
    ]
    result = OrgTeamItem(
        team_id=team.team_id,
        workspace_id=team.workspace_id,
        name=team.name,
        mission=team.mission,
        auto_form_threshold_n=team.auto_form_threshold_n,
        orchestration_agent_id=team.orchestration_agent_id,
        orchestration_agent_name=team.orchestration_agent_name,
        leader_agent_id=election.winner_agent_id,
        leader_agent_name=election.winner_agent_name,
        leader_elected_at_ms=election.resolved_at_ms,
        status=TeamStatusEnum.ACTIVE.value,
        members=members,
        created_at_ms=team.created_at_ms,
        updated_at_ms=now_ms,
    )
    return result


def with_team_status(
    *,
    team: OrgTeamItem,
    team_status: TeamStatusEnum,
    updated_at_ms: int,
) -> OrgTeamItem:
    """Rebuild OrgTeamItem with an updated status and timestamp without model_copy.

    Args:
        team: Existing team item.
        team_status: Target team lifecycle status.
        updated_at_ms: Current epoch ms.
    Return:
        Updated OrgTeamItem.
    """
    result = OrgTeamItem(
        team_id=team.team_id,
        workspace_id=team.workspace_id,
        name=team.name,
        mission=team.mission,
        auto_form_threshold_n=team.auto_form_threshold_n,
        orchestration_agent_id=team.orchestration_agent_id,
        orchestration_agent_name=team.orchestration_agent_name,
        leader_agent_id=team.leader_agent_id,
        leader_agent_name=team.leader_agent_name,
        leader_elected_at_ms=team.leader_elected_at_ms,
        status=team_status.value,
        members=list(team.members),
        created_at_ms=team.created_at_ms,
        updated_at_ms=updated_at_ms,
    )
    return result


def strongest_candidate(*, candidates: list[ElectionCandidateItem]) -> ElectionCandidateItem:
    """Pick the highest-performance candidate (tenure breaks ties).

    Args:
        candidates: Candidates.
    Return:
        The strongest candidate.
    """
    result = max(candidates, key=lambda c: (c.performance_pct, c.tenure_minutes, c.candidate_id))
    return result


def derive_proposal_state(*, pass_count: int, block_count: int, quorum_required: int) -> str:
    """Derive the proposal state from its tallies.

    Args:
        pass_count: PASS votes.
        block_count: BLOCK votes.
        quorum_required: PASS votes needed.
    Return:
        OPEN, PASSED or BLOCKED.
    """
    if block_count > 0:
        return ProposalStateEnum.BLOCKED.value
    if pass_count >= quorum_required:
        return ProposalStateEnum.PASSED.value
    return ProposalStateEnum.OPEN.value


def with_proposal_vote_update(
    *,
    proposal: GovernanceProposalItem,
    vote: ProposalVoteItem,
    voter_id: str,
) -> GovernanceProposalItem:
    """Rebuild GovernanceProposalItem with a newly cast or replaced vote without model_copy.

    Args:
        proposal: Existing OPEN proposal.
        vote: Newly cast vote item.
        voter_id: Voter identifier whose previous vote, if any, is replaced.
    Return:
        Updated GovernanceProposalItem.
    """
    votes = [item for item in proposal.votes if item.voter_id != voter_id] + [vote]
    pass_count = sum(1 for item in votes if item.verdict == ProposalVerdictEnum.PASS.value)
    warn_count = sum(1 for item in votes if item.verdict == ProposalVerdictEnum.WARN.value)
    block_count = sum(1 for item in votes if item.verdict == ProposalVerdictEnum.BLOCK.value)
    state = derive_proposal_state(
        pass_count=pass_count,
        block_count=block_count,
        quorum_required=proposal.quorum_required,
    )
    result = GovernanceProposalItem(
        proposal_id=proposal.proposal_id,
        workspace_id=proposal.workspace_id,
        team_id=proposal.team_id,
        title=proposal.title,
        description=proposal.description,
        category=proposal.category,
        state=state,
        quorum_required=proposal.quorum_required,
        pass_count=pass_count,
        warn_count=warn_count,
        block_count=block_count,
        votes=votes,
        created_at_ms=proposal.created_at_ms,
    )
    return result
