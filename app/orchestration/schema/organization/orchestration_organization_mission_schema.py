"""Strict response contracts for native Organization Mission routes (frozen slice-2 contract)."""

from typing import Annotated

from pydantic import Field

from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationTeamLeadershipSchema,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_mission_types import (
    CandidateEffectiveResponse,
    CandidateEvidenceKind,
    CandidateResponse,
    DispositionKind,
    MeritHoldReason,
    MeritLeaderlessReason,
    MeritOutcome,
    MissionCloseReason,
    MissionObligationWeight,
    MissionPlanState,
    MissionState,
    MissionVerdict,
    MissionWeightSum,
    NonNegativeMissionRevision,
    ObligationStatus,
    PerformanceState,
    PositiveMissionRevision,
)
from app.orchestration.schema.types.organization_types import NonNilCanonicalOrganizationUUID
from app.shared.base_schema import StrictSchemaModel


class OrganizationMissionSubmissionSchema(StrictSchemaModel):
    """One submission recorded against an obligation (server time; late after T1)."""

    submission_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="submissionId", description="Submission UUID."),
    ]
    summary: Annotated[str, Field(description="Submission summary.")]
    dag_run_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="dagRunId", description="Referenced team-staffed DagRun UUID, if any."),
    ]
    submitted_at_ms: Annotated[
        TimestampMs,
        Field(alias="submittedAtMs", description="Server submission time in Unix milliseconds."),
    ]
    late: Annotated[bool, Field(description="Whether the submission arrived after T1.")]


class OrganizationMissionVerdictSchema(StrictSchemaModel):
    """One append-only independent verdict; the highest sequence is current."""

    verdict_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="verdictId", description="Verdict UUID."),
    ]
    sequence: Annotated[PositiveMissionRevision, Field(description="Verdict sequence (1-based).")]
    verdict: Annotated[MissionVerdict, Field(description="ACCEPTED or CONFIRMED_UNFULFILLED.")]
    submission_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="submissionId", description="Cited on-time submission for ACCEPTED."),
    ]
    verifier_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="verifierParticipationId", description="Verifier participation UUID."),
    ]
    verifier_profile_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="verifierProfileId", description="Verifier Agent Profile UUID."),
    ]
    rationale: Annotated[str, Field(description="Verifier rationale.")]
    recorded_at_ms: Annotated[
        TimestampMs,
        Field(alias="recordedAtMs", description="Server record time in Unix milliseconds."),
    ]


class OrganizationMissionObligationSchema(StrictSchemaModel):
    """One pre-declared personal obligation due at T1."""

    obligation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="obligationId", description="Obligation UUID."),
    ]
    assignee_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="assigneeParticipationId", description="Assignee participation UUID."),
    ]
    assignee_profile_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="assigneeProfileId", description="Assignee Agent Profile UUID."),
    ]
    weight: Annotated[
        MissionObligationWeight,
        Field(description="Exact integer weight; difficulty stars for plans since slice 4."),
    ]
    acceptance_criteria: Annotated[
        str,
        Field(alias="acceptanceCriteria", description="Pre-declared acceptance criteria."),
    ]
    due_at_ms: Annotated[
        TimestampMs,
        Field(alias="dueAtMs", description="Common deadline (T1) in Unix milliseconds."),
    ]
    status: Annotated[ObligationStatus, Field(description="Current verdict status.")]
    verdict_sequence: Annotated[
        NonNegativeMissionRevision,
        Field(alias="verdictSequence", description="Current verdict sequence (0 = none)."),
    ]
    submissions: Annotated[
        list[OrganizationMissionSubmissionSchema],
        Field(description="Submissions in record order."),
    ]
    verdicts: Annotated[
        list[OrganizationMissionVerdictSchema],
        Field(description="Verdict history in sequence order."),
    ]


class OrganizationMissionCandidateEvidenceSchema(StrictSchemaModel):
    """One append-only evidence row of a leadership candidate."""

    evidence_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="evidenceId", description="Evidence UUID."),
    ]
    kind: Annotated[CandidateEvidenceKind, Field(description="Evidence kind.")]
    summary: Annotated[str, Field(description="Evidence summary.")]
    submission_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="submissionId", description="Cited submission UUID, if any."),
    ]
    dag_run_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="dagRunId", description="Referenced team-staffed DagRun UUID, if any."),
    ]
    recorded_at_ms: Annotated[
        TimestampMs,
        Field(alias="recordedAtMs", description="Server record time in Unix milliseconds."),
    ]


class OrganizationMissionCandidateSchema(StrictSchemaModel):
    """One leadership candidate of the plan with its response and evidence."""

    participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="participationId", description="Candidate participation UUID."),
    ]
    profile_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="profileId", description="Candidate Agent Profile UUID."),
    ]
    joined: Annotated[bool, Field(description="Whether the candidate is currently JOINED.")]
    recorded_response: Annotated[
        CandidateResponse | None,
        Field(alias="recordedResponse", description="Latest recorded response, if any."),
    ]
    effective_response: Annotated[
        CandidateEffectiveResponse,
        Field(alias="effectiveResponse", description="Response as used by merit evaluation."),
    ]
    evidence: Annotated[
        list[OrganizationMissionCandidateEvidenceSchema],
        Field(description="Evidence rows in record order."),
    ]


class OrganizationMissionPerformanceSchema(StrictSchemaModel):
    """Exact integer performance weights (no ratio is computed by the gateway)."""

    accepted_weight: Annotated[
        MissionWeightSum,
        Field(alias="acceptedWeight", description="Sum of ACCEPTED obligation weights."),
    ]
    obligation_weight: Annotated[
        MissionWeightSum,
        Field(alias="obligationWeight", description="Sum of all assigned obligation weights."),
    ]
    pending_weight: Annotated[
        MissionWeightSum,
        Field(alias="pendingWeight", description="Sum of obligation weights without a verdict."),
    ]
    state: Annotated[PerformanceState, Field(description="Performance evaluability.")]


class OrganizationMissionMemberPerformanceSchema(StrictSchemaModel):
    """One row of the per-member performance ledger."""

    participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="participationId", description="Member participation UUID."),
    ]
    profile_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="profileId", description="Member Agent Profile UUID."),
    ]
    joined: Annotated[bool, Field(description="Whether the member is currently JOINED.")]
    candidate: Annotated[bool, Field(description="Whether the member is a plan candidate.")]
    performance: Annotated[
        OrganizationMissionPerformanceSchema,
        Field(description="Member performance against this plan."),
    ]


class OrganizationMissionDispositionMemberSchema(StrictSchemaModel):
    """Immutable member snapshot recorded with one disposition."""

    participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="participationId", description="Member participation UUID."),
    ]
    candidate: Annotated[bool, Field(description="Whether the member was a candidate.")]
    effective_response: Annotated[
        CandidateEffectiveResponse | None,
        Field(alias="effectiveResponse", description="Candidate response; null if not one."),
    ]
    substantive_work_evidence_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="substantiveWorkEvidenceId", description="Earliest substantive evidence."),
    ]
    qualification_evidence_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="qualificationEvidenceId", description="Earliest qualification evidence."),
    ]
    tied: Annotated[bool, Field(description="Whether the member was in an exact tie.")]
    performance: Annotated[
        OrganizationMissionPerformanceSchema,
        Field(description="Member performance snapshot."),
    ]


class OrganizationMissionDispositionSchema(StrictSchemaModel):
    """One disposition of a started plan, including the merit selection outcome."""

    disposition_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="dispositionId", description="Disposition UUID."),
    ]
    sequence: Annotated[PositiveMissionRevision, Field(description="Disposition sequence.")]
    kind: Annotated[DispositionKind, Field(description="Disposition kind.")]
    fact_revision: Annotated[
        PositiveMissionRevision,
        Field(alias="factRevision", description="Fact revision the disposition evaluated."),
    ]
    leadership_revision_before: Annotated[
        PositiveMissionRevision,
        Field(alias="leadershipRevisionBefore", description="Leadership revision before."),
    ]
    leadership_revision_after: Annotated[
        PositiveMissionRevision | None,
        Field(alias="leadershipRevisionAfter", description="Leadership revision after SELECTED."),
    ]
    merit_outcome: Annotated[
        MeritOutcome | None,
        Field(alias="meritOutcome", description="Initial merit outcome, if evaluated."),
    ]
    selected_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="selectedParticipationId", description="Selected Team Leader, if any."),
    ]
    hold_reason: Annotated[
        MeritHoldReason | None,
        Field(alias="holdReason", description="Reason the selection is held, if any."),
    ]
    hold_candidate_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="holdCandidateParticipationId", description="Candidate the hold concerns."),
    ]
    leaderless_reason: Annotated[
        MeritLeaderlessReason | None,
        Field(alias="leaderlessReason", description="Reason no leader was selected, if any."),
    ]
    tied_candidate_participation_ids: Annotated[
        list[NonNilCanonicalOrganizationUUID],
        Field(alias="tiedCandidateParticipationIds", description="Exactly tied candidates."),
    ]
    revalidated: Annotated[
        bool,
        Field(description="Whether an explicit revalidated candidate set was applied."),
    ]
    reason: Annotated[str | None, Field(description="Replan reason (REPLAN only).")]
    members: Annotated[
        list[OrganizationMissionDispositionMemberSchema],
        Field(description="Immutable member snapshots ([] for REPLAN)."),
    ]
    recorded_at_ms: Annotated[
        TimestampMs,
        Field(alias="recordedAtMs", description="Server record time in Unix milliseconds."),
    ]


class OrganizationMissionPlanSchema(StrictSchemaModel):
    """The evaluation plan of one Mission with T0/T1/T2, facts, ledger and dispositions."""

    plan_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="planId", description="Plan UUID."),
    ]
    state: Annotated[MissionPlanState, Field(description="Plan lifecycle state.")]
    revision: Annotated[PositiveMissionRevision, Field(description="Head plan version.")]
    t0_commit_at_ms: Annotated[
        TimestampMs,
        Field(alias="t0CommitAtMs", description="T0: server publish time of the head version."),
    ]
    t1_submission_cutoff_ms: Annotated[
        TimestampMs,
        Field(alias="t1SubmissionCutoffMs", description="T1: submission cutoff."),
    ]
    t2_checkpoint_ms: Annotated[
        TimestampMs,
        Field(alias="t2CheckpointMs", description="T2: evaluation checkpoint."),
    ]
    started_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="startedAtMs", description="Plan start time, null while DRAFT."),
    ]
    fact_revision: Annotated[
        NonNegativeMissionRevision,
        Field(alias="factRevision", description="Fact revision (0 until started)."),
    ]
    candidates: Annotated[
        list[OrganizationMissionCandidateSchema],
        Field(description="Leadership candidates of the plan."),
    ]
    obligations: Annotated[
        list[OrganizationMissionObligationSchema],
        Field(description="Pre-declared obligations of the plan."),
    ]
    ledger: Annotated[
        list[OrganizationMissionMemberPerformanceSchema],
        Field(description="Per-member performance ledger ([] while DRAFT)."),
    ]
    dispositions: Annotated[
        list[OrganizationMissionDispositionSchema],
        Field(description="Dispositions in sequence order."),
    ]


class OrganizationMissionSchema(StrictSchemaModel):
    """One native Organization Team Mission (OrganizationMissionWire)."""

    mission_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="missionId", description="Mission UUID."),
    ]
    organization_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="organizationId", description="Native Organization UUID."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Organization Team UUID."),
    ]
    purpose: Annotated[str, Field(description="Mission purpose.")]
    state: Annotated[MissionState, Field(description="OPEN or CLOSED.")]
    close_reason: Annotated[
        MissionCloseReason | None,
        Field(alias="closeReason", description="Close reason, null while OPEN."),
    ]
    revision: Annotated[PositiveMissionRevision, Field(description="Mission revision.")]
    created_at_ms: Annotated[
        TimestampMs,
        Field(alias="createdAtMs", description="Creation time in Unix milliseconds."),
    ]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while OPEN."),
    ]
    plan: Annotated[
        OrganizationMissionPlanSchema | None,
        Field(description="Evaluation plan, null until published."),
    ]


class OrganizationMissionSummarySchema(StrictSchemaModel):
    """One Mission row of the Team Mission list."""

    mission_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="missionId", description="Mission UUID."),
    ]
    purpose: Annotated[str, Field(description="Mission purpose.")]
    state: Annotated[MissionState, Field(description="OPEN or CLOSED.")]
    close_reason: Annotated[
        MissionCloseReason | None,
        Field(alias="closeReason", description="Close reason, null while OPEN."),
    ]
    created_at_ms: Annotated[
        TimestampMs,
        Field(alias="createdAtMs", description="Creation time in Unix milliseconds."),
    ]
    closed_at_ms: Annotated[
        TimestampMs | None,
        Field(alias="closedAtMs", description="Close time, null while OPEN."),
    ]
    plan_state: Annotated[
        MissionPlanState | None,
        Field(alias="planState", description="Plan state, null without a plan."),
    ]
    latest_disposition_kind: Annotated[
        DispositionKind | None,
        Field(alias="latestDispositionKind", description="Latest disposition kind, if any."),
    ]
    merit_outcome: Annotated[
        MeritOutcome | None,
        Field(alias="meritOutcome", description="Latest merit outcome, if any."),
    ]


class OrganizationMissionMutationResponse(StrictSchemaModel):
    """Mission command result (or idempotent replay) with the Team leadership state."""

    mission: Annotated[OrganizationMissionSchema, Field(description="Post-command Mission.")]
    leadership: Annotated[
        OrganizationTeamLeadershipSchema,
        Field(description="Post-command Team leadership state."),
    ]
    replayed: Annotated[bool, Field(description="Whether a prior request was replayed.")]


class OrganizationMissionListResponse(StrictSchemaModel):
    """Newest Missions of one Team with its leadership state."""

    team_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="teamId", description="Organization Team UUID."),
    ]
    leadership: Annotated[
        OrganizationTeamLeadershipSchema,
        Field(description="Current Team leadership state."),
    ]
    missions: Annotated[
        list[OrganizationMissionSummarySchema],
        Field(description="Newest Missions first (at most 32)."),
    ]


class OrganizationMissionReadResponse(StrictSchemaModel):
    """One Mission with its plan, facts, ledger and dispositions."""

    mission: Annotated[OrganizationMissionSchema, Field(description="Mission record.")]
