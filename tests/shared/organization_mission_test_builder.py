"""Wire fixtures for native Organization Mission (slice 2) Orchestration replies."""

from pydantic import JsonValue

ORGANIZATION_ID = "00000000-0000-7000-8000-000000000301"
TEAM_ID = "00000000-0000-7000-8000-000000000302"
MISSION_ID = "00000000-0000-7000-8000-000000000303"
PLAN_ID = "00000000-0000-7000-8000-000000000304"
PARTICIPATION_A = "00000000-0000-7000-8000-000000000305"
PARTICIPATION_B = "00000000-0000-7000-8000-000000000306"
PROFILE_A = "00000000-0000-7000-8000-000000000307"
PROFILE_B = "00000000-0000-7000-8000-000000000308"
OBLIGATION_A = "00000000-0000-7000-8000-000000000309"
OBLIGATION_B = "00000000-0000-7000-8000-000000000310"
SUBMISSION_A = "00000000-0000-7000-8000-000000000311"
VERDICT_A = "00000000-0000-7000-8000-000000000312"
EVIDENCE_A = "00000000-0000-7000-8000-000000000313"
EVIDENCE_B = "00000000-0000-7000-8000-000000000314"
DISPOSITION_A = "00000000-0000-7000-8000-000000000315"
DISPOSITION_B = "00000000-0000-7000-8000-000000000316"
DAG_RUN_ID = "00000000-0000-7000-8000-000000000317"
ORCHESTRATOR_PARTICIPATION = "00000000-0000-7000-8000-000000000318"
ORCHESTRATOR_PROFILE = "00000000-0000-7000-8000-000000000319"

T0_MS = 1_700_000_000_000
T1_MS = 1_700_000_600_000
T2_MS = 1_700_000_900_000


def leadership_wire(*, selected: bool) -> dict[str, JsonValue]:
    """Build an OrganizationTeamLeadershipWire before or after merit selection."""
    result: dict[str, JsonValue] = {
        "state": "ACTIVE" if selected else "LEADERLESS",
        "leaderParticipationId": PARTICIPATION_A if selected else None,
        "leaderProfileId": PROFILE_A if selected else None,
        "revision": 2 if selected else 1,
        "basis": "MERIT_SELECTED" if selected else "CREATED",
        "updatedAtMs": T2_MS if selected else T0_MS,
    }
    return result


def _performance(*, accepted: int, total: int, pending: int, state: str) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "acceptedWeight": accepted,
        "obligationWeight": total,
        "pendingWeight": pending,
        "state": state,
    }
    return result


def _disposition_member(
    *,
    participation_id: str,
    effective_response: str,
    substantive: str | None,
    performance: dict[str, JsonValue],
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "participationId": participation_id,
        "candidate": True,
        "effectiveResponse": effective_response,
        "substantiveWorkEvidenceId": substantive,
        "qualificationEvidenceId": None,
        "tied": False,
        "performance": performance,
    }
    return result


def plan_wire() -> dict[str, JsonValue]:
    """Build a DECIDED plan exercising every nested wire shape and nullable key."""
    final_a = _performance(accepted=3, total=3, pending=0, state="FINAL")
    final_b = _performance(accepted=0, total=1, pending=0, state="FINAL")
    result: dict[str, JsonValue] = {
        "planId": PLAN_ID,
        "state": "DECIDED",
        "revision": 1,
        "t0CommitAtMs": T0_MS,
        "t1SubmissionCutoffMs": T1_MS,
        "t2CheckpointMs": T2_MS,
        "startedAtMs": T0_MS + 1_000,
        "factRevision": 6,
        "candidates": [
            {
                "participationId": PARTICIPATION_A,
                "profileId": PROFILE_A,
                "joined": True,
                "recordedResponse": "ACCEPTED",
                "effectiveResponse": "ACCEPTED",
                "evidence": [
                    {
                        "evidenceId": EVIDENCE_A,
                        "kind": "SUBSTANTIVE_WORK",
                        "summary": "Shipped the parser",
                        "submissionId": SUBMISSION_A,
                        "dagRunId": DAG_RUN_ID,
                        "recordedAtMs": T0_MS + 5_000,
                    },
                    {
                        "evidenceId": EVIDENCE_B,
                        "kind": "QUALIFICATION",
                        "summary": "Reviewed three plans",
                        "submissionId": None,
                        "dagRunId": None,
                        "recordedAtMs": T0_MS + 6_000,
                    },
                ],
            },
            {
                "participationId": PARTICIPATION_B,
                "profileId": PROFILE_B,
                "joined": False,
                "recordedResponse": None,
                "effectiveResponse": "UNAVAILABLE",
                "evidence": [],
            },
        ],
        "obligations": [
            {
                "obligationId": OBLIGATION_A,
                "assigneeParticipationId": PARTICIPATION_A,
                "assigneeProfileId": PROFILE_A,
                "weight": 3,
                "acceptanceCriteria": "Parser passes the corpus",
                "dueAtMs": T1_MS,
                "status": "ACCEPTED",
                "verdictSequence": 1,
                "submissions": [
                    {
                        "submissionId": SUBMISSION_A,
                        "summary": "Parser done",
                        "dagRunId": DAG_RUN_ID,
                        "submittedAtMs": T0_MS + 4_000,
                        "late": False,
                    }
                ],
                "verdicts": [
                    {
                        "verdictId": VERDICT_A,
                        "sequence": 1,
                        "verdict": "ACCEPTED",
                        "submissionId": SUBMISSION_A,
                        "verifierParticipationId": ORCHESTRATOR_PARTICIPATION,
                        "verifierProfileId": ORCHESTRATOR_PROFILE,
                        "rationale": "Corpus green",
                        "recordedAtMs": T0_MS + 7_000,
                    }
                ],
            },
            {
                "obligationId": OBLIGATION_B,
                "assigneeParticipationId": PARTICIPATION_B,
                "assigneeProfileId": PROFILE_B,
                "weight": 1,
                "acceptanceCriteria": "Docs updated",
                "dueAtMs": T1_MS,
                "status": "CONFIRMED_UNFULFILLED",
                "verdictSequence": 1,
                "submissions": [],
                "verdicts": [
                    {
                        "verdictId": "00000000-0000-7000-8000-000000000320",
                        "sequence": 1,
                        "verdict": "CONFIRMED_UNFULFILLED",
                        "submissionId": None,
                        "verifierParticipationId": ORCHESTRATOR_PARTICIPATION,
                        "verifierProfileId": ORCHESTRATOR_PROFILE,
                        "rationale": "Nothing submitted by T1",
                        "recordedAtMs": T1_MS + 1,
                    }
                ],
            },
        ],
        "ledger": [
            {
                "participationId": PARTICIPATION_A,
                "profileId": PROFILE_A,
                "joined": True,
                "candidate": True,
                "performance": final_a,
            },
            {
                "participationId": PARTICIPATION_B,
                "profileId": PROFILE_B,
                "joined": False,
                "candidate": True,
                "performance": final_b,
            },
        ],
        "dispositions": [
            {
                "dispositionId": DISPOSITION_A,
                "sequence": 1,
                "kind": "HOLD",
                "factRevision": 5,
                "leadershipRevisionBefore": 1,
                "leadershipRevisionAfter": None,
                "meritOutcome": "HOLD",
                "selectedParticipationId": None,
                "holdReason": "MISSING_QUALIFICATION_EVIDENCE",
                "holdCandidateParticipationId": PARTICIPATION_A,
                "leaderlessReason": None,
                "tiedCandidateParticipationIds": [],
                "revalidated": False,
                "reason": None,
                "members": [
                    _disposition_member(
                        participation_id=PARTICIPATION_A,
                        effective_response="ACCEPTED",
                        substantive=EVIDENCE_A,
                        performance=final_a,
                    ),
                ],
                "recordedAtMs": T2_MS,
            },
            {
                "dispositionId": DISPOSITION_B,
                "sequence": 2,
                "kind": "DECIDED",
                "factRevision": 6,
                "leadershipRevisionBefore": 1,
                "leadershipRevisionAfter": 2,
                "meritOutcome": "SELECTED",
                "selectedParticipationId": PARTICIPATION_A,
                "holdReason": None,
                "holdCandidateParticipationId": None,
                "leaderlessReason": None,
                "tiedCandidateParticipationIds": [],
                "revalidated": True,
                "reason": None,
                "members": [
                    _disposition_member(
                        participation_id=PARTICIPATION_A,
                        effective_response="ACCEPTED",
                        substantive=EVIDENCE_A,
                        performance=final_a,
                    ),
                    _disposition_member(
                        participation_id=PARTICIPATION_B,
                        effective_response="UNAVAILABLE",
                        substantive=None,
                        performance=final_b,
                    ),
                ],
                "recordedAtMs": T2_MS + 10,
            },
        ],
    }
    return result


def mission_wire(
    *,
    team_id: str = TEAM_ID,
    mission_id: str = MISSION_ID,
    decided: bool = True,
) -> dict[str, JsonValue]:
    """Build an OrganizationMissionWire, either freshly OPEN or CLOSED by a DECIDED plan."""
    result: dict[str, JsonValue] = {
        "missionId": mission_id,
        "organizationId": ORGANIZATION_ID,
        "teamId": team_id,
        "purpose": "Ship the parser",
        "state": "CLOSED" if decided else "OPEN",
        "closeReason": "PLAN_DECIDED" if decided else None,
        "revision": 2 if decided else 1,
        "createdAtMs": T0_MS - 1_000,
        "closedAtMs": T2_MS + 10 if decided else None,
        "plan": plan_wire() if decided else None,
    }
    return result


def mission_list_wire(*, team_id: str = TEAM_ID) -> dict[str, JsonValue]:
    """Build the Team Mission list reply with one decided and one open Mission."""
    result: dict[str, JsonValue] = {
        "teamId": team_id,
        "leadership": leadership_wire(selected=True),
        "missions": [
            {
                "missionId": "00000000-0000-7000-8000-000000000321",
                "purpose": "Follow-up",
                "state": "OPEN",
                "closeReason": None,
                "createdAtMs": T2_MS + 100,
                "closedAtMs": None,
                "planState": None,
                "latestDispositionKind": None,
                "meritOutcome": None,
            },
            {
                "missionId": MISSION_ID,
                "purpose": "Ship the parser",
                "state": "CLOSED",
                "closeReason": "PLAN_DECIDED",
                "createdAtMs": T0_MS - 1_000,
                "closedAtMs": T2_MS + 10,
                "planState": "DECIDED",
                "latestDispositionKind": "DECIDED",
                "meritOutcome": "SELECTED",
            },
        ],
    }
    return result
