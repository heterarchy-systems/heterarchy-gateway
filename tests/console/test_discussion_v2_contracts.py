"""Contract, authority, normalization, and confinement tests for Discussion Arena v2 BFF."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionBudgetEnum
from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.gateway_test_builder import GatewayTestClientBuilder, RouteResponseTable


def _sample_models() -> JsonObject:
    return {
        "a": {
            "id": "gpt-6.2-sol",
            "label": "Sol",
            "provider": "codex",
            "modelId": "gpt-6.2-sol",
            "effect": "xhigh",
            "assistant": None,
        },
        "moderator": {
            "id": "gpt-6.2-astra",
            "label": "Astra",
            "provider": "codex",
            "modelId": "gpt-6.2-astra",
            "effect": "high",
            "assistant": None,
        },
        "b": {
            "id": "gemini-4-hydrogen",
            "label": "Hydrogen",
            "provider": "agy",
            "modelId": "gemini-4-hydrogen",
            "effect": "high",
            "assistant": None,
        },
    }


def _legacy_session_payload(*, session_id: str = "disc-legacy-1") -> JsonObject:
    return {
        "sessionId": session_id,
        "requestId": "req-legacy",
        "title": "Legacy Discussion",
        "goal": "Evaluate boundary safety",
        "presetId": "standard-debate",
        "harnessVersion": "2026.11.1",
        "status": "partial",
        "workspaceId": "ws-1",
        "workspaceName": "Workspace",
        "workspacePath": None,
        "models": _sample_models(),
        "attachedSkills": [],
        "enableWebSearch": True,
        "roundCounter": 1,
        "maxRounds": 4,
        "steps": [
            {
                "stepIndex": 0,
                "round": 1,
                "role": "a",
                "opening": True,
                "convergenceGate": False,
                "isSteering": False,
                "shortLabel": "A1",
                "title": "Opening",
                "instruction": "Propose",
                "status": "completed",
            }
        ],
        "activeStep": {
            "stepIndex": 1,
            "role": "b",
            "model": "gemini-4-hydrogen",
            "label": "B1",
            "title": "Critique",
            "round": 1,
        },
        "turns": [
            {
                "turnSeq": 1,
                "role": "a",
                "model": "gpt-6.2-sol",
                "text": "Opening proposal",
                "reasoningSummary": None,
                "jobId": "run-1",
                "roundIndex": 1,
                "stepLabel": "A1",
                "isSteering": False,
                "events": [],
                "createdAtMs": 1_700_000_000_100,
            }
        ],
        "liveEvents": [],
        "unavailableMessage": None,
        "stoppedByUser": False,
        "pendingInterventionsCount": 0,
        "favorite": False,
        "revision": 2,
        "startedAtMs": 1_700_000_000_000,
        "stepStartedAtMs": 1_700_000_000_200,
        "createdAtMs": 1_700_000_000_000,
        "updatedAtMs": 1_700_000_000_200,
    }


def _legacy_summary_payload(*, session_id: str = "disc-legacy-1") -> JsonObject:
    return {
        "sessionId": session_id,
        "title": "Legacy",
        "goal": "Goal",
        "presetId": "standard-debate",
        "status": "completed",
        "workspaceId": None,
        "workspaceName": None,
        "workspacePath": None,
        "models": _sample_models(),
        "attachedSkills": [],
        "roundCounter": 1,
        "maxRounds": 4,
        "turnCount": 2,
        "unavailableMessage": None,
        "stoppedByUser": False,
        "favorite": False,
        "revision": 2,
        "startedAtMs": 1_700_000_000_000,
        "stepStartedAtMs": None,
        "createdAtMs": 1_700_000_000_000,
        "updatedAtMs": 1_700_000_000_200,
    }


def _v2_session_payload(*, session_id: str = "disc-v2-1") -> JsonObject:
    base = _legacy_session_payload(session_id=session_id)
    base["status"] = "running"
    base["personas"] = {
        "a": {
            "personaId": "pragmatic-builder",
            "displayName": "실용주의 시스템 엔지니어",
            "instructions": "Focus on minimal blast radius.",
        },
        "moderator": None,
        "b": None,
    }
    base["activeSteps"] = [
        {
            "stepIndex": 0,
            "role": "a",
            "model": "gpt-6.2-sol",
            "label": "A 블라인드",
            "title": "A 독립 발제",
            "round": 1,
        },
        {
            "stepIndex": 1,
            "role": "b",
            "model": "gemini-4-hydrogen",
            "label": "B 블라인드",
            "title": "B 독립 발제",
            "round": 1,
        },
    ]
    base["steps"] = [
        {
            "stepIndex": 0,
            "round": 1,
            "role": "a",
            "opening": True,
            "convergenceGate": False,
            "blindParallel": True,
            "isSteering": False,
            "shortLabel": "A 블라인드",
            "title": "A 독립 발제",
            "instruction": "Independent opening",
            "status": "running",
        }
    ]
    base["turns"] = [
        {
            "turnSeq": 1,
            "role": "a",
            "model": "gpt-6.2-sol",
            "text": "Blind thesis",
            "reasoningSummary": None,
            "jobId": "run-blind-1",
            "roundIndex": 1,
            "stepLabel": "A 블라인드",
            "isSteering": False,
            "events": [],
            "latencyMs": 1_450,
            "createdAtMs": 1_700_000_000_300,
        }
    ]
    base["parentSessionId"] = "disc-root"
    base["forkedFromTurnSeq"] = 2
    base["branchLabel"] = "캐시 대안"
    base["quotaExhaustedRole"] = "b"
    base["adrReceipt"] = {
        "noteId": "note-adr-1",
        "path": "adrs/cache-strategy.md",
        "contentHash": "abc123",
        "wikilink": "[[adrs/cache-strategy]]",
        "savedAtMs": 1_700_000_001_000,
    }
    return base


def _build_client(
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    handler: httpx.MockTransport,
    global_skill_roots: tuple[str, ...] = (),
) -> TestClient:
    builder = (
        GatewayTestClientBuilder()
        .with_local_state(tmp_path, monkeypatch=monkeypatch)
        .with_alexandria_api_url("http://127.0.0.1:8000")
        .with_handler(handler.handle_request)
    )
    if global_skill_roots:
        builder = builder.with_global_skill_roots(global_skill_roots)
    return builder.build_client()


def test_discussion_personas_crud_normalization_and_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify persona CRUD forwarding, multi-debater pack extraDebaters normalization, and bounds."""
    from pydantic import ValidationError

    from app.console.schema.discussion.console_discussion_persona_schema import (
        DiscussionPackDefaults,
        DiscussionPackSeatConfig,
        DiscussionPersonaItem,
    )

    recorded: list[tuple[str, str, JsonValue]] = []
    pack_extra_debaters = [
        "business-finance-operator-v1",
        "business-go-to-market-v1",
        "business-product-operations-v1",
        "business-competitive-strategy-v1",
    ]
    post_mode = "single"

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append((request.method, request.url.path, body))
        if request.method == "GET" and request.url.path == "/v1/discussion-personas":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "personas": [
                        {
                            "personaId": "triad-adversarial-audit",
                            "displayName": "3인 공방 감사 팩",
                            "description": None,
                            "roleScope": "triad",
                            "instructions": None,
                            "seats": {
                                "a": "Build cleanly",
                                "moderator": "Judge evidence",
                                "b": "Break assumptions",
                            },
                            "builtIn": True,
                            "updatedAtMs": 1_700_000_000_000,
                        },
                        {
                            "personaId": "pack-startup-business-full-6-v1",
                            "displayName": "창업·비즈니스 6인 종합 검증 팩",
                            "description": "6인 종합 검증",
                            "roleScope": "pack",
                            "categories": ["창업·비즈니스"],
                            "instructions": "각 좌석의 전문 관점을 함께 적용한다.",
                            "seats": {
                                "a": "startup-founder-strategist-v1",
                                "moderator": "business-neutral-chair-v1",
                                "b": "business-customer-discovery-v1",
                                "extraDebaters": pack_extra_debaters,
                            },
                            "packDefaults": {
                                "moderatorPromptId": "neutral-inquiry",
                                "maxRounds": 4,
                                "enableWebSearch": True,
                            },
                            "seatConfigs": [
                                {
                                    "seat": "moderator",
                                    "personaId": "business-neutral-chair-v1",
                                    "profileId": "profile-chair",
                                },
                                {
                                    "seat": "a",
                                    "personaId": "startup-founder-strategist-v1",
                                    "provider": "claude",
                                    "modelId": "claude-opus-5-5",
                                    "effect": "high",
                                    "attachedSkills": ["code-review"],
                                    "assistantCount": 2,
                                    "assistantProvider": "claude",
                                    "assistantModelId": "claude-sonnet-5-5",
                                    "assistantEffect": "medium",
                                    "assistantSkills": ["deepsearch"],
                                },
                                {
                                    "seat": "extra_3",
                                    "modelId": "gpt-6.2-sol",
                                },
                            ],
                            "builtIn": False,
                            "updatedAtMs": 1_700_000_000_100,
                        },
                        {
                            "personaId": "profile-bound-reviewer",
                            "displayName": "Profile Bound Reviewer",
                            "description": "Uses profile defaults",
                            "roleScope": "debater",
                            "categories": ["설계"],
                            "instructions": "Review carefully.",
                            "defaultProfile": "profile-claude-fable",
                            "builtIn": False,
                            "updatedAtMs": 1_700_000_000_200,
                        },
                        {
                            "personaId": "model-bound-reviewer",
                            "displayName": "Model Bound Reviewer",
                            "description": "Uses direct model defaults",
                            "roleScope": "debater",
                            "categories": ["설계"],
                            "instructions": "Check invariants.",
                            "defaultProvider": "claude",
                            "defaultModel": "claude-opus-5-5",
                            "defaultEffect": "high",
                            "builtIn": False,
                            "updatedAtMs": 1_700_000_000_300,
                        },
                    ]
                },
            )
        if request.method == "POST" and request.url.path == "/v1/discussion-personas":
            if post_mode == "pack_overflow":
                return httpx.Response(
                    status.HTTP_201_CREATED,
                    json={
                        "personaId": "pack-overflow",
                        "displayName": "Overflow Pack",
                        "description": "Too many debaters",
                        "roleScope": "pack",
                        "categories": ["창업·비즈니스"],
                        "instructions": "",
                        "seats": {
                            "a": "p-a",
                            "moderator": "p-m",
                            "b": "p-b",
                            "extraDebaters": [f"p-{idx}" for idx in range(7)],
                        },
                        "builtIn": False,
                        "updatedAtMs": 1_700_000_000_600,
                    },
                )
            return httpx.Response(
                status.HTTP_201_CREATED,
                json={
                    "personaId": "custom-reviewer",
                    "displayName": "Custom Reviewer",
                    "description": "Checks invariants",
                    "roleScope": "b",
                    "instructions": "Verify invariants.",
                    "builtIn": False,
                    "updatedAtMs": 1_700_000_000_500,
                },
            )
        if request.method == "DELETE" and request.url.path == "/v1/discussion-personas/custom-1":
            return httpx.Response(
                status.HTTP_200_OK,
                json={"personaId": "custom-1", "deleted": True},
            )
        if request.method == "DELETE" and request.url.path == "/v1/discussion-personas/built-in":
            return httpx.Response(
                status.HTTP_400_BAD_REQUEST,
                json={"code": "INVALID_INPUT", "message": "Built-in locked", "retryable": False},
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        listed = client.get("/diagnostics/console/discussion/personas")
        assert listed.status_code == status.HTTP_200_OK
        personas = listed.json()["personas"]
        persona = personas[0]
        assert persona["description"] == ""
        assert persona["instructions"] == ""
        assert persona["seats"] == {
            "a": "Build cleanly",
            "moderator": "Judge evidence",
            "b": "Break assumptions",
            "c": None,
            "d": None,
            "e": None,
            "extraDebaters": [],
        }
        assert persona["defaultProfile"] is None
        assert persona["defaultProvider"] is None
        assert persona["defaultModel"] is None
        assert persona["defaultEffect"] is None
        assert persona["packDefaults"] is None
        assert persona["seatConfigs"] == []
        six_pack = personas[1]
        assert six_pack["personaId"] == "pack-startup-business-full-6-v1"
        assert six_pack["roleScope"] == "pack"
        assert six_pack["seats"] == {
            "a": "startup-founder-strategist-v1",
            "moderator": "business-neutral-chair-v1",
            "b": "business-customer-discovery-v1",
            "c": None,
            "d": None,
            "e": None,
            "extraDebaters": pack_extra_debaters,
        }
        assert six_pack["packDefaults"] == {
            "moderatorPromptId": "neutral-inquiry",
            "maxRounds": 4,
            "enableWebSearch": True,
            "round1Mode": None,
        }
        assert len(six_pack["seatConfigs"]) == 3
        assert six_pack["seatConfigs"][0] == {
            "seat": "moderator",
            "personaId": "business-neutral-chair-v1",
            "profileId": "profile-chair",
            "provider": None,
            "modelId": None,
            "effect": None,
            "attachedSkills": [],
            "assistantCount": None,
            "assistantProvider": None,
            "assistantModelId": None,
            "assistantEffect": None,
            "assistantSkills": [],
        }
        assert six_pack["seatConfigs"][1] == {
            "seat": "a",
            "personaId": "startup-founder-strategist-v1",
            "profileId": None,
            "provider": "claude",
            "modelId": "claude-opus-5-5",
            "effect": "high",
            "attachedSkills": ["code-review"],
            "assistantCount": 2,
            "assistantProvider": "claude",
            "assistantModelId": "claude-sonnet-5-5",
            "assistantEffect": "medium",
            "assistantSkills": ["deepsearch"],
        }
        assert six_pack["seatConfigs"][2]["seat"] == "extra_3"
        assert six_pack["seatConfigs"][2]["modelId"] == "gpt-6.2-sol"
        assert six_pack["seatConfigs"][2]["attachedSkills"] == []
        assert six_pack["seatConfigs"][2]["assistantSkills"] == []
        profile_bound = personas[2]
        assert profile_bound["defaultProfile"] == "profile-claude-fable"
        assert profile_bound["defaultProvider"] is None
        assert profile_bound["defaultModel"] is None
        assert profile_bound["defaultEffect"] is None
        model_bound = personas[3]
        assert model_bound["defaultProfile"] is None
        assert model_bound["defaultProvider"] == "claude"
        assert model_bound["defaultModel"] == "claude-opus-5-5"
        assert model_bound["defaultEffect"] == "high"

        created = client.post(
            "/diagnostics/console/discussion/personas",
            json={"tomlContent": 'schema_version = 1\nid = "custom-reviewer"\n', "fileName": None},
        )
        assert created.status_code == status.HTTP_201_CREATED
        assert created.json()["seats"] is None
        assert recorded[-1] == (
            "POST",
            "/v1/discussion-personas",
            {
                "tomlContent": 'schema_version = 1\nid = "custom-reviewer"\n',
                "overwrite": False,
            },
        )

        overwritten = client.post(
            "/diagnostics/console/discussion/personas",
            json={
                "fileName": "custom-reviewer.toml",
                "tomlContent": 'schema_version = 1\nid = "custom-reviewer"\n',
                "overwrite": True,
            },
        )
        assert overwritten.status_code == status.HTTP_201_CREATED
        assert recorded[-1] == (
            "POST",
            "/v1/discussion-personas",
            {
                "fileName": "custom-reviewer.toml",
                "tomlContent": 'schema_version = 1\nid = "custom-reviewer"\n',
                "overwrite": True,
            },
        )

        bad_overwrite = client.post(
            "/diagnostics/console/discussion/personas",
            json={
                "tomlContent": 'schema_version = 1\nid = "custom-reviewer"\n',
                "overwrite": "true",
                "fileName": None,
            },
        )
        assert bad_overwrite.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        post_mode = "pack_overflow"
        overflow_resp = client.post(
            "/diagnostics/console/discussion/personas",
            json={"tomlContent": 'schema_version = 1\nid = "pack-overflow"\n', "fileName": None},
        )
        assert overflow_resp.status_code == status.HTTP_502_BAD_GATEWAY

        deleted = client.delete("/diagnostics/console/discussion/personas/custom-1")
        assert deleted.status_code == status.HTTP_200_OK
        assert deleted.json() == {"personaId": "custom-1", "deleted": True}

        builtin_err = client.delete("/diagnostics/console/discussion/personas/built-in")
        assert builtin_err.status_code == status.HTTP_400_BAD_REQUEST
        assert builtin_err.json()["message"] == "Built-in locked"

        bad_segment = client.delete("/diagnostics/console/discussion/personas/bad..id")
        assert bad_segment.status_code == status.HTTP_400_BAD_REQUEST
        assert len(recorded) == 6

    base_seat: JsonObject = {
        "seat": "a",
        "personaId": None,
        "profileId": None,
        "provider": None,
        "modelId": None,
        "effect": None,
        "attachedSkills": [],
        "assistantCount": None,
        "assistantProvider": None,
        "assistantModelId": None,
        "assistantEffect": None,
        "assistantSkills": [],
    }
    base_persona: JsonObject = {
        "personaId": "p-check",
        "displayName": "Check",
        "description": "",
        "roleScope": "debater",
        "categories": ["설계"],
        "instructions": "",
        "seats": None,
        "defaultProfile": None,
        "defaultProvider": None,
        "defaultModel": None,
        "defaultEffect": None,
        "packDefaults": None,
        "seatConfigs": [],
        "builtIn": False,
        "updatedAtMs": 1_700_000_000_400,
    }
    for bad_persona in (
        {**base_persona, "defaultProvider": "unknown_cli"},
        {**base_persona, "roleScope": "pack", "seatConfigs": [base_seat for _ in range(10)]},
    ):
        with pytest.raises(ValidationError):
            DiscussionPersonaItem.model_validate(bad_persona)
    for bad_rounds in (1, 7):
        with pytest.raises(ValidationError):
            DiscussionPackDefaults.model_validate(
                {
                    "moderatorPromptId": None,
                    "maxRounds": bad_rounds,
                    "enableWebSearch": None,
                    "round1Mode": None,
                }
            )
    for bad_seat in (
        {**base_seat, "seat": "extra_6"},
        {**base_seat, "assistantCount": 4},
        {**base_seat, "assistantCount": -1},
    ):
        with pytest.raises(ValidationError):
            DiscussionPackSeatConfig.model_validate(bad_seat)


def test_discussion_v2_legacy_normalization_and_extended_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ensure legacy DB session rows normalize cleanly and v2 fields survive round-trip."""

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-legacy-1":
            legacy = _legacy_session_payload(session_id="disc-legacy-1")
            legacy["personas"] = {}
            return httpx.Response(status.HTTP_200_OK, json=legacy)
        if request.method == "POST" and request.url.path == "/v1/discussions":
            return httpx.Response(
                status.HTTP_201_CREATED, json=_v2_session_payload(session_id="disc-v2-1")
            )
        if request.method == "GET" and request.url.path == "/v1/discussions":
            return httpx.Response(
                status.HTTP_200_OK, json={"sessions": [_legacy_summary_payload()]}
            )
        if request.method == "PATCH" and request.url.path == "/v1/discussions/disc-v2-1":
            body: JsonValue = json.loads(request.content.decode("utf-8"))
            assert body == {"favorite": True}
            return httpx.Response(
                status.HTTP_200_OK, json=_v2_session_payload(session_id="disc-v2-1")
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        legacy_res = client.get("/diagnostics/console/discussions/disc-legacy-1")
        assert legacy_res.status_code == status.HTTP_200_OK
        legacy_json = legacy_res.json()
        assert legacy_json["steps"][0]["blindParallel"] is False
        assert legacy_json["turns"][0]["latencyMs"] is None
        assert legacy_json["personas"] == {
            "a": None,
            "moderator": None,
            "b": None,
            "c": None,
            "d": None,
            "e": None,
        }
        assert len(legacy_json["activeSteps"]) == 1
        assert legacy_json["parentSessionId"] is None
        assert legacy_json["adrReceipt"] is None
        assert legacy_json["compactions"] == []

        list_res = client.get("/diagnostics/console/discussions")
        assert list_res.status_code == status.HTTP_200_OK
        summary = list_res.json()["sessions"][0]
        assert summary["parentSessionId"] is None
        assert summary["forkedFromTurnSeq"] is None
        assert summary["branchLabel"] is None

        create_res = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Compare caching topologies",
                "models": _sample_models(),
                "enableWebSearch": False,
                "attachedSkills": [],
                "personas": {
                    "a": "pragmatic-builder",
                    "triadPersonaId": None,
                    "b": None,
                    "moderator": None,
                },
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert create_res.status_code == status.HTTP_201_CREATED
        v2_json = create_res.json()
        assert len(v2_json["activeSteps"]) == 2
        assert v2_json["steps"][0]["blindParallel"] is True
        assert v2_json["turns"][0]["latencyMs"] == 1_450
        assert v2_json["quotaExhaustedRole"] == "b"
        assert v2_json["branchLabel"] == "캐시 대안"
        assert v2_json["adrReceipt"]["wikilink"] == "[[adrs/cache-strategy]]"

        patch_res = client.patch(
            "/diagnostics/console/discussions/disc-v2-1",
            json={"favorite": True, "title": None},
        )
        assert patch_res.status_code == status.HTTP_200_OK


_MEMBER_OPENER: JsonObject = {
    "kind": "member",
    "dagRunId": "0199a000-0000-7000-8000-000000000001",
    "memberId": "0199a000-0000-7000-8000-000000000002",
    "rosterName": "worker-1",
    "roleKind": "WORKER",
    "teamId": "0199a000-0000-7000-8000-000000000003",
    "organizationId": "0199a000-0000-7000-8000-000000000004",
}


def _build_origin_client(*, openers: dict[str, JsonObject | None]) -> TestClient:
    """Serve one room per opener, on its own path and in the list; None is a room without origin."""

    def with_origin(*, room: JsonObject, opener: JsonObject | None) -> JsonObject:
        if opener is None:
            return room
        return {**room, "origin": {"purpose": "Choose the limit", "openedBy": opener}}

    summaries: list[JsonValue] = [
        with_origin(room=_legacy_summary_payload(session_id=room_id), opener=opener)
        for room_id, opener in openers.items()
    ]
    routes: RouteResponseTable = {
        ("GET", "/v1/discussions"): (status.HTTP_200_OK, {"sessions": summaries})
    }
    for room_id, opener in openers.items():
        session = with_origin(room=_legacy_session_payload(session_id=room_id), opener=opener)
        routes["GET", f"/v1/discussions/{room_id}"] = (status.HTTP_200_OK, session)
    return GatewayTestClientBuilder().with_route_table(routes, on_match=None).build_client()


def test_discussion_origin_reaches_the_session_and_the_list() -> None:
    """Rooms with and without an origin come through together, absent keys as null."""
    member_without_team: JsonObject = {
        key: value
        for key, value in _MEMBER_OPENER.items()
        if key not in {"teamId", "organizationId"}
    }
    expected: dict[str, JsonValue] = {
        "member": {"purpose": "Choose the limit", "openedBy": _MEMBER_OPENER},
        "member-without-team": {
            "purpose": "Choose the limit",
            "openedBy": {**member_without_team, "teamId": None, "organizationId": None},
        },
        "operator": {"purpose": "Choose the limit", "openedBy": {"kind": "operator"}},
        "without-origin": None,
    }
    with _build_origin_client(
        openers={
            "member": _MEMBER_OPENER,
            "member-without-team": member_without_team,
            "operator": {"kind": "operator"},
            "without-origin": None,
        }
    ) as client:
        listed = client.get("/diagnostics/console/discussions")
        assert listed.status_code == status.HTTP_200_OK, listed.text
        assert {room["sessionId"]: room["origin"] for room in listed.json()["sessions"]} == expected
        for room_id, origin in expected.items():
            session = client.get(f"/diagnostics/console/discussions/{room_id}")
            assert session.status_code == status.HTTP_200_OK, session.text
            assert session.json()["origin"] == origin


@pytest.mark.parametrize(
    "opener",
    [
        {**_MEMBER_OPENER, "kind": "schedule"},
        {"kind": "schedule"},
    ],
    ids=["unknown_kind", "bare_unknown_kind"],
)
def test_discussion_origin_of_another_shape_is_an_upstream_error(opener: JsonObject) -> None:
    """A broken opener is refused on both reads, never passed on."""
    with _build_origin_client(openers={"broken": opener}) as client:
        for path in ("discussions", "discussions/broken"):
            refused = client.get(f"/diagnostics/console/{path}")
            assert refused.status_code == status.HTTP_502_BAD_GATEWAY, path
            assert refused.json()["code"] == "ORCHESTRATION_INVALID_PAYLOAD"


def test_discussion_v2_resume_fork_plan_handoff_and_adr_draft(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify resume, fork, long-timeout plan-handoff, and adr-draft routes."""
    recorded: list[tuple[str, str, JsonValue, JsonValue]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        timeout_ext = request.extensions.get("timeout")
        read_timeout = timeout_ext.get("read") if isinstance(timeout_ext, dict) else None
        recorded.append((request.method, request.url.path, body, read_timeout))

        if request.url.path == "/v1/discussions/disc-1/resume":
            return httpx.Response(status.HTTP_200_OK, json=_v2_session_payload(session_id="disc-1"))
        if request.url.path == "/v1/discussions/disc-1/fork":
            forked = _v2_session_payload(session_id="disc-fork-1")
            forked["parentSessionId"] = "disc-1"
            forked["forkedFromTurnSeq"] = 2
            forked["branchLabel"] = "대안"
            return httpx.Response(status.HTTP_201_CREATED, json=forked)
        if request.url.path == "/v1/discussions/disc-1/plan-handoff":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "sessionId": "disc-1",
                    "moderatorModel": "gpt-6.2-astra",
                    "planTitle": "Implement Cache",
                    "planPrompt": "Step 1: Add cache layer.",
                    "recommendedMode": "dag",
                    "citedPaths": ["app/cache.py"],
                    "generatedAtMs": 1_700_000_005_000,
                },
            )
        if request.url.path == "/v1/discussions/disc-1/adr-draft":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "sessionId": "disc-1",
                    "moderatorModel": "gpt-6.2-astra",
                    "title": "ADR-001 Cache Strategy",
                    "suggestedPath": "adrs/001-cache.md",
                    "tags": ["adr", "cache"],
                    "markdownBody": "# 1. Context\nDecision.",
                    "approvalToken": "adr-tok-0195",
                    "generatedAtMs": 1_700_000_006_000,
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        resume_empty = client.post("/diagnostics/console/discussions/disc-1/resume")
        assert resume_empty.status_code == status.HTTP_200_OK
        assert recorded[-1][2] == {}

        resume_swap = client.post(
            "/diagnostics/console/discussions/disc-1/resume",
            json={"models": _sample_models()},
        )
        assert resume_swap.status_code == status.HTTP_200_OK

        fork_res = client.post(
            "/diagnostics/console/discussions/disc-1/fork",
            json={
                "upToTurnSeq": 2,
                "branchLabel": "대안",
                "models": None,
                "steeringPrompt": "Explore Redis",
            },
        )
        assert fork_res.status_code == status.HTTP_201_CREATED
        assert fork_res.json()["sessionId"] == "disc-fork-1"
        assert fork_res.json()["parentSessionId"] == "disc-1"

        plan_res = client.post("/diagnostics/console/discussions/disc-1/plan-handoff")
        assert plan_res.status_code == status.HTTP_200_OK
        assert plan_res.json()["recommendedMode"] == "dag"
        assert recorded[-1][3] == float(DiscussionBudgetEnum.PLAN_OR_ADR_EXCHANGE_TIMEOUT_SECONDS)

        draft_res = client.post(
            "/diagnostics/console/discussions/disc-1/adr-draft",
            json={"projectSlug": "heterarchy-gateway"},
        )
        assert draft_res.status_code == status.HTTP_200_OK
        assert draft_res.json()["approvalToken"] == "adr-tok-0195"
        assert recorded[-1][3] == float(DiscussionBudgetEnum.PLAN_OR_ADR_EXCHANGE_TIMEOUT_SECONDS)


def test_discussion_adr_commit_authority_invariant_and_alexandria_roundtrip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject unapproved ADR commits before upstream I/O; persist approved ADRs via Alexandria."""
    recorded: list[tuple[str, str, str, JsonValue]] = []
    fail_alexandria = False

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append((request.method, request.url.host, request.url.path, body))
        if request.url.path == "/obsidian/notes/update":
            if fail_alexandria:
                return httpx.Response(
                    status.HTTP_409_CONFLICT,
                    json={"detail": {"error_code": "IDENTITY_CONFLICT"}},
                )
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "operation": "create",
                    "write_mode": "upsert",
                    "match_by": "path",
                    "note": {
                        "id": "note-uuid-99",
                        "path": "adrs/001-cache.md",
                        "content_hash": "blake3-deadbeef",
                        "wikilink": "[[adrs/001-cache]]",
                    },
                },
            )
        if request.method == "PATCH" and request.url.path == "/v1/discussions/disc-1":
            updated = _v2_session_payload(session_id="disc-1")
            assert isinstance(body, dict)
            updated["adrReceipt"] = body["adrReceipt"]
            return httpx.Response(status.HTTP_200_OK, json=updated)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        rejection_cases: dict[str, tuple[JsonObject, int]] = {
            "human_approved_false": (
                {
                    "title": "ADR-001",
                    "path": "adrs/001-cache",
                    "project": "gateway",
                    "tags": ["adr"],
                    "markdownBody": "# Decision",
                    "approvalToken": "adr-tok-1",
                    "humanApproved": False,
                },
                status.HTTP_400_BAD_REQUEST,
            ),
            "blank_approval_token": (
                {
                    "title": "ADR-001",
                    "path": "adrs/001-cache",
                    "tags": ["adr"],
                    "markdownBody": "# Decision",
                    "approvalToken": "   ",
                    "project": None,
                    "humanApproved": True,
                },
                status.HTTP_400_BAD_REQUEST,
            ),
            "non_bool_human_approved": (
                {
                    "title": "ADR-001",
                    "path": "adrs/001-cache",
                    "tags": ["adr"],
                    "markdownBody": "# Decision",
                    "approvalToken": "adr-tok-1",
                    "project": None,
                    "humanApproved": "true",
                },
                status.HTTP_422_UNPROCESSABLE_CONTENT,
            ),
            "traversal_path": (
                {
                    "title": "ADR-001",
                    "path": "../outside.md",
                    "tags": ["adr"],
                    "markdownBody": "# Decision",
                    "approvalToken": "adr-tok-1",
                    "project": None,
                    "humanApproved": True,
                },
                status.HTTP_400_BAD_REQUEST,
            ),
        }
        for payload, expected_status in rejection_cases.values():
            res = client.post("/diagnostics/console/discussions/disc-1/adr-commit", json=payload)
            assert res.status_code == expected_status
        assert recorded == []

        fail_alexandria = True
        failed = client.post(
            "/diagnostics/console/discussions/disc-1/adr-commit",
            json={
                "title": "ADR-001",
                "path": "adrs/001-cache",
                "project": "gateway",
                "tags": ["adr"],
                "markdownBody": "# Decision",
                "approvalToken": "adr-tok-1",
                "humanApproved": True,
            },
        )
        assert failed.status_code == status.HTTP_409_CONFLICT
        assert failed.json()["message"] == "IDENTITY_CONFLICT"
        assert len(recorded) == 1

        fail_alexandria = False
        recorded.clear()
        committed = client.post(
            "/diagnostics/console/discussions/disc-1/adr-commit",
            json={
                "title": "ADR-001 Cache",
                "path": "adrs/001-cache",
                "project": "gateway",
                "tags": ["adr", "cache"],
                "markdownBody": "# 1. Decision",
                "approvalToken": "adr-tok-1",
                "humanApproved": True,
            },
        )
        assert committed.status_code == status.HTTP_200_OK
        commit_json = committed.json()
        assert commit_json["sessionId"] == "disc-1"
        assert commit_json["receipt"]["noteId"] == "note-uuid-99"
        assert commit_json["receipt"]["path"] == "adrs/001-cache.md"
        assert commit_json["receipt"]["contentHash"] == "blake3-deadbeef"
        assert commit_json["receipt"]["wikilink"] == "[[adrs/001-cache]]"

        assert len(recorded) == 2
        assert recorded[0][0] == "POST"
        assert recorded[0][2] == "/obsidian/notes/update"
        alex_payload = recorded[0][3]
        assert isinstance(alex_payload, dict)
        assert alex_payload["alexandria_type"] == "implementation_history"
        assert alex_payload["match_by"] == "path"
        assert alex_payload["path"] == "adrs/001-cache.md"
        assert alex_payload["upsert"] is True
        assert "idempotency_key" not in alex_payload
        assert recorded[1][0] == "PATCH"
        assert recorded[1][2] == "/v1/discussions/disc-1"


def test_discussion_citations_and_source_snippet_confinement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify workspace root confinement, symlink/binary rejection, and bounded snippet windows."""
    ws = tmp_path / "my-project"
    (ws / "app").mkdir(parents=True)
    source_lines = [f"line {idx}" for idx in range(1, 201)]
    (ws / "app" / "main.py").write_text("\n".join(source_lines) + "\n", encoding="utf-8")
    (ws / "app" / "blob.bin").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00binary")
    (ws / "app" / "bad-utf8.txt").write_bytes(b"\xff\xfe\xfd")
    (ws / "app" / "huge.log").write_bytes(b"a" * (2 * 1024 * 1024 + 1))

    outside_file = tmp_path / "outside-secret.txt"
    outside_file.write_text("TOP SECRET\n", encoding="utf-8")
    (ws / "app" / "escape-link.txt").symlink_to(outside_file)

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(lambda _req: httpx.Response(status.HTTP_404_NOT_FOUND)),
    ) as client:
        targets = [
            "app/main.py#L10-L15",
            "app/main.py:20:24",
            "my-project/app/main.py#L3",
            "app/main.py#L999",
            "https://docs.python.org/3/",
            "app/escape-link.txt",
            str(outside_file),
            "../outside-secret.txt",
            "app/main.py\x00.txt",
            "app/blob.bin",
            "app/bad-utf8.txt",
            "app/huge.log",
        ]
        verify_res = client.post(
            "/diagnostics/console/discussion/verify-citations",
            json={"workspacePath": str(ws), "targets": targets},
        )
        assert verify_res.status_code == status.HTTP_200_OK
        items = {item["rawTarget"]: item for item in verify_res.json()["items"]}

        assert items["app/main.py#L10-L15"]["verified"] is True
        assert items["app/main.py#L10-L15"]["relativePath"] == "app/main.py"
        assert items["app/main.py#L10-L15"]["startLine"] == 10
        assert items["app/main.py#L10-L15"]["endLine"] == 15
        assert items["app/main.py#L10-L15"]["totalLines"] == 200

        assert items["app/main.py:20:24"]["verified"] is True
        assert items["app/main.py:20:24"]["startLine"] == 20
        assert items["app/main.py:20:24"]["endLine"] == 24

        assert items["my-project/app/main.py#L3"]["verified"] is True
        assert items["my-project/app/main.py#L3"]["relativePath"] == "app/main.py"

        assert items["app/main.py#L999"]["verified"] is False
        assert items["https://docs.python.org/3/"]["kind"] == "url"
        assert items["https://docs.python.org/3/"]["verified"] is True

        for rejected_target in (
            "app/escape-link.txt",
            str(outside_file),
            "../outside-secret.txt",
            "app/main.py\x00.txt",
            "app/blob.bin",
            "app/bad-utf8.txt",
            "app/huge.log",
        ):
            assert items[rejected_target]["verified"] is False
            assert items[rejected_target]["reason"]

        too_many = client.post(
            "/diagnostics/console/discussion/verify-citations",
            json={"workspacePath": str(ws), "targets": ["app/main.py"] * 129},
        )
        assert too_many.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        snippet_res = client.post(
            "/diagnostics/console/discussion/source-snippet",
            json={
                "workspacePath": str(ws),
                "relativePath": "my-project/app/main.py",
                "startLine": 25,
                "endLine": 26,
            },
        )
        assert snippet_res.status_code == status.HTTP_200_OK
        snippet_json = snippet_res.json()
        assert snippet_json["relativePath"] == "app/main.py"
        assert snippet_json["startLine"] == 17
        assert snippet_json["endLine"] == 34
        assert snippet_json["totalLines"] == 200
        assert snippet_json["lines"][0] == {"lineNumber": 17, "content": "line 17"}

        clamped_res = client.post(
            "/diagnostics/console/discussion/source-snippet",
            json={
                "workspacePath": str(ws),
                "relativePath": "app/main.py",
                "startLine": 1,
                "endLine": 190,
            },
        )
        assert clamped_res.status_code == status.HTTP_200_OK
        clamped_json = clamped_res.json()
        assert clamped_json["startLine"] == 1
        assert clamped_json["endLine"] == 120
        assert len(clamped_json["lines"]) == 120

        snippet_rejects: dict[str, tuple[str, int]] = {
            "symlink_escape": ("app/escape-link.txt", status.HTTP_400_BAD_REQUEST),
            "outside_abs": (str(outside_file), status.HTTP_400_BAD_REQUEST),
            "binary_file": ("app/blob.bin", status.HTTP_400_BAD_REQUEST),
            "oversized_file": ("app/huge.log", status.HTTP_400_BAD_REQUEST),
            "missing_file": ("app/nonexistent.py", status.HTTP_404_NOT_FOUND),
        }
        for rel_path, expected_status in snippet_rejects.values():
            bad_snippet = client.post(
                "/diagnostics/console/discussion/source-snippet",
                json={
                    "workspacePath": str(ws),
                    "relativePath": rel_path,
                    "endLine": None,
                    "startLine": None,
                },
            )
            assert bad_snippet.status_code == expected_status


def test_discussion_compaction_normalization_and_route(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify compactions normalization, invalid-payload rejection, and POST compactions route."""
    recorded: list[tuple[str, str, JsonValue, JsonValue]] = []
    compaction_entries: list[JsonValue] = [
        {
            "compactionId": "cmp-r1-auto",
            "roundIndex": 1,
            "upToTurnSeq": 3,
            "source": "auto",
            "headline": "Round 1 synthesis",
            "summaryMarkdown": "## Decisions\n- Keep strict boundaries.",
            "promptChars": 4_200,
            "promptBytes": 4_480,
            "budgetChars": 160_000,
            "budgetBytes": 204_800,
            "anchoredTurnSeqs": [1, 3],
            "omittedTurnSeqs": [],
            "createdAtMs": 1_700_000_003_000,
        },
        {
            "compactionId": "cmp-r1-mod",
            "roundIndex": 1,
            "upToTurnSeq": 3,
            "source": "moderator",
            "headline": "Moderator deep compaction",
            "summaryMarkdown": "## Key Decisions\n- Use compaction ledger.",
            "promptChars": 3_100,
            "promptBytes": 3_320,
            "budgetChars": 160_000,
            "budgetBytes": 204_800,
            "anchoredTurnSeqs": [1, 3],
            "omittedTurnSeqs": [2],
            "createdAtMs": 1_700_000_004_000,
        },
    ]

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        timeout_ext = request.extensions.get("timeout")
        read_timeout = timeout_ext.get("read") if isinstance(timeout_ext, dict) else None
        recorded.append((request.method, request.url.path, body, read_timeout))

        if request.method == "GET" and request.url.path == "/v1/discussions/disc-null-comp":
            null_payload = _v2_session_payload(session_id="disc-null-comp")
            null_payload["compactions"] = None
            return httpx.Response(status.HTTP_200_OK, json=null_payload)
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-corrupt-comp":
            corrupt = _v2_session_payload(session_id="disc-corrupt-comp")
            corrupt["compactions"] = [
                {
                    "compactionId": "cmp-bad",
                    "roundIndex": 1,
                    "upToTurnSeq": 1,
                    "source": "unknown",
                    "headline": "Bad source",
                    "summaryMarkdown": "",
                    "promptChars": 10,
                    "promptBytes": 10,
                    "budgetChars": 160_000,
                    "budgetBytes": 204_800,
                    "anchoredTurnSeqs": [1],
                    "omittedTurnSeqs": [],
                    "createdAtMs": 1_700_000_000_000,
                }
            ]
            return httpx.Response(status.HTTP_200_OK, json=corrupt)
        if request.method == "POST" and request.url.path == "/v1/discussions/disc-1/compactions":
            updated = _v2_session_payload(session_id="disc-1")
            updated["status"] = "completed"
            updated["compactions"] = compaction_entries
            return httpx.Response(status.HTTP_200_OK, json=updated)
        if request.method == "POST" and request.url.path == "/v1/discussions/disc-busy/compactions":
            return httpx.Response(
                status.HTTP_409_CONFLICT,
                json={
                    "code": "INVALID_DISCUSSION_STATE",
                    "message": "Discussion is currently running.",
                    "retryable": False,
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        null_res = client.get("/diagnostics/console/discussions/disc-null-comp")
        assert null_res.status_code == status.HTTP_200_OK
        assert null_res.json()["compactions"] == []

        corrupt_res = client.get("/diagnostics/console/discussions/disc-corrupt-comp")
        assert corrupt_res.status_code == status.HTTP_502_BAD_GATEWAY
        assert corrupt_res.json()["code"] == "ORCHESTRATION_INVALID_PAYLOAD"

        empty_res = client.post("/diagnostics/console/discussions/disc-1/compactions")
        assert empty_res.status_code == status.HTTP_200_OK
        empty_json = empty_res.json()
        assert len(empty_json["compactions"]) == 2
        assert empty_json["compactions"] == compaction_entries
        assert recorded[-1][2] == {}
        assert recorded[-1][3] == float(DiscussionBudgetEnum.PLAN_OR_ADR_EXCHANGE_TIMEOUT_SECONDS)

        focused_res = client.post(
            "/diagnostics/console/discussions/disc-1/compactions",
            json={"focusNote": "Check caching invariants"},
        )
        assert focused_res.status_code == status.HTTP_200_OK
        assert recorded[-1][2] == {"focusNote": "Check caching invariants"}

        null_note_res = client.post(
            "/diagnostics/console/discussions/disc-1/compactions",
            json={"focusNote": None},
        )
        assert null_note_res.status_code == status.HTTP_200_OK
        assert recorded[-1][2] == {}

        conflict_res = client.post("/diagnostics/console/discussions/disc-busy/compactions")
        assert conflict_res.status_code == status.HTTP_409_CONFLICT
        assert conflict_res.json()["code"] == "INVALID_DISCUSSION_STATE"

        call_count_before_bad_segment = len(recorded)
        bad_segment_res = client.post("/diagnostics/console/discussions/bad..id/compactions")
        assert bad_segment_res.status_code == status.HTTP_400_BAD_REQUEST
        assert len(recorded) == call_count_before_bad_segment


def test_discussion_plan_handoff_stream_relay_and_pre_sse_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Moderator live planning SSE relay, pre-SSE admission errors, and body handling."""
    recorded: list[tuple[str, str, JsonValue, str | None, str | None, str | None]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append(
            (
                request.method,
                request.url.path,
                body,
                request.headers.get("accept"),
                request.headers.get("content-type"),
                request.headers.get("authorization"),
            )
        )
        if request.url.path == "/v1/discussions/disc-busy/plan-handoff/stream":
            return httpx.Response(
                status.HTTP_409_CONFLICT,
                json={
                    "code": "INVALID_DISCUSSION_STATE",
                    "message": "Discussion is currently running.",
                    "retryable": False,
                },
            )
        if request.url.path == "/v1/discussions/disc-no-runner/plan-handoff/stream":
            return httpx.Response(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                json={
                    "code": "RUNNER_UNAVAILABLE",
                    "message": "Runner daemon unavailable.",
                    "retryable": True,
                },
            )
        if request.url.path == "/v1/discussions/disc-bad-ctype/plan-handoff/stream":
            return httpx.Response(
                status.HTTP_200_OK,
                headers={"content-type": "application/json"},
                json={"unexpected": True},
            )
        if request.url.path == "/v1/discussions/disc-1/plan-handoff/stream":
            started_payload = {
                "sessionId": "disc-1",
                "runId": "run-plan-1",
                "moderatorModel": "gpt-6.2-astra",
                "effect": "high",
                "turnCount": 4,
                "citedPaths": ["app/bootstrap.py"],
                "promptChars": 2_400,
                "startedAtMs": 1_700_000_000_000,
            }
            live_payload = {
                "sessionId": "disc-1",
                "runId": "run-plan-1",
                "elapsedMs": 320,
                "event": {
                    "sequence": 1,
                    "eventType": "item.completed",
                    "itemType": "reasoning",
                    "actionKind": "thinking",
                    "actionLabel": "추론 중",
                    "detail": "Inspecting module boundaries",
                    "command": None,
                    "filePath": None,
                    "status": "completed",
                    "reasoningSummary": "Evaluating Forge and Orchestration contracts.",
                    "textPreview": None,
                },
            }
            done_payload = {
                "sessionId": "disc-1",
                "moderatorModel": "gpt-6.2-astra",
                "planTitle": "Wire Ensure Scope",
                "planPrompt": "Step 1: Register Forge location and workspace.",
                "recommendedMode": "dag",
                "citedPaths": ["app/bootstrap.py"],
                "generatedAtMs": 1_700_000_001_000,
            }
            sse_bytes = (
                f"event: started\ndata: {json.dumps(started_payload)}\n\n"
                ": keepalive\n\n"
                f"event: live_event\ndata: {json.dumps(live_payload)}\n\n"
                f"event: done\ndata: {json.dumps(done_payload)}\n\n"
            ).encode()
            return httpx.Response(
                status.HTTP_200_OK,
                headers={"content-type": "text/event-stream; charset=utf-8"},
                content=sse_bytes,
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        bad_segment = client.post("/diagnostics/console/discussions/bad..id/plan-handoff/stream")
        assert bad_segment.status_code == status.HTTP_400_BAD_REQUEST
        assert recorded == []

        busy_res = client.post("/diagnostics/console/discussions/disc-busy/plan-handoff/stream")
        assert busy_res.status_code == status.HTTP_409_CONFLICT
        assert busy_res.json()["code"] == "INVALID_DISCUSSION_STATE"

        unavailable_res = client.post(
            "/diagnostics/console/discussions/disc-no-runner/plan-handoff/stream"
        )
        assert unavailable_res.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert unavailable_res.json()["code"] == "RUNNER_UNAVAILABLE"

        bad_ctype = client.post(
            "/diagnostics/console/discussions/disc-bad-ctype/plan-handoff/stream"
        )
        assert bad_ctype.status_code == status.HTTP_502_BAD_GATEWAY
        assert bad_ctype.json()["code"] == "ORCHESTRATION_INVALID_EVENT_STREAM"

        stream_res = client.post(
            "/diagnostics/console/discussions/disc-1/plan-handoff/stream",
            json={"additionalInstructions": "Focus on boundaries"},
            headers={"Authorization": "Bearer operator-live-tok"},
        )
        assert stream_res.status_code == status.HTTP_200_OK
        assert stream_res.headers["cache-control"] == "no-cache"
        assert stream_res.headers["x-accel-buffering"] == "no"
        assert "event: started" in stream_res.text
        assert ": keepalive" in stream_res.text
        assert "event: live_event" in stream_res.text
        assert "event: done" in stream_res.text
        assert "Wire Ensure Scope" in stream_res.text
        assert recorded[-1] == (
            "POST",
            "/v1/discussions/disc-1/plan-handoff/stream",
            {"additionalInstructions": "Focus on boundaries"},
            "text/event-stream",
            "application/json",
            "Bearer operator-live-tok",
        )

        empty_res = client.post("/diagnostics/console/discussions/disc-1/plan-handoff/stream")
        assert empty_res.status_code == status.HTTP_200_OK
        assert recorded[-1][2] == {}

        null_res = client.post(
            "/diagnostics/console/discussions/disc-1/plan-handoff/stream",
            json={"additionalInstructions": None},
        )
        assert null_res.status_code == status.HTTP_200_OK
        assert recorded[-1][2] == {}


def test_discussion_epoch_extension_commit_order_interventions_and_plan_history(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify v4 epoch completions, extension-decision route, requestId forwarding, and planHistory."""
    recorded: list[tuple[str, str, JsonValue]] = []

    sample_completion: JsonObject = {
        "epochNumber": 1,
        "conclusionTurnSeq": 6,
        "endedAtMs": 1_700_000_005_000,
        "terminationReason": "max_rounds_reached",
        "consensusOutcome": "remaining_disagreement",
        "hasConcreteDisagreement": True,
        "summaryHeadline": "최대 라운드 종료 — \u2018Cache\u2019이 최대 라운드에 도달했습니다.",
    }
    sample_pending_ext: JsonObject = {
        "epochNumber": 1,
        "suggestedExtraRounds": 1,
        "reason": "캐시 무효화 시점 이견이 남아 있습니다.",
        "triggerKind": "max_rounds_disagreement",
        "requestedAtMs": 1_700_000_004_000,
    }
    sample_receipt: JsonObject = {
        "requestId": "req-int-1",
        "assignedEpoch": 1,
        "disposition": "current_epoch",
        "committedAtMs": 1_700_000_003_000,
        "summaryHeadline": "추가 조건 접수 — 추가하신 조건을 1회차에 저장했습니다.",
    }
    sample_plan_item: JsonObject = {
        "planId": "plan-1",
        "planTitle": "Implement Cache Invalidation",
        "planPrompt": "Step 1: Add invalidation hook",
        "recommendedMode": "dag",
        "moderatorModel": "gpt-6.2-astra",
        "citedPaths": ["src/cache.rs"],
        "generatedAtMs": 1_700_000_006_000,
        "launches": [
            {
                "runId": "run-dag-1",
                "executionMode": "dag",
                "title": "Cache DAG",
                "launchedAtMs": 1_700_000_007_000,
            }
        ],
    }

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append((request.method, request.url.path, body))
        if request.method == "GET" and request.url.path == "/v1/discussions":
            legacy_summary: JsonObject = {
                "sessionId": "disc-legacy-sum",
                "title": "Legacy",
                "goal": "Legacy check",
                "presetId": "standard-debate",
                "status": "completed",
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
                "models": _sample_models(),
                "attachedSkills": [],
                "roundCounter": 2,
                "maxRounds": 4,
                "turnCount": 4,
                "unavailableMessage": None,
                "stoppedByUser": False,
                "favorite": False,
                "revision": 2,
                "startedAtMs": 1_700_000_000_000,
                "stepStartedAtMs": None,
                "createdAtMs": 1_700_000_000_000,
                "updatedAtMs": 1_700_000_001_000,
            }
            v4_summary = dict(legacy_summary)
            v4_summary["sessionId"] = "disc-v4-sum"
            v4_summary["status"] = "partial"
            v4_summary["latestCompletion"] = sample_completion
            v4_summary["pendingExtension"] = sample_pending_ext
            v4_summary["planCount"] = 1
            return httpx.Response(
                status.HTTP_200_OK,
                json={"sessions": [v4_summary, legacy_summary]},
            )
        session_payload = _v2_session_payload(session_id="disc-v4")
        session_payload["epochCompletions"] = [sample_completion]
        session_payload["latestCompletion"] = sample_completion
        session_payload["pendingExtension"] = None
        session_payload["lastInterventionReceipt"] = sample_receipt
        session_payload["planHistory"] = [sample_plan_item]
        if request.method == "POST" and request.url.path == "/v1/discussions/disc-v4/interventions":
            return httpx.Response(status.HTTP_200_OK, json=session_payload)
        if request.method == "PATCH" and request.url.path == "/v1/discussions/disc-v4":
            return httpx.Response(status.HTTP_200_OK, json=session_payload)
        if (
            request.method == "POST"
            and request.url.path == "/v1/discussions/disc-v4/extension-decision"
        ):
            session_payload["status"] = "running"
            return httpx.Response(status.HTTP_200_OK, json=session_payload)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        listed = client.get("/diagnostics/console/discussions")
        assert listed.status_code == status.HTTP_200_OK
        sessions = listed.json()["sessions"]
        assert sessions[0]["latestCompletion"]["terminationReason"] == "max_rounds_reached"
        assert sessions[0]["pendingExtension"]["triggerKind"] == "max_rounds_disagreement"
        assert sessions[0]["planCount"] == 1
        assert sessions[1]["latestCompletion"] is None
        assert sessions[1]["pendingExtension"] is None
        assert sessions[1]["planCount"] == 0

        intervened = client.post(
            "/diagnostics/console/discussions/disc-v4/interventions",
            json={"text": "Redis TTL 3일 유지 조건 반영", "requestId": "req-int-1"},
        )
        assert intervened.status_code == status.HTTP_200_OK
        assert intervened.json()["lastInterventionReceipt"]["disposition"] == "current_epoch"
        assert recorded[-1] == (
            "POST",
            "/v1/discussions/disc-v4/interventions",
            {"text": "Redis TTL 3일 유지 조건 반영", "requestId": "req-int-1"},
        )

        patched = client.patch(
            "/diagnostics/console/discussions/disc-v4",
            json={
                "planLaunch": {
                    "planId": "plan-1",
                    "runId": "run-dag-1",
                    "executionMode": "dag",
                    "title": "Cache DAG",
                    "launchedAtMs": 1_764_374_400_000,
                },
                "favorite": None,
                "title": None,
            },
        )
        assert patched.status_code == status.HTTP_200_OK
        assert patched.json()["planHistory"][0]["launches"][0]["runId"] == "run-dag-1"
        assert recorded[-1] == (
            "PATCH",
            "/v1/discussions/disc-v4",
            {
                "planLaunch": {
                    "planId": "plan-1",
                    "runId": "run-dag-1",
                    "executionMode": "dag",
                    "title": "Cache DAG",
                    "launchedAtMs": 1_764_374_400_000,
                }
            },
        )

        bad_ext = client.post(
            "/diagnostics/console/discussions/bad..id/extension-decision",
            json={"approve": True},
        )
        assert bad_ext.status_code == status.HTTP_400_BAD_REQUEST
        assert recorded[-1][1] == "/v1/discussions/disc-v4"

        approved = client.post(
            "/diagnostics/console/discussions/disc-v4/extension-decision",
            json={"approve": True, "extraRounds": 2},
        )
        assert approved.status_code == status.HTTP_200_OK
        assert approved.json()["status"] == "running"
        assert recorded[-1] == (
            "POST",
            "/v1/discussions/disc-v4/extension-decision",
            {"approve": True, "extraRounds": 2},
        )


def test_discussion_rejects_retired_models_on_write_while_preserving_historical_reads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject GPT-5.x, GPT-6 Sol, Gemini 3.8 Flash, and Gemini 4 Argon on write routes while reading legacy rows."""
    recorded: list[tuple[str, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        recorded.append((request.method, request.url.path))
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-legacy-retired":
            legacy_models = _sample_models()
            seat_a = legacy_models["a"]
            seat_b = legacy_models["b"]
            assert isinstance(seat_a, dict) and isinstance(seat_b, dict)
            seat_a["id"] = "gpt-6-sol"
            seat_a["modelId"] = "gpt-6-sol"
            seat_b["id"] = "gemini-3.8-flash"
            seat_b["modelId"] = "gemini-3-8-flash-high"
            payload = _legacy_session_payload(session_id="disc-legacy-retired")
            payload["models"] = legacy_models
            return httpx.Response(status.HTTP_200_OK, json=payload)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        for retired_model in (
            "gpt-5.6-sol",
            "gpt-5.6-terra",
            "gpt-6-sol",
            "gemini-3.8-flash",
            "gemini-3-8-flash-high",
            "gemini-4-argon",
            "agy/gemini-4-argon",
            "gemini-4-argon-high",
        ):
            bad_models = _sample_models()
            seat_a = bad_models["a"]
            assert isinstance(seat_a, dict)
            seat_a["id"] = retired_model
            seat_a["modelId"] = retired_model
            create_resp = client.post(
                "/diagnostics/console/discussions",
                json={
                    "goal": "Reject retired discussion seat",
                    "models": bad_models,
                    "enableWebSearch": False,
                    "attachedSkills": [],
                    "requestId": None,
                    "presetId": None,
                    "maxRounds": None,
                    "workspaceId": None,
                    "workspaceName": None,
                    "workspacePath": None,
                },
            )
            assert create_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, retired_model
            resume_resp = client.post(
                "/diagnostics/console/discussions/disc-legacy-retired/resume",
                json={"models": bad_models},
            )
            assert resume_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, retired_model
        assert recorded == []

        historical = client.get("/diagnostics/console/discussions/disc-legacy-retired")
        assert historical.status_code == status.HTTP_200_OK
        assert historical.json()["models"]["a"]["modelId"] == "gpt-6-sol"
        assert historical.json()["models"]["b"]["modelId"] == "gemini-3-8-flash-high"
        assert historical.json()["models"]["a"]["assistantCount"] == 0
        assert historical.json()["models"]["a"]["assistant"] is None


def test_discussion_assistants_allowlist_moderator_solo_and_harness_constitutions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enforce Moderator solo, 0..=3 assistant bounds, retired rejection, and upstream 400 passthrough."""
    recorded: list[tuple[str, str, JsonValue]] = []
    upstream_reject_assistants: set[tuple[str, str]] = {("codex", "gpt-6.2-sol")}

    def assistant_spec(*, provider: str, model_id: str, effect: str = "high") -> JsonObject:
        return {
            "id": model_id,
            "label": model_id,
            "provider": provider,
            "modelId": model_id,
            "effect": effect,
        }

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append((request.method, request.url.path, body))
        if request.method == "GET" and request.url.path == "/v1/discussion-harness":
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "schemaVersion": 2,
                    "harnessId": "heterarchy-discussion",
                    "version": "2026.11.2",
                    "activePresetId": "standard-debate",
                    "presets": [
                        {
                            "id": "standard-debate",
                            "displayName": "표준 토론",
                            "description": "표준",
                            "defaultMaxRounds": 4,
                        }
                    ],
                    "defaultMaxRounds": 4,
                    "system": {
                        "participantPreamble": "읽기 전용 참가자",
                        "untrustedTurnsGuard": "비신뢰 경계",
                        "citationHarness": "인용 하네스",
                        "injectedSteeringPrefix": "스티어링 우선",
                        "debaterConstitution": "진리 탐구·스틸맨·반증 조건",
                        "moderatorConstitution": "무사견·주제 이탈 차단·단독 심판",
                        "assistantConstitution": "발언권 없음·사실 브리프 1-hop 종료",
                    },
                    "convergenceGate": {
                        "concludedTag": "CONCLUDED",
                        "continueTag": "CONTINUE_ROUND",
                        "gateInstructionTemplate": "ROUND {current_round}/{max_rounds}",
                        "finalSynthesisInstruction": "최종 합의",
                    },
                    "initialSteps": [
                        {
                            "stepIndex": 0,
                            "round": 1,
                            "role": "a",
                            "opening": True,
                            "convergenceGate": False,
                            "blindParallel": True,
                            "shortLabel": "A1",
                            "title": "A 제안",
                            "instruction": "설계 제안",
                        }
                    ],
                    "adaptiveRoundSteps": [
                        {
                            "role": "moderator",
                            "convergenceGate": True,
                            "shortLabel": "게이트",
                            "title": "게이트",
                            "finalShortLabel": "종료",
                            "finalTitle": "최종",
                            "instruction": "판정",
                        }
                    ],
                    "humanFollowupSteps": [
                        {
                            "role": "moderator",
                            "convergenceGate": True,
                            "shortLabel": "후속",
                            "title": "후속",
                            "instruction": "정리",
                        }
                    ],
                    "injectedSteeringStep": {
                        "role": "moderator",
                        "shortLabel": "스티어링",
                        "title": "스티어링",
                        "instruction": "복귀",
                    },
                },
            )
        if request.method == "POST" and request.url.path in {
            "/v1/discussions",
            "/v1/discussions/disc-assist-1/resume",
            "/v1/discussions/disc-assist-1/fork",
        }:
            if isinstance(body, dict) and isinstance(body.get("models"), dict):
                seat_a_body = body["models"].get("a")
                if isinstance(seat_a_body, dict) and isinstance(seat_a_body.get("assistant"), dict):
                    asst_body = seat_a_body["assistant"]
                    pair = (str(asst_body.get("provider", "")), str(asst_body.get("modelId", "")))
                    if pair in upstream_reject_assistants:
                        return httpx.Response(
                            status.HTTP_400_BAD_REQUEST,
                            json={
                                "code": "INVALID_DISCUSSION_INPUT",
                                "message": f"Assistant model '{pair[1]}' is not in models.toml assistant pool",
                                "retryable": False,
                            },
                        )
            session = _v2_session_payload(session_id="disc-assist-1")
            if isinstance(body, dict) and isinstance(body.get("models"), dict):
                session["models"] = body["models"]
            status_code = (
                status.HTTP_201_CREATED
                if request.url.path in {"/v1/discussions", "/v1/discussions/disc-assist-1/fork"}
                else status.HTTP_200_OK
            )
            return httpx.Response(status_code, json=session)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        harness_resp = client.get("/diagnostics/console/discussion/harness")
        assert harness_resp.status_code == status.HTTP_200_OK
        system_body = harness_resp.json()["system"]
        assert system_body["debaterConstitution"] == "진리 탐구·스틸맨·반증 조건"
        assert system_body["moderatorConstitution"] == "무사견·주제 이탈 차단·단독 심판"
        assert system_body["assistantConstitution"] == "발언권 없음·사실 브리프 1-hop 종료"

        recorded.clear()

        # 1. Moderator solo invariant rejections (count > 0 or assistant != None).
        for mod_patch in (
            {
                "assistantCount": 1,
                "assistant": assistant_spec(provider="codex", model_id="gpt-6-luna"),
            },
            {
                "assistantCount": 0,
                "assistant": assistant_spec(provider="codex", model_id="gpt-6-luna"),
            },
        ):
            models = _sample_models()
            mod_seat = models["moderator"]
            assert isinstance(mod_seat, dict)
            mod_seat.update(mod_patch)
            resp = client.post(
                "/diagnostics/console/discussions",
                json={
                    "goal": "Solo mod",
                    "models": models,
                    "enableWebSearch": False,
                    "attachedSkills": [],
                    "requestId": None,
                    "presetId": None,
                    "maxRounds": None,
                    "workspaceId": None,
                    "workspaceName": None,
                    "workspacePath": None,
                },
            )
            assert resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, mod_patch
            assert "Moderator" in resp.text

        # 2. Count bounds, type strictness, missing assistant, and blank effect rejections.
        invalid_a_patches: list[JsonObject] = [
            {"assistantCount": -1, "assistant": None},
            {
                "assistantCount": 4,
                "assistant": assistant_spec(provider="codex", model_id="gpt-6-luna"),
            },
            {
                "assistantCount": True,
                "assistant": assistant_spec(provider="codex", model_id="gpt-6-luna"),
            },
            {
                "assistantCount": "2",
                "assistant": assistant_spec(provider="codex", model_id="gpt-6-luna"),
            },
            {"assistantCount": 1, "assistant": None},
            {
                "assistantCount": 1,
                "assistant": assistant_spec(provider="codex", model_id="gpt-6-luna", effect="   "),
            },
        ]
        for bad_patch in invalid_a_patches:
            models = _sample_models()
            seat_a = models["a"]
            assert isinstance(seat_a, dict)
            seat_a.update(bad_patch)
            resp = client.post(
                "/diagnostics/console/discussions",
                json={
                    "goal": "Bad count",
                    "models": models,
                    "enableWebSearch": False,
                    "attachedSkills": [],
                    "requestId": None,
                    "presetId": None,
                    "maxRounds": None,
                    "workspaceId": None,
                    "workspaceName": None,
                    "workspacePath": None,
                },
            )
            assert resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, bad_patch

        # 3. Retired assistant models are still rejected pre-upstream on create/resume/fork.
        retired_cases = (
            ("codex", "gpt-5.6-sol"),
            ("codex", "gpt-5.6-sol:deep"),
            ("codex", "gpt-6-sol"),
            ("agy", "gemini-3.8-flash"),
            ("agy", "agy/gemini-3.8-flash"),
        )
        for bad_provider, bad_model in retired_cases:
            models = _sample_models()
            seat_a = models["a"]
            assert isinstance(seat_a, dict)
            seat_a["assistantCount"] = 1
            seat_a["assistant"] = assistant_spec(provider=bad_provider, model_id=bad_model)
            create_bad = client.post(
                "/diagnostics/console/discussions",
                json={
                    "goal": "Reject retired assistant model",
                    "models": models,
                    "enableWebSearch": False,
                    "attachedSkills": [],
                    "requestId": None,
                    "presetId": None,
                    "maxRounds": None,
                    "workspaceId": None,
                    "workspaceName": None,
                    "workspacePath": None,
                },
            )
            assert create_bad.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, (
                bad_provider,
                bad_model,
            )
            resume_bad = client.post(
                "/diagnostics/console/discussions/disc-assist-1/resume",
                json={"models": models},
            )
            assert resume_bad.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, (
                bad_provider,
                bad_model,
            )
            fork_bad = client.post(
                "/diagnostics/console/discussions/disc-assist-1/fork",
                json={
                    "upToTurnSeq": 1,
                    "branchLabel": "bad",
                    "steeringPrompt": None,
                    "models": models,
                },
            )
            assert fork_bad.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, (
                bad_provider,
                bad_model,
            )
        assert recorded == []

        # 3b. Active non-pool assistant model delegates to Orchestration and preserves HTTP 400.
        upstream_rejected_models = _sample_models()
        seat_a_rej = upstream_rejected_models["a"]
        assert isinstance(seat_a_rej, dict)
        seat_a_rej["assistantCount"] = 1
        seat_a_rej["assistant"] = assistant_spec(provider="codex", model_id="gpt-6.2-sol")
        upstream_400 = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Delegate assistant pool check to Orchestration",
                "models": upstream_rejected_models,
                "enableWebSearch": False,
                "attachedSkills": [],
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert upstream_400.status_code == status.HTTP_400_BAD_REQUEST, upstream_400.text
        assert upstream_400.json()["code"] == "INVALID_DISCUSSION_INPUT"
        assert upstream_400.json()["retryable"] is False
        assert len(recorded) == 1

        # 4. Dynamic 7th catalog assistant model + active cross-provider pairings forward cleanly.
        allowed_pairs = (
            (
                "agy",
                "agy/claude-opus-5-5",
                "codex",
                "gpt-6-luna",
                2,
                "codex",
                "gpt-6.2-sol",
                "agy",
                "gemini-4-neon",
                3,
            ),
            (
                "agy",
                "agy/claude-sonnet-5-5",
                "codex",
                "/gpt-6.1-terra:high",
                1,
                "codex",
                "gpt-6.1-sol",
                "agy",
                "gemini-5-xenon",
                2,
            ),
            (
                "claude",
                "claude-fable-5-2",
                "claude",
                "claude-sonnet-5-5-max",
                2,
                "claude",
                "claude-opus-5-5",
                "claude",
                "claude-haiku-5-5",
                1,
            ),
        )
        for (
            a_prov,
            a_model,
            a_asst_prov,
            a_asst_model,
            a_count,
            b_prov,
            b_model,
            b_asst_prov,
            b_asst_model,
            b_count,
        ) in allowed_pairs:
            cross_models: JsonObject = {
                "a": {
                    "id": a_model,
                    "label": a_model,
                    "provider": a_prov,
                    "modelId": a_model,
                    "effect": "high",
                    "assistantCount": a_count,
                    "assistant": assistant_spec(provider=a_asst_prov, model_id=a_asst_model),
                },
                "moderator": {
                    "id": "gpt-6.2-astra",
                    "label": "Astra",
                    "provider": "codex",
                    "modelId": "gpt-6.2-astra",
                    "effect": "high",
                    "assistantCount": 0,
                    "assistant": None,
                },
                "b": {
                    "id": b_model,
                    "label": b_model,
                    "provider": b_prov,
                    "modelId": b_model,
                    "effect": "high",
                    "assistantCount": b_count,
                    "assistant": assistant_spec(provider=b_asst_prov, model_id=b_asst_model),
                },
            }
            ok_create = client.post(
                "/diagnostics/console/discussions",
                json={
                    "goal": "Cross-provider backstage scouts",
                    "models": cross_models,
                    "enableWebSearch": False,
                    "attachedSkills": [],
                    "requestId": None,
                    "presetId": None,
                    "maxRounds": None,
                    "workspaceId": None,
                    "workspaceName": None,
                    "workspacePath": None,
                },
            )
            assert ok_create.status_code == status.HTTP_201_CREATED, (a_asst_model, b_asst_model)
            res_models = ok_create.json()["models"]
            assert res_models["a"]["assistantCount"] == a_count
            assert res_models["a"]["assistant"]["modelId"] == a_asst_model
            assert res_models["moderator"]["assistantCount"] == 0
            assert res_models["moderator"]["assistant"] is None
            assert res_models["b"]["assistantCount"] == b_count
            assert res_models["b"]["assistant"]["modelId"] == b_asst_model

        # 5. Debater assistantCount == 0 normalizes stale assistant to None on resume & fork.
        stale_zero_models = _sample_models()
        seat_a = stale_zero_models["a"]
        assert isinstance(seat_a, dict)
        seat_a["assistantCount"] = 0
        seat_a["assistant"] = assistant_spec(provider="codex", model_id="gpt-6.1-terra")
        ok_resume = client.post(
            "/diagnostics/console/discussions/disc-assist-1/resume",
            json={"models": stale_zero_models},
        )
        assert ok_resume.status_code == status.HTTP_200_OK
        forwarded_resume = recorded[-1][2]
        assert isinstance(forwarded_resume, dict)
        forwarded_models = forwarded_resume["models"]
        assert isinstance(forwarded_models, dict)
        assert forwarded_models["a"]["assistantCount"] == 0
        assert forwarded_models["a"]["assistant"] is None

        ok_fork = client.post(
            "/diagnostics/console/discussions/disc-assist-1/fork",
            json={
                "upToTurnSeq": 1,
                "branchLabel": "clean",
                "steeringPrompt": None,
                "models": stale_zero_models,
            },
        )
        assert ok_fork.status_code == status.HTTP_201_CREATED
        assert ok_fork.json()["models"]["a"]["assistant"] is None


def test_triad_models_per_seat_attached_skills_resolve_without_participants(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pure Triad models.{moderator,a,b}.attachedSkills resolve into scoped skillInstructions."""
    skills_root = tmp_path / "global_skills"
    for slug, heading in (
        ("room-base", "Room Base Skill"),
        ("chair-rule", "Moderator Chair Skill"),
        ("seat-a-audit", "Seat A Audit Skill"),
        ("seat-a-scout", "Seat A Assistant Skill"),
        ("seat-b-verify", "Seat B Verify Skill"),
        ("seat-b-fork", "Seat B Fork Skill"),
    ):
        skill_dir = skills_root / slug
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {slug}\ndescription: {heading}\n---\n# {heading}\n",
            encoding="utf-8",
        )
    recorded: list[tuple[str, str, JsonValue]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append((request.method, request.url.path, body))
        if request.method == "POST" and request.url.path == "/v1/discussions":
            assert isinstance(body, dict) and isinstance(body.get("models"), dict)
            return httpx.Response(
                status.HTTP_201_CREATED,
                json=_legacy_session_payload(session_id="disc-triad-skills-1"),
            )
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-triad-skills-1":
            return httpx.Response(
                status.HTTP_200_OK,
                json=_legacy_session_payload(session_id="disc-triad-skills-1"),
            )
        if (
            request.method == "POST"
            and request.url.path == "/v1/discussions/disc-triad-skills-1/fork"
        ):
            return httpx.Response(
                status.HTTP_201_CREATED,
                json=_legacy_session_payload(session_id="disc-triad-skills-fork"),
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
        global_skill_roots=(str(skills_root),),
    ) as client:
        models: JsonObject = {
            "a": {
                "id": "claude-opus-5-5",
                "label": "Opus",
                "provider": "claude",
                "modelId": "claude-opus-5-5",
                "effect": "high",
                "attachedSkills": ["$seat-a-audit", "seat-a-audit"],
                "assistantCount": 1,
                "assistant": {
                    "id": "claude-sonnet-5-5",
                    "label": "Sonnet",
                    "provider": "claude",
                    "modelId": "claude-sonnet-5-5",
                    "effect": "medium",
                    "attachedSkills": ["seat-a-scout"],
                },
            },
            "moderator": {
                "id": "gpt-6.2-astra",
                "label": "Astra",
                "provider": "codex",
                "modelId": "gpt-6.2-astra",
                "effect": "high",
                "attachedSkills": ["chair-rule"],
                "assistantCount": 0,
                "assistant": None,
            },
            "b": {
                "id": "gemini-4-hydrogen",
                "label": "Hydrogen",
                "provider": "agy",
                "modelId": "gemini-4-hydrogen",
                "effect": "high",
                "attachedSkills": ["seat-b-verify"],
                "assistantCount": 0,
                "assistant": None,
            },
        }
        created = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Pure 3-Party Triad with per-seat skills",
                "models": models,
                "attachedSkills": ["room-base"],
                "enableWebSearch": False,
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert created.status_code == status.HTTP_201_CREATED, created.text
        # Upstream response omitted attachedSkills on seats -> normalized to []
        assert created.json()["models"]["a"]["attachedSkills"] == []
        assert created.json()["models"]["moderator"]["attachedSkills"] == []
        assert created.json()["models"]["b"]["attachedSkills"] == []

        sent_create = recorded[0][2]
        assert isinstance(sent_create, dict)
        assert "participants" not in sent_create
        sent_models = sent_create["models"]
        assert isinstance(sent_models, dict)
        assert sent_models["moderator"]["attachedSkills"] == ["chair-rule"]
        assert sent_models["a"]["attachedSkills"] == ["seat-a-audit"]
        assert sent_models["b"]["attachedSkills"] == ["seat-b-verify"]
        sent_instructions = sent_create["skillInstructions"]
        assert isinstance(sent_instructions, list)
        assert [
            (item["participantId"], item["id"])
            for item in sent_instructions
            if isinstance(item, dict)
        ] == [
            (None, "room-base"),
            ("moderator", "chair-rule"),
            ("seat-1", "seat-a-audit"),
            ("seat-1:assistant", "seat-a-scout"),
            ("seat-2", "seat-b-verify"),
        ]

        # Fork with pure Triad models.{b}.attachedSkills resolves without participants.
        fork_models = _sample_models()
        seat_b = fork_models["b"]
        assert isinstance(seat_b, dict)
        seat_b["attachedSkills"] = ["seat-b-fork"]
        forked = client.post(
            "/diagnostics/console/discussions/disc-triad-skills-1/fork",
            json={
                "upToTurnSeq": 1,
                "branchLabel": "triad-skill-fork",
                "models": fork_models,
                "steeringPrompt": None,
            },
        )
        assert forked.status_code == status.HTTP_201_CREATED, forked.text
        sent_fork = recorded[-1][2]
        assert isinstance(sent_fork, dict)
        assert sent_fork["models"]["b"]["attachedSkills"] == ["seat-b-fork"]
        fork_instructions = sent_fork["skillInstructions"]
        assert isinstance(fork_instructions, list)
        assert [
            (item["participantId"], item["id"])
            for item in fork_instructions
            if isinstance(item, dict)
        ] == [("seat-2", "seat-b-fork")]


def test_discussion_enable_ui_mockups_roundtrip_and_strict_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify enableUiMockups create forwarding, legacy False normalization, fork preservation, and 422."""
    recorded: list[tuple[str, str, JsonValue]] = []
    stored_flag = False

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal stored_flag
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append((request.method, request.url.path, body))
        if request.method == "POST" and request.url.path == "/v1/discussions":
            assert isinstance(body, dict)
            flag = body.get("enableUiMockups")
            stored_flag = flag is True
            resp = _legacy_session_payload(session_id="disc-ui-mockup-1")
            if stored_flag:
                resp["enableUiMockups"] = True
            return httpx.Response(status.HTTP_201_CREATED, json=resp)
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-ui-mockup-1":
            resp = _legacy_session_payload(session_id="disc-ui-mockup-1")
            resp["enableUiMockups"] = stored_flag
            return httpx.Response(status.HTTP_200_OK, json=resp)
        if request.method == "POST" and request.url.path == "/v1/discussions/disc-ui-mockup-1/fork":
            resp = _legacy_session_payload(session_id="disc-ui-mockup-fork")
            resp["enableUiMockups"] = stored_flag
            return httpx.Response(status.HTTP_201_CREATED, json=resp)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        # 1. Omitted enableUiMockups defaults to False on create and legacy response without the key.
        default_res = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Standard debate",
                "models": _sample_models(),
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert default_res.status_code == status.HTTP_201_CREATED, default_res.text
        assert default_res.json()["enableUiMockups"] is False
        sent_default = recorded[-1][2]
        assert isinstance(sent_default, dict)
        assert sent_default["enableUiMockups"] is False

        # 2. Explicit enableUiMockups=True forwards and persists across create, get, and fork.
        active_res = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Design settings screen",
                "models": _sample_models(),
                "enableUiMockups": True,
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert active_res.status_code == status.HTTP_201_CREATED, active_res.text
        assert active_res.json()["enableUiMockups"] is True
        sent_active = recorded[-1][2]
        assert isinstance(sent_active, dict)
        assert sent_active["enableUiMockups"] is True

        read_res = client.get("/diagnostics/console/discussions/disc-ui-mockup-1")
        assert read_res.status_code == status.HTTP_200_OK
        assert read_res.json()["enableUiMockups"] is True

        fork_res = client.post(
            "/diagnostics/console/discussions/disc-ui-mockup-1/fork",
            json={
                "upToTurnSeq": 1,
                "steeringPrompt": None,
                "models": None,
                "branchLabel": "mockup-fork",
            },
        )
        assert fork_res.status_code == status.HTTP_201_CREATED
        assert fork_res.json()["enableUiMockups"] is True

        # 3. Non-boolean enableUiMockups rejected fail-closed with 422.
        bad_res = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Invalid type",
                "models": _sample_models(),
                "enableUiMockups": "true",
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert bad_res.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


def test_discussion_harness_context_budgets_forwarding_legacy_none_and_strict_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify authoritative contextBudgets pass-through, legacy omission -> None, and strict rejection."""
    authoritative_budgets: JsonObject = {
        "standard": {
            "promptTokens": 80_000,
            "promptBytes": 240_000,
            "perSeatSkillTokens": 12_000,
            "sessionUniqueSkillTokens": 32_000,
        },
        "deep": {
            "promptTokens": 200_000,
            "promptBytes": 600_000,
            "perSeatSkillTokens": 24_000,
            "sessionUniqueSkillTokens": 64_000,
        },
        "perSkillCapTokens": 16_000,
        "maxAttachedSkills": 32,
    }

    def base_harness() -> JsonObject:
        return {
            "schemaVersion": 2,
            "harnessId": "heterarchy-discussion",
            "version": "2026.12.1",
            "activePresetId": "standard-debate",
            "presets": [
                {
                    "id": "standard-debate",
                    "displayName": "Standard Debate",
                    "description": "Standard debate preset",
                    "defaultMaxRounds": 4,
                }
            ],
            "defaultMaxRounds": 4,
            "system": {
                "participantPreamble": "read-only",
                "untrustedTurnsGuard": "untrusted",
                "citationHarness": "cite",
                "injectedSteeringPrefix": "steer",
                "debaterConstitution": "debater",
                "moderatorConstitution": "moderator",
                "assistantConstitution": "assistant",
            },
            "convergenceGate": {
                "concludedTag": "CONCLUDED",
                "continueTag": "CONTINUE_ROUND",
                "gateInstructionTemplate": "ROUND {current_round}/{max_rounds}",
                "finalSynthesisInstruction": "final",
            },
            "initialSteps": [
                {
                    "stepIndex": 0,
                    "round": 1,
                    "role": "a",
                    "opening": True,
                    "convergenceGate": False,
                    "blindParallel": True,
                    "shortLabel": "A1",
                    "title": "Opening",
                    "instruction": "Propose",
                }
            ],
            "adaptiveRoundSteps": [
                {
                    "role": "moderator",
                    "convergenceGate": True,
                    "shortLabel": "Gate",
                    "title": "Gate",
                    "finalShortLabel": "Final",
                    "finalTitle": "Final",
                    "instruction": "Decide",
                }
            ],
            "humanFollowupSteps": [
                {
                    "role": "moderator",
                    "convergenceGate": True,
                    "shortLabel": "Followup",
                    "title": "Followup",
                    "instruction": "Summarize",
                }
            ],
            "injectedSteeringStep": {
                "role": "moderator",
                "shortLabel": "Steer",
                "title": "Steer",
                "instruction": "Return",
            },
        }

    cases: dict[str, tuple[JsonObject, int, JsonValue]] = {
        "authoritative_budgets": (
            {**base_harness(), "contextBudgets": authoritative_budgets},
            status.HTTP_200_OK,
            authoritative_budgets,
        ),
        "legacy_omitted_normalized_to_none": (
            base_harness(),
            status.HTTP_200_OK,
            None,
        ),
        "invalid_zero_prompt_tokens": (
            {
                **base_harness(),
                "contextBudgets": {
                    **authoritative_budgets,
                    "standard": {
                        "promptTokens": 0,
                        "promptBytes": 240_000,
                        "perSeatSkillTokens": 12_000,
                        "sessionUniqueSkillTokens": 32_000,
                    },
                },
            },
            status.HTTP_502_BAD_GATEWAY,
            None,
        ),
        "unknown_budget_field_rejected": (
            {
                **base_harness(),
                "contextBudgets": {
                    **authoritative_budgets,
                    "unexpectedKey": 123,
                },
            },
            status.HTTP_502_BAD_GATEWAY,
            None,
        ),
    }

    active_payload: list[JsonObject] = [base_harness()]

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/discussion-harness":
            return httpx.Response(status.HTTP_200_OK, json=active_payload[0])
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        for case_id, (wire_payload, expected_status, expected_budgets) in cases.items():
            active_payload[0] = wire_payload
            resp = client.get("/diagnostics/console/discussion/harness")
            assert resp.status_code == expected_status, (case_id, resp.text)
            if expected_status == status.HTTP_200_OK:
                assert resp.json()["contextBudgets"] == expected_budgets, case_id
