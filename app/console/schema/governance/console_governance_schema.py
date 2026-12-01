"""Schemas for console organization governance: teams, 5-minute SLA leader elections, proposals."""

from typing import Annotated

from pydantic import Field

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_governance_enums import (
    ConsoleGovernanceBudgetEnum,
)


class OrgTeamMemberItem(StrictSchemaModel):
    """One agent in a team with its voter eligibility."""

    agent_id: Annotated[str, Field(description="Agent identifier.")]
    display_name: Annotated[str, Field(description="Agent display name.")]
    model: Annotated[str, Field(description="Model backing the agent.")]
    role: Annotated[str, Field(description="ORCHESTRATOR, LEADER, WORKER or VERIFIER.")]
    tenure_minutes: Annotated[int, Field(description="Tenure in minutes.", ge=0)]
    performance_pct: Annotated[int, Field(description="Performance percentage.", ge=0, le=100)]
    voter_eligible: Annotated[bool, Field(description="Whether the agent may vote.")]
    eligibility_reason: Annotated[str, Field(description="Why the agent may or may not vote.")]


class OrgTeamItem(StrictSchemaModel):
    """One autonomous team within a workspace."""

    team_id: Annotated[str, Field(description="Team identifier.")]
    workspace_id: Annotated[str, Field(description="Owning workspace.")]
    name: Annotated[str, Field(description="Team name.")]
    mission: Annotated[str, Field(description="Team mission.")]
    auto_form_threshold_n: Annotated[int, Field(description="Auto-form member threshold.")]
    orchestration_agent_id: Annotated[str, Field(description="Orchestration agent id.")]
    orchestration_agent_name: Annotated[str, Field(description="Orchestration agent name.")]
    leader_agent_id: Annotated[str | None, Field(description="Elected leader id.")]
    leader_agent_name: Annotated[str | None, Field(description="Elected leader name.")]
    leader_elected_at_ms: Annotated[int | None, Field(description="Leader election time.")]
    status: Annotated[str, Field(description="ACTIVE, ELECTING_LEADER or STANDBY.")]
    members: Annotated[list[OrgTeamMemberItem], Field(description="Team members.")]
    created_at_ms: Annotated[int, Field(description="Creation epoch ms.", ge=0)]
    updated_at_ms: Annotated[int, Field(description="Update epoch ms.", ge=0)]


class ElectionCandidateItem(StrictSchemaModel):
    """One leader candidate with live tallies."""

    candidate_id: Annotated[str, Field(description="Candidate agent id.")]
    display_name: Annotated[str, Field(description="Candidate name.")]
    model: Annotated[str, Field(description="Candidate model.")]
    manifesto: Annotated[str, Field(description="Candidate statement.")]
    tenure_minutes: Annotated[int, Field(description="Tenure in minutes.", ge=0)]
    performance_pct: Annotated[int, Field(description="Performance percentage.", ge=0)]
    yes_votes: Annotated[int, Field(description="YES ballots.", ge=0)]
    no_votes: Annotated[int, Field(description="NO ballots.", ge=0)]
    abstain_votes: Annotated[int, Field(description="ABSTAIN ballots.", ge=0)]


class ElectionBallotItem(StrictSchemaModel):
    """One cast election ballot."""

    ballot_id: Annotated[str, Field(description="Ballot identifier.")]
    voter_id: Annotated[str, Field(description="Voter agent id.")]
    voter_name: Annotated[str, Field(description="Voter name.")]
    candidate_id: Annotated[str, Field(description="Candidate agent id.")]
    choice: Annotated[str, Field(description="YES, NO or ABSTAIN.")]
    rationale: Annotated[str, Field(description="Ballot rationale.")]
    cast_at_ms: Annotated[int, Field(description="Cast epoch ms.", ge=0)]


class LeaderElectionItem(StrictSchemaModel):
    """One 5-minute SLA leader election."""

    election_id: Annotated[str, Field(description="Election identifier.")]
    team_id: Annotated[str, Field(description="Team identifier.")]
    team_name: Annotated[str, Field(description="Team name.")]
    workspace_id: Annotated[str, Field(description="Workspace identifier.")]
    scope_kind: Annotated[str, Field(description="Election scope kind.")]
    state: Annotated[str, Field(description="OPEN, ELECTED or EXPIRED_FALLBACK.")]
    opened_at_ms: Annotated[int, Field(description="Open epoch ms.", ge=0)]
    deadline_ms: Annotated[int, Field(description="opened_at_ms + 300000.", ge=0)]
    resolved_at_ms: Annotated[int | None, Field(description="Resolution epoch ms.")]
    sla_within_5m_met: Annotated[bool, Field(description="Resolved before the deadline.")]
    electorate_digest_sha256: Annotated[str, Field(description="Frozen electorate digest.")]
    electorate_size: Annotated[int, Field(description="Eligible voter count.", ge=0)]
    quorum_required: Annotated[int, Field(description="Team quorum required (ceil(2E/3)).", ge=1)]
    candidates: Annotated[list[ElectionCandidateItem], Field(description="Candidates.")]
    ballots: Annotated[list[ElectionBallotItem], Field(description="Cast ballots.")]
    winner_agent_id: Annotated[str | None, Field(description="Winner agent id.")]
    winner_agent_name: Annotated[str | None, Field(description="Winner name.")]


class ProposalVoteItem(StrictSchemaModel):
    """One governance proposal vote."""

    vote_id: Annotated[str, Field(description="Vote identifier.")]
    voter_id: Annotated[str, Field(description="Voter identifier.")]
    voter_name: Annotated[str, Field(description="Voter name.")]
    verdict: Annotated[str, Field(description="PASS, WARN or BLOCK.")]
    rationale: Annotated[str, Field(description="Vote rationale.")]
    cast_at_ms: Annotated[int, Field(description="Cast epoch ms.", ge=0)]


class GovernanceProposalItem(StrictSchemaModel):
    """One governance / review council proposal."""

    proposal_id: Annotated[str, Field(description="Proposal identifier.")]
    workspace_id: Annotated[str, Field(description="Workspace identifier.")]
    team_id: Annotated[str | None, Field(description="Optional owning team.")]
    title: Annotated[str, Field(description="Proposal title.")]
    description: Annotated[str, Field(description="Proposal description.")]
    category: Annotated[str, Field(description="Proposal category.")]
    state: Annotated[str, Field(description="OPEN, PASSED or BLOCKED.")]
    quorum_required: Annotated[int, Field(description="PASS votes needed.", ge=1)]
    pass_count: Annotated[int, Field(description="PASS votes.", ge=0)]
    warn_count: Annotated[int, Field(description="WARN votes.", ge=0)]
    block_count: Annotated[int, Field(description="BLOCK votes.", ge=0)]
    votes: Annotated[list[ProposalVoteItem], Field(description="Cast votes.")]
    created_at_ms: Annotated[int, Field(description="Creation epoch ms.", ge=0)]


class OrganizationGovernanceResponse(StrictSchemaModel):
    """Full organization and governance state of one workspace."""

    workspace_id: Annotated[str, Field(description="Workspace identifier.")]
    auto_form_threshold_n: Annotated[int, Field(description="Default auto-form threshold.")]
    election_sla_ms: Annotated[int, Field(description="Leader election SLA in ms.")]
    voter_tenure_threshold_ms: Annotated[int, Field(description="Voter tenure threshold.")]
    voter_performance_threshold_pct: Annotated[
        int, Field(description="Voter performance threshold (exclusive).")
    ]
    teams: Annotated[list[OrgTeamItem], Field(description="Teams.")]
    elections: Annotated[list[LeaderElectionItem], Field(description="Leader elections.")]
    proposals: Annotated[list[GovernanceProposalItem], Field(description="Proposals.")]


class OrgTeamMemberInput(ConsoleInputModel):
    """Member specification for a new team."""

    agent_id: Annotated[str, Field(description="Optional explicit agent ID.", max_length=120)] = ""
    display_name: Annotated[
        str, Field(description="Agent display name.", min_length=1, max_length=120)
    ]
    model: Annotated[
        str,
        Field(
            description="Optional explicit model backing the agent; empty resolves from allowed pool.",
            max_length=120,
        ),
    ] = ""
    role: Annotated[str, Field(description="Organization role.", max_length=32)] = "WORKER"
    tenure_minutes: Annotated[
        int, Field(description="Agent tenure in minutes.", ge=0, le=10_000_000)
    ] = 0
    performance_pct: Annotated[
        int, Field(description="Agent performance percentage.", ge=0, le=100)
    ] = 0


class CreateOrgTeamRequest(ConsoleInputModel):
    """Create a team, optionally auto-opening a leader election."""

    workspace_id: Annotated[
        str, Field(description="Owning workspace identifier.", min_length=1, max_length=160)
    ]
    name: Annotated[str, Field(description="Team name.", min_length=1, max_length=160)]
    mission: Annotated[str, Field(description="Team mission statement.", max_length=2000)]
    auto_form_threshold_n: Annotated[
        int, Field(description="Member threshold for automatic election.", ge=1, le=64)
    ] = int(ConsoleGovernanceBudgetEnum.DEFAULT_AUTO_FORM_THRESHOLD_N)
    orchestration_agent_name: Annotated[
        str, Field(description="Orchestrator display name.", min_length=1, max_length=120)
    ] = "Team Orchestrator"
    orchestrator_model: Annotated[
        str | None,
        Field(description="Optional explicit orchestrator model identifier."),
    ] = None
    member_specs: Annotated[
        tuple[OrgTeamMemberInput, ...], Field(description="Initial non-orchestrator members.")
    ] = ()
    excluded_models: Annotated[
        tuple[str, ...],
        Field(description="Optional excluded model identifiers blocked from team formation."),
    ] = ()
    trigger_leader_election: Annotated[
        bool, Field(description="Whether to auto-open an election upon reaching threshold.")
    ] = True


class StartLeaderElectionRequest(ConsoleInputModel):
    """Open a fresh 5-minute SLA leader election on a team."""

    workspace_id: Annotated[
        str, Field(description="Workspace identifier.", min_length=1, max_length=160)
    ]
    team_id: Annotated[str, Field(description="Team identifier.", min_length=1, max_length=160)]
    candidate_ids: Annotated[
        tuple[str, ...], Field(description="Optional explicit candidate agent identifiers.")
    ] = ()


class CastElectionBallotRequest(ConsoleInputModel):
    """Cast one election ballot."""

    workspace_id: Annotated[
        str, Field(description="Workspace identifier.", min_length=1, max_length=160)
    ]
    voter_id: Annotated[str, Field(description="Voter agent ID.", min_length=1, max_length=160)]
    voter_name: Annotated[str, Field(description="Voter display name.", max_length=160)]
    candidate_id: Annotated[
        str, Field(description="Target candidate ID.", min_length=1, max_length=160)
    ]
    choice: Annotated[
        str, Field(description="Ballot choice: YES, NO, or ABSTAIN.", min_length=1, max_length=16)
    ]
    rationale: Annotated[str, Field(description="Optional ballot rationale.", max_length=2000)] = ""


class SimulateElectionRequest(ConsoleInputModel):
    """Auto-cast ballots for every remaining eligible voter."""

    workspace_id: Annotated[
        str, Field(description="Workspace identifier.", min_length=1, max_length=160)
    ]


class CreateGovernanceProposalRequest(ConsoleInputModel):
    """Create a governance proposal."""

    workspace_id: Annotated[
        str, Field(description="Workspace identifier.", min_length=1, max_length=160)
    ]
    team_id: Annotated[str | None, Field(description="Optional sponsoring team ID.")] = None
    title: Annotated[str, Field(description="Proposal title.", min_length=1, max_length=200)]
    description: Annotated[str, Field(description="Proposal details.", max_length=4000)]
    category: Annotated[
        str, Field(description="Proposal category.", min_length=1, max_length=64)
    ] = "ARCHITECTURE"
    quorum_required: Annotated[int, Field(description="Required PASS votes.", ge=1, le=64)] = int(
        ConsoleGovernanceBudgetEnum.DEFAULT_PROPOSAL_QUORUM
    )


class CastProposalVoteRequest(ConsoleInputModel):
    """Cast one governance proposal vote."""

    workspace_id: Annotated[
        str, Field(description="Workspace identifier.", min_length=1, max_length=160)
    ]
    voter_id: Annotated[str, Field(description="Voter agent ID.", min_length=1, max_length=160)]
    voter_name: Annotated[str, Field(description="Voter display name.", max_length=160)]
    verdict: Annotated[
        str, Field(description="Vote verdict: PASS, WARN, or BLOCK.", min_length=1, max_length=16)
    ]
    rationale: Annotated[str, Field(description="Optional vote rationale.", max_length=2000)] = ""
