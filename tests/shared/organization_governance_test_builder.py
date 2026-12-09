"""Wire fixtures for native Organization governance and succession Orchestration replies."""

from pathlib import Path

from pydantic import JsonValue

from app.shared.types.json_contract import decode_json

ORGANIZATION_ID = "00000000-0000-7000-8000-000000000401"
TEAM_ID = "00000000-0000-7000-8000-000000000402"
MOTION_ID = "00000000-0000-7000-8000-000000000403"
LEADER_PARTICIPATION = "00000000-0000-7000-8000-000000000404"
LEADER_PROFILE = "00000000-0000-7000-8000-000000000405"
MEMBER_A = "00000000-0000-7000-8000-000000000406"
MEMBER_A_PROFILE = "00000000-0000-7000-8000-000000000407"
MEMBER_B = "00000000-0000-7000-8000-000000000408"
MEMBER_B_PROFILE = "00000000-0000-7000-8000-000000000409"
MEMBER_C = "00000000-0000-7000-8000-000000000410"
MEMBER_C_PROFILE = "00000000-0000-7000-8000-000000000411"
DISPOSITION_ID = "00000000-0000-7000-8000-000000000412"
PRIOR_RECALL_ID = "00000000-0000-7000-8000-000000000413"
VOIDED_MOTION_ID = "00000000-0000-7000-8000-000000000414"
LEGACY_ELECTION_ID = "00000000-0000-7000-8000-000000000415"
SELECTION_ID = "00000000-0000-7000-8000-000000000416"
DECISION_ID = "00000000-0000-7000-8000-000000000417"
MEMBER_D = "00000000-0000-7000-8000-000000000418"
MEMBER_D_PROFILE = "00000000-0000-7000-8000-000000000419"
VERIFIER_PARTICIPATION = "00000000-0000-7000-8000-000000000420"
VERIFIER_PROFILE = "00000000-0000-7000-8000-000000000421"
CITED_MISSION_ID = "00000000-0000-7000-8000-000000000422"
STATEMENT_TURN_A = "00000000-0000-7000-8000-000000000423"
STATEMENT_TURN_B = "00000000-0000-7000-8000-000000000424"
STATEMENT_TURN_C = "00000000-0000-7000-8000-000000000425"
STATEMENT_TURN_D = "00000000-0000-7000-8000-000000000426"
VERDICT_TURN_A = "00000000-0000-7000-8000-000000000427"
MEMBER_E = "00000000-0000-7000-8000-000000000428"
MEMBER_E_PROFILE = "00000000-0000-7000-8000-000000000429"
STATEMENT_TURN_E = "00000000-0000-7000-8000-000000000430"
VERDICT_TURN_E = "00000000-0000-7000-8000-000000000431"
RUN_ID_BASE = "00000000-0000-7000-8000-0000000005"
_CAPTURED_SELECTION = (
    Path(__file__).parent / "fixtures" / "organization" / ("successor_selection_selected.json")
)

OPENED_MS = 1_700_100_000_000
DEADLINE_MS = OPENED_MS + 300_000
SELECTION_OPENED_MS = DEADLINE_MS + 600_000


def leadership_wire(*, recalled: bool) -> dict[str, JsonValue]:
    """Build an OrganizationTeamLeadershipWire before or after a successful recall."""
    result: dict[str, JsonValue] = {
        "state": "LEADERLESS" if recalled else "ACTIVE",
        "leaderParticipationId": None if recalled else LEADER_PARTICIPATION,
        "leaderProfileId": None if recalled else LEADER_PROFILE,
        "revision": 3 if recalled else 2,
        "basis": "RECALLED" if recalled else "MERIT_SELECTED",
        "updatedAtMs": DEADLINE_MS + 5 if recalled else OPENED_MS - 60_000,
    }
    return result


def _roster_entry(
    *,
    participation_id: str,
    profile_id: str,
    position: str,
    eligibility: str,
    joined: bool = True,
    disposition_id: str | None = None,
    accepted: int | None = None,
    obligation: int | None = None,
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "participationId": participation_id,
        "profileId": profile_id,
        "joinedAtMs": OPENED_MS - 7_200_000,
        "joined": joined,
        "position": position,
        "eligibility": eligibility,
        "performanceDispositionId": disposition_id,
        "acceptedWeight": accepted,
        "obligationWeight": obligation,
    }
    return result


def _ballot(*, voter: str, profile: str, sequence: int, choice: str) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "voterParticipationId": voter,
        "voterProfileId": profile,
        "sequence": sequence,
        "choice": choice,
        "recordedAtMs": OPENED_MS + sequence * 1_000,
    }
    return result


def motion_wire(
    *,
    closed: bool,
    team_id: str = TEAM_ID,
    motion_id: str = MOTION_ID,
) -> dict[str, JsonValue]:
    """Build an N=4 RECALL with the incumbent included, OPEN or CLOSED as RECALLED.

    The roster exercises every position/eligibility shape and each nullable key; one member
    is INELIGIBLE, so E=3, Q=2 and minimum YES=2.
    """
    ballots: list[JsonValue] = [
        _ballot(voter=MEMBER_A, profile=MEMBER_A_PROFILE, sequence=1, choice="YES"),
    ]
    if closed:
        ballots.append(
            _ballot(voter=MEMBER_B, profile=MEMBER_B_PROFILE, sequence=2, choice="YES"),
        )
    tally: JsonValue = (
        {"yesCount": 2, "noCount": 0, "abstainCount": 0, "absentCount": 1} if closed else None
    )
    result: dict[str, JsonValue] = {
        "motionId": motion_id,
        "organizationId": ORGANIZATION_ID,
        "teamId": team_id,
        "kind": "RECALL",
        "state": "CLOSED" if closed else "OPEN",
        "revision": 2 if closed else 1,
        "leadershipRevisionAtOpen": 2,
        "leadershipRevisionAfter": 3 if closed else None,
        "incumbentParticipationId": LEADER_PARTICIPATION,
        "incumbentProfileId": LEADER_PROFILE,
        "nomineeParticipationId": None,
        "nomineeProfileId": None,
        "registeredMemberCount": 4,
        "incumbentIncluded": True,
        "electorateCount": 3,
        "requiredQuorum": 2,
        "minimumYesVotes": 2,
        "openedAtMs": OPENED_MS,
        "deadlineAtMs": DEADLINE_MS,
        "closedAtMs": DEADLINE_MS + 5 if closed else None,
        "outcome": "RECALLED" if closed else None,
        "voidReason": None,
        "lockoutUntilMs": None,
        "tally": tally,
        "roster": [
            _roster_entry(
                participation_id=LEADER_PARTICIPATION,
                profile_id=LEADER_PROFILE,
                position="INCUMBENT",
                eligibility="TENURE",
            ),
            _roster_entry(
                participation_id=MEMBER_A,
                profile_id=MEMBER_A_PROFILE,
                position="MEMBER",
                eligibility="TENURE",
            ),
            _roster_entry(
                participation_id=MEMBER_B,
                profile_id=MEMBER_B_PROFILE,
                position="MEMBER",
                eligibility="FINALIZED_PERFORMANCE",
                disposition_id=DISPOSITION_ID,
                accepted=31,
                obligation=100,
            ),
            _roster_entry(
                participation_id=MEMBER_C,
                profile_id=MEMBER_C_PROFILE,
                position="MEMBER",
                eligibility="INELIGIBLE",
                joined=False,
            ),
        ],
        "ballots": ballots,
    }
    return result


def selection_summary_wire(*, is_open: bool) -> dict[str, JsonValue]:
    """Build a round-1 selection summary, OPEN in STATEMENTS or CLOSED NOT_SELECTED (EXACT_TIE)."""
    result: dict[str, JsonValue] = {
        "selectionId": SELECTION_ID,
        "round": 1,
        "state": "OPEN" if is_open else "CLOSED",
        "phase": "STATEMENTS" if is_open else "VERIFICATION",
        "outcome": None if is_open else "NOT_SELECTED",
        "notSelectedReason": None if is_open else "EXACT_TIE",
        "voidReason": None,
        "selectedParticipationId": None,
        "openedAtMs": SELECTION_OPENED_MS,
        "statementsDeadlineMs": SELECTION_OPENED_MS + 1_800_000,
        "verificationDeadlineMs": SELECTION_OPENED_MS + 3_600_000,
        "closedAtMs": None if is_open else SELECTION_OPENED_MS + 3_600_000,
    }
    return result


def owner_decision_wire(*, resolved: bool, decision_id: str = DECISION_ID) -> dict[str, JsonValue]:
    """Build a SUCCESSOR_SELECTION_STALLED owner decision, OPEN or RESOLVED with RETRY."""
    result: dict[str, JsonValue] = {
        "decisionId": decision_id,
        "kind": "SUCCESSOR_SELECTION_STALLED",
        "state": "RESOLVED" if resolved else "OPEN",
        "leadershipRevisionAtOpen": 3,
        "openingSelectionId": SELECTION_ID,
        "openedAtMs": SELECTION_OPENED_MS + 2_400_000,
        "resolution": "RETRY" if resolved else None,
        "closedAtMs": SELECTION_OPENED_MS + 2_500_000 if resolved else None,
    }
    return result


SUCCESSOR_POLICY: dict[str, JsonValue] = {
    "minAccepted": 5,
    "minHighDifficultyAccepted": 2,
    "highDifficultyStars": 4,
    "minRatePercent": 30,
    "maxStars": 5,
}
_REOPEN_AT_MS = SELECTION_OPENED_MS + 3_600_000 + 3_600_000


def _successor_state(standing: str) -> dict[str, JsonValue]:
    """Pair a successor standing with its open selection, owner decision and waiting state."""
    waiting: dict[str, JsonValue | None] = {
        "REOPEN_TIMER": {"reason": "REOPEN_TIMER", "reopenAtMs": _REOPEN_AT_MS},
        "ORCHESTRATOR_KEPT": {"reason": "ORCHESTRATOR_KEPT", "reopenAtMs": None},
    }
    selection_open = standing == "SELECTION_OPEN"
    result: dict[str, JsonValue] = {
        "openSelection": selection_summary_wire(is_open=True) if selection_open else None,
        "ownerDecision": owner_decision_wire(resolved=False)
        if standing == "OWNER_DECISION_OPEN"
        else None,
        "successorStanding": "WAITING_REOPEN" if standing in waiting else standing,
        "successorWaiting": waiting.get(standing),
    }
    return result


def governance_wire(
    *, team_id: str = TEAM_ID, standing: str = "SELECTION_OPEN"
) -> dict[str, JsonValue]:
    """Build a leaderless Team governance read after a RECALLED close.

    The history keeps a legacy closed SUCCESSOR_ELECTION, a moot and an invalidated recall. With
    standing SELECTION_OPEN the round-1 selection is OPEN; otherwise it closed NOT_SELECTED.
    REOPEN_TIMER and ORCHESTRATOR_KEPT build a WAITING_REOPEN standing with that reason.
    """
    legacy_election: dict[str, JsonValue] = {
        "motionId": LEGACY_ELECTION_ID,
        "kind": "SUCCESSOR_ELECTION",
        "state": "CLOSED",
        "outcome": "NOT_ELECTED",
        "voidReason": None,
        "openedAtMs": DEADLINE_MS + 60_000,
        "deadlineAtMs": DEADLINE_MS + 360_000,
        "closedAtMs": DEADLINE_MS + 360_000,
        "lockoutUntilMs": None,
    }
    successor = _successor_state(standing=standing)
    result: dict[str, JsonValue] = {
        "teamId": team_id,
        "leadership": leadership_wire(recalled=True),
        "governance": {
            "openMotion": None,
            "recallLockedUntilMs": None,
            **successor,
            "successorPolicy": SUCCESSOR_POLICY,
        },
        "motions": [
            legacy_election,
            {
                "motionId": MOTION_ID,
                "kind": "RECALL",
                "state": "CLOSED",
                "outcome": "RECALLED",
                "voidReason": None,
                "openedAtMs": OPENED_MS,
                "deadlineAtMs": DEADLINE_MS,
                "closedAtMs": DEADLINE_MS + 5,
                "lockoutUntilMs": None,
            },
            {
                "motionId": VOIDED_MOTION_ID,
                "kind": "RECALL",
                "state": "CLOSED",
                "outcome": "VOIDED",
                "voidReason": "LEADERSHIP_CHANGED",
                "openedAtMs": OPENED_MS - 4_000_000,
                "deadlineAtMs": OPENED_MS - 3_700_000,
                "closedAtMs": OPENED_MS - 3_900_000,
                "lockoutUntilMs": None,
            },
            {
                "motionId": PRIOR_RECALL_ID,
                "kind": "RECALL",
                "state": "CLOSED",
                "outcome": "INVALIDATED",
                "voidReason": None,
                "openedAtMs": OPENED_MS - 9_000_000,
                "deadlineAtMs": OPENED_MS - 8_700_000,
                "closedAtMs": OPENED_MS - 8_700_000,
                "lockoutUntilMs": OPENED_MS - 6_900_000,
            },
        ],
        "selections": [selection_summary_wire(is_open=standing == "SELECTION_OPEN")],
    }
    return result


def _actor(*, participation_id: str, profile_id: str) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {"participationId": participation_id, "profileId": profile_id}
    return result


def _member(
    *,
    participation_id: str,
    profile_id: str,
    counts: tuple[int, int, int, int],
    disqualified: str | None,
    standing: str,
    selected: bool = False,
) -> dict[str, JsonValue]:
    accepted, high, accepted_weight, assigned_weight = counts
    result: dict[str, JsonValue] = {
        "participationId": participation_id,
        "profileId": profile_id,
        "joinedAtMs": OPENED_MS - 7_200_000,
        "acceptedCount": accepted,
        "highDifficultyAcceptedCount": high,
        "acceptedWeight": accepted_weight,
        "assignedWeight": assigned_weight,
        "disqualifiedReason": disqualified,
        "standing": standing,
        "tied": False,
        "selected": selected,
    }
    return result


def _turn(
    *,
    turn_id: str,
    subject_kind: str,
    subject_id: str,
    actor: dict[str, JsonValue],
    state: str,
    run_suffix: str | None,
    failure_code: str | None = None,
    release_count: int = 0,
    last_release_code: str | None = None,
) -> dict[str, JsonValue]:
    dispatched = run_suffix is not None
    result: dict[str, JsonValue] = {
        "turnId": turn_id,
        "subjectKind": subject_kind,
        "subjectId": subject_id,
        "actor": actor,
        "attempt": 1,
        "state": state,
        "engine": "codex" if dispatched else None,
        "model": "gpt-5.2" if dispatched else None,
        "runId": f"{RUN_ID_BASE}{run_suffix}" if dispatched else None,
        "failureCode": failure_code,
        "releaseCount": release_count,
        "lastReleaseCode": last_release_code,
        "createdAtMs": SELECTION_OPENED_MS + 1_000,
        "finishedAtMs": SELECTION_OPENED_MS + 600_000,
    }
    return result


def selection_wire(
    *, team_id: str = TEAM_ID, selection_id: str = SELECTION_ID
) -> dict[str, JsonValue]:
    """Build a CLOSED SELECTED selection exercising every statement and turn outcome.

    The recalled incumbent is excluded; member A states VALID and meets every criterion; B
    declines with a reason; C is INVALID for a bad citation; D's statement turn was SKIPPED; E's
    VALID statement was not accepted because the verifier left PLAN UNOBSERVED without evidence.
    """
    member_a = _actor(participation_id=MEMBER_A, profile_id=MEMBER_A_PROFILE)
    member_b = _actor(participation_id=MEMBER_B, profile_id=MEMBER_B_PROFILE)
    member_c = _actor(participation_id=MEMBER_C, profile_id=MEMBER_C_PROFILE)
    member_d = _actor(participation_id=MEMBER_D, profile_id=MEMBER_D_PROFILE)
    member_e = _actor(participation_id=MEMBER_E, profile_id=MEMBER_E_PROFILE)
    verifier = _actor(participation_id=VERIFIER_PARTICIPATION, profile_id=VERIFIER_PROFILE)
    criteria = ("GOAL", "PLAN", "RISKS", "HANDOVER")
    recorded_ms = SELECTION_OPENED_MS + 300_000
    result: dict[str, JsonValue] = {
        "selectionId": selection_id,
        "organizationId": ORGANIZATION_ID,
        "teamId": team_id,
        "round": 1,
        "state": "CLOSED",
        "phase": "VERIFICATION",
        "leadershipRevisionAtOpen": 3,
        "leadershipRevisionAfter": 4,
        "excluded": _actor(participation_id=LEADER_PARTICIPATION, profile_id=LEADER_PROFILE),
        "verifier": verifier,
        "openedAtMs": SELECTION_OPENED_MS,
        "statementsDeadlineMs": SELECTION_OPENED_MS + 1_800_000,
        "verificationDeadlineMs": SELECTION_OPENED_MS + 3_600_000,
        "verificationStartedAtMs": SELECTION_OPENED_MS + 900_000,
        "closedAtMs": SELECTION_OPENED_MS + 2_400_000,
        "outcome": "SELECTED",
        "notSelectedReason": None,
        "voidReason": None,
        "selected": member_a,
        "members": [
            _member(
                participation_id=LEADER_PARTICIPATION,
                profile_id=LEADER_PROFILE,
                counts=(9, 4, 30, 40),
                disqualified="EXCLUDED_INCUMBENT",
                standing="NOT_QUALIFIED",
            ),
            _member(
                participation_id=MEMBER_A,
                profile_id=MEMBER_A_PROFILE,
                counts=(6, 3, 21, 25),
                disqualified=None,
                standing="ACCEPTED",
                selected=True,
            ),
            _member(
                participation_id=MEMBER_B,
                profile_id=MEMBER_B_PROFILE,
                counts=(5, 2, 15, 30),
                disqualified=None,
                standing="DECLINED",
            ),
            _member(
                participation_id=MEMBER_C,
                profile_id=MEMBER_C_PROFILE,
                counts=(5, 2, 14, 20),
                disqualified=None,
                standing="INVALID",
            ),
            _member(
                participation_id=MEMBER_D,
                profile_id=MEMBER_D_PROFILE,
                counts=(5, 2, 12, 24),
                disqualified=None,
                standing="NO_STATEMENT",
            ),
            _member(
                participation_id=MEMBER_E,
                profile_id=MEMBER_E_PROFILE,
                counts=(7, 3, 22, 30),
                disqualified=None,
                standing="NOT_ACCEPTED",
            ),
        ],
        "statements": [
            {
                "turnId": STATEMENT_TURN_A,
                "candidate": member_a,
                "state": "VALID",
                "invalidReason": None,
                "declineReason": None,
                "sections": {
                    "goal": "Ship the audit pipeline the team committed to.",
                    "plan": "Finish the two open obligations, then rotate reviews weekly.",
                    "risks": "Reviewer capacity; mitigated by pairing.",
                    "handover": "Keep the current review rota for one mission.",
                    "citations": [CITED_MISSION_ID],
                },
                "recordedAtMs": recorded_ms,
                "judgments": [
                    {
                        "criterion": criterion,
                        "judgment": "MET",
                        "evidence": f"{criterion} is cited.",
                    }
                    for criterion in criteria
                ],
            },
            {
                "turnId": STATEMENT_TURN_B,
                "candidate": member_b,
                "state": "DECLINED",
                "invalidReason": None,
                "declineReason": "I lead another mission this quarter.",
                "sections": None,
                "recordedAtMs": recorded_ms,
                "judgments": [],
            },
            {
                "turnId": STATEMENT_TURN_C,
                "candidate": member_c,
                "state": "INVALID",
                "invalidReason": "BAD_CITATION",
                "declineReason": None,
                "sections": None,
                "recordedAtMs": recorded_ms,
                "judgments": [],
            },
            {
                "turnId": STATEMENT_TURN_E,
                "candidate": member_e,
                "state": "VALID",
                "invalidReason": None,
                "declineReason": None,
                "sections": {
                    "goal": "Keep the audit pipeline green.",
                    "plan": "Rotate reviews.",
                    "risks": "Thin coverage of the parser.",
                    "handover": "None needed.",
                    "citations": [],
                },
                "recordedAtMs": recorded_ms,
                "judgments": [
                    {"criterion": "GOAL", "judgment": "MET", "evidence": "Matches the purpose."},
                    {"criterion": "PLAN", "judgment": "UNOBSERVED", "evidence": None},
                    {"criterion": "RISKS", "judgment": "MET", "evidence": "Names a real gap."},
                    {"criterion": "HANDOVER", "judgment": "UNMET", "evidence": "Nothing to hand."},
                ],
            },
        ],
        "turns": [
            _turn(
                turn_id=STATEMENT_TURN_A,
                subject_kind="SUCCESSOR_STATEMENT",
                subject_id=selection_id,
                actor=member_a,
                state="COMPLETED",
                run_suffix="01",
            ),
            _turn(
                turn_id=STATEMENT_TURN_B,
                subject_kind="SUCCESSOR_STATEMENT",
                subject_id=selection_id,
                actor=member_b,
                state="COMPLETED",
                run_suffix="02",
            ),
            _turn(
                turn_id=STATEMENT_TURN_C,
                subject_kind="SUCCESSOR_STATEMENT",
                subject_id=selection_id,
                actor=member_c,
                state="COMPLETED",
                run_suffix="03",
            ),
            _turn(
                turn_id=STATEMENT_TURN_D,
                subject_kind="SUCCESSOR_STATEMENT",
                subject_id=selection_id,
                actor=member_d,
                state="SKIPPED",
                run_suffix=None,
                failure_code="ENGINE_UNAVAILABLE",
            ),
            _turn(
                turn_id=VERDICT_TURN_A,
                subject_kind="SUCCESSOR_VERDICT",
                subject_id=STATEMENT_TURN_A,
                actor=verifier,
                state="COMPLETED",
                run_suffix="04",
                release_count=1,
                last_release_code="RUNNER_BUSY",
            ),
            _turn(
                turn_id=STATEMENT_TURN_E,
                subject_kind="SUCCESSOR_STATEMENT",
                subject_id=selection_id,
                actor=member_e,
                state="COMPLETED",
                run_suffix="05",
            ),
            _turn(
                turn_id=VERDICT_TURN_E,
                subject_kind="SUCCESSOR_VERDICT",
                subject_id=STATEMENT_TURN_E,
                actor=verifier,
                state="COMPLETED",
                run_suffix="06",
            ),
        ],
    }
    return result


def captured_selection_wire() -> dict[str, JsonValue]:
    """Load a selection object as a live Gateway returned it for a test Organization."""
    captured = decode_json(_CAPTURED_SELECTION.read_bytes())
    assert isinstance(captured, dict)
    result = captured
    return result
