"""Wire fixtures for native Organization governance (slice 3) Orchestration replies."""

from pydantic import JsonValue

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

OPENED_MS = 1_700_100_000_000
DEADLINE_MS = OPENED_MS + 300_000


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


def governance_wire(*, team_id: str = TEAM_ID) -> dict[str, JsonValue]:
    """Build a Team governance read after a RECALLED close, with older moot/invalid motions."""
    successor_open: dict[str, JsonValue] = {
        "motionId": "00000000-0000-7000-8000-000000000415",
        "kind": "SUCCESSOR_ELECTION",
        "state": "OPEN",
        "outcome": None,
        "voidReason": None,
        "openedAtMs": DEADLINE_MS + 60_000,
        "deadlineAtMs": DEADLINE_MS + 360_000,
        "closedAtMs": None,
        "lockoutUntilMs": None,
    }
    result: dict[str, JsonValue] = {
        "teamId": team_id,
        "leadership": leadership_wire(recalled=True),
        "governance": {"openMotion": successor_open, "recallLockedUntilMs": None},
        "motions": [
            successor_open,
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
    }
    return result
