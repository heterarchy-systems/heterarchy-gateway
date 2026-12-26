"""Provider-local validation for passive Runner CLI quota observations."""

from app.console.application.console_cli_quota_app import _normalize_cli_quotas_payload
from app.console.schema.cli.console_cli_schema import CliQuotasResponse
from app.shared.ingredient_element.gateway.console_cli_enums import (
    CliQuotaIssueEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import CliQuotaStateEnum
from app.shared.types.base_types import JsonObject, JsonValue


def test_extended_runner_states_preserve_details_and_null_observation_times() -> None:
    """Normalize passive rate-limit states without inventing timestamps or windows."""
    payload: JsonObject = {
        "codex_state": "limited",
        "primary": None,
        "secondary": None,
        "codex_observed_at_ms": 123_000,
        "codex_rate_limit": {
            "retry_after_sec": 30,
            "resets_at_sec": None,
            "window_kind": "weekly",
        },
        "codex_error_code": "CLI_QUOTA_EXHAUSTED",
        "antigravity": {
            "state": "available",
            "windows": [
                {
                    "group": "gemini",
                    "duration_minutes": 10_080,
                    "remaining_fraction": 0.42,
                    "resets_at_sec": None,
                }
            ],
            "observed_at_ms": None,
            "rate_limit": None,
            "error_code": None,
        },
        "claude": {
            "state": "unreported",
            "windows": [],
            "observed_at_ms": None,
            "rate_limit": None,
            "error_code": None,
        },
        "observed_at_ms": None,
    }

    response = CliQuotasResponse.model_validate(_normalize_cli_quotas_payload(payload=payload))

    assert response.codex_state == CliQuotaStateEnum.UNAVAILABLE.value
    assert response.codex_issue == CliQuotaIssueEnum.LIMITED.value
    assert response.primary is None
    assert response.codex_observed_at_ms == 123_000
    assert response.codex_rate_limit is not None
    assert response.codex_rate_limit.retry_after_sec == 30
    assert response.codex_error_code == "CLI_QUOTA_EXHAUSTED"
    assert response.antigravity.windows[0].duration_minutes == 10_080
    assert response.antigravity.observed_at_ms is None
    assert response.claude is not None
    assert response.claude.issue == CliQuotaIssueEnum.UNREPORTED.value
    assert response.claude.observed_at_ms is None
    assert response.observed_at_ms is None


def test_invalid_codex_data_does_not_hide_valid_other_providers() -> None:
    """Reject only the malformed Codex provider and preserve valid sibling windows."""
    payload: JsonValue = {
        "codex_state": "available",
        "primary": {
            "used_percent": 101,
            "duration_minutes": 300,
            "resets_at_sec": None,
            "nearing_exhaustion": False,
        },
        "secondary": None,
        "codex_observed_at_ms": 123_000,
        "codex_rate_limit": None,
        "codex_error_code": None,
        "antigravity": {
            "state": "available",
            "windows": [
                {
                    "group": "gemini",
                    "duration_minutes": 10_080,
                    "remaining_fraction": 0.42,
                    "resets_at_sec": None,
                    "nearing_exhaustion": False,
                }
            ],
            "observed_at_ms": None,
            "rate_limit": None,
            "error_code": None,
        },
        "claude": {
            "state": "available",
            "windows": [
                {
                    "bucket": "all_models",
                    "duration_minutes": 10_080,
                    "used_percent": 12,
                    "resets_at_sec": None,
                    "nearing_exhaustion": False,
                }
            ],
            "observed_at_ms": 123_000,
            "rate_limit": None,
            "error_code": None,
        },
        "observed_at_ms": 123_000,
    }

    response = CliQuotasResponse.model_validate(_normalize_cli_quotas_payload(payload=payload))

    assert response.codex_state == CliQuotaStateEnum.UNAVAILABLE.value
    assert response.codex_issue == CliQuotaIssueEnum.INVALID.value
    assert response.primary is None
    assert response.antigravity.windows[0].remaining_fraction == 0.42
    assert response.claude is not None
    assert response.claude.windows[0].used_percent == 12


def test_codex_account_window_time_remains_separate_from_passive_run_time() -> None:
    """Keep numeric account-window freshness distinct from passive CLI-run observation time."""
    payload: JsonObject = {
        "codex_state": "available",
        "primary": {
            "used_percent": 25,
            "duration_minutes": 10_080,
            "resets_at_sec": None,
            "nearing_exhaustion": False,
        },
        "secondary": None,
        "codex_observed_at_ms": 111_000,
        "codex_account_observed_at_ms": 222_000,
        "observed_at_ms": None,
    }

    observed = CliQuotasResponse.model_validate(_normalize_cli_quotas_payload(payload=payload))
    assert observed.codex_observed_at_ms == 111_000
    assert observed.codex_account_observed_at_ms == 222_000

    payload["codex_account_observed_at_ms"] = None
    unknown_account_time = CliQuotasResponse.model_validate(
        _normalize_cli_quotas_payload(payload=payload)
    )
    assert unknown_account_time.codex_observed_at_ms == 111_000
    assert unknown_account_time.codex_account_observed_at_ms is None
