"""Wire fixtures for Organization-level governance: replacing the Orchestrator."""

from pydantic import JsonValue

from tests.shared.organization_governance_test_builder import SUCCESSOR_POLICY

ORGANIZATION_ID = "00000000-0000-7000-8000-000000000601"
TEAM_A = "00000000-0000-7000-8000-000000000602"
TEAM_B = "00000000-0000-7000-8000-000000000603"
TEAM_C = "00000000-0000-7000-8000-000000000604"
ORCHESTRATOR = "00000000-0000-7000-8000-000000000605"
ORCHESTRATOR_PROFILE = "00000000-0000-7000-8000-000000000606"
LEADER_A = "00000000-0000-7000-8000-000000000607"
LEADER_A_PROFILE = "00000000-0000-7000-8000-000000000608"
LEADER_B = "00000000-0000-7000-8000-000000000609"
LEADER_B_PROFILE = "00000000-0000-7000-8000-000000000610"
LEADER_C = "00000000-0000-7000-8000-000000000611"
LEADER_C_PROFILE = "00000000-0000-7000-8000-000000000612"
MOTION_ID = "00000000-0000-7000-8000-000000000613"
PRIOR_MOTION_ID = "00000000-0000-7000-8000-000000000614"
SELECTION_ID = "00000000-0000-7000-8000-000000000615"
PRIOR_SELECTION_ID = "00000000-0000-7000-8000-000000000616"
DECISION_ID = "00000000-0000-7000-8000-000000000617"
PRIOR_DECISION_ID = "00000000-0000-7000-8000-000000000618"
SIGNAL_ID = "00000000-0000-7000-8000-000000000619"
REVIEW_SIGNAL_ID = "00000000-0000-7000-8000-000000000620"
MISSION_ID = "00000000-0000-7000-8000-000000000621"
DISPOSITION_ID = "00000000-0000-7000-8000-000000000622"
PLAN_ID = "00000000-0000-7000-8000-000000000623"
MISTAKE_SELECTION_ID = "00000000-0000-7000-8000-000000000624"
MISTAKE_FACT_ID = "00000000-0000-7000-8000-000000000625"
OPINION_TURN_A = "00000000-0000-7000-8000-000000000626"
OPINION_TURN_B = "00000000-0000-7000-8000-000000000627"
BALLOT_TURN_A = "00000000-0000-7000-8000-000000000628"
BALLOT_TURN_B = "00000000-0000-7000-8000-000000000629"
STATEMENT_TURN_A = "00000000-0000-7000-8000-000000000630"
STATEMENT_TURN_B = "00000000-0000-7000-8000-000000000631"
VERDICT_TURN_A = "00000000-0000-7000-8000-000000000632"
CITED_MISSION_ID = "00000000-0000-7000-8000-000000000633"
REPLACEMENT_ID = "00000000-0000-7000-8000-000000000634"
PRIOR_REPLACEMENT_ID = "00000000-0000-7000-8000-000000000635"
_RUN_ID_BASE = "00000000-0000-7000-8000-0000000007"

OPENED_MS = 1_700_200_000_000
_OPINIONS_DEADLINE_MS = OPENED_MS + 480_000
_BALLOTS_DEADLINE_MS = OPENED_MS + 900_000
_SEATED_MS = OPENED_MS - 86_400_000

DECISION_KINDS = (
    "ORCHESTRATOR_REVIEW",
    "ORCHESTRATOR_APPOINTMENT",
    "ORCHESTRATOR_SELECTION_STALLED",
)
_DECISION_ROWS: dict[str, tuple[str, list[JsonValue]]] = {
    "ORCHESTRATOR_REVIEW": ("RETAINED_BEFORE", ["KEEP", "REPLACE"]),
    "ORCHESTRATOR_APPOINTMENT": ("NO_DISINTERESTED_VERIFIER", ["APPOINT", "KEEP_CURRENT"]),
    "ORCHESTRATOR_SELECTION_STALLED": ("FAILED_ROUNDS", ["RETRY", "KEEP_CURRENT"]),
}


def named(*, participation_id: str, profile_id: str, name: str | None) -> dict[str, JsonValue]:
    """Build a NamedActor."""
    result: dict[str, JsonValue] = {
        "participationId": participation_id,
        "profileId": profile_id,
        "displayName": name,
    }
    return result


def _actor(*, participation_id: str, profile_id: str) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {"participationId": participation_id, "profileId": profile_id}
    return result


_ORCHESTRATOR = named(participation_id=ORCHESTRATOR, profile_id=ORCHESTRATOR_PROFILE, name="Orla")
_LEADER_A = named(participation_id=LEADER_A, profile_id=LEADER_A_PROFILE, name="Ada")
_LEADER_B = named(participation_id=LEADER_B, profile_id=LEADER_B_PROFILE, name="Bo")
_LEADER_C = named(participation_id=LEADER_C, profile_id=LEADER_C_PROFILE, name=None)


def _turn(
    *, turn_id: str, kind: str, subject_id: str, actor: dict[str, JsonValue], state: str
) -> dict[str, JsonValue]:
    finished = state == "COMPLETED"
    result: dict[str, JsonValue] = {
        "turnId": turn_id,
        "subjectKind": kind,
        "subjectId": subject_id,
        "actor": actor,
        "attempt": 1,
        "state": state,
        "engine": "codex",
        "model": "gpt-5.2",
        "runId": f"{_RUN_ID_BASE}{turn_id[-2:]}",
        "failureCode": None,
        "releaseCount": 0,
        "lastReleaseCode": None,
        "createdAtMs": OPENED_MS + 1_000,
        "finishedAtMs": OPENED_MS + 60_000 if finished else None,
    }
    return result


def poor_result_signal_wire(*, state: str = "OPENED") -> dict[str, JsonValue]:
    """Build a POOR_DIRECT_RESULT signal against the seated Orchestrator (seat revision 2)."""
    result: dict[str, JsonValue] = {
        "signalId": SIGNAL_ID,
        "kind": "POOR_DIRECT_RESULT",
        "groundsKey": PLAN_ID,
        "seatRevision": 2,
        "orchestratorParticipationId": ORCHESTRATOR,
        "facts": {
            "teamId": TEAM_A,
            "teamName": None,
            "leadershipRevision": 3,
            "missionId": MISSION_ID,
            "dispositionId": DISPOSITION_ID,
            "planId": PLAN_ID,
            "planRevision": 2,
            "acceptedStars": 4,
            "totalStars": 15,
            "obligations": 5,
            "planStartedAtMs": OPENED_MS - 7_200_000,
            "decidedAtMs": OPENED_MS - 120_000,
        },
        "detectedAtMs": OPENED_MS - 60_000,
        "state": state,
        "motionId": MOTION_ID if state == "OPENED" else None,
        "decisionId": None,
        "closeReason": None,
        "retryAfterMs": None,
        "closedAtMs": None,
    }
    return result


def standing_lost_signal_wire() -> dict[str, JsonValue]:
    """Build a VERIFIER_STANDING_LOST signal escalated to the review decision."""
    result: dict[str, JsonValue] = {
        "signalId": REVIEW_SIGNAL_ID,
        "kind": "VERIFIER_STANDING_LOST",
        "groundsKey": MISTAKE_FACT_ID,
        "seatRevision": 2,
        "orchestratorParticipationId": ORCHESTRATOR,
        "facts": {
            "baselineMs": _SEATED_MS,
            "mistakes": [
                {
                    "selectionId": MISTAKE_SELECTION_ID,
                    "teamId": TEAM_B,
                    "leader": _LEADER_B,
                    "selectionOpenedAtMs": _SEATED_MS + 3_600_000,
                    "fact": "RECALLED",
                    "factId": MISTAKE_FACT_ID,
                    "factAtMs": OPENED_MS - 600_000,
                }
            ],
        },
        "detectedAtMs": OPENED_MS - 30_000,
        "state": "ESCALATED",
        "motionId": None,
        "decisionId": DECISION_ID,
        "closeReason": None,
        "retryAfterMs": None,
        "closedAtMs": None,
    }
    return result


def _elector(
    *, elector: dict[str, JsonValue], team_id: str, standing: str, team_name: str | None
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "elector": elector,
        "teamId": team_id,
        "teamName": team_name,
        "leadershipRevisionAtOpen": 3,
        "standing": standing,
        "stillLeader": True,
    }
    return result


def motion_wire(
    *,
    closed: bool = False,
    motion_id: str = MOTION_ID,
    organization_id: str = ORGANIZATION_ID,
) -> dict[str, JsonValue]:
    """Build an Orchestrator vote over Teams A, B and C.

    A and B are COUNTED electors who each wrote an opinion and cast a ballot; C is UNRESPONSIVE
    and excluded. Open: signal-driven, in BALLOTS. Closed: owner-requested and RETAINED.
    """
    proceedings: dict[str, JsonValue] = {
        "origin": "OWNER_REQUEST" if closed else "SIGNAL",
        "signal": None if closed else poor_result_signal_wire(),
        "ownerGrounds": "Direct missions keep missing their goals." if closed else None,
        "phase": "BALLOTS",
        "opinionsDeadlineMs": _OPINIONS_DEADLINE_MS,
        "ballotsDeadlineMs": _BALLOTS_DEADLINE_MS,
        "ballotsStartedAtMs": _OPINIONS_DEADLINE_MS - 60_000,
        "voidCause": None,
    }
    actor_a = _actor(participation_id=LEADER_A, profile_id=LEADER_A_PROFILE)
    actor_b = _actor(participation_id=LEADER_B, profile_id=LEADER_B_PROFILE)
    result: dict[str, JsonValue] = {
        "motionId": motion_id,
        "organizationId": organization_id,
        "seatRevision": 2,
        "subject": _ORCHESTRATOR,
        "state": "CLOSED" if closed else "OPEN",
        "openedAtMs": OPENED_MS,
        "closedAtMs": _BALLOTS_DEADLINE_MS if closed else None,
        "electorateCount": 2,
        "requiredQuorum": 2,
        "minimumYes": 2,
        "outcome": "RETAINED" if closed else None,
        "voidReason": None,
        "tally": {"yesCount": 1, "noCount": 1, "abstainCount": 0, "absentCount": 0}
        if closed
        else None,
        "invalidCount": 0,
        "electorate": [
            _elector(elector=_LEADER_A, team_id=TEAM_A, standing="COUNTED", team_name="Audit"),
            _elector(elector=_LEADER_B, team_id=TEAM_B, standing="COUNTED", team_name=None),
            _elector(
                elector=_LEADER_C, team_id=TEAM_C, standing="UNRESPONSIVE", team_name="Ledger"
            ),
        ],
        "proceedings": proceedings,
        "opinions": [
            {
                "author": _LEADER_A,
                "turnId": OPINION_TURN_A,
                "opinion": "Two of five direct obligations were rejected.",
                "recordedAtMs": OPENED_MS + 60_000,
            },
            {
                "author": _LEADER_B,
                "turnId": OPINION_TURN_B,
                "opinion": "The plan was sound; review capacity was not.",
                "recordedAtMs": OPENED_MS + 61_000,
            },
        ],
        "ballotActs": [
            {
                "voter": _LEADER_A,
                "turnId": BALLOT_TURN_A,
                "kind": "YES",
                "reason": "Results stayed below a third.",
                "invalidCode": None,
                "recordedAtMs": _OPINIONS_DEADLINE_MS + 1_000,
            },
            {
                "voter": _LEADER_B,
                "turnId": BALLOT_TURN_B,
                "kind": "NO",
                "reason": None,
                "invalidCode": None,
                "recordedAtMs": _OPINIONS_DEADLINE_MS + 2_000,
            },
        ],
        "exclusions": [{"member": _LEADER_C, "reason": "UNRESPONSIVE"}],
        "turns": [
            _turn(
                turn_id=OPINION_TURN_A,
                kind="ORCHESTRATOR_OPINION",
                subject_id=motion_id,
                actor=actor_a,
                state="COMPLETED",
            ),
            _turn(
                turn_id=OPINION_TURN_B,
                kind="ORCHESTRATOR_OPINION",
                subject_id=motion_id,
                actor=actor_b,
                state="COMPLETED",
            ),
            _turn(
                turn_id=BALLOT_TURN_A,
                kind="ORCHESTRATOR_BALLOT",
                subject_id=motion_id,
                actor=actor_a,
                state="COMPLETED",
            ),
            _turn(
                turn_id=BALLOT_TURN_B,
                kind="ORCHESTRATOR_BALLOT",
                subject_id=motion_id,
                actor=actor_b,
                state="COMPLETED",
            ),
        ],
    }
    return result


def _member(
    *,
    leader: dict[str, JsonValue],
    team_id: str,
    disqualified: str | None,
    candidacy: str | None,
    verifier_pool: str | None,
) -> dict[str, JsonValue]:
    verifies = verifier_pool is not None
    result: dict[str, JsonValue] = {
        "leader": leader,
        "teamId": team_id,
        "teamName": f"Team {str(leader['participationId'])[-2:]}",
        "leadershipRevisionAtOpen": 3,
        "joinedAtMs": _SEATED_MS,
        "acceptedCount": 6,
        "highDifficultyAcceptedCount": 2 if disqualified is None else 0,
        "acceptedWeight": 20,
        "assignedWeight": 30,
        "disqualifiedReason": disqualified,
        "eligibility": "ELIGIBLE",
        "fixedRole": None,
        "candidacy": candidacy,
        "verifierPool": verifier_pool,
        "mayVerify": True if verifies else None,
        "result": None,
        "rank": None,
        "tied": False,
        "selected": False,
    }
    return result


def _statement_a() -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "turnId": STATEMENT_TURN_A,
        "candidate": _actor(participation_id=LEADER_A, profile_id=LEADER_A_PROFILE),
        "state": "VALID",
        "invalidReason": None,
        "declineReason": None,
        "sections": {
            "goal": "Bring direct missions back above half of their stars.",
            "plan": "Route every direct mission through a Team review first.",
            "risks": "Slower turnaround; mitigated by a shared review rota.",
            "handover": "Keep the current mission queue for one cycle.",
            "citations": [CITED_MISSION_ID],
        },
        "recordedAtMs": OPENED_MS + 300_000,
        "judgments": [],
    }
    return result


def selection_wire(
    *, selection_id: str = SELECTION_ID, organization_id: str = ORGANIZATION_ID
) -> dict[str, JsonValue]:
    """Build an OPEN selection round in VERIFICATION.

    Leader A stood with a VALID statement, B declined, and C (below the work minimum, so never a
    candidate) verifies A's statement.
    """
    actor_a = _actor(participation_id=LEADER_A, profile_id=LEADER_A_PROFILE)
    actor_b = _actor(participation_id=LEADER_B, profile_id=LEADER_B_PROFILE)
    actor_c = _actor(participation_id=LEADER_C, profile_id=LEADER_C_PROFILE)
    result: dict[str, JsonValue] = {
        "selectionId": selection_id,
        "organizationId": organization_id,
        "replacementId": REPLACEMENT_ID,
        "seatRevision": 2,
        "round": 1,
        "state": "OPEN",
        "phase": "VERIFICATION",
        "verifier": _LEADER_C,
        "openedAtMs": OPENED_MS,
        "statementsDeadlineMs": OPENED_MS + 1_800_000,
        "verificationDeadlineMs": OPENED_MS + 3_600_000,
        "verificationStartedAtMs": OPENED_MS + 900_000,
        "closedAtMs": None,
        "outcome": None,
        "notSelectedReason": None,
        "voidReason": None,
        "selected": None,
        "countsAsFailedRound": None,
        "members": [
            _member(
                leader=_LEADER_A,
                team_id=TEAM_A,
                disqualified=None,
                candidacy="STOOD",
                verifier_pool=None,
            ),
            _member(
                leader=_LEADER_B,
                team_id=TEAM_B,
                disqualified=None,
                candidacy="DECLINED",
                verifier_pool="DECLINED",
            ),
            _member(
                leader=_LEADER_C,
                team_id=TEAM_C,
                disqualified="BELOW_MINIMUM_WORK",
                candidacy=None,
                verifier_pool="NOT_QUALIFIED",
            ),
        ],
        "statements": [
            _statement_a(),
            {
                "turnId": STATEMENT_TURN_B,
                "candidate": actor_b,
                "state": "DECLINED",
                "invalidReason": None,
                "declineReason": "My Team's mission ends next week.",
                "sections": None,
                "recordedAtMs": OPENED_MS + 310_000,
                "judgments": [],
            },
        ],
        "turns": [
            _turn(
                turn_id=STATEMENT_TURN_A,
                kind="ORCHESTRATOR_STATEMENT",
                subject_id=selection_id,
                actor=actor_a,
                state="COMPLETED",
            ),
            _turn(
                turn_id=STATEMENT_TURN_B,
                kind="ORCHESTRATOR_STATEMENT",
                subject_id=selection_id,
                actor=actor_b,
                state="COMPLETED",
            ),
            _turn(
                turn_id=VERDICT_TURN_A,
                kind="ORCHESTRATOR_VERDICT",
                subject_id=STATEMENT_TURN_A,
                actor=actor_c,
                state="DISPATCHED",
            ),
        ],
    }
    return result


def _decision_detail(kind: str) -> dict[str, JsonValue]:
    review: JsonValue = None
    appointment: JsonValue = None
    stalled: JsonValue = None
    if kind == "ORCHESTRATOR_REVIEW":
        review = {
            "signal": standing_lost_signal_wire(),
            "ownerGrounds": None,
            "priorMotion": motion_wire(closed=True, motion_id=PRIOR_MOTION_ID),
            "priorDecisionId": None,
        }
    elif kind == "ORCHESTRATOR_APPOINTMENT":
        candidate = _member(
            leader=_LEADER_A,
            team_id=TEAM_A,
            disqualified=None,
            candidacy="STOOD",
            verifier_pool=None,
        )
        candidate.update({"result": "ACCEPTED", "rank": 1})
        appointment = {
            "selectionId": SELECTION_ID,
            "candidates": [{"member": candidate, "statement": _statement_a()}],
        }
    else:
        stalled = {"failedRounds": 3, "lastSelectionId": PRIOR_SELECTION_ID}
    result: dict[str, JsonValue] = {
        "review": review,
        "appointment": appointment,
        "stalled": stalled,
    }
    return result


def decision_wire(
    *, kind: str, resolution: str | None = None, decision_id: str = DECISION_ID
) -> dict[str, JsonValue]:
    """Build an Organization-level owner decision, OPEN or RESOLVED with one resolution."""
    cause, allowed = _DECISION_ROWS[kind]
    resolved = resolution is not None
    result: dict[str, JsonValue] = {
        "decisionId": decision_id,
        "kind": kind,
        "cause": cause,
        "state": "RESOLVED" if resolved else "OPEN",
        "seatRevision": 2,
        "openedAtMs": OPENED_MS,
        "closedAtMs": OPENED_MS + 3_600_000 if resolved else None,
        "resolution": resolution,
        "appointed": _LEADER_A if resolution == "APPOINT" else None,
        "countsAsRetention": True if resolution in ("KEEP", "KEEP_CURRENT") else None,
        "allowedResolutions": allowed,
        **_decision_detail(kind),
    }
    return result


def _replacement(*, pending: bool) -> JsonValue:
    if not pending:
        return None
    result: dict[str, JsonValue] = {
        "replacementId": REPLACEMENT_ID,
        "seatRevision": 2,
        "state": "PENDING",
        "causeKind": "MOTION",
        "causeId": PRIOR_MOTION_ID,
        "failedRounds": 1,
        "openedAtMs": OPENED_MS - 600_000,
        "closedAtMs": None,
        "closedBy": None,
    }
    return result


def _history() -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "seats": [
            {
                "seatRevision": 1,
                "actor": named(participation_id=LEADER_B, profile_id=LEADER_B_PROFILE, name="Bo"),
                "seatedAtMs": _SEATED_MS - 86_400_000,
                "endedAtMs": _SEATED_MS,
                "basis": "CREATED",
                "basisRef": None,
            }
        ],
        "motions": [
            {
                "motionId": PRIOR_MOTION_ID,
                "seatRevision": 2,
                "origin": "OWNER_REQUEST",
                "outcome": "RETAINED",
                "voidReason": None,
                "openedAtMs": _SEATED_MS + 3_600_000,
                "closedAtMs": _SEATED_MS + 4_500_000,
            }
        ],
        "selections": [
            {
                "selectionId": PRIOR_SELECTION_ID,
                "replacementId": PRIOR_REPLACEMENT_ID,
                "seatRevision": 1,
                "round": 1,
                "outcome": "NOT_SELECTED",
                "notSelectedReason": "EXACT_TIE",
                "voidReason": None,
                "selectedParticipationId": None,
                "countsAsFailedRound": True,
                "openedAtMs": _SEATED_MS - 7_200_000,
                "closedAtMs": _SEATED_MS - 3_600_000,
            }
        ],
        "decisions": [
            {
                "decisionId": PRIOR_DECISION_ID,
                "kind": "ORCHESTRATOR_REVIEW",
                "cause": "TOO_FEW_LEADERS",
                "state": "RESOLVED",
                "resolution": "KEEP",
                "countsAsRetention": False,
                "openedAtMs": _SEATED_MS + 7_200_000,
                "closedAtMs": _SEATED_MS + 7_300_000,
            }
        ],
    }
    return result


def governance_wire(
    *, subject: str = "motion", organization_id: str = ORGANIZATION_ID
) -> dict[str, JsonValue]:
    """Build an Organization-level governance read with one OPEN subject.

    subject is "motion" (seated, vote open), "selection" (replacement pending, round open), a
    decision kind (pending for APPOINTMENT and STALLED, seated for REVIEW), or "none".
    """
    pending = subject == "selection" or subject in DECISION_KINDS[1:]
    result: dict[str, JsonValue] = {
        "organizationId": organization_id,
        "orchestrator": {
            "actor": _ORCHESTRATOR,
            "seatRevision": 2,
            "seatedAtMs": _SEATED_MS,
            "standing": "REPLACEMENT_PENDING" if pending else "SEATED",
            "retention": {
                "source": "SIGNAL_VOTE",
                "id": PRIOR_MOTION_ID,
                "atMs": _SEATED_MS + 4_500_000,
            },
            "verifierMistakes": 1,
            "verifierBaselineMs": _SEATED_MS,
        },
        "policy": {
            "leaderCount": 3,
            "countedLeaderCount": 2,
            "votePossible": True,
            "requiredQuorum": 2,
            "minimumYes": 2,
            "opinionsWindowMs": 480_000,
            "ballotsWindowMs": 420_000,
            "verifierMistakesBeforeReplacement": 2,
            "failedRoundsBeforeOwner": 3,
            "successorPolicy": SUCCESSOR_POLICY,
        },
        "leaders": [
            {
                "teamId": TEAM_A,
                "teamName": "Audit",
                "leader": _LEADER_A,
                "leadershipRevision": 3,
                "standing": "COUNTED",
                "candidateBlock": None,
                "disqualifiedReason": None,
            },
            {
                "teamId": TEAM_B,
                "teamName": "Billing",
                "leader": _LEADER_B,
                "leadershipRevision": 3,
                "standing": "COUNTED",
                "candidateBlock": "OPEN_RECALL",
                "disqualifiedReason": None,
            },
            {
                "teamId": TEAM_C,
                "teamName": "Ledger",
                "leader": _LEADER_C,
                "leadershipRevision": 3,
                "standing": "UNRESPONSIVE",
                "candidateBlock": "UNRESPONSIVE",
                "disqualifiedReason": "BELOW_MINIMUM_WORK",
            },
        ],
        "pendingSignals": [],
        "replacement": _replacement(pending=pending),
        "motion": motion_wire(organization_id=organization_id) if subject == "motion" else None,
        "selection": selection_wire(organization_id=organization_id)
        if subject == "selection"
        else None,
        "ownerDecision": decision_wire(kind=subject) if subject in DECISION_KINDS else None,
        "history": _history(),
    }
    return result
