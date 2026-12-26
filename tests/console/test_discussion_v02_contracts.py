"""Focused v0.2 contract tests for Gateway Discussion BFF (AC01, AC04, AC05, AC06, AC13, AC20, AC24, AC25)."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.console.utils.discussion_skill_budget_utils import estimate_tokens_utf8
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    DiscussionBudgetEnum,
    DiscussionContextPresetEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.discussion_test_builder import write_skill_md as _write_skill_md
from tests.shared.gateway_test_builder import GatewayTestClientBuilder


def _build_client(
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    handler: httpx.MockTransport,
    global_skill_roots: tuple[str, ...] = (),
    plugin_skill_roots: tuple[str, ...] = (),
) -> TestClient:
    return (
        GatewayTestClientBuilder()
        .with_local_state(tmp_path, monkeypatch=monkeypatch)
        .with_alexandria_api_url("http://127.0.0.1:8000")
        .with_global_skill_roots(global_skill_roots)
        .with_plugin_skill_roots(plugin_skill_roots)
        .with_handler(handler.handle_request)
        .build_client()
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
            "assistant": None,
            "moderatorSystemPromptId": None,
            "attachedSkills": [],
            "referenceScope": None,
        },
        {
            "participantId": "seat-2",
            "displayName": "Rates Strategist",
            "role": "debater",
            "provider": "codex",
            "modelId": "gpt-6.1-terra",
            "effect": "medium",
            "personaId": "rates-strategist",
            "assistant": None,
            "moderatorSystemPromptId": None,
            "attachedSkills": [],
            "referenceScope": None,
        },
        {
            "participantId": "seat-3",
            "displayName": "Risk Skeptic",
            "role": "debater",
            "provider": "agy",
            "modelId": "gemini-4-hydrogen",
            "effect": "medium",
            "personaId": "risk-skeptic",
            "assistant": None,
            "attachedSkills": [],
            "moderatorSystemPromptId": None,
            "referenceScope": None,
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
            "assistant": None,
            "attachedSkills": [],
            "referenceScope": None,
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
        plugin_skill_roots=(str(plugin_root),),
    )
    with client:
        roster = _sample_three_debater_participants()
        seat_1 = roster[0]
        seat_2 = roster[1]
        assert isinstance(seat_1, dict) and isinstance(seat_2, dict)
        seat_1["referenceScope"] = {
            "workspaceId": None,
            "workspaceName": None,
            "workspacePath": str(ws_alpha),
        }
        seat_1["attachedSkills"] = [
            ".agents/skills/domain-check",
            ".agents/skills/team-a/shared-audit",
        ]
        seat_2["referenceScope"] = {
            "workspaceId": None,
            "workspaceName": None,
            "workspacePath": str(ws_beta),
        }
        seat_2["attachedSkills"] = [".agents/skills/domain-check"]

        ok_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Compare alpha vs beta rate assumptions",
                "participants": roster,
                "attachedSkills": ["macro/rates/yield-curve"],
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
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
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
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
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
            },
        )
        assert missing_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "UnresolvedSkillOrPersona" in missing_resp.text
        assert len(mutation_bodies) == 1


def test_skill_limits_reject_without_silent_truncation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify UTF-8 token estimator vectors, deduplicated skill budgets, and standard vs deep caps."""
    golden_vectors: tuple[tuple[str, int], ...] = (
        ("", 0),
        ("a", 1),
        ("abcd", 2),
        ("가나다", 3),
        ("Hello 토론 123", 6),
    )
    for sample_text, expected_tokens in golden_vectors:
        assert estimate_tokens_utf8(text=sample_text) == expected_tokens

    assert int(DiscussionBudgetEnum.MAX_EXCHANGE_REQUEST_BYTES) == 4 * 1024 * 1024
    assert int(DiscussionBudgetEnum.MAX_SKILL_INSTRUCTION_TOKENS) == 16_000
    assert int(DiscussionBudgetEnum.STANDARD_SEAT_SKILL_TOKENS) == 24_000
    assert int(DiscussionBudgetEnum.DEEP_SEAT_SKILL_TOKENS) == 48_000
    assert int(DiscussionBudgetEnum.STANDARD_TOTAL_UNIQUE_SKILL_TOKENS) == 96_000
    assert int(DiscussionBudgetEnum.DEEP_TOTAL_UNIQUE_SKILL_TOKENS) == 160_000

    ws = tmp_path / "ws_limits"
    # Exceeds 16,000-token (48,000 UTF-8 byte) per-skill cap.
    _write_skill_md(
        skill_dir=ws / ".agents" / "skills" / "oversized-single",
        name="Oversized Single",
        description="Too long",
        body="X" * 48_100,
    )
    # ~14,000 tokens each (~42,000 UTF-8 bytes) — valid individually (<= 16k).
    _write_skill_md(
        skill_dir=ws / ".agents" / "skills" / "dev-skill-guide-pack",
        name="Dev Skill Guide Pack",
        description="Large shared pack",
        body="D" * 41_900,
    )
    _write_skill_md(
        skill_dir=ws / ".agents" / "skills" / "seat-extra-pack",
        name="Seat Extra Pack",
        description="Second large pack pushing combined seat total to ~28k tok",
        body="E" * 41_900,
    )
    # Two ~11,500-token packs (~34,500 B each => 23k tok/seat <= 24k standard; 32 bindings > 1 MiB wire).
    _write_skill_md(
        skill_dir=ws / ".agents" / "skills" / "shared-wire-a",
        name="Shared Wire A",
        description="Shared wire pack A",
        body="W" * 34_400,
    )
    _write_skill_md(
        skill_dir=ws / ".agents" / "skills" / "shared-wire-b",
        name="Shared Wire B",
        description="Shared wire pack B",
        body="Z" * 34_400,
    )
    # 8 distinct ~13,000-token skills (~39,000 bytes each => ~104,000 unique tok > 96k standard).
    for idx in range(8):
        _write_skill_md(
            skill_dir=ws / ".agents" / "skills" / f"unique-pack-{idx}",
            name=f"Unique Pack {idx}",
            description="Distinct per-scope pack",
            body=chr(ord("A") + idx) * 38_900,
        )

    sent_bodies: list[JsonObject] = []
    sent_wire_lengths: list[int] = []

    def orchestration_handler(request: httpx.Request) -> httpx.Response:
        sent_wire_lengths.append(len(request.content))
        raw_obj: JsonValue = json.loads(request.content.decode("utf-8"))
        if isinstance(raw_obj, dict):
            sent_bodies.append(raw_obj)
            response_payload = _minimal_session_response()
            if isinstance(raw_obj.get("contextPreset"), str):
                response_payload["contextPreset"] = raw_obj["contextPreset"]
            return httpx.Response(status_code=status.HTTP_201_CREATED, json=response_payload)
        return httpx.Response(status_code=status.HTTP_201_CREATED, json=_minimal_session_response())

    client = _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(orchestration_handler),
    )
    with client:
        # 1. Single skill > 16,000 tokens fails closed with 0 upstream mutations.
        single_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Single limit",
                "participants": _sample_three_debater_participants(),
                "workspacePath": str(ws),
                "attachedSkills": ["oversized-single"],
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
            },
        )
        assert single_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "SkillLimitExceeded" in single_resp.text
        assert "16000-token per-skill limit" in single_resp.text

        # 2. > 32 attached skill entries fails closed.
        count_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Count limit",
                "participants": _sample_three_debater_participants(),
                "workspacePath": str(ws),
                "attachedSkills": [f"skill-{i}" for i in range(33)],
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
            },
        )
        assert count_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert sent_bodies == []

        # 3. Same ~14k-tok skill pack attached to Room + Moderator + Seat A + Seat B + Assistants
        #    SUCCEEDS under default standard preset (deduplicated per-seat & session-wide).
        shared_models: JsonObject = {
            "a": {
                "id": "gpt-6.2-sol",
                "label": "A",
                "provider": "codex",
                "modelId": "gpt-6.2-sol",
                "effect": "high",
                "attachedSkills": ["dev-skill-guide-pack"],
                "assistantCount": 2,
                "assistant": {
                    "id": "gpt-6-luna",
                    "label": "Luna",
                    "provider": "codex",
                    "modelId": "gpt-6-luna",
                    "effect": "medium",
                    "attachedSkills": ["dev-skill-guide-pack"],
                },
            },
            "moderator": {
                "id": "gpt-6.2-astra",
                "label": "Mod",
                "provider": "codex",
                "modelId": "gpt-6.2-astra",
                "effect": "high",
                "attachedSkills": ["dev-skill-guide-pack"],
                "assistant": None,
            },
            "b": {
                "id": "gemini-4-hydrogen",
                "label": "B",
                "provider": "agy",
                "modelId": "gemini-4-hydrogen",
                "effect": "high",
                "attachedSkills": ["dev-skill-guide-pack"],
                "assistantCount": 1,
                "assistant": {
                    "id": "gemini-4-neon",
                    "label": "Neon",
                    "provider": "agy",
                    "modelId": "gemini-4-neon",
                    "effect": "high",
                    "attachedSkills": ["dev-skill-guide-pack"],
                },
            },
        }
        dedup_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Deduplicated shared pack across room, seats, and assistants",
                "models": shared_models,
                "workspacePath": str(ws),
                "attachedSkills": ["dev-skill-guide-pack"],
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
            },
        )
        assert dedup_resp.status_code == status.HTTP_201_CREATED, dedup_resp.text
        assert dedup_resp.json()["contextPreset"] == DiscussionContextPresetEnum.STANDARD.value
        assert len(sent_bodies) == 1

        # 4. Per-seat union exceeding 24,000 tok fails in standard, succeeds in deep (48,000 tok).
        seat_overflow_roster = _sample_three_debater_participants()
        seat_1 = seat_overflow_roster[0]
        assert isinstance(seat_1, dict)
        seat_1["attachedSkills"] = ["seat-extra-pack"]
        seat_std_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Seat exceeds standard 24k cap",
                "participants": seat_overflow_roster,
                "workspacePath": str(ws),
                "attachedSkills": ["dev-skill-guide-pack"],
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
            },
        )
        assert seat_std_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "SkillLimitExceeded" in seat_std_resp.text
        assert "seat 'seat-1'" in seat_std_resp.text
        assert "24000" in seat_std_resp.text
        assert len(sent_bodies) == 1

        seat_deep_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Seat succeeds under deep 48k cap",
                "contextPreset": "deep",
                "participants": seat_overflow_roster,
                "workspacePath": str(ws),
                "attachedSkills": ["dev-skill-guide-pack"],
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
            },
        )
        assert seat_deep_resp.status_code == status.HTTP_201_CREATED, seat_deep_resp.text
        assert seat_deep_resp.json()["contextPreset"] == DiscussionContextPresetEnum.DEEP.value
        assert sent_bodies[-1].get("contextPreset") == "deep"

        # 5. Assistant scope union exceeding 24,000 tok fails naming 'seat-1:assistant', succeeds in deep.
        asst_roster = _sample_three_debater_participants()
        asst_seat_1 = asst_roster[0]
        assert isinstance(asst_seat_1, dict)
        asst_seat_1["assistantCount"] = 1
        asst_seat_1["assistant"] = {
            "id": "gpt-6-luna",
            "label": "Luna",
            "provider": "codex",
            "modelId": "gpt-6-luna",
            "effect": "medium",
            "attachedSkills": ["seat-extra-pack"],
        }
        asst_std_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Assistant exceeds standard 24k cap",
                "participants": asst_roster,
                "workspacePath": str(ws),
                "attachedSkills": ["dev-skill-guide-pack"],
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
            },
        )
        assert asst_std_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "SkillLimitExceeded" in asst_std_resp.text
        assert "'seat-1:assistant'" in asst_std_resp.text

        asst_deep_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Assistant succeeds in deep",
                "contextPreset": "deep",
                "participants": asst_roster,
                "workspacePath": str(ws),
                "attachedSkills": ["dev-skill-guide-pack"],
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
            },
        )
        assert asst_deep_resp.status_code == status.HTTP_201_CREATED, asst_deep_resp.text

        # 6. Session-wide unique skill cap (>96k tok in standard, <=160k tok in deep).
        unique_roster: list[JsonValue] = [
            {
                "participantId": f"seat-{idx + 1}",
                "displayName": f"Debater {idx + 1}",
                "role": "debater",
                "provider": "codex",
                "modelId": "gpt-6.1-terra",
                "effect": "medium",
                "attachedSkills": [f"unique-pack-{idx}"],
                "assistantCount": 1 if idx < 3 else 0,
                "assistant": (
                    {
                        "id": "gpt-6-luna",
                        "label": "Luna",
                        "provider": "codex",
                        "modelId": "gpt-6-luna",
                        "effect": "medium",
                        "attachedSkills": [f"unique-pack-{idx + 5}"],
                    }
                    if idx < 3
                    else None
                ),
                "personaId": None,
                "moderatorSystemPromptId": None,
                "referenceScope": None,
            }
            for idx in range(5)
        ]
        unique_roster.append(
            {
                "participantId": "moderator",
                "displayName": "Chair",
                "role": "moderator",
                "provider": "agy",
                "modelId": "gemini-4-neon",
                "effect": "high",
                "personaId": None,
                "moderatorSystemPromptId": None,
                "attachedSkills": [],
                "referenceScope": None,
                "assistant": None,
            }
        )
        before_session_cap = len(sent_bodies)
        unique_std_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Session unique exceeds 96k standard cap",
                "participants": unique_roster,
                "workspacePath": str(ws),
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
            },
        )
        assert unique_std_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "SkillLimitExceeded" in unique_std_resp.text
        assert "96000-token session limit" in unique_std_resp.text
        assert len(sent_bodies) == before_session_cap

        unique_deep_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Session unique succeeds under 160k deep cap",
                "contextPreset": "deep",
                "participants": unique_roster,
                "workspacePath": str(ws),
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
            },
        )
        assert unique_deep_resp.status_code == status.HTTP_201_CREATED, unique_deep_resp.text

        # 7. Valid 32-binding multi-party dedup payload exceeding old 1 MiB limit succeeds under 4 MiB cap.
        large_wire_roster: list[JsonValue] = [
            {
                "participantId": f"seat-{idx + 1}",
                "displayName": f"Debater {idx + 1}",
                "role": "debater",
                "provider": "codex",
                "modelId": "gpt-6.1-terra",
                "effect": "medium",
                "attachedSkills": ["shared-wire-a", "shared-wire-b"],
                "assistantCount": 1,
                "assistant": {
                    "id": "gpt-6-luna",
                    "label": "Luna",
                    "provider": "codex",
                    "modelId": "gpt-6-luna",
                    "effect": "medium",
                    "attachedSkills": ["shared-wire-a", "shared-wire-b"],
                },
                "personaId": None,
                "moderatorSystemPromptId": None,
                "referenceScope": None,
            }
            for idx in range(8)
        ]
        large_wire_roster.append(
            {
                "participantId": "moderator",
                "displayName": "Chair",
                "role": "moderator",
                "provider": "agy",
                "modelId": "gemini-4-neon",
                "effect": "high",
                "personaId": None,
                "moderatorSystemPromptId": None,
                "attachedSkills": [],
                "referenceScope": None,
                "assistant": None,
            }
        )
        large_wire_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "32 deduplicated bindings exceeding 1 MiB wire bytes succeed under 4 MiB cap",
                "participants": large_wire_roster,
                "workspacePath": str(ws),
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
            },
        )
        assert large_wire_resp.status_code == status.HTTP_201_CREATED, large_wire_resp.text
        assert sent_wire_lengths[-1] > 1_048_576


def test_context_preset_wire_normalization_fail_closed_and_fork_budget(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify contextPreset defaults to standard on legacy readback, rejects invalid wire values, and governs Fork."""
    ws_fork = tmp_path / "ws_preset_fork"
    _write_skill_md(
        skill_dir=ws_fork / ".agents" / "skills" / "fork-pack-a",
        name="Fork Pack A",
        description="First 14k pack",
        body="A" * 41_900,
    )
    _write_skill_md(
        skill_dir=ws_fork / ".agents" / "skills" / "fork-pack-b",
        name="Fork Pack B",
        description="Second 14k pack",
        body="B" * 41_900,
    )

    fork_bodies: list[JsonObject] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/discussions":
            legacy_summary: JsonObject = {
                "sessionId": "disc-legacy-sum",
                "title": "Legacy Summary",
                "goal": "Goal",
                "presetId": "standard-debate",
                "status": "completed",
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
                "models": _minimal_session_response()["models"],
                "attachedSkills": [],
                "roundCounter": 2,
                "maxRounds": 4,
                "turnCount": 4,
                "unavailableMessage": None,
                "stoppedByUser": False,
                "favorite": False,
                "revision": 2,
                "startedAtMs": 1_764_374_400_000,
                "stepStartedAtMs": None,
                "createdAtMs": 1_764_374_400_000,
                "updatedAtMs": 1_764_374_400_000,
            }
            deep_summary = dict(legacy_summary)
            deep_summary["sessionId"] = "disc-deep-sum"
            deep_summary["contextPreset"] = "deep"
            return httpx.Response(
                status_code=status.HTTP_200_OK,
                json={"sessions": [legacy_summary, deep_summary]},
            )
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-bad-preset":
            bad_payload = _minimal_session_response(session_id="disc-bad-preset")
            bad_payload["contextPreset"] = "ultra"
            return httpx.Response(status_code=status.HTTP_200_OK, json=bad_payload)
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-parent-std":
            parent_payload = _minimal_session_response(session_id="disc-parent-std")
            parent_payload["specRevision"] = 1
            parent_payload["spec"] = {
                "specRevision": 1,
                "legacyTriadUpgraded": False,
                "protocolId": "inquiry",
                "moderatorSystemPrompt": None,
                "participants": [],
                "referenceScope": None,
                "maxConcurrency": 2,
                "frozenAtMs": 1_764_374_400_000,
                "specSha256": "a" * 64,
            }
            return httpx.Response(status_code=status.HTTP_200_OK, json=parent_payload)
        if request.method == "POST" and request.url.path == "/v1/discussions/disc-parent-std/fork":
            raw_obj: JsonValue = json.loads(request.content.decode("utf-8"))
            if isinstance(raw_obj, dict):
                fork_bodies.append(raw_obj)
            child = _minimal_session_response(session_id="disc-child-deep")
            child["contextPreset"] = "deep"
            return httpx.Response(status_code=status.HTTP_201_CREATED, json=child)
        return httpx.Response(status_code=status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handler),
    ) as client:
        # 1. List summaries normalize omitted contextPreset -> 'standard' and preserve 'deep'.
        list_resp = client.get("/diagnostics/console/discussions")
        assert list_resp.status_code == status.HTTP_200_OK, list_resp.text
        sessions = list_resp.json()["sessions"]
        assert [item["contextPreset"] for item in sessions] == ["standard", "deep"]

        # 2. Parent session with omitted contextPreset normalizes both root & spec -> 'standard'.
        read_resp = client.get("/diagnostics/console/discussions/disc-parent-std")
        assert read_resp.status_code == status.HTTP_200_OK, read_resp.text
        assert read_resp.json()["contextPreset"] == "standard"
        assert read_resp.json()["spec"]["contextPreset"] == "standard"

        # 3. Invalid upstream contextPreset fails closed with 502 (never silently coerced).
        bad_upstream = client.get("/diagnostics/console/discussions/disc-bad-preset")
        assert bad_upstream.status_code == status.HTTP_502_BAD_GATEWAY

        # 4. Invalid client contextPreset fails with 422.
        bad_client = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Invalid preset",
                "contextPreset": "ultra",
                "participants": _sample_three_debater_participants(),
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert bad_client.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        # 5. Fork with ~28k combined room skills fails under inherited standard, succeeds with deep.
        fork_std_fail = client.post(
            "/diagnostics/console/discussions/disc-parent-std/fork",
            json={
                "upToTurnSeq": 1,
                "branchLabel": "std-overflow",
                "workspacePath": str(ws_fork),
                "attachedSkills": ["fork-pack-a", "fork-pack-b"],
                "models": None,
                "steeringPrompt": None,
            },
        )
        assert fork_std_fail.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "SkillLimitExceeded" in fork_std_fail.text
        assert fork_bodies == []

        fork_deep_ok = client.post(
            "/diagnostics/console/discussions/disc-parent-std/fork",
            json={
                "upToTurnSeq": 1,
                "branchLabel": "deep-branch",
                "contextPreset": "deep",
                "workspacePath": str(ws_fork),
                "attachedSkills": ["fork-pack-a", "fork-pack-b"],
                "models": None,
                "steeringPrompt": None,
            },
        )
        assert fork_deep_ok.status_code == status.HTTP_201_CREATED, fork_deep_ok.text
        assert fork_deep_ok.json()["contextPreset"] == "deep"
        assert len(fork_bodies) == 1
        assert fork_bodies[0].get("contextPreset") == "deep"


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
                "assistant": None,
                "moderatorSystemPromptId": None,
                "personaId": None,
                "referenceScope": None,
            },
            {
                "participantId": "seat-2",
                "displayName": "Rates Strategist",
                "role": "debater",
                "provider": "codex",
                "modelId": "gpt-6.1-terra",
                "effect": "medium",
                "referenceScope": {
                    "workspacePath": str(ws_fork),
                    "workspaceId": None,
                    "workspaceName": None,
                },
                "attachedSkills": ["missing-fork-skill"],
                "assistant": None,
                "moderatorSystemPromptId": None,
                "personaId": None,
            },
            {
                "participantId": "moderator",
                "displayName": "Neutral Chair",
                "role": "moderator",
                "provider": "agy",
                "modelId": "gemini-4-neon",
                "effect": "high",
                "moderatorSystemPromptId": "inquiry",
                "assistant": None,
                "attachedSkills": [],
                "personaId": None,
                "referenceScope": None,
            },
        ]
        bad_fork_resp = client.post(
            "/diagnostics/console/discussions/disc-parent/fork",
            json={
                "upToTurnSeq": 2,
                "branchLabel": "bad-branch",
                "participants": bad_fork_participants,
                "models": None,
                "steeringPrompt": None,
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
                "models": None,
                "steeringPrompt": None,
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
    )
    with client:
        bad_debater = _sample_three_debater_participants()
        first = bad_debater[0]
        assert isinstance(first, dict)
        first["moderatorSystemPromptId"] = "inquiry"
        resp_sys = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Test separation",
                "participants": bad_debater,
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert resp_sys.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert upstream_calls == 0

        too_few: list[JsonValue] = [
            _sample_three_debater_participants()[0],
            _sample_three_debater_participants()[3],
        ]
        resp_few = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Test min debaters",
                "participants": too_few,
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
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
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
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
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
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
                    "protocolKind": None,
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


def test_per_assistant_skills_validation_catalog_resolution_and_legacy_readback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolve assistant.attachedSkills alongside seat skills and normalize legacy responses."""
    global_skills = tmp_path / "global_skills"
    _write_skill_md(
        skill_dir=global_skills / "counterexample",
        name="Counterexample",
        description="Debater counterexample rules",
        body="DEBATER_COUNTEREXAMPLE_ONLY_BODY",
    )
    _write_skill_md(
        skill_dir=global_skills / "source-check",
        name="Source Check",
        description="Assistant source verification rules",
        body="ASSISTANT_SOURCE_CHECK_ONLY_BODY",
    )
    recorded: list[tuple[str, str, JsonValue]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body: JsonValue = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append((request.method, request.url.path, body))
        if request.method == "POST" and request.url.path == "/v1/discussions":
            resp = _minimal_session_response(session_id="disc-asst-skills")
            if isinstance(body, dict) and isinstance(body.get("models"), dict):
                resp["models"] = body["models"]
            return httpx.Response(status.HTTP_201_CREATED, json=resp)
        if request.method == "GET" and request.url.path == "/v1/discussions/disc-legacy-assistant":
            legacy = _minimal_session_response(session_id="disc-legacy-assistant")
            models_obj = legacy["models"]
            assert isinstance(models_obj, dict)
            seat_a = models_obj["a"]
            assert isinstance(seat_a, dict)
            seat_a["assistantCount"] = 1
            seat_a["assistant"] = {
                "id": "gpt-6-luna",
                "label": "GPT-6 Luna",
                "provider": "codex",
                "modelId": "gpt-6-luna",
                "effect": "medium",
            }
            legacy_spec: JsonObject = {
                "specRevision": 1,
                "legacyTriadUpgraded": False,
                "protocolId": "inquiry",
                "moderatorSystemPrompt": None,
                "participants": [
                    {
                        "participantId": "seat-1",
                        "displayName": "A",
                        "role": "debater",
                        "provider": "codex",
                        "modelId": "gpt-6.1-terra",
                        "effect": "medium",
                        "modelHistory": [],
                        "personaId": None,
                        "personaSnapshot": None,
                        "moderatorSystemPromptId": None,
                        "moderatorSystemPromptSnapshot": None,
                        "attachedSkills": [],
                        "referenceScope": None,
                        "assistantCount": 1,
                        "assistant": {
                            "id": "gpt-6-luna",
                            "label": "GPT-6 Luna",
                            "provider": "codex",
                            "modelId": "gpt-6-luna",
                            "effect": "medium",
                        },
                    }
                ],
                "referenceScope": None,
                "maxConcurrency": 2,
                "frozenAtMs": 1_764_374_400_000,
                "specSha256": "abc123",
            }
            legacy["spec"] = legacy_spec
            return httpx.Response(status.HTTP_200_OK, json=legacy)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
        global_skill_roots=(str(global_skills),),
    ) as client:
        # 1. Multi-party create resolves both seat and assistant skills with dedup & $-stripping.
        participants = _sample_three_debater_participants()
        seat_1 = participants[0]
        assert isinstance(seat_1, dict)
        seat_1["attachedSkills"] = ["counterexample"]
        seat_1["assistantCount"] = 2
        seat_1["assistant"] = {
            "id": "gpt-6-luna",
            "label": "GPT-6 Luna",
            "provider": "codex",
            "modelId": "gpt-6-luna",
            "effect": "medium",
            "attachedSkills": [" $source-check ", "source-check", "counterexample"],
        }
        mp_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Verify assistant skill isolation",
                "participants": participants,
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert mp_resp.status_code == status.HTTP_201_CREATED, mp_resp.text
        sent_mp = recorded[-1][2]
        assert isinstance(sent_mp, dict)
        sent_participants = sent_mp["participants"]
        assert isinstance(sent_participants, list)
        sent_seat_1 = sent_participants[0]
        assert isinstance(sent_seat_1, dict)
        sent_assistant = sent_seat_1["assistant"]
        assert isinstance(sent_assistant, dict)
        assert sent_assistant["attachedSkills"] == ["source-check", "counterexample"]
        sent_instructions = sent_mp["skillInstructions"]
        assert isinstance(sent_instructions, list)
        resolved_pairs = [
            (entry["participantId"], entry["id"])
            for entry in sent_instructions
            if isinstance(entry, dict)
        ]
        assert resolved_pairs == [
            ("seat-1", "counterexample"),
            ("seat-1:assistant", "source-check"),
            ("seat-1:assistant", "counterexample"),
        ]
        bodies_by_pair = {
            (entry["participantId"], entry["id"]): entry["content"]
            for entry in sent_instructions
            if isinstance(entry, dict)
        }
        assert "DEBATER_COUNTEREXAMPLE_ONLY_BODY" in str(
            bodies_by_pair[("seat-1", "counterexample")]
        )
        assert "ASSISTANT_SOURCE_CHECK_ONLY_BODY" in str(
            bodies_by_pair[("seat-1:assistant", "source-check")]
        )
        assert "DEBATER_COUNTEREXAMPLE_ONLY_BODY" in str(
            bodies_by_pair[("seat-1:assistant", "counterexample")]
        )

        # 2. Legacy 3-seat models resolves models.a.assistant.attachedSkills under seat-1:assistant.
        legacy_models: JsonObject = {
            "a": {
                "id": "gpt-6.2-sol",
                "label": "A",
                "provider": "codex",
                "modelId": "gpt-6.2-sol",
                "effect": "high",
                "assistantCount": 1,
                "assistant": {
                    "id": "gemini-4-neon",
                    "label": "Gemini 4 Neon",
                    "provider": "agy",
                    "modelId": "gemini-4-neon",
                    "effect": "high",
                    "attachedSkills": ["$source-check"],
                },
            },
            "moderator": {
                "id": "gpt-6.2-astra",
                "label": "Mod",
                "provider": "codex",
                "modelId": "gpt-6.2-astra",
                "effect": "high",
                "assistant": None,
            },
            "b": {
                "id": "gemini-4-hydrogen",
                "label": "B",
                "provider": "agy",
                "modelId": "gemini-4-hydrogen",
                "effect": "high",
                "assistant": None,
            },
        }
        legacy_create = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Legacy models assistant skill",
                "models": legacy_models,
                "requestId": None,
                "presetId": None,
                "maxRounds": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert legacy_create.status_code == status.HTTP_201_CREATED, legacy_create.text
        sent_legacy = recorded[-1][2]
        assert isinstance(sent_legacy, dict)
        sent_models = sent_legacy["models"]
        assert isinstance(sent_models, dict)
        sent_a = sent_models["a"]
        assert isinstance(sent_a, dict)
        sent_a_asst = sent_a["assistant"]
        assert isinstance(sent_a_asst, dict)
        assert sent_a_asst["attachedSkills"] == ["source-check"]
        legacy_instructions = sent_legacy["skillInstructions"]
        assert isinstance(legacy_instructions, list)
        assert [
            (entry["participantId"], entry["id"])
            for entry in legacy_instructions
            if isinstance(entry, dict)
        ] == [("seat-1:assistant", "source-check")]

        # 3. Reject invalid/unresolved/oversized assistant skill IDs pre-call with HTTP 422.
        before_calls = len(recorded)
        for bad_skill in ("", "   ", "$", "bad\nctrl", "x" * 201, "nonexistent-skill"):
            bad_participants = _sample_three_debater_participants()
            bad_seat = bad_participants[0]
            assert isinstance(bad_seat, dict)
            bad_seat["assistantCount"] = 1
            bad_seat["assistant"] = {
                "id": "gpt-6-luna",
                "label": "GPT-6 Luna",
                "provider": "codex",
                "modelId": "gpt-6-luna",
                "effect": "medium",
                "attachedSkills": [bad_skill],
            }
            bad_res = client.post(
                "/diagnostics/console/discussions",
                json={
                    "goal": "Reject bad assistant skill",
                    "participants": bad_participants,
                    "maxRounds": None,
                    "models": None,
                    "presetId": None,
                    "requestId": None,
                    "workspaceId": None,
                    "workspaceName": None,
                    "workspacePath": None,
                },
            )
            assert bad_res.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, bad_skill
        assert len(recorded) == before_calls

        # 4. Legacy session readback without assistant.attachedSkills normalizes losslessly to [].
        read_legacy = client.get("/diagnostics/console/discussions/disc-legacy-assistant")
        assert read_legacy.status_code == status.HTTP_200_OK, read_legacy.text
        read_json = read_legacy.json()
        assert read_json["models"]["a"]["assistant"]["attachedSkills"] == []
        assert read_json["spec"]["participants"][0]["assistant"]["attachedSkills"] == []


def test_multiparty_assistant_delegates_pool_to_orchestration_and_blocks_retired(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forward a dynamic 7th assistant model to Orchestration, pass through 400, and reject retired."""
    forwarded_models: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/discussions":
            body: JsonValue = json.loads(request.content.decode("utf-8"))
            assert isinstance(body, dict)
            parts = body.get("participants")
            assert isinstance(parts, list)
            seat_0 = parts[0]
            assert isinstance(seat_0, dict)
            asst = seat_0.get("assistant")
            assert isinstance(asst, dict)
            model_id = str(asst.get("modelId", ""))
            forwarded_models.append(model_id)
            if model_id == "gpt-6.2-sol":
                return httpx.Response(
                    status.HTTP_400_BAD_REQUEST,
                    json={
                        "code": "INVALID_DISCUSSION_INPUT",
                        "message": "Assistant model 'gpt-6.2-sol' is not in models.toml assistant pool",
                        "retryable": False,
                    },
                )
            return httpx.Response(
                status.HTTP_201_CREATED,
                json=_minimal_session_response(session_id="disc-7th-assistant"),
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        # 1. Dynamic 7th assistant model passes Gateway cleanly to Orchestration.
        seventh_participants = _sample_three_debater_participants()
        seat_0 = seventh_participants[0]
        assert isinstance(seat_0, dict)
        seat_0["assistantCount"] = 1
        seat_0["assistant"] = {
            "id": "gemini-5-xenon",
            "label": "Gemini 5 Xenon",
            "provider": "agy",
            "modelId": "gemini-5-xenon",
            "effect": "deep",
        }
        ok_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "7th assistant model from models.toml",
                "participants": seventh_participants,
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert ok_resp.status_code == status.HTTP_201_CREATED, ok_resp.text
        assert forwarded_models == ["gemini-5-xenon"]

        # 2. Orchestration 400 INVALID_DISCUSSION_INPUT passes through intact.
        seat_0["assistant"] = {
            "id": "gpt-6.2-sol",
            "label": "GPT-6.2 Sol",
            "provider": "codex",
            "modelId": "gpt-6.2-sol",
            "effect": "high",
        }
        err_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Orchestration rejects non-pool assistant",
                "participants": seventh_participants,
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert err_resp.status_code == status.HTTP_400_BAD_REQUEST, err_resp.text
        assert err_resp.json()["code"] == "INVALID_DISCUSSION_INPUT"
        assert forwarded_models == ["gemini-5-xenon", "gpt-6.2-sol"]

        # 3. Retired assistant modelId is still blocked pre-upstream with 422 and 0 upstream calls.
        seat_0["assistant"] = {
            "id": "custom-alias",
            "label": "Retired Alias",
            "provider": "codex",
            "modelId": "gpt-5.6-sol:deep",
            "effect": "deep",
        }
        retired_resp = client.post(
            "/diagnostics/console/discussions",
            json={
                "goal": "Block retired assistant modelId",
                "participants": seventh_participants,
                "maxRounds": None,
                "models": None,
                "presetId": None,
                "requestId": None,
                "workspaceId": None,
                "workspaceName": None,
                "workspacePath": None,
            },
        )
        assert retired_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, retired_resp.text
        assert forwarded_models == ["gemini-5-xenon", "gpt-6.2-sol"]
