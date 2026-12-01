"""Focused v0.2 contract tests for Gateway Discussion BFF (AC01, AC04, AC05, AC06, AC13, AC20, AC24, AC25)."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.gateway_test_builder import GatewayTestClientBuilder


def _build_client(
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    handler: httpx.MockTransport,
    db_name: str,
    global_skill_roots: tuple[str, ...] = (),
    plugin_skill_roots: tuple[str, ...] = (),
) -> TestClient:
    monkeypatch.setenv("GATEWAY_RUNTIME_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", raising=False)
    return (
        GatewayTestClientBuilder()
        .with_database_url(f"sqlite+aiosqlite:///{tmp_path / db_name}")
        .with_alexandria_api_url("http://127.0.0.1:8000")
        .with_global_skill_roots(global_skill_roots)
        .with_plugin_skill_roots(plugin_skill_roots)
        .with_handler(handler.handle_request)
        .build_client()
    )


def _write_skill_md(*, skill_dir: Path, name: str, description: str, body: str) -> None:
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n{body}\n",
        encoding="utf-8",
    )


def _minimal_session_response(*, session_id: str = "disc-v02-1") -> JsonObject:
    return {
        "sessionId": session_id,
        "requestId": "req-v02-1",
        "title": "Macro Rate Path",
        "goal": "Analyze rate path under persistent inflation",
        "presetId": "standard-debate",
        "harnessVersion": "2026.11.2",
        "status": "running",
        "workspaceId": None,
        "workspaceName": None,
        "workspacePath": None,
        "models": {
            "a": {
                "id": "gpt-6.1-terra",
                "label": "Macro A",
                "provider": "codex",
                "modelId": "gpt-6.1-terra",
                "effect": "medium",
            },
            "moderator": {
                "id": "gemini-4-neon",
                "label": "Chair",
                "provider": "agy",
                "modelId": "gemini-4-neon",
                "effect": "high",
            },
            "b": {
                "id": "gpt-6.1-terra",
                "label": "Macro B",
                "provider": "codex",
                "modelId": "gpt-6.1-terra",
                "effect": "medium",
            },
        },
        "attachedSkills": [],
        "enableWebSearch": True,
        "roundCounter": 1,
        "maxRounds": 4,
        "steps": [],
        "activeStep": None,
        "turns": [],
        "liveEvents": [],
        "unavailableMessage": None,
        "stoppedByUser": False,
        "pendingInterventionsCount": 0,
        "favorite": False,
        "revision": 1,
        "startedAtMs": 1_764_374_400_000,
        "stepStartedAtMs": None,
        "createdAtMs": 1_764_374_400_000,
        "updatedAtMs": 1_764_374_400_000,
    }


def _sample_three_debater_participants() -> list[JsonValue]:
    return [
        {
            "participantId": "seat-1",
            "displayName": "Macro Economist",
            "role": "debater",
            "provider": "codex",
            "modelId": "gpt-6.1-terra",
            "effect": "medium",
            "personaId": "macro-analyst",
        },
        {
            "participantId": "seat-2",
            "displayName": "Rates Strategist",
            "role": "debater",
            "provider": "codex",
            "modelId": "gpt-6.1-terra",
            "effect": "medium",
            "personaId": "rates-strategist",
        },
        {
            "participantId": "seat-3",
            "displayName": "Risk Skeptic",
            "role": "debater",
            "provider": "agy",
            "modelId": "gemini-4-hydrogen",
            "effect": "medium",
            "personaId": "risk-skeptic",
        },
        {
            "participantId": "moderator",
            "displayName": "Neutral Chair",
            "role": "moderator",
            "provider": "agy",
            "modelId": "gemini-4-neon",
            "effect": "high",
            "personaId": "neutral-steering-chair",
            "moderatorSystemPromptId": "inquiry",
        },
    ]


def test_ac20_per_seat_workspace_catalog_parity_and_ambiguous_alias_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC05/AC20: Per-seat workspaces do not merge same relativeId; depth-3 roots & ambiguous aliases work."""
    ws_alpha = tmp_path / "ws_alpha"
    ws_beta = tmp_path / "ws_beta"
    plugin_root = tmp_path / "plugin_skills"

    _write_skill_md(
        skill_dir=ws_alpha / ".agents" / "skills" / "domain-check",
        name="Alpha Domain Check",
        description="Alpha workspace rules",
        body="ALPHA_SEAT_ONLY_BODY",
    )
    _write_skill_md(
        skill_dir=ws_beta / ".agents" / "skills" / "domain-check",
        name="Beta Domain Check",
        description="Beta workspace rules",
        body="BETA_SEAT_ONLY_BODY",
    )
    _write_skill_md(
        skill_dir=plugin_root / "macro" / "rates" / "yield-curve",
        name="Yield Curve Lens",
        description="Depth-3 plugin skill",
        body="COMMON_PLUGIN_YIELD_BODY",
    )
    # Create two distinct skills sharing basename alias 'shared-audit' inside ws_alpha.
    _write_skill_md(
        skill_dir=ws_alpha / ".agents" / "skills" / "team-a" / "shared-audit",
        name="Team A Audit",
        description="A",
        body="TEAM_A_AUDIT_BODY",
    )
    _write_skill_md(
        skill_dir=ws_alpha / ".codex" / "skills" / "team-b" / "shared-audit",
        name="Team B Audit",
        description="B",
        body="TEAM_B_AUDIT_BODY",
    )

    mutation_bodies: list[JsonObject] = []

    def orchestration_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/discussions":
            raw_obj: JsonValue = json.loads(request.content.decode("utf-8"))
            if isinstance(raw_obj, dict):
                mutation_bodies.append(raw_obj)
            return httpx.Response(
                status_code=status.HTTP_201_CREATED,
                json=_minimal_session_response(),
            )
        return httpx.Response(status_code=status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    client = _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(orchestration_handler),
        db_name="ac20_per_seat.db",
        plugin_skill_roots=(str(plugin_root),),
    )
    with client:
        roster = _sample_three_debater_participants()
        seat_1 = roster[0]
        seat_2 = roster[1]
        assert isinstance(seat_1, dict) and isinstance(seat_2, dict)
        seat_1["referenceScope"] = {"workspacePath": str(ws_alpha)}
        seat_1["attachedSkills"] = [
            ".agents/skills/domain-check",
            ".agents/skills/team-a/shared-audit",
        ]
        seat_2["referenceScope"] = {"workspacePath": str(ws_beta)}
        seat_2["attachedSkills"] = [".agents/skills/domain-check"]

        ok_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Compare alpha vs beta rate assumptions",
                "participants": roster,
                "attachedSkills": ["macro/rates/yield-curve"],
            },
        )
        assert ok_resp.status_code == status.HTTP_201_CREATED
        assert len(mutation_bodies) == 1
        instructions = mutation_bodies[0].get("skillInstructions")
        assert isinstance(instructions, list) and len(instructions) == 4

        keyed: dict[tuple[JsonValue, JsonValue], str] = {}
        for entry in instructions:
            assert isinstance(entry, dict)
            content_val = entry.get("content")
            assert isinstance(content_val, str)
            keyed[(entry.get("participantId"), entry.get("id"))] = content_val

        assert "COMMON_PLUGIN_YIELD_BODY" in keyed[(None, "macro/rates/yield-curve")]
        assert "ALPHA_SEAT_ONLY_BODY" in keyed[("seat-1", ".agents/skills/domain-check")]
        assert "TEAM_A_AUDIT_BODY" in keyed[("seat-1", ".agents/skills/team-a/shared-audit")]
        assert "BETA_SEAT_ONLY_BODY" in keyed[("seat-2", ".agents/skills/domain-check")]

        # Ambiguous bare alias 'shared-audit' MUST reject fail-closed with 0 new upstream mutations.
        ambig_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Ambiguous alias check",
                "participants": _sample_three_debater_participants(),
                "workspacePath": str(ws_alpha),
                "attachedSkills": ["shared-audit"],
            },
        )
        assert ambig_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "ambiguous" in ambig_resp.text.lower()
        assert len(mutation_bodies) == 1

        # Unresolved skill ID MUST reject fail-closed with 0 new upstream mutations.
        missing_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Missing skill check",
                "participants": _sample_three_debater_participants(),
                "workspacePath": str(ws_alpha),
                "attachedSkills": ["non-existent-skill-xyz"],
            },
        )
        assert missing_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "UnresolvedSkillOrPersona" in missing_resp.text
        assert len(mutation_bodies) == 1


def test_skill_limits_reject_without_silent_truncation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Discussion skill limits (32 count, 16,000 per-skill, 48,000 total) fail-closed without truncation."""
    ws = tmp_path / "ws_limits"
    _write_skill_md(
        skill_dir=ws / ".agents" / "skills" / "oversized-single",
        name="Oversized Single",
        description="Too long",
        body="X" * 16_005,
    )
    for idx in range(4):
        _write_skill_md(
            skill_dir=ws / ".agents" / "skills" / f"chunk-{idx}",
            name=f"Chunk {idx}",
            description="Large valid single skill",
            body="Y" * 13_000,
        )

    upstream_mutations = 0

    def orchestration_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal upstream_mutations
        upstream_mutations += 1
        return httpx.Response(
            status_code=status.HTTP_201_CREATED,
            json=_minimal_session_response(),
        )

    client = _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(orchestration_handler),
        db_name="skill_limits.db",
    )
    with client:
        single_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Single limit",
                "participants": _sample_three_debater_participants(),
                "workspacePath": str(ws),
                "attachedSkills": ["oversized-single"],
            },
        )
        assert single_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "SkillLimitExceeded" in single_resp.text

        total_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Total limit",
                "participants": _sample_three_debater_participants(),
                "workspacePath": str(ws),
                "attachedSkills": ["chunk-0", "chunk-1", "chunk-2", "chunk-3"],
            },
        )
        assert total_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "SkillLimitExceeded" in total_resp.text

        count_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Count limit",
                "participants": _sample_three_debater_participants(),
                "workspacePath": str(ws),
                "attachedSkills": [f"skill-{i}" for i in range(33)],
            },
        )
        assert count_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert upstream_mutations == 0


def test_fork_skill_resolution_inherits_unchanged_and_blocks_unresolved_before_mutation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fork preserves unchanged frozen seat skills and resolves only changed scopes (0 mutations on failure)."""
    ws_fork = tmp_path / "ws_fork"
    _write_skill_md(
        skill_dir=ws_fork / ".agents" / "skills" / "new-seat2-skill",
        name="New Seat 2 Skill",
        description="Freshly attached on Fork",
        body="FRESH_FORK_SEAT2_BODY",
    )

    empty_json_list: list[JsonValue] = []
    parent_session = _minimal_session_response(session_id="disc-parent")
    parent_session["specRevision"] = 1
    parent_session["spec"] = {
        "specRevision": 1,
        "legacyTriadUpgraded": False,
        "protocolId": "inquiry",
        "moderatorSystemPrompt": None,
        "participants": [
            {
                "participantId": "seat-1",
                "displayName": "Macro Economist",
                "role": "debater",
                "provider": "codex",
                "modelId": "gpt-6.1-terra",
                "effect": "medium",
                "modelHistory": empty_json_list,
                "personaId": "macro-analyst",
                "personaSnapshot": None,
                "moderatorSystemPromptId": None,
                "moderatorSystemPromptSnapshot": None,
                # 'frozen-deleted-on-disk' no longer exists on disk; unchanged scope must NOT fail!
                "attachedSkills": ["frozen-deleted-on-disk"],
                "referenceScope": None,
                "assistantCount": 0,
                "assistant": None,
            },
            {
                "participantId": "seat-2",
                "displayName": "Rates Strategist",
                "role": "debater",
                "provider": "codex",
                "modelId": "gpt-6.1-terra",
                "effect": "medium",
                "modelHistory": empty_json_list,
                "personaId": "rates-strategist",
                "personaSnapshot": None,
                "moderatorSystemPromptId": None,
                "moderatorSystemPromptSnapshot": None,
                "attachedSkills": ["old-seat2-skill"],
                "referenceScope": None,
                "assistantCount": 0,
                "assistant": None,
            },
            {
                "participantId": "moderator",
                "displayName": "Neutral Chair",
                "role": "moderator",
                "provider": "agy",
                "modelId": "gemini-4-neon",
                "effect": "high",
                "modelHistory": empty_json_list,
                "personaId": "neutral-steering-chair",
                "personaSnapshot": None,
                "moderatorSystemPromptId": "inquiry",
                "moderatorSystemPromptSnapshot": None,
                "attachedSkills": empty_json_list,
                "referenceScope": None,
                "assistantCount": 0,
                "assistant": None,
            },
        ],
        "referenceScope": None,
        "maxConcurrency": 2,
        "frozenAtMs": 1_764_374_400_000,
        "specSha256": "f" * 64,
    }

    fork_mutations: list[JsonObject] = []

    def orchestration_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-parent":
            return httpx.Response(status_code=status.HTTP_200_OK, json=parent_session)
        if request.method == "POST" and request.url.path == "/v1/discussions/disc-parent/fork":
            raw_obj: JsonValue = json.loads(request.content.decode("utf-8"))
            if isinstance(raw_obj, dict):
                fork_mutations.append(raw_obj)
            child = _minimal_session_response(session_id="disc-child")
            child["parentSessionId"] = "disc-parent"
            child["forkedFromTurnSeq"] = 2
            child["branchLabel"] = "rates-recheck"
            return httpx.Response(status_code=status.HTTP_201_CREATED, json=child)
        return httpx.Response(status_code=status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    client = _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(orchestration_handler),
        db_name="fork_skills.db",
    )
    with client:
        # 1. Unresolved Fork skill on seat-2 MUST fail with 422 and 0 POST /fork mutations.
        bad_fork_participants: list[JsonValue] = [
            {
                "participantId": "seat-1",
                "displayName": "Macro Economist",
                "role": "debater",
                "provider": "codex",
                "modelId": "gpt-6.1-terra",
                "effect": "medium",
                "attachedSkills": ["frozen-deleted-on-disk"],
            },
            {
                "participantId": "seat-2",
                "displayName": "Rates Strategist",
                "role": "debater",
                "provider": "codex",
                "modelId": "gpt-6.1-terra",
                "effect": "medium",
                "referenceScope": {"workspacePath": str(ws_fork)},
                "attachedSkills": ["missing-fork-skill"],
            },
            {
                "participantId": "moderator",
                "displayName": "Neutral Chair",
                "role": "moderator",
                "provider": "agy",
                "modelId": "gemini-4-neon",
                "effect": "high",
                "moderatorSystemPromptId": "inquiry",
            },
        ]
        bad_fork_resp = client.post(
            "/diagnostics/console/discussions/disc-parent/fork",
            json={
                "upToTurnSeq": 2,
                "branchLabel": "bad-branch",
                "participants": bad_fork_participants,
            },
        )
        assert bad_fork_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "UnresolvedSkillOrPersona" in bad_fork_resp.text
        assert fork_mutations == []

        # 2. Valid Fork resolves changed seat-2 skill while leaving unchanged seat-1 to inherit frozen body.
        seat_2_ok = bad_fork_participants[1]
        assert isinstance(seat_2_ok, dict)
        seat_2_ok["attachedSkills"] = ["new-seat2-skill"]
        ok_fork_resp = client.post(
            "/diagnostics/console/discussions/disc-parent/fork",
            json={
                "upToTurnSeq": 2,
                "branchLabel": "rates-recheck",
                "participants": bad_fork_participants,
            },
        )
        assert ok_fork_resp.status_code == status.HTTP_201_CREATED
        assert len(fork_mutations) == 1
        forwarded_insts = fork_mutations[0].get("skillInstructions")
        assert isinstance(forwarded_insts, list) and len(forwarded_insts) == 1
        only_inst = forwarded_insts[0]
        assert isinstance(only_inst, dict)
        assert only_inst.get("participantId") == "seat-2"
        assert only_inst.get("id") == "new-seat2-skill"
        assert "FRESH_FORK_SEAT2_BODY" in str(only_inst.get("content"))


def test_ac01_ac05_ac13_rejects_debater_prompt_roster_and_sub_2n_plus_3_budget(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC01/AC05/AC13: Debaters reject system prompt; roster 2..=8; totalCallBudget enforces >= 2N+3."""
    upstream_calls = 0

    def orchestration_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal upstream_calls
        upstream_calls += 1
        return httpx.Response(status_code=status.HTTP_201_CREATED, json=_minimal_session_response())

    client = _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(orchestration_handler),
        db_name="ac01_ac05_ac13.db",
    )
    with client:
        bad_debater = _sample_three_debater_participants()
        first = bad_debater[0]
        assert isinstance(first, dict)
        first["moderatorSystemPromptId"] = "inquiry"
        resp_sys = client.post(
            "/diagnostics/console/discussions",
            json={"goal": "Test separation", "participants": bad_debater},
        )
        assert resp_sys.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert upstream_calls == 0

        too_few: list[JsonValue] = [
            _sample_three_debater_participants()[0],
            _sample_three_debater_participants()[3],
        ]
        resp_few = client.post(
            "/diagnostics/console/discussions",
            json={"goal": "Test min debaters", "participants": too_few},
        )
        assert resp_few.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert upstream_calls == 0

        # N=3 debaters requires minimum 2*3 + 3 = 9 calls; 8 must be rejected with 0 upstream calls.
        resp_low_budget = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Test 2N+3 budget floor",
                "participants": _sample_three_debater_participants(),
                "totalCallBudget": 8,
            },
        )
        assert resp_low_budget.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert upstream_calls == 0

        resp_min_budget = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Exact 2N+3 budget floor",
                "participants": _sample_three_debater_participants(),
                "totalCallBudget": 9,
            },
        )
        assert resp_min_budget.status_code == status.HTTP_201_CREATED
        assert upstream_calls == 1


def test_intervention_receipt_closed_phase_draft_revision_and_builtin_prompt_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify receipt 3-field preservation/null-normalization, closed phaseKind, ge=1 revision, and prompt collision."""
    prompt_item: JsonObject = {
        "promptId": "inquiry",
        "displayName": "탐구·설명 규약",
        "description": "사실과 가정을 분리합니다.",
        "protocolKind": "inquiry",
        "instructions": "중립적으로 쟁점을 정리하라.",
        "builtIn": True,
        "sha256": "a" * 64,
        "updatedAtMs": 1_764_374_400_000,
    }
    prompt_mutations = 0

    def orchestration_handler(request: httpx.Request) -> httpx.Response:
        nonlocal prompt_mutations
        if request.method == "GET" and request.url.path == "/v1/discussion-moderator-prompts":
            return httpx.Response(status_code=status.HTTP_200_OK, json={"prompts": [prompt_item]})
        if request.method == "POST" and request.url.path == "/v1/discussion-moderator-prompts":
            prompt_mutations += 1
            custom = dict(prompt_item)
            custom["promptId"] = "custom-macro"
            custom["builtIn"] = False
            return httpx.Response(status_code=status.HTTP_201_CREATED, json=custom)
        if (
            request.method == "DELETE"
            and request.url.path == "/v1/discussion-moderator-prompts/custom-macro"
        ):
            prompt_mutations += 1
            return httpx.Response(
                status_code=status.HTTP_200_OK,
                json={"promptId": "custom-macro", "deleted": True},
            )
        if request.method == "GET" and request.url.path == "/v1/discussion-personas":
            return httpx.Response(
                status_code=status.HTTP_200_OK,
                json={
                    "personas": [
                        {
                            "personaId": "legacy-custom",
                            "displayName": "Legacy Persona",
                            "description": "Old format",
                            "roleScope": "any",
                            "instructions": "Analyze carefully.",
                            "seats": None,
                            "builtIn": False,
                            "updatedAtMs": 1_764_374_400_000,
                        }
                    ]
                },
            )
        if (
            request.method == "POST"
            and request.url.path == "/v1/discussions/disc-int-v02/interventions"
        ):
            empty_issues: list[JsonValue] = []
            session = _minimal_session_response(session_id="disc-int-v02")
            session["lastInterventionReceipt"] = {
                "requestId": "req-prem-1",
                "assignedEpoch": 1,
                "disposition": "current_epoch",
                "committedAtMs": 1_764_374_401_000,
                "summaryHeadline": "1차 발제 완료 직후 전제 변경 반영 예정",
                "kind": "premise_override",
                "lifecycle": "accepted",
                "expectedBoundary": "after_phase_1_opening",
            }
            session["stepAttributions"] = [
                {
                    "stepIndex": 0,
                    "stepId": "step-0",
                    "participantId": "seat-1",
                    "phaseId": "epoch1-opening",
                    "phaseKind": "phase_1_opening",
                    "required": True,
                    "parallelGroup": "opening",
                    "baselineId": "base-1",
                    "assignedIssueIds": empty_issues,
                }
            ]
            return httpx.Response(status_code=status.HTTP_200_OK, json=session)
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-bad-receipt":
            bad_session = _minimal_session_response(session_id="disc-bad-receipt")
            bad_session["lastInterventionReceipt"] = {
                "requestId": "req-bad",
                "assignedEpoch": 1,
                "disposition": "current_epoch",
                "committedAtMs": 1_764_374_401_000,
                "summaryHeadline": "손상된 상태",
                "lifecycle": "invalid_lifecycle_state",
            }
            return httpx.Response(status_code=status.HTTP_200_OK, json=bad_session)
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-bad-phase":
            empty_issues = []
            bad_phase = _minimal_session_response(session_id="disc-bad-phase")
            bad_phase["stepAttributions"] = [
                {
                    "stepIndex": 0,
                    "stepId": "step-0",
                    "participantId": "seat-1",
                    "phaseId": "epoch1-opening",
                    "phaseKind": "phase_99_bogus",
                    "required": True,
                    "parallelGroup": None,
                    "baselineId": None,
                    "assignedIssueIds": empty_issues,
                }
            ]
            return httpx.Response(status_code=status.HTTP_200_OK, json=bad_phase)
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-zero-rev":
            zero_rev = _minimal_session_response(session_id="disc-zero-rev")
            zero_rev["finalStances"] = [
                {
                    "participantId": "seat-1",
                    "issueId": "iss-1",
                    "draftRevision": 0,
                    "stance": "support",
                    "conditionOrReason": None,
                    "changedFromOpening": None,
                    "turnSeq": 4,
                }
            ]
            return httpx.Response(status_code=status.HTTP_200_OK, json=zero_rev)
        return httpx.Response(status_code=status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    client = _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(orchestration_handler),
        db_name="receipt_phase_prompts.db",
    )
    with client:
        # 1. Built-in moderator prompt collisions rejected with 422 and 0 upstream mutations.
        for builtin_slug in ("inquiry", "comparison", "ideation", "INQUIRY"):
            collide_upsert = client.post(
                "/diagnostics/console/discussion/moderator-prompts",
                json={
                    "promptId": builtin_slug,
                    "displayName": "충돌 시도",
                    "description": "내장 덮어쓰기 시도",
                    "instructions": "허용 불가",
                },
            )
            assert collide_upsert.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        collide_del = client.delete("/diagnostics/console/discussion/moderator-prompts/comparison")
        assert collide_del.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert prompt_mutations == 0

        # 2. Valid custom moderator prompt CRUD and legacy persona categories fallback.
        create_resp = client.post(
            "/diagnostics/console/discussion/moderator-prompts",
            json={
                "promptId": "custom-macro",
                "displayName": "거시 투자심의 규약",
                "description": "하방 리스크 중심",
                "protocolKind": "custom",
                "instructions": "거시 전제와 반전 조건을 분리하라.",
            },
        )
        assert create_resp.status_code == status.HTTP_201_CREATED
        del_resp = client.delete("/diagnostics/console/discussion/moderator-prompts/custom-macro")
        assert del_resp.status_code == status.HTTP_200_OK
        assert prompt_mutations == 2

        persona_resp = client.get("/diagnostics/console/discussion/personas")
        assert persona_resp.status_code == status.HTTP_200_OK
        assert persona_resp.json()["personas"][0]["categories"] == ["미분류"]

        # 3. Intervention receipt preserves kind/lifecycle/expectedBoundary and closed step phaseKind.
        int_resp = client.post(
            "/diagnostics/console/discussions/disc-int-v02/interventions",
            json={
                "text": "실질금리 상단을 2.5%로 가정 변경",
                "requestId": "req-prem-1",
                "kind": "premise_override",
                "premiseOverrideMode": "after_current_phase",
            },
        )
        assert int_resp.status_code == status.HTTP_200_OK
        receipt = int_resp.json()["lastInterventionReceipt"]
        assert receipt["kind"] == "premise_override"
        assert receipt["lifecycle"] == "accepted"
        assert receipt["expectedBoundary"] == "after_phase_1_opening"
        assert int_resp.json()["stepAttributions"][0]["phaseKind"] == "phase_1_opening"

        # 4. Invalid new enum values or draftRevision=0 are NEVER masked into valid state (fail-closed 502).
        for bad_id in ("disc-bad-receipt", "disc-bad-phase", "disc-zero-rev"):
            bad_read = client.get(f"/diagnostics/console/discussions/{bad_id}")
            assert bad_read.status_code == status.HTTP_502_BAD_GATEWAY, bad_id
