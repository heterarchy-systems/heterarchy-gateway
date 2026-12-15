"""Contract tests for native Organization BFF routes (frozen organization slice-1 contract)."""

import httpx
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import JsonValue

from app.shared.types.json_contract import decode_json
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable

_ORGANIZATION_ID = "00000000-0000-7000-8000-000000000101"
_OTHER_ORGANIZATION_ID = "00000000-0000-7000-8000-000000000199"
_TEAM_ID = "00000000-0000-7000-8000-000000000102"
_OTHER_TEAM_ID = "00000000-0000-7000-8000-000000000198"
_REQUEST_ID = "00000000-0000-7000-8000-000000000103"
_ORCHESTRATOR_PROFILE_ID = "00000000-0000-7000-8000-000000000104"
_ORCHESTRATOR_PARTICIPATION_ID = "00000000-0000-7000-8000-000000000105"
_WORKSPACE_ID = "00000000-0000-7000-8000-00000000010a"
_PROFILE_A = "00000000-0000-7000-8000-000000000106"
_PROFILE_B = "00000000-0000-7000-8000-000000000107"
_PARTICIPATION_A = "00000000-0000-7000-8000-000000000108"
_PARTICIPATION_B = "00000000-0000-7000-8000-000000000109"
_INTERNAL = "/internal/v1/organizations"
_PUBLIC = "/orchestrations/organizations"
_PROJECT_CREATE = f"/orchestrations/projects/{_WORKSPACE_ID}/organization/create"
_TEAM_PUBLIC = f"{_PUBLIC}/{_ORGANIZATION_ID}/teams/{_TEAM_ID}"
_TEAM_INTERNAL = f"{_INTERNAL}/{_ORGANIZATION_ID}/teams/{_TEAM_ID}"

type Captured = list[tuple[str, str, JsonValue | None, str | None]]


def _build_client(routes: RouteResponseTable, captured: Captured) -> TestClient:
    def on_match(request: httpx.Request) -> None:
        body = decode_json(request.content) if request.content else None
        captured.append(
            (request.method, request.url.path, body, request.headers.get("authorization"))
        )

    client = GatewayTestClientBuilder().with_route_table(routes, on_match=on_match).build_client()
    client.headers.update({"Authorization": "Bearer operator-token"})
    result = client
    return result


def _organization(*, organization_id: str = _ORGANIZATION_ID) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "organizationId": organization_id,
        "displayName": "Research Org",
        "purpose": "Project-independent research",
        "state": "ACTIVE",
        "revision": 1,
        "orchestrator": {
            "profileId": _ORCHESTRATOR_PROFILE_ID,
            "participationId": _ORCHESTRATOR_PARTICIPATION_ID,
            "displayName": None,
        },
        "createdAtMs": 1_700_000_000_000,
        "updatedAtMs": 1_700_000_000_000,
        "workspaceId": _WORKSPACE_ID,
    }
    return result


def _capacity(*, teams_used: int = 1, agents_used: int = 3) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "teamsUsed": teams_used,
        "teamsLimit": 4,
        "agentsUsed": agents_used,
        "agentsLimit": 12,
        "teamMembersLimit": 8,
    }
    return result


def _member(
    *,
    participation_id: str,
    profile_id: str,
    role: str | None,
    persona_skill_id: str | None = None,
    include_persona_skill_id: bool = True,
    organization_id: str = _ORGANIZATION_ID,
    state: str = "joined",
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "workspaceId": organization_id,
        "teamId": _TEAM_ID,
        "participationId": participation_id,
        "profileId": profile_id,
        "displayName": None,
        "role": role,
        "state": state,
        "revision": 1,
        "joinedAtMs": 1_700_000_001_000,
        "leftAtMs": None,
    }
    if include_persona_skill_id:
        result["personaSkillId"] = persona_skill_id
    return result


def _organization_team(
    *,
    team_id: str = _TEAM_ID,
    organization_id: str = _ORGANIZATION_ID,
    team_state: str = "active",
    members: list[JsonValue] | None = None,
    leadership: dict[str, JsonValue] | None = None,
) -> dict[str, JsonValue]:
    roster: list[JsonValue] = (
        members
        if members is not None
        else [
            _member(participation_id=_PARTICIPATION_A, profile_id=_PROFILE_A, role="Reviewer"),
            _member(participation_id=_PARTICIPATION_B, profile_id=_PROFILE_B, role=None),
        ]
    )
    result: dict[str, JsonValue] = {
        "team": {
            "teamId": team_id,
            "workspaceId": organization_id,
            "name": "Alpha",
            "purpose": "Research lane",
            "state": team_state,
            "revision": 1,
            "createdBy": {
                "key": "operator",
                "displayName": "Operator",
                "participationId": None,
                "profileId": None,
                "participantId": None,
                "sessionId": None,
            },
            "createdAtMs": 1_700_000_001_000,
            "updatedAtMs": 1_700_000_001_000,
            "formedAtMs": 1_700_000_001_000,
        },
        "maxMembers": 4,
        "leadership": leadership
        if leadership is not None
        else {
            "state": "LEADERLESS",
            "leaderParticipationId": None,
            "leaderProfileId": None,
            "revision": 1,
            "basis": "CREATED",
            "updatedAtMs": 1_700_000_001_000,
        },
        "members": roster,
    }
    return result


def _team_mutation(
    *,
    team_id: str = _TEAM_ID,
    organization_id: str = _ORGANIZATION_ID,
    team_state: str = "active",
) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "team": _organization_team(
            team_id=team_id, organization_id=organization_id, team_state=team_state
        ),
        "capacity": _capacity(),
        "replayed": False,
    }
    return result


def _team_create_body() -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {
        "requestId": _REQUEST_ID,
        "teamId": _TEAM_ID,
        "name": "Alpha",
        "purpose": "Research lane",
        "maxMembers": 4,
        "members": [
            {"profileId": _PROFILE_A, "role": "Reviewer"},
            {"profileId": _PROFILE_B, "role": None},
        ],
    }
    return result


def test_native_organization_routes_forward_exact_requests_and_preserve_responses() -> None:
    ledger_reply: dict[str, JsonValue] = {
        "organization": _organization(),
        "capacity": _capacity(),
        "teams": [
            _organization_team(),
            _organization_team(
                leadership={
                    "state": "ACTIVE",
                    "leaderParticipationId": _PARTICIPATION_A,
                    "leaderProfileId": _PROFILE_A,
                    "revision": 2,
                    "basis": "MERIT_SELECTED",
                    "updatedAtMs": 1_700_000_002_000,
                },
            ),
        ],
    }
    add_body: dict[str, JsonValue] = {
        "requestId": _REQUEST_ID,
        "expectedTeamRevision": 1,
        "profileId": _PROFILE_B,
        "role": "Builder",
    }
    remove_body: dict[str, JsonValue] = {
        "requestId": _REQUEST_ID,
        "expectedTeamRevision": 2,
        "participationId": _PARTICIPATION_B,
    }
    retire_body: dict[str, JsonValue] = {"requestId": _REQUEST_ID, "expectedTeamRevision": 3}
    mutation_reply = _team_mutation()
    retired_reply = _team_mutation(team_state="retired")
    routes: RouteResponseTable = {
        ("GET", f"{_INTERNAL}/{_ORGANIZATION_ID}/ledger"): (200, ledger_reply),
        ("POST", f"{_INTERNAL}/{_ORGANIZATION_ID}/teams/create"): (200, mutation_reply),
        ("POST", f"{_TEAM_INTERNAL}/members/add"): (200, mutation_reply),
        ("POST", f"{_TEAM_INTERNAL}/members/remove"): (200, mutation_reply),
        ("POST", f"{_TEAM_INTERNAL}/retire"): (200, retired_reply),
    }
    calls: dict[str, tuple[str, str, dict[str, JsonValue] | None, int, JsonValue]] = {
        "ledger": ("GET", f"{_PUBLIC}/{_ORGANIZATION_ID}/ledger", None, 200, ledger_reply),
        "team_create": (
            "POST",
            f"{_PUBLIC}/{_ORGANIZATION_ID}/teams",
            _team_create_body(),
            200,
            mutation_reply,
        ),
        "member_add": ("POST", f"{_TEAM_PUBLIC}/members/add", add_body, 200, mutation_reply),
        "member_remove": (
            "POST",
            f"{_TEAM_PUBLIC}/members/remove",
            remove_body,
            200,
            mutation_reply,
        ),
        "retire": ("POST", f"{_TEAM_PUBLIC}/retire", retire_body, 200, retired_reply),
    }
    captured: Captured = []

    with _build_client(routes, captured) as client:
        for label, (method, path, body, expected_status, expected_body) in calls.items():
            response = client.request(method, path, json=body)
            assert response.status_code == expected_status, (label, response.text)
            assert response.json() == expected_body, label

    expected_team_create_forwarded: dict[str, JsonValue] = {
        **_team_create_body(),
        "members": [
            {"profileId": _PROFILE_A, "role": "Reviewer", "personaSkillId": None},
            {"profileId": _PROFILE_B, "role": None, "personaSkillId": None},
        ],
    }
    assert captured == [
        ("GET", f"{_INTERNAL}/{_ORGANIZATION_ID}/ledger", None, "Bearer operator-token"),
        (
            "POST",
            f"{_INTERNAL}/{_ORGANIZATION_ID}/teams/create",
            expected_team_create_forwarded,
            "Bearer operator-token",
        ),
        (
            "POST",
            f"{_TEAM_INTERNAL}/members/add",
            {**add_body, "personaSkillId": None},
            "Bearer operator-token",
        ),
        ("POST", f"{_TEAM_INTERNAL}/members/remove", remove_body, "Bearer operator-token"),
        ("POST", f"{_TEAM_INTERNAL}/retire", retire_body, "Bearer operator-token"),
    ]


def test_native_organization_routes_reject_invalid_inputs_before_transport() -> None:
    base_team = _team_create_body()
    members = base_team["members"]
    assert isinstance(members, list)
    invalid_posts: dict[str, tuple[str, dict[str, JsonValue]]] = {
        "create_client_workspace_id": (
            _PROJECT_CREATE,
            {
                "requestId": _REQUEST_ID,
                "organizationId": _ORGANIZATION_ID,
                "displayName": "Org",
                "purpose": "",
                "orchestratorProfileId": _ORCHESTRATOR_PROFILE_ID,
                "workspaceId": _ORGANIZATION_ID,
            },
        ),
        "create_multi_line_display_name": (
            _PROJECT_CREATE,
            {
                "requestId": _REQUEST_ID,
                "organizationId": _ORGANIZATION_ID,
                "displayName": "Org\nSecond line",
                "purpose": "",
                "orchestratorProfileId": _ORCHESTRATOR_PROFILE_ID,
            },
        ),
        "create_uppercase_uuid": (
            _PROJECT_CREATE,
            {
                "requestId": _REQUEST_ID,
                "organizationId": "00000000-0000-7000-8000-0000000001AA",
                "displayName": "Org",
                "purpose": "",
                "orchestratorProfileId": _ORCHESTRATOR_PROFILE_ID,
            },
        ),
        "team_max_members_below_two": (
            f"{_PUBLIC}/{_ORGANIZATION_ID}/teams",
            {**base_team, "maxMembers": 1},
        ),
        "team_max_members_above_eight": (
            f"{_PUBLIC}/{_ORGANIZATION_ID}/teams",
            {**base_team, "maxMembers": 9},
        ),
        "team_role_too_long": (
            f"{_PUBLIC}/{_ORGANIZATION_ID}/teams",
            {**base_team, "members": [{"profileId": _PROFILE_A, "role": "r" * 65}, members[1]]},
        ),
        "team_role_multi_line": (
            f"{_PUBLIC}/{_ORGANIZATION_ID}/teams",
            {**base_team, "members": [{"profileId": _PROFILE_A, "role": "a\nb"}, members[1]]},
        ),
        "team_member_role_key_missing": (
            f"{_PUBLIC}/{_ORGANIZATION_ID}/teams",
            {**base_team, "members": [{"profileId": _PROFILE_A}, members[1]]},
        ),
        "add_bool_revision": (
            f"{_TEAM_PUBLIC}/members/add",
            {
                "requestId": _REQUEST_ID,
                "expectedTeamRevision": True,
                "profileId": _PROFILE_A,
                "role": None,
            },
        ),
        "remove_nil_participation": (
            f"{_TEAM_PUBLIC}/members/remove",
            {
                "requestId": _REQUEST_ID,
                "expectedTeamRevision": 1,
                "participationId": "00000000-0000-0000-0000-000000000000",
            },
        ),
        "retire_unknown_field": (
            f"{_TEAM_PUBLIC}/retire",
            {"requestId": _REQUEST_ID, "expectedTeamRevision": 1, "teamId": _TEAM_ID},
        ),
        "nil_organization_path": (
            "/orchestrations/organizations/00000000-0000-0000-0000-000000000000/teams",
            base_team,
        ),
    }
    captured: Captured = []

    with _build_client({}, captured) as client:
        for label, (path, body) in invalid_posts.items():
            response = client.post(path, json=body)
            assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, label
        bad_ledger = client.get(f"{_PUBLIC}/not-a-uuid/ledger")
        assert bad_ledger.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    assert captured == []


def test_native_organization_failure_codes_pass_through_unchanged() -> None:
    cases: dict[str, tuple[str, str, dict[str, JsonValue], int, dict[str, JsonValue]]] = {
        "team_cap": (
            f"{_INTERNAL}/{_ORGANIZATION_ID}/teams/create",
            f"{_PUBLIC}/{_ORGANIZATION_ID}/teams",
            _team_create_body(),
            status.HTTP_409_CONFLICT,
            {"code": "ORG_TEAM_CAP_REACHED", "message": "4 teams", "retryable": False},
        ),
    }
    for label, (internal, public, body, error_status, error_body) in cases.items():
        captured: Captured = []
        with _build_client({("POST", internal): (error_status, error_body)}, captured) as client:
            response = client.post(public, json=body)
        assert response.status_code == error_status, label
        assert response.json() == error_body, label
        assert len(captured) == 1, label


def test_native_organization_responses_fail_closed_on_identity_and_invariant_breaks() -> None:
    leaderless_with_leader: dict[str, JsonValue] = {
        "state": "LEADERLESS",
        "leaderParticipationId": _PARTICIPATION_A,
        "leaderProfileId": _PROFILE_A,
        "revision": 1,
        "basis": "CREATED",
        "updatedAtMs": 1_700_000_001_000,
    }
    left_member = _member(
        participation_id=_PARTICIPATION_A, profile_id=_PROFILE_A, role=None, state="left"
    )
    broken_replies: dict[str, tuple[str, str, JsonValue]] = {
        "ledger_other_organization": (
            "GET",
            f"{_INTERNAL}/{_ORGANIZATION_ID}/ledger",
            {
                "organization": _organization(organization_id=_OTHER_ORGANIZATION_ID),
                "capacity": _capacity(),
                "teams": [],
            },
        ),
        "retire_other_team": (
            "POST",
            f"{_TEAM_INTERNAL}/retire",
            _team_mutation(team_id=_OTHER_TEAM_ID),
        ),
        "retire_team_escaped_organization": (
            "POST",
            f"{_TEAM_INTERNAL}/retire",
            _team_mutation(organization_id=_OTHER_ORGANIZATION_ID),
        ),
        "retire_left_member_listed": (
            "POST",
            f"{_TEAM_INTERNAL}/retire",
            {
                "team": _organization_team(members=[left_member]),
                "capacity": _capacity(),
                "replayed": False,
            },
        ),
        "retire_leaderless_with_leader": (
            "POST",
            f"{_TEAM_INTERNAL}/retire",
            {
                "team": _organization_team(leadership=leaderless_with_leader),
                "capacity": _capacity(),
                "replayed": False,
            },
        ),
    }
    public_paths = {
        f"{_INTERNAL}/{_ORGANIZATION_ID}/ledger": f"{_PUBLIC}/{_ORGANIZATION_ID}/ledger",
        f"{_TEAM_INTERNAL}/retire": f"{_TEAM_PUBLIC}/retire",
    }
    for label, (method, internal, reply) in broken_replies.items():
        captured: Captured = []
        body: dict[str, JsonValue] | None = (
            {"requestId": _REQUEST_ID, "expectedTeamRevision": 1} if method == "POST" else None
        )
        with _build_client({(method, internal): (200, reply)}, captured) as client:
            response = client.request(method, public_paths[internal], json=body)
        assert response.status_code == status.HTTP_502_BAD_GATEWAY, (label, response.text)
        assert response.json()["code"] == "orchestration_invalid_payload", label


def test_native_organization_team_member_persona_skill_id_contract_and_rejection() -> None:
    """Thread personaSkillId across Team create/member-add requests and member record readbacks."""
    team_create_body: dict[str, JsonValue] = {
        **_team_create_body(),
        "members": [
            {
                "profileId": _PROFILE_A,
                "role": "Backtester",
                "personaSkillId": "persona-quant-backtester",
            },
            {"profileId": _PROFILE_B, "role": None, "personaSkillId": "  "},
        ],
    }
    team_reply: dict[str, JsonValue] = {
        "team": _organization_team(
            members=[
                _member(
                    participation_id=_PARTICIPATION_A,
                    profile_id=_PROFILE_A,
                    role="Backtester",
                    persona_skill_id="persona-quant-backtester",
                ),
                _member(
                    participation_id=_PARTICIPATION_B,
                    profile_id=_PROFILE_B,
                    role=None,
                    include_persona_skill_id=False,
                ),
            ]
        ),
        "capacity": _capacity(),
        "replayed": False,
    }
    add_body: dict[str, JsonValue] = {
        "requestId": _REQUEST_ID,
        "expectedTeamRevision": 1,
        "profileId": _PROFILE_B,
        "role": "Risk",
        "personaSkillId": "persona-risk-underwriter",
    }
    add_reply: dict[str, JsonValue] = {
        "team": _organization_team(
            members=[
                _member(
                    participation_id=_PARTICIPATION_A,
                    profile_id=_PROFILE_A,
                    role="Backtester",
                    persona_skill_id="persona-quant-backtester",
                ),
                _member(
                    participation_id=_PARTICIPATION_B,
                    profile_id=_PROFILE_B,
                    role="Risk",
                    persona_skill_id="persona-risk-underwriter",
                ),
            ]
        ),
        "capacity": _capacity(),
        "replayed": False,
    }
    captured: Captured = []
    routes: RouteResponseTable = {
        ("POST", f"{_INTERNAL}/{_ORGANIZATION_ID}/teams/create"): (200, team_reply),
        ("POST", f"{_TEAM_INTERNAL}/members/add"): (200, add_reply),
    }
    with _build_client(routes, captured) as client:
        created = client.post(f"{_PUBLIC}/{_ORGANIZATION_ID}/teams", json=team_create_body)
        added = client.post(f"{_TEAM_PUBLIC}/members/add", json=add_body)
        bad_create = client.post(
            f"{_PUBLIC}/{_ORGANIZATION_ID}/teams",
            json={
                **_team_create_body(),
                "members": [
                    {"profileId": _PROFILE_A, "role": "Bad", "personaSkillId": "INVALID!"},
                    {"profileId": _PROFILE_B, "role": None},
                ],
            },
        )
        bad_add = client.post(
            f"{_TEAM_PUBLIC}/members/add",
            json={**add_body, "personaSkillId": "-bad-prefix"},
        )

    assert created.status_code == status.HTTP_200_OK, created.text
    assert [m["personaSkillId"] for m in created.json()["team"]["members"]] == [
        "persona-quant-backtester",
        None,
    ]
    assert added.status_code == status.HTTP_200_OK, added.text
    assert [m["personaSkillId"] for m in added.json()["team"]["members"]] == [
        "persona-quant-backtester",
        "persona-risk-underwriter",
    ]
    assert bad_create.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert bad_add.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert len(captured) == 2
    assert captured[0][2] == {
        **_team_create_body(),
        "members": [
            {
                "profileId": _PROFILE_A,
                "role": "Backtester",
                "personaSkillId": "persona-quant-backtester",
            },
            {"profileId": _PROFILE_B, "role": None, "personaSkillId": None},
        ],
    }
    assert captured[1][2] == add_body

    bad_source_reply: dict[str, JsonValue] = {
        "team": _organization_team(
            members=[
                _member(
                    participation_id=_PARTICIPATION_A,
                    profile_id=_PROFILE_A,
                    role="Bad",
                    persona_skill_id="NOT_A_VALID_SLUG",
                )
            ]
        ),
        "capacity": _capacity(),
        "replayed": False,
    }
    with _build_client(
        {("POST", f"{_TEAM_INTERNAL}/members/add"): (200, bad_source_reply)}, []
    ) as client:
        bad_source = client.post(f"{_TEAM_PUBLIC}/members/add", json=add_body)
    assert bad_source.status_code == status.HTTP_502_BAD_GATEWAY
    assert bad_source.json()["code"] == "orchestration_invalid_payload"
