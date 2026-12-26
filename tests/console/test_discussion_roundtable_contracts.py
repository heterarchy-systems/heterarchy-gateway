"""Contract boundary and regression tests for 4-to-6-seat Roundtable Discussion BFF."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.discussion_test_builder import write_skill_md
from tests.shared.gateway_test_builder import GatewayTestClientBuilder


def _seat(
    *,
    model_id: str = "gpt-6.2-sol",
    label: str = "Seat",
    provider: str = "codex",
    effect: str = "high",
    attached_skills: list[JsonValue] | None = None,
    assistant_count: int = 0,
    assistant: JsonObject | None = None,
) -> JsonObject:
    payload: JsonObject = {
        "id": model_id,
        "label": label,
        "provider": provider,
        "modelId": model_id,
        "effect": effect,
        "assistantCount": assistant_count,
        "assistant": assistant,
    }
    if attached_skills is not None:
        payload["attachedSkills"] = attached_skills
    return payload


def _assistant_spec(
    *,
    model_id: str = "gemini-4-neon",
    provider: str = "agy",
    effect: str = "high",
    attached_skills: list[JsonValue] | None = None,
) -> JsonObject:
    payload: JsonObject = {
        "id": model_id,
        "label": "Scout",
        "provider": provider,
        "modelId": model_id,
        "effect": effect,
    }
    if attached_skills is not None:
        payload["attachedSkills"] = attached_skills
    return payload


def _roundtable_models(*, seat_count: int) -> JsonObject:
    models: JsonObject = {
        "a": _seat(model_id="gpt-6.2-sol", label="A"),
        "moderator": _seat(model_id="gpt-6.2-astra", label="Moderator"),
        "b": _seat(model_id="gemini-4-hydrogen", label="B", provider="agy"),
    }
    if seat_count >= 4:
        models["c"] = _seat(model_id="claude-opus-5-5", label="C", provider="claude")
    if seat_count >= 5:
        models["d"] = _seat(model_id="gemini-4-carbon", label="D", provider="agy")
    if seat_count >= 6:
        models["e"] = _seat(model_id="gpt-6.2-luna", label="E")
    return models


def _roundtable_session_payload(
    *,
    session_id: str,
    models: JsonObject,
    round1_mode: str | None,
    quota_exhausted_role: str | None = None,
) -> JsonObject:
    active_roles: list[str] = ["a", "b"]
    for opt in ("c", "d", "e"):
        if models.get(opt) is not None:
            active_roles.append(opt)
    steps: list[JsonValue] = [
        {
            "stepIndex": idx,
            "round": 1,
            "role": role,
            "opening": True,
            "convergenceGate": False,
            "blindParallel": round1_mode != "sequential",
            "isSteering": False,
            "shortLabel": f"{role.upper()}1",
            "title": f"Opening {role.upper()}",
            "instruction": "Independent thesis",
            "status": "completed",
        }
        for idx, role in enumerate(active_roles)
    ]
    active_steps: list[JsonValue] = [
        {
            "stepIndex": idx,
            "role": role,
            "model": "gpt-6.2-sol",
            "label": f"{role.upper()}1",
            "title": f"Opening {role.upper()}",
            "round": 1,
        }
        for idx, role in enumerate(active_roles)
    ]
    turns: list[JsonValue] = [
        {
            "turnSeq": idx + 1,
            "role": role,
            "model": "gpt-6.2-sol",
            "text": f"Thesis from {role}",
            "reasoningSummary": None,
            "jobId": f"run-{role}-1",
            "roundIndex": 1,
            "stepLabel": f"{role.upper()}1",
            "isSteering": False,
            "events": [],
            "latencyMs": 1_200,
            "createdAtMs": 1_700_000_000_100 + idx,
        }
        for idx, role in enumerate(active_roles)
    ]
    personas: JsonObject = {
        role: {
            "personaId": f"persona-{role}",
            "displayName": f"Persona {role.upper()}",
            "instructions": f"Perspective for {role}",
        }
        for role in ("a", "moderator", "b", "c", "d", "e")
        if models.get(role) is not None
    }
    payload: JsonObject = {
        "sessionId": session_id,
        "requestId": f"req-{session_id}",
        "title": "Roundtable Session",
        "goal": "Evaluate architectural tradeoffs",
        "presetId": "standard-debate",
        "harnessVersion": "2026.12.1",
        "status": "partial" if quota_exhausted_role is not None else "running",
        "workspaceId": None,
        "workspaceName": None,
        "workspacePath": None,
        "models": models,
        "personas": personas,
        "attachedSkills": [],
        "enableWebSearch": False,
        "roundCounter": 1,
        "maxRounds": 4,
        "steps": steps,
        "activeStep": active_steps[0],
        "activeSteps": active_steps,
        "turns": turns,
        "liveEvents": [],
        "unavailableMessage": None,
        "quotaExhaustedRole": quota_exhausted_role,
        "stoppedByUser": False,
        "pendingInterventionsCount": 0,
        "favorite": False,
        "revision": 3,
        "startedAtMs": 1_700_000_000_000,
        "stepStartedAtMs": 1_700_000_000_100,
        "createdAtMs": 1_700_000_000_000,
        "updatedAtMs": 1_700_000_000_200,
    }
    if round1_mode is not None:
        payload["round1Mode"] = round1_mode
    return payload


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


def test_roundtable_create_4_to_6_seats_round1_mode_personas_and_triad_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 4-to-6-seat create, round1Mode forwarding, 2N+3 call budget, list summary, and 3-seat isolation."""
    recorded: list[tuple[str, str, JsonValue]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append((request.method, request.url.path, body))
        if request.method == "POST" and request.url.path == "/v1/discussions":
            assert isinstance(body, dict)
            models = body["models"]
            assert isinstance(models, dict)
            raw_mode = body.get("round1Mode")
            mode = raw_mode if isinstance(raw_mode, str) else None
            quota_role = "d" if models.get("d") is not None else None
            return httpx.Response(
                status.HTTP_201_CREATED,
                json=_roundtable_session_payload(
                    session_id="disc-rt-1",
                    models=models,
                    round1_mode=mode,
                    quota_exhausted_role=quota_role,
                ),
            )
        if request.method == "GET" and request.url.path == "/v1/discussions":
            summary_models = _roundtable_models(seat_count=6)
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "sessions": [
                        {
                            "sessionId": "disc-rt-1",
                            "title": "Six-seat Roundtable",
                            "goal": "Evaluate tradeoffs",
                            "presetId": "standard-debate",
                            "status": "running",
                            "workspaceId": None,
                            "workspaceName": None,
                            "workspacePath": None,
                            "models": summary_models,
                            "attachedSkills": [],
                            "roundCounter": 1,
                            "maxRounds": 4,
                            "turnCount": 5,
                            "unavailableMessage": None,
                            "stoppedByUser": False,
                            "favorite": False,
                            "revision": 2,
                            "startedAtMs": 1_700_000_000_000,
                            "stepStartedAtMs": None,
                            "createdAtMs": 1_700_000_000_000,
                            "updatedAtMs": 1_700_000_000_100,
                        }
                    ]
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        # 1. Six-seat Roundtable with round1Mode="sequential", personas a..e, and assistant on c.
        six_models = _roundtable_models(seat_count=6)
        six_models["c"] = _seat(
            model_id="claude-opus-5-5",
            label="C",
            provider="claude",
            assistant_count=1,
            assistant=_assistant_spec(model_id="gemini-4-neon"),
        )
        six_models["e"] = _seat(
            model_id="gpt-6.2-luna",
            label="E",
            assistant_count=0,
            assistant=_assistant_spec(model_id="gemini-4-neon"),
        )
        created_six = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Six-seat roundtable review",
                "round1Mode": "sequential",
                "models": six_models,
                "personas": {
                    "a": "persona-a",
                    "moderator": "persona-mod",
                    "b": "persona-b",
                    "c": "persona-c",
                    "d": "persona-d",
                    "e": "persona-e",
                    "triadPersonaId": None,
                },
                "totalCallBudget": 13,
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert created_six.status_code == status.HTTP_201_CREATED, created_six.text
        six_json = created_six.json()
        assert six_json["round1Mode"] == "sequential"
        assert six_json["quotaExhaustedRole"] == "d"
        assert [turn["role"] for turn in six_json["turns"]] == ["a", "b", "c", "d", "e"]
        assert [step["role"] for step in six_json["steps"]] == ["a", "b", "c", "d", "e"]
        assert six_json["models"]["c"]["modelId"] == "claude-opus-5-5"
        assert six_json["models"]["d"]["modelId"] == "gemini-4-carbon"
        assert six_json["models"]["e"]["assistant"] is None
        assert six_json["personas"]["c"]["personaId"] == "persona-c"
        assert six_json["personas"]["d"]["personaId"] == "persona-d"
        assert six_json["personas"]["e"]["personaId"] == "persona-e"

        sent_six = recorded[0][2]
        assert isinstance(sent_six, dict)
        assert sent_six["round1Mode"] == "sequential"
        sent_six_models = sent_six["models"]
        assert isinstance(sent_six_models, dict)
        assert set(sent_six_models.keys()) == {"a", "moderator", "b", "c", "d", "e"}
        sent_six_personas = sent_six["personas"]
        assert isinstance(sent_six_personas, dict)
        assert sent_six_personas["c"] == "persona-c"
        assert sent_six_personas["d"] == "persona-d"
        assert sent_six_personas["e"] == "persona-e"

        # 2. Four-seat Roundtable enforces 2N+3 floor (N=3 -> minimum 9) and passes parallel mode.
        low_budget = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Four-seat low budget",
                "round1Mode": "parallel",
                "models": _roundtable_models(seat_count=4),
                "totalCallBudget": 8,
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert low_budget.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "N=3" in low_budget.text

        ok_four = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Four-seat parallel",
                "round1Mode": "parallel",
                "models": _roundtable_models(seat_count=4),
                "totalCallBudget": 9,
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert ok_four.status_code == status.HTTP_201_CREATED, ok_four.text
        assert ok_four.json()["round1Mode"] == "parallel"
        assert ok_four.json()["models"]["c"] is not None
        assert ok_four.json()["models"]["d"] is None
        assert ok_four.json()["models"]["e"] is None

        # 3. Legacy 3-seat Triad strips stray round1Mode and omits optional c/d/e upstream.
        triad_res = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Three-seat regression check",
                "round1Mode": "sequential",
                "models": _roundtable_models(seat_count=3),
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert triad_res.status_code == status.HTTP_201_CREATED, triad_res.text
        sent_triad = recorded[-1][2]
        assert isinstance(sent_triad, dict)
        assert "round1Mode" not in sent_triad
        sent_triad_models = sent_triad["models"]
        assert isinstance(sent_triad_models, dict)
        assert set(sent_triad_models.keys()) == {"a", "moderator", "b"}
        assert triad_res.json()["round1Mode"] is None
        assert triad_res.json()["models"]["c"] is None

        # 4. Invalid round1Mode rejected fail-closed with 422 before upstream call.
        before_calls = len(recorded)
        bad_mode = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Invalid round1Mode",
                "round1Mode": "broadcast",
                "models": _roundtable_models(seat_count=4),
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert bad_mode.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert len(recorded) == before_calls

        # 5. Session list summary normalizes models.{c,d,e} and fallback participantCount == 6.
        listed = client.get("/diagnostics/console/discussions")
        assert listed.status_code == status.HTTP_200_OK, listed.text
        summary = listed.json()["sessions"][0]
        assert summary["participantCount"] == 6
        assert summary["models"]["e"]["modelId"] == "gpt-6.2-luna"


def test_roundtable_contiguity_retired_models_and_assistant_rejection_across_create_resume_fork(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject non-contiguous seats, retired models, and bad assistants across create, resume, and fork."""
    recorded: list[tuple[str, str, JsonValue]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append((request.method, request.url.path, body))
        if request.method == "POST" and request.url.path in {
            "/v1/discussions/disc-rt-2/resume",
            "/v1/discussions/disc-rt-2/fork",
        }:
            assert isinstance(body, dict)
            models = body["models"]
            assert isinstance(models, dict)
            return httpx.Response(
                status.HTTP_200_OK,
                json=_roundtable_session_payload(
                    session_id="disc-rt-2",
                    models=models,
                    round1_mode="parallel",
                    quota_exhausted_role="c",
                ),
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    invalid_model_cases: dict[str, JsonObject] = {
        "gap_d_without_c": {
            **_roundtable_models(seat_count=3),
            "d": _seat(model_id="gemini-4-carbon", label="D", provider="agy"),
        },
        "gap_e_without_c_and_d": {
            **_roundtable_models(seat_count=3),
            "e": _seat(model_id="gpt-6.2-luna", label="E"),
        },
        "gap_e_without_d": {
            **_roundtable_models(seat_count=4),
            "e": _seat(model_id="gpt-6.2-luna", label="E"),
        },
        "retired_primary_on_c": {
            **_roundtable_models(seat_count=3),
            "c": _seat(model_id="gpt-6-sol", label="Retired C"),
        },
        "retired_primary_on_e": {
            **_roundtable_models(seat_count=5),
            "e": _seat(model_id="gemini-3-8-flash-high", label="Retired E", provider="agy"),
        },
        "retired_assistant_on_d": {
            **_roundtable_models(seat_count=4),
            "d": _seat(
                model_id="gemini-4-carbon",
                label="D",
                provider="agy",
                assistant_count=1,
                assistant=_assistant_spec(model_id="gpt-5.4", provider="codex"),
            ),
        },
        "missing_assistant_spec_on_c": {
            **_roundtable_models(seat_count=3),
            "c": _seat(
                model_id="claude-opus-5-5",
                label="C",
                provider="claude",
                assistant_count=1,
                assistant=None,
            ),
        },
    }

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        for case_name, bad_models in invalid_model_cases.items():
            create_res = client.post(
                "/diagnostics/console/discussions",
                json={
                    "goal": f"Invalid case {case_name}",
                    "models": bad_models,
                    "requestId": None,
                    "presetId": None,
                    "maxRounds": None,
                    "workspaceId": None,
                    "workspaceName": None,
                    "workspacePath": None,
                },
            )
            assert create_res.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, case_name

            resume_res = client.post(
                "/diagnostics/console/discussions/disc-rt-2/resume",
                json={"models": bad_models},
            )
            assert resume_res.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, case_name

            fork_res = client.post(
                "/diagnostics/console/discussions/disc-rt-2/fork",
                json={
                    "upToTurnSeq": 1,
                    "branchLabel": f"fork-{case_name}",
                    "models": bad_models,
                    "steeringPrompt": None,
                },
            )
            assert fork_res.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, case_name

        assert len(recorded) == 0

        # Valid 5-seat Resume and Fork forward seats c and d cleanly.
        valid_five = _roundtable_models(seat_count=5)
        resume_ok = client.post(
            "/diagnostics/console/discussions/disc-rt-2/resume",
            json={"models": valid_five},
        )
        assert resume_ok.status_code == status.HTTP_200_OK, resume_ok.text
        assert resume_ok.json()["quotaExhaustedRole"] == "c"
        sent_resume = recorded[0][2]
        assert isinstance(sent_resume, dict)
        sent_resume_models = sent_resume["models"]
        assert isinstance(sent_resume_models, dict)
        assert set(sent_resume_models.keys()) == {"a", "moderator", "b", "c", "d"}

        fork_ok = client.post(
            "/diagnostics/console/discussions/disc-rt-2/fork",
            json={
                "upToTurnSeq": 2,
                "branchLabel": "five-seat-branch",
                "models": valid_five,
                "steeringPrompt": None,
            },
        )
        assert fork_ok.status_code == status.HTTP_201_CREATED, fork_ok.text
        sent_fork = recorded[-1][2]
        assert isinstance(sent_fork, dict)
        sent_fork_models = sent_fork["models"]
        assert isinstance(sent_fork_models, dict)
        assert set(sent_fork_models.keys()) == {"a", "moderator", "b", "c", "d"}


def test_roundtable_skill_resolution_and_fork_for_seats_c_d_e_and_assistants(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolve SKILL.md bodies for seats c/d/e and their assistants under canonical seat-3..seat-5 IDs."""
    skills_root = tmp_path / "global_skills"
    for slug in (
        "room-base",
        "seat-c-audit",
        "seat-c-scout",
        "seat-d-check",
        "seat-e-review",
        "seat-e-scout",
        "seat-d-fork-new",
    ):
        write_skill_md(
            skill_dir=skills_root / slug,
            name=f"Skill {slug}",
            description=f"Test skill {slug}",
            body=f"Authoritative body for {slug}.\n",
        )

    recorded: list[tuple[str, str, JsonValue]] = []

    def _parent_participant(*, pid: str, role: str, attached: list[JsonValue]) -> JsonObject:
        return {
            "participantId": pid,
            "displayName": pid,
            "role": role,
            "provider": "codex",
            "modelId": "gpt-6.2-sol",
            "effect": "high",
            "modelHistory": [],
            "personaId": None,
            "personaSnapshot": None,
            "moderatorSystemPromptId": None,
            "moderatorSystemPromptSnapshot": None,
            "attachedSkills": attached,
            "referenceScope": None,
            "assistantCount": 0,
            "assistant": None,
        }

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append((request.method, request.url.path, body))
        if request.method == "POST" and request.url.path == "/v1/discussions":
            assert isinstance(body, dict)
            models = body["models"]
            assert isinstance(models, dict)
            return httpx.Response(
                status.HTTP_201_CREATED,
                json=_roundtable_session_payload(
                    session_id="disc-rt-skills",
                    models=models,
                    round1_mode="parallel",
                ),
            )
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-rt-skills":
            parent_models = _roundtable_models(seat_count=6)
            parent_payload = _roundtable_session_payload(
                session_id="disc-rt-skills",
                models=parent_models,
                round1_mode="parallel",
            )
            parent_payload["spec"] = {
                "specRevision": 1,
                "legacyTriadUpgraded": False,
                "protocolId": "inquiry",
                "contextPreset": "standard",
                "moderatorSystemPrompt": None,
                "participants": [
                    _parent_participant(pid="moderator", role="moderator", attached=[]),
                    _parent_participant(pid="seat-1", role="debater", attached=[]),
                    _parent_participant(pid="seat-2", role="debater", attached=[]),
                    _parent_participant(pid="seat-3", role="debater", attached=["seat-c-audit"]),
                    _parent_participant(pid="seat-4", role="debater", attached=["seat-d-check"]),
                    _parent_participant(pid="seat-5", role="debater", attached=["seat-e-review"]),
                ],
                "referenceScope": None,
                "maxConcurrency": 2,
                "frozenAtMs": 1_700_000_000_000,
                "specSha256": "abc123",
            }
            return httpx.Response(status.HTTP_200_OK, json=parent_payload)
        if request.method == "POST" and request.url.path == "/v1/discussions/disc-rt-skills/fork":
            assert isinstance(body, dict)
            models = body["models"]
            assert isinstance(models, dict)
            return httpx.Response(
                status.HTTP_201_CREATED,
                json=_roundtable_session_payload(
                    session_id="disc-rt-skills-fork",
                    models=models,
                    round1_mode="parallel",
                ),
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
        global_skill_roots=(str(skills_root),),
    ) as client:
        models = _roundtable_models(seat_count=6)
        models["c"] = _seat(
            model_id="claude-opus-5-5",
            label="C",
            provider="claude",
            attached_skills=["$seat-c-audit", "seat-c-audit"],
            assistant_count=1,
            assistant=_assistant_spec(attached_skills=["$seat-c-scout"]),
        )
        models["d"] = _seat(
            model_id="gemini-4-carbon",
            label="D",
            provider="agy",
            attached_skills=["seat-d-check"],
        )
        models["e"] = _seat(
            model_id="gpt-6.2-luna",
            label="E",
            attached_skills=["seat-e-review"],
            assistant_count=2,
            assistant=_assistant_spec(attached_skills=["seat-e-scout"]),
        )
        created = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Six-seat skill scoping",
                "models": models,
                "attachedSkills": ["room-base"],
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert created.status_code == status.HTTP_201_CREATED, created.text
        sent_create = recorded[0][2]
        assert isinstance(sent_create, dict)
        sent_models = sent_create["models"]
        assert isinstance(sent_models, dict)
        assert sent_models["c"]["attachedSkills"] == ["seat-c-audit"]
        assert sent_models["c"]["assistant"]["attachedSkills"] == ["seat-c-scout"]
        sent_instructions = sent_create["skillInstructions"]
        assert isinstance(sent_instructions, list)
        assert [
            (item["participantId"], item["id"])
            for item in sent_instructions
            if isinstance(item, dict)
        ] == [
            (None, "room-base"),
            ("seat-3", "seat-c-audit"),
            ("seat-3:assistant", "seat-c-scout"),
            ("seat-4", "seat-d-check"),
            ("seat-5", "seat-e-review"),
            ("seat-5:assistant", "seat-e-scout"),
        ]

        # Fork preserves unchanged seat-3/seat-4 skills and resolves newly added seat-4 & seat-5:assistant skills.
        fork_models = _roundtable_models(seat_count=6)
        fork_models["c"] = _seat(
            model_id="claude-opus-5-5",
            label="C",
            provider="claude",
            attached_skills=["seat-c-audit"],
        )
        fork_models["d"] = _seat(
            model_id="gemini-4-carbon",
            label="D",
            provider="agy",
            attached_skills=["seat-d-check", "seat-d-fork-new"],
        )
        fork_models["e"] = _seat(
            model_id="gpt-6.2-luna",
            label="E",
            attached_skills=["seat-e-review"],
            assistant_count=1,
            assistant=_assistant_spec(attached_skills=["seat-e-scout"]),
        )
        forked = client.post(
            "/diagnostics/console/discussions/disc-rt-skills/fork",
            json={
                "upToTurnSeq": 2,
                "branchLabel": "rt-skill-fork",
                "models": fork_models,
                "steeringPrompt": None,
            },
        )
        assert forked.status_code == status.HTTP_201_CREATED, forked.text
        sent_fork = recorded[-1][2]
        assert isinstance(sent_fork, dict)
        fork_instructions = sent_fork["skillInstructions"]
        assert isinstance(fork_instructions, list)
        assert [
            (item["participantId"], item["id"])
            for item in fork_instructions
            if isinstance(item, dict)
        ] == [
            ("seat-4", "seat-d-fork-new"),
            ("seat-5:assistant", "seat-e-scout"),
        ]

        # Missing skill on seat e fails closed with 422 before calling Orchestration.
        before_calls = len(recorded)
        bad_models = _roundtable_models(seat_count=6)
        bad_models["e"] = _seat(
            model_id="gpt-6.2-luna",
            label="E",
            attached_skills=["nonexistent-skill-e"],
        )
        missing_res = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Missing seat e skill",
                "models": bad_models,
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert missing_res.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "UnresolvedSkillOrPersona" in missing_res.text
        assert len(recorded) == before_calls


def test_roundtable_pack_persona_schema_decoding_and_role_scopes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Decode 4-to-6-seat persona packs (seats.c..e, packDefaults.round1Mode, seatConfigs.c..e) and reject bad payloads."""
    response_mode = "valid"

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/discussion-personas":
            if response_mode == "bad_round1_mode":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "personas": [
                            {
                                "personaId": "pack-bad-mode",
                                "displayName": "Bad Mode Pack",
                                "description": "",
                                "roleScope": "pack",
                                "categories": ["설계"],
                                "instructions": "",
                                "seats": {
                                    "a": "p-a",
                                    "moderator": "p-m",
                                    "b": "p-b",
                                    "c": "p-c",
                                },
                                "packDefaults": {"round1Mode": "invalid_mode"},
                                "seatConfigs": [],
                                "builtIn": False,
                                "updatedAtMs": 1_700_000_000_000,
                            }
                        ]
                    },
                )
            if response_mode == "empty_seat_c":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "personas": [
                            {
                                "personaId": "pack-empty-c",
                                "displayName": "Empty C Pack",
                                "description": "",
                                "roleScope": "pack",
                                "categories": ["설계"],
                                "instructions": "",
                                "seats": {
                                    "a": "p-a",
                                    "moderator": "p-m",
                                    "b": "p-b",
                                    "c": "",
                                },
                                "builtIn": False,
                                "updatedAtMs": 1_700_000_000_000,
                            }
                        ]
                    },
                )
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "personas": [
                        {
                            "personaId": "seat-c-critic",
                            "displayName": "Seat C Critic",
                            "description": "Targets seat c",
                            "roleScope": "c",
                            "categories": ["검증"],
                            "instructions": "Challenge assumptions.",
                            "seats": None,
                            "builtIn": False,
                            "updatedAtMs": 1_700_000_000_000,
                        },
                        {
                            "personaId": "seat-d-verifier",
                            "displayName": "Seat D Verifier",
                            "description": "Targets seat d",
                            "roleScope": "d",
                            "categories": ["검증"],
                            "instructions": "Verify constraints.",
                            "seats": None,
                            "builtIn": False,
                            "updatedAtMs": 1_700_000_000_001,
                        },
                        {
                            "personaId": "seat-e-synthesizer",
                            "displayName": "Seat E Synthesizer",
                            "description": "Targets seat e",
                            "roleScope": "e",
                            "categories": ["검증"],
                            "instructions": "Check edge conditions.",
                            "seats": None,
                            "builtIn": False,
                            "updatedAtMs": 1_700_000_000_002,
                        },
                        {
                            "personaId": "roundtable-5-perspectives",
                            "displayName": "5인 다자 합동 회의 팩",
                            "description": "도메인 중립 5인 합동 회의",
                            "roleScope": "pack",
                            "categories": ["일반"],
                            "instructions": "각 관점을 대조한다.",
                            "seats": {
                                "a": "p-a",
                                "moderator": "p-m",
                                "b": "p-b",
                                "c": "seat-c-critic",
                                "d": "seat-d-verifier",
                            },
                            "packDefaults": {
                                "moderatorPromptId": "inquiry",
                                "maxRounds": 4,
                                "enableWebSearch": True,
                                "round1Mode": "sequential",
                            },
                            "seatConfigs": [
                                {"seat": "moderator", "personaId": "p-m"},
                                {"seat": "a", "personaId": "p-a"},
                                {"seat": "b", "personaId": "p-b"},
                                {"seat": "c", "personaId": "seat-c-critic", "assistantCount": 1},
                                {"seat": "d", "personaId": "seat-d-verifier"},
                                {"seat": "e", "personaId": "seat-e-synthesizer"},
                            ],
                            "builtIn": True,
                            "updatedAtMs": 1_700_000_000_010,
                        },
                    ]
                },
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        valid_res = client.get("/diagnostics/console/discussion/personas")
        assert valid_res.status_code == status.HTTP_200_OK, valid_res.text
        personas = valid_res.json()["personas"]
        assert [item["roleScope"] for item in personas] == ["c", "d", "e", "pack"]
        pack = personas[3]
        assert pack["seats"] == {
            "a": "p-a",
            "moderator": "p-m",
            "b": "p-b",
            "c": "seat-c-critic",
            "d": "seat-d-verifier",
            "e": None,
            "extraDebaters": [],
        }
        assert pack["packDefaults"] == {
            "moderatorPromptId": "inquiry",
            "maxRounds": 4,
            "enableWebSearch": True,
            "round1Mode": "sequential",
        }
        assert [cfg["seat"] for cfg in pack["seatConfigs"]] == [
            "moderator",
            "a",
            "b",
            "c",
            "d",
            "e",
        ]

        response_mode = "bad_round1_mode"
        bad_mode_res = client.get("/diagnostics/console/discussion/personas")
        assert bad_mode_res.status_code == status.HTTP_502_BAD_GATEWAY

        response_mode = "empty_seat_c"
        empty_c_res = client.get("/diagnostics/console/discussion/personas")
        assert empty_c_res.status_code == status.HTTP_502_BAD_GATEWAY
