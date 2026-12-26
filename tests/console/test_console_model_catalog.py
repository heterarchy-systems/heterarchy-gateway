"""Contract tests for Console BFF GET /diagnostics/console/model-catalog."""

import copy
import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.console.schema.model_catalog.console_model_catalog_schema import ModelCatalogResponse
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.utils.model_policy import is_retired_model, normalize_model_identity
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

type CatalogMutator = Callable[[JsonObject], None]


def _build_client(
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    handler: httpx.MockTransport,
) -> TestClient:
    return (
        GatewayTestClientBuilder()
        .with_local_state(tmp_path, monkeypatch=monkeypatch)
        .with_handler(handler.handle_request)
        .build_client()
    )


def _model_entry(
    *,
    model_id: str,
    provider: str,
    display_name: str,
    supports_fast_mode: bool,
    strength_label: str,
    effects: list[str],
    default_effect: str,
    affinity: tuple[int, int, int, int],
    recommended: tuple[str, str, str, str],
) -> JsonObject:
    effects_json: list[JsonValue] = list(effects)
    entry: JsonObject = {
        "id": model_id,
        "provider": provider,
        "displayName": display_name,
        "supportsFastMode": supports_fast_mode,
        "strengthLabel": strength_label,
        "effects": effects_json,
        "defaultEffect": default_effect,
        "roleAffinity": {
            "COORDINATOR": affinity[0],
            "LEADER_CANDIDATE": affinity[1],
            "WORKER": affinity[2],
            "VERIFIER": affinity[3],
            "RESEARCHER": affinity[0],
            "REVIEWER": affinity[3],
            "SYNTHESIZER": affinity[1],
        },
        "recommendedEffects": {
            "COORDINATOR": recommended[0],
            "LEADER_CANDIDATE": recommended[1],
            "WORKER": recommended[2],
            "VERIFIER": recommended[3],
            "RESEARCHER": recommended[0],
            "REVIEWER": recommended[3],
            "SYNTHESIZER": recommended[0],
        },
    }
    return entry


def _canonical_catalog_payload() -> JsonObject:
    codex_standard = ["low", "medium", "high", "xhigh", "ultra"]
    codex_astra_6 = ["minimal", "low", "medium", "high", "xhigh", "ultra"]
    agy_extra = ["low", "medium", "high", "extra"]
    claude_standard = ["low", "medium", "high", "xhigh", "max"]

    models: list[JsonValue] = [
        _model_entry(
            model_id="gpt-6.2-sol",
            provider="codex",
            display_name="GPT-6.2 Sol",
            supports_fast_mode=True,
            strength_label="계약·심층 검증",
            effects=codex_standard,
            default_effect="xhigh",
            affinity=(82, 88, 76, 100),
            recommended=("high", "xhigh", "high", "xhigh"),
        ),
        _model_entry(
            model_id="gpt-6.2-astra",
            provider="codex",
            display_name="GPT-6.2 Astra",
            supports_fast_mode=True,
            strength_label="총괄·작업 분해",
            effects=codex_standard,
            default_effect="high",
            affinity=(100, 95, 84, 84),
            recommended=("high", "high", "high", "xhigh"),
        ),
        _model_entry(
            model_id="gpt-6.1-terra",
            provider="codex",
            display_name="GPT-6.1 Terra",
            supports_fast_mode=True,
            strength_label="고속 구현·리팩터",
            effects=codex_standard,
            default_effect="high",
            affinity=(74, 76, 94, 72),
            recommended=("high", "high", "high", "xhigh"),
        ),
        _model_entry(
            model_id="gpt-6-astra",
            provider="codex",
            display_name="GPT-6 Astra",
            supports_fast_mode=True,
            strength_label="광역 조율·계획",
            effects=codex_astra_6,
            default_effect="high",
            affinity=(90, 86, 78, 78),
            recommended=("high", "high", "high", "high"),
        ),
        _model_entry(
            model_id="gemini-4-hydrogen",
            provider="agy",
            display_name="Gemini 4 Hydrogen",
            supports_fast_mode=False,
            strength_label="초심층 추론·감사",
            effects=agy_extra,
            default_effect="extra",
            affinity=(88, 90, 80, 98),
            recommended=("high", "extra", "high", "extra"),
        ),
        _model_entry(
            model_id="gemini-4-neon",
            provider="agy",
            display_name="Gemini 4 Neon",
            supports_fast_mode=False,
            strength_label="다중모듈 리드·설계",
            effects=agy_extra,
            default_effect="extra",
            affinity=(96, 100, 90, 88),
            recommended=("extra", "extra", "high", "extra"),
        ),
        _model_entry(
            model_id="gemini-helium",
            provider="agy",
            display_name="Gemini Helium",
            supports_fast_mode=False,
            strength_label="고속 심층 추론·합성",
            effects=agy_extra,
            default_effect="extra",
            affinity=(82, 84, 94, 86),
            recommended=("high", "extra", "high", "extra"),
        ),
        _model_entry(
            model_id="claude-opus-5-5",
            provider="claude",
            display_name="Claude Opus 5.5",
            supports_fast_mode=True,
            strength_label="심층 설계·조율",
            effects=claude_standard,
            default_effect="high",
            affinity=(95, 94, 82, 94),
            recommended=("high", "high", "high", "high"),
        ),
    ]
    catalog: JsonObject = {
        "schemaVersion": 1,
        "catalogVersion": "2026.12.5",
        "defaultModelId": "gpt-6.2-astra",
        "defaultDiscussionAssistantModelId": "gpt-6.1-terra",
        "discussionAssistantModelIds": [
            "gpt-6.1-terra",
            "gemini-4-hydrogen",
            "gemini-4-neon",
        ],
        "discussionSeatDefaults": {
            "a": "gpt-6.2-sol",
            "moderator": "gpt-6.2-astra",
            "b": "gpt-6.1-terra",
        },
        "effectTitles": {
            "extra": "Extra High",
            "flash": "Flash",
            "high": "High",
            "low": "Low",
            "max": "max",
            "medium": "Medium",
            "minimal": "Minimal",
            "ultra": "Ultra",
            "xhigh": "xhigh",
        },
        "effectRunnerEfforts": {
            "extra": "extra",
            "flash": "flash",
            "high": "high",
            "low": "low",
            "max": "max",
            "medium": "medium",
            "minimal": "minimal",
            "ultra": "ultra",
            "xhigh": "xhigh",
        },
        "defaultSwitchCooldownSeconds": 120,
        "maxSwitchCooldownSeconds": 900,
        "maxAutoSwitchesPerTurn": 3,
        "lanes": {
            "deep_architecture": {
                "laneId": "deep_architecture",
                "title": "심층 아키텍처",
                "defaultModelId": "gpt-6.2-astra",
                "defaultEffect": "high",
                "roleModels": {
                    "RESEARCHER": "gemini-4-hydrogen",
                    "REVIEWER": "gpt-6.2-sol",
                    "SYNTHESIZER": "gpt-6.2-astra",
                },
                "roleEffects": {
                    "RESEARCHER": "extra",
                    "REVIEWER": "xhigh",
                    "SYNTHESIZER": "high",
                },
                "fallbackChain": ["gpt-6.2-sol"],
                "minSwitchCooldownSeconds": 240,
            },
            "research_synthesis": {
                "laneId": "research_synthesis",
                "title": "리서치·종합",
                "defaultModelId": "gemini-4-hydrogen",
                "defaultEffect": "extra",
                "roleModels": {},
                "roleEffects": {},
            },
        },
        "models": models,
    }
    _model_by_id(catalog, target_id="gpt-6.2-astra")["fallbackChain"] = ["gpt-6.2-sol"]
    _model_by_id(catalog, target_id="gpt-6.2-sol")["minSwitchCooldownSeconds"] = 180
    return catalog


def _mutated_catalog(mutator: CatalogMutator) -> JsonObject:
    payload = copy.deepcopy(_canonical_catalog_payload())
    mutator(payload)
    return payload


def _first_model(payload: JsonObject) -> JsonObject:
    models = payload["models"]
    assert isinstance(models, list)
    first = models[0]
    assert isinstance(first, dict)
    return first


def _model_by_id(payload: JsonObject, *, target_id: str) -> JsonObject:
    models = payload["models"]
    assert isinstance(models, list)
    for item in models:
        if isinstance(item, dict) and item.get("id") == target_id:
            return item
    raise AssertionError(f"Expected model '{target_id}' in fixture")


def test_model_catalog_passes_unchanged_on_local_loopback_and_blocks_forwarded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject forwarded remote requests with 403 and pass the seven-role catalog through unchanged."""
    expected_catalog = _canonical_catalog_payload()
    observed_requests: list[tuple[str, str, str | None]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        observed_requests.append(
            (request.method, request.url.path, request.headers.get("authorization"))
        )
        if request.method == "GET" and request.url.path == "/v1/model-catalog":
            return httpx.Response(status.HTTP_200_OK, json=expected_catalog)
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        forwarded_response = client.get(
            "/diagnostics/console/model-catalog",
            headers={
                "X-Forwarded-For": "203.0.113.42",
                "X-Orchestration-Authorization": "Bearer remote-operator-token",
            },
        )
        assert forwarded_response.status_code == status.HTTP_403_FORBIDDEN
        assert observed_requests == []

        response = client.get(
            "/diagnostics/console/model-catalog",
            headers={
                "X-Orchestration-Authorization": "Bearer local-operator-token",
            },
        )
        assert response.status_code == status.HTTP_200_OK, response.text
        assert observed_requests == [
            ("GET", "/v1/model-catalog", "Bearer local-operator-token"),
        ]

        assert response.json() == expected_catalog

        # An empty lanes table is the one key Orchestration leaves out.
        del expected_catalog["lanes"]
        response = client.get("/diagnostics/console/model-catalog")
        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json() == expected_catalog


def test_model_catalog_schema_and_route_fail_closed_on_contract_violations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject every catalog that breaks an identity, effect, failover or lane rule."""

    def _set_retired_model(payload: JsonObject) -> None:
        entry = _model_by_id(payload, target_id="gpt-6-astra")
        entry["id"] = "gpt-5.6-sol"

    def _set_claude_baked_suffix(payload: JsonObject) -> None:
        entry = _model_by_id(payload, target_id="claude-opus-5-5")
        entry["id"] = "claude-opus-5-5-high"

    def _set_agy_baked_suffix(payload: JsonObject) -> None:
        entry = _model_by_id(payload, target_id="gemini-4-neon")
        entry["id"] = "gemini-4-neon-extra"
        assistants = payload["discussionAssistantModelIds"]
        assert isinstance(assistants, list)
        assistants[assistants.index("gemini-4-neon")] = "gemini-4-neon-extra"

    def _drop_effect_title(payload: JsonObject) -> None:
        titles = payload["effectTitles"]
        assert isinstance(titles, dict)
        del titles["extra"]

    def _add_top_level_extra(payload: JsonObject) -> None:
        payload["unexpectedField"] = True

    def _add_model_extra(payload: JsonObject) -> None:
        _first_model(payload)["extraField"] = "forbidden"

    def _camel_case_role_affinity(payload: JsonObject) -> None:
        affinity = _first_model(payload)["roleAffinity"]
        assert isinstance(affinity, dict)
        affinity["leaderCandidate"] = affinity.pop("LEADER_CANDIDATE")

    def _bad_schema_version(payload: JsonObject) -> None:
        payload["schemaVersion"] = 2

    def _unknown_default_model(payload: JsonObject) -> None:
        payload["defaultModelId"] = "gpt-9.9-missing"

    def _unknown_seat_default(payload: JsonObject) -> None:
        seats = payload["discussionSeatDefaults"]
        assert isinstance(seats, dict)
        seats["moderator"] = "gpt-9.9-missing"

    def _assistant_default_outside_pool(payload: JsonObject) -> None:
        payload["defaultDiscussionAssistantModelId"] = "gpt-6.2-sol"

    def _duplicate_model_id(payload: JsonObject) -> None:
        models = payload["models"]
        assert isinstance(models, list)
        models.append(copy.deepcopy(_first_model(payload)))

    def _duplicate_effect(payload: JsonObject) -> None:
        _first_model(payload)["effects"] = ["low", "low", "high", "xhigh", "ultra"]

    def _default_effect_outside_effects(payload: JsonObject) -> None:
        entry = _model_by_id(payload, target_id="gemini-helium")
        entry["defaultEffect"] = "ultra"

    def _recommended_effect_outside_effects(payload: JsonObject) -> None:
        entry = _model_by_id(payload, target_id="gemini-helium")
        recommended = entry["recommendedEffects"]
        assert isinstance(recommended, dict)
        recommended["VERIFIER"] = "ultra"

    def _affinity_out_of_range(payload: JsonObject) -> None:
        affinity = _first_model(payload)["roleAffinity"]
        assert isinstance(affinity, dict)
        affinity["VERIFIER"] = 101

    def _unknown_provider(payload: JsonObject) -> None:
        _first_model(payload)["provider"] = "openai"

    def _missing_effect_runner_effort_key(payload: JsonObject) -> None:
        efforts = payload["effectRunnerEfforts"]
        assert isinstance(efforts, dict)
        del efforts["extra"]

    def _unsupported_native_runner_effort(payload: JsonObject) -> None:
        efforts = payload["effectRunnerEfforts"]
        assert isinstance(efforts, dict)
        efforts["ultra"] = "turbo"

    def _invalid_effect_key_syntax(payload: JsonObject) -> None:
        titles = payload["effectTitles"]
        efforts = payload["effectRunnerEfforts"]
        assert isinstance(titles, dict) and isinstance(efforts, dict)
        titles["Bad-Key"] = "Bad"
        efforts["Bad-Key"] = "high"

    def _drop_researcher_role(payload: JsonObject) -> None:
        affinity = _first_model(payload)["roleAffinity"]
        assert isinstance(affinity, dict)
        del affinity["RESEARCHER"]

    def _bad_researcher_effect(payload: JsonObject) -> None:
        entry = _model_by_id(payload, target_id="gemini-helium")
        recommended = entry["recommendedEffects"]
        assert isinstance(recommended, dict)
        recommended["RESEARCHER"] = "ultra"

    def _self_fallback(payload: JsonObject) -> None:
        _model_by_id(payload, target_id="gpt-6.2-astra")["fallbackChain"] = ["gpt-6.2-astra"]

    def _cyclic_fallback(payload: JsonObject) -> None:
        _model_by_id(payload, target_id="gpt-6.2-astra")["fallbackChain"] = ["gpt-6.2-sol"]
        _model_by_id(payload, target_id="gpt-6.2-sol")["fallbackChain"] = ["gpt-6.2-astra"]

    def _cooldown_inverted(payload: JsonObject) -> None:
        payload["defaultSwitchCooldownSeconds"] = 300
        payload["maxSwitchCooldownSeconds"] = 120

    def _too_many_switches(payload: JsonObject) -> None:
        payload["maxAutoSwitchesPerTurn"] = 11

    def _lane_key_mismatch(payload: JsonObject) -> None:
        lanes = payload["lanes"]
        assert isinstance(lanes, dict)
        arch = lanes["deep_architecture"]
        assert isinstance(arch, dict)
        arch["laneId"] = "quick_fix"

    def _lane_unknown_role_model(payload: JsonObject) -> None:
        lanes = payload["lanes"]
        assert isinstance(lanes, dict)
        arch = lanes["deep_architecture"]
        assert isinstance(arch, dict)
        role_models = arch["roleModels"]
        assert isinstance(role_models, dict)
        role_models["RESEARCHER"] = "gpt-9.9-missing"

    def _lane_unsupported_role_effect(payload: JsonObject) -> None:
        lanes = payload["lanes"]
        assert isinstance(lanes, dict)
        arch = lanes["deep_architecture"]
        assert isinstance(arch, dict)
        role_models = arch["roleModels"]
        role_effects = arch["roleEffects"]
        assert isinstance(role_models, dict) and isinstance(role_effects, dict)
        role_models["REVIEWER"] = "gemini-helium"
        role_effects["REVIEWER"] = "ultra"

    def _lane_fallback_includes_default(payload: JsonObject) -> None:
        lanes = payload["lanes"]
        assert isinstance(lanes, dict)
        arch = lanes["deep_architecture"]
        assert isinstance(arch, dict)
        arch["fallbackChain"] = ["gpt-6.2-astra"]

    invalid_cases: dict[str, JsonObject] = {
        "retired_model_id": _mutated_catalog(_set_retired_model),
        "claude_baked_effort_suffix": _mutated_catalog(_set_claude_baked_suffix),
        "agy_baked_effort_suffix": _mutated_catalog(_set_agy_baked_suffix),
        "missing_effect_title": _mutated_catalog(_drop_effect_title),
        "top_level_extra_field": _mutated_catalog(_add_top_level_extra),
        "model_extra_field": _mutated_catalog(_add_model_extra),
        "role_affinity_camel_case_key": _mutated_catalog(_camel_case_role_affinity),
        "schema_version_mismatch": _mutated_catalog(_bad_schema_version),
        "unknown_default_model_id": _mutated_catalog(_unknown_default_model),
        "unknown_discussion_seat_default": _mutated_catalog(_unknown_seat_default),
        "default_assistant_outside_pool": _mutated_catalog(_assistant_default_outside_pool),
        "duplicate_model_id": _mutated_catalog(_duplicate_model_id),
        "duplicate_model_effect": _mutated_catalog(_duplicate_effect),
        "default_effect_outside_effects": _mutated_catalog(_default_effect_outside_effects),
        "recommended_effect_outside_effects": _mutated_catalog(_recommended_effect_outside_effects),
        "affinity_out_of_range": _mutated_catalog(_affinity_out_of_range),
        "unknown_provider": _mutated_catalog(_unknown_provider),
        "missing_effect_runner_effort_key": _mutated_catalog(_missing_effect_runner_effort_key),
        "unsupported_native_runner_effort": _mutated_catalog(_unsupported_native_runner_effort),
        "invalid_effect_key_syntax": _mutated_catalog(_invalid_effect_key_syntax),
        "missing_role": _mutated_catalog(_drop_researcher_role),
        "recommended_researcher_outside_effects": _mutated_catalog(_bad_researcher_effect),
        "fallback_self_reference": _mutated_catalog(_self_fallback),
        "fallback_cycle": _mutated_catalog(_cyclic_fallback),
        "cooldown_inverted": _mutated_catalog(_cooldown_inverted),
        "max_auto_switches_over_limit": _mutated_catalog(_too_many_switches),
        "lane_key_mismatch": _mutated_catalog(_lane_key_mismatch),
        "lane_unknown_role_model": _mutated_catalog(_lane_unknown_role_model),
        "lane_unsupported_role_effect": _mutated_catalog(_lane_unsupported_role_effect),
        "lane_fallback_includes_default": _mutated_catalog(_lane_fallback_includes_default),
    }

    active_payload: list[JsonObject] = [_canonical_catalog_payload()]

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/model-catalog":
            return httpx.Response(status.HTTP_200_OK, json=active_payload[0])
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        for case_name, bad_payload in invalid_cases.items():
            with pytest.raises(ValidationError) as exc_info:
                ModelCatalogResponse.model_validate(bad_payload)
            if case_name.startswith("retired_"):
                assert "retired" in str(exc_info.value).lower(), case_name

            active_payload[0] = bad_payload
            resp = client.get("/diagnostics/console/model-catalog")
            assert resp.status_code == status.HTTP_502_BAD_GATEWAY, (case_name, resp.text)
            error_body = resp.json()
            assert error_body["code"] == "ORCHESTRATION_INVALID_PAYLOAD", case_name
            assert error_body["retryable"] is False, case_name


def test_console_model_catalog_maps_upstream_503_and_unreachable_to_retryable_503(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Map upstream 503 and unreachable/timeout errors to retryable 503 while preserving 401."""
    mode = ["upstream_503_explicit"]

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method != "GET" or request.url.path != "/v1/model-catalog":
            return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})
        current = mode[0]
        if current == "upstream_503_explicit":
            return httpx.Response(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                json={
                    "code": "SERVICE_UNAVAILABLE",
                    "message": "Model catalog warming up",
                    "retryable": True,
                },
            )
        if current == "upstream_503_implicit_retryable":
            return httpx.Response(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                json={"detail": "Orchestration busy"},
            )
        if current == "upstream_connect_error":
            raise httpx.ConnectError("Connection refused", request=request)
        if current == "upstream_timeout":
            raise httpx.ReadTimeout("Orchestration timed out", request=request)
        if current == "upstream_401_preserved":
            return httpx.Response(
                status.HTTP_401_UNAUTHORIZED,
                json={
                    "code": "UNAUTHORIZED",
                    "message": "Bearer token rejected",
                    "retryable": False,
                },
            )
        return httpx.Response(status.HTTP_500_INTERNAL_SERVER_ERROR, json={"code": "UNEXPECTED"})

    expected_cases: dict[str, tuple[int, bool]] = {
        "upstream_503_explicit": (status.HTTP_503_SERVICE_UNAVAILABLE, True),
        "upstream_503_implicit_retryable": (status.HTTP_503_SERVICE_UNAVAILABLE, True),
        "upstream_connect_error": (status.HTTP_503_SERVICE_UNAVAILABLE, True),
        "upstream_timeout": (status.HTTP_503_SERVICE_UNAVAILABLE, True),
        "upstream_401_preserved": (status.HTTP_401_UNAUTHORIZED, False),
    }

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        for case_name, (expected_status, expected_retryable) in expected_cases.items():
            mode[0] = case_name
            resp = client.get("/diagnostics/console/model-catalog")
            assert resp.status_code == expected_status, (case_name, resp.text)
            body = resp.json()
            assert body["retryable"] is expected_retryable, (case_name, body)
            assert isinstance(body["code"], str) and body["code"], (case_name, body)
            assert isinstance(body["message"], str) and body["message"], (case_name, body)


def _catalog_with_custom_effect() -> JsonObject:
    payload = _canonical_catalog_payload()
    titles = payload["effectTitles"]
    efforts = payload["effectRunnerEfforts"]
    models = payload["models"]
    assistants = payload["discussionAssistantModelIds"]
    assert (
        isinstance(titles, dict)
        and isinstance(efforts, dict)
        and isinstance(models, list)
        and isinstance(assistants, list)
    )
    titles["deep"] = "Deep Reasoning"
    efforts["deep"] = "xhigh"
    models.append(
        _model_entry(
            model_id="gemini-5-xenon",
            provider="agy",
            display_name="Gemini 5 Xenon",
            supports_fast_mode=False,
            strength_label="차세대 심층 추론",
            effects=["low", "medium", "high", "deep"],
            default_effect="deep",
            affinity=(92, 95, 88, 99),
            recommended=("high", "deep", "high", "deep"),
        )
    )
    assistants.append("gemini-5-xenon")
    return payload


def test_normalize_model_identity_custom_effect_and_provider_prefix_safety() -> None:
    """Strip valid custom :effect suffixes while preserving provider-prefixed model tokens."""
    assert normalize_model_identity(model="gpt-6.2-sol:deep") == "gpt-6.2-sol"
    assert normalize_model_identity(model="/gpt-6.2-sol:deep_v2") == "gpt-6.2-sol"
    assert normalize_model_identity(model="codex:gpt-6.2-sol") == "codex:gpt-6.2-sol"
    assert normalize_model_identity(model="codex:deep") == "codex:deep"
    assert normalize_model_identity(model="agy:custom_model") == "agy:custom_model"
    assert normalize_model_identity(model="claude:opus") == "claude:opus"
    assert normalize_model_identity(model="codex:gpt-6.2-sol:deep") == "codex:gpt-6.2-sol"

    assert is_retired_model(model="gpt-5.6-sol:deep") is True
    assert is_retired_model(model="gpt-6-sol:deep_v2") is True
    assert is_retired_model(model="agy/gemini-3.8-flash:deep") is True
    assert is_retired_model(model="gemini-4-argon") is True
    assert is_retired_model(model="agy/gemini-4-argon:deep") is True
    assert is_retired_model(model="gemini-4-argon-high") is True
    assert is_retired_model(model="gpt-6.2-sol:deep") is False
    assert is_retired_model(model="gemini-helium:deep") is False
    assert is_retired_model(model="claude-opus-5-6:max") is False
    assert is_retired_model(model="claude-sonnet-5-6:max") is False


def test_console_chat_and_stream_translate_custom_effect_and_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Translate custom catalog effects to runner_effort while persisting the catalog effect key."""
    dynamic_catalog = _catalog_with_custom_effect()
    catalog_available = [True]
    catalog_calls: list[str] = []
    runner_payloads: list[tuple[str, JsonObject]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/model-catalog":
            catalog_calls.append(request.url.path)
            if not catalog_available[0]:
                return httpx.Response(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    json={
                        "code": "MODEL_CATALOG_UNAVAILABLE",
                        "message": "Catalog broken",
                        "retryable": True,
                    },
                )
            return httpx.Response(status.HTTP_200_OK, json=dynamic_catalog)
        if request.method == "POST" and request.url.path == "/v1/runs":
            body: JsonValue = json.loads(request.content.decode("utf-8"))
            assert isinstance(body, dict)
            runner_payloads.append(("/v1/runs", body))
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "run_id": body["run_id"],
                    "execution_status": "completed",
                    "error_code": None,
                    "reply": "Sync deep reply",
                    "reasoning_summary": "Deep thought",
                    "events": [],
                    "diagnostic": None,
                    "latency_ms": 12,
                },
            )
        if request.method == "POST" and request.url.path == "/v1/runs/stream":
            body = json.loads(request.content.decode("utf-8"))
            assert isinstance(body, dict)
            runner_payloads.append(("/v1/runs/stream", body))
            sse_text = (
                "event: started\ndata: "
                + json.dumps(
                    {
                        "provider": body["provider"],
                        "model_id": body["model_id"],
                        "effect": body["effect"],
                        "workspace_bound": False,
                        "web_search_enabled": False,
                    }
                )
                + "\n\n"
                + "event: final\ndata: "
                + json.dumps(
                    {
                        "run_id": body["run_id"],
                        "execution_status": "completed",
                        "error_code": None,
                        "reply": "Stream deep reply",
                        "reasoning_summary": None,
                        "events": [],
                        "diagnostic": None,
                        "latency_ms": 15,
                    }
                )
                + "\n\n"
            )
            return httpx.Response(
                status.HTTP_200_OK,
                content=sse_text.encode("utf-8"),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

    with _build_client(
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        handler=httpx.MockTransport(handle),
    ) as client:
        # 1. Native effect bypasses /v1/model-catalog completely (0 extra upstream calls).
        native_resp = client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "chat-native-effect",
                "message": "Native check",
                "model_id": "gpt-6.2-sol",
                "provider": "codex",
                "effect": "high",
                "workspace_id": None,
            },
        )
        assert native_resp.status_code == status.HTTP_200_OK, native_resp.text
        assert catalog_calls == []
        assert runner_payloads[-1] == ("/v1/runs", runner_payloads[-1][1])
        assert runner_payloads[-1][1]["effect"] == "high"

        # 2. Custom effect "deep" resolves to runner_effort "xhigh" while persisting "deep".
        custom_resp = client.post(
            "/diagnostics/console/chat",
            json={
                "thread_id": "chat-custom-deep",
                "message": "Deep sync check",
                "model_id": "gpt-6.2-sol",
                "provider": "codex",
                "effect": "deep",
                "workspace_id": None,
            },
        )
        assert custom_resp.status_code == status.HTTP_200_OK, custom_resp.text
        assert len(catalog_calls) == 1
        assert runner_payloads[-1][0] == "/v1/runs"
        assert runner_payloads[-1][1]["effect"] == "xhigh"
        custom_body = custom_resp.json()
        assert custom_body["effect"] == "deep"
        assert [msg["effect"] for msg in custom_body["messages"]] == ["deep", "deep"]

        history_resp = client.get("/diagnostics/console/chat/chat-custom-deep")
        assert history_resp.status_code == status.HTTP_200_OK
        assert [msg["effect"] for msg in history_resp.json()["messages"]] == ["deep", "deep"]

        # 3. Custom effect "deep" on SSE stream sends "xhigh" to Runner and keeps "deep" on SSE & DB.
        stream_resp = client.post(
            "/diagnostics/console/chat/stream",
            json={
                "thread_id": "chat-stream-deep",
                "message": "Deep stream check",
                "model_id": "gemini-5-xenon",
                "provider": "agy",
                "workspace_id": None,
                "effect": "deep",
            },
        )
        assert stream_resp.status_code == status.HTTP_200_OK, stream_resp.text
        assert runner_payloads[-1][0] == "/v1/runs/stream"
        assert runner_payloads[-1][1]["effect"] == "xhigh"
        assert '"effect":"deep"' in stream_resp.text
        assert '"effect":"xhigh"' not in stream_resp.text
        stream_history = client.get("/diagnostics/console/chat/chat-stream-deep")
        assert stream_history.status_code == status.HTTP_200_OK
        assert [msg["effect"] for msg in stream_history.json()["messages"]] == ["deep", "deep"]

        # 4. Unknown custom effect fails closed with HTTP 400 and 0 Runner calls.
        runs_before = len(runner_payloads)
        for endpoint in ("/diagnostics/console/chat", "/diagnostics/console/chat/stream"):
            unknown_resp = client.post(
                endpoint,
                json={
                    "thread_id": "chat-unknown-effect",
                    "message": "Unknown effect check",
                    "model_id": "gpt-6.2-sol",
                    "provider": "codex",
                    "workspace_id": None,
                    "effect": "not_in_catalog",
                },
            )
            assert unknown_resp.status_code == status.HTTP_400_BAD_REQUEST, (
                endpoint,
                unknown_resp.text,
            )
        assert len(runner_payloads) == runs_before

        # 5. Catalog 503 when custom effect requested fails closed with HTTP 503 and 0 Runner calls.
        catalog_available[0] = False
        for endpoint in ("/diagnostics/console/chat", "/diagnostics/console/chat/stream"):
            unavail_resp = client.post(
                endpoint,
                json={
                    "thread_id": "chat-catalog-down",
                    "message": "Unavailable catalog check",
                    "model_id": "gpt-6.2-sol",
                    "provider": "codex",
                    "workspace_id": None,
                    "effect": "deep",
                },
            )
            assert unavail_resp.status_code == status.HTTP_503_SERVICE_UNAVAILABLE, (
                endpoint,
                unavail_resp.text,
            )
        assert len(runner_payloads) == runs_before
