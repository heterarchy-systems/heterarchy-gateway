"""Schemas for Codex, Antigravity (agy), and Claude Code CLI detection and quotas."""

from typing import Annotated

from pydantic import Field, JsonValue, Strict, model_validator

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.types.console_cli_types import (
    WireAntigravityQuotaGroup,
    WireClaudeQuotaBucket,
    WireCliErrorCode,
    WireCliQuotaIssue,
    WireCliQuotaState,
)
from app.shared.base_schema import StrictSchemaModel


class CliToolStatus(StrictSchemaModel):
    """Detection and registration state of one CLI executable."""

    tool: Annotated[str, Field(description="CLI tool key: codex, agy, or claude.")]
    display_name: Annotated[str, Field(description="Human readable CLI name.")]
    configured_path: Annotated[
        str | None, Field(description="User-registered executable path, if any.")
    ]
    effective_path: Annotated[
        str | None, Field(description="Executable path that would be used right now.")
    ]
    source: Annotated[
        str,
        Field(
            description=(
                "How effective_path was resolved: configured, path, login_shell, known_dir, "
                "configured_invalid or not_found."
            )
        ),
    ]
    detected_candidates: Annotated[
        list[str], Field(description="Every valid executable found by auto-detection.")
    ]
    executable_valid: Annotated[bool, Field(description="Whether effective_path is runnable.")]
    version: Annotated[str | None, Field(description="Reported CLI version, when probed.")]
    login_state: Annotated[str, Field(description="logged_in, logged_out or unknown (not probed).")]
    login_detail: Annotated[str, Field(description="Short explanation of login_state.")]
    json_stream_mode: Annotated[
        str, Field(description="Structured JSON event mode this CLI offers.")
    ]
    notes: Annotated[list[str], Field(description="Operator-facing caveats.")]
    enabled: Annotated[
        bool,
        Field(description="Whether this CLI agent is enabled for model selection and execution."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit enabled=True when upstream Runner snapshots omit the flag.

        Args:
            value: Unvalidated CLI tool status JSON payload.
        Return:
            Normalized payload with an explicit enabled boolean.
        """
        if isinstance(value, dict) and "enabled" not in value:
            normalized: JsonValue = {**value, "enabled": True}
            return normalized
        result = value
        return result


class CliSettingsResponse(StrictSchemaModel):
    """Detection snapshot for all supported CLI tools."""

    tools: Annotated[list[CliToolStatus], Field(description="Per-tool status.")]
    detected_at_ms: Annotated[int, Field(description="Detection epoch milliseconds.", ge=0)]


class CodexQuotaWindow(StrictSchemaModel):
    """One provider-reported Codex account quota window."""

    used_percent: Annotated[int, Field(description="Reported usage in percent.", ge=0, le=100)]
    duration_minutes: Annotated[
        int | None, Field(description="Window length in minutes when reported.", gt=0)
    ]
    resets_at_sec: Annotated[
        int | None, Field(description="Reset Unix timestamp in seconds when reported.", ge=0)
    ]
    nearing_exhaustion: Annotated[
        bool, Field(description="Whether this Codex quota window is nearing exhaustion.")
    ]


class CliRateLimitDetail(StrictSchemaModel):
    """Provider-reported rate-limit details from a passive CLI run observation."""

    retry_after_sec: Annotated[
        int | None,
        Field(description="Retry delay in seconds when reported.", ge=0, le=9_007_199_254_740_991),
    ]
    resets_at_sec: Annotated[
        int | None, Field(description="Quota reset Unix timestamp when reported.", ge=0)
    ]
    window_kind: Annotated[
        str | None, Field(description="Provider-reported limit window identifier.", max_length=128)
    ]


class AntigravityQuotaWindow(StrictSchemaModel):
    """One reported window for an Antigravity subscription model group."""

    group: Annotated[WireAntigravityQuotaGroup, Field(description="Shared model quota group.")]
    duration_minutes: Annotated[int, Field(description="Window duration in minutes.", gt=0)]
    remaining_fraction: Annotated[
        float | None,
        Field(description="Quota fraction remaining, or null for a disabled window.", ge=0, le=1),
    ]
    resets_at_sec: Annotated[int | None, Field(description="Reset time as Unix seconds.", ge=0)]
    nearing_exhaustion: Annotated[
        bool, Field(description="Whether this Antigravity quota window is nearing exhaustion.")
    ]


class AntigravityQuotas(StrictSchemaModel):
    """Availability of the Antigravity CLI subscription quota."""

    state: Annotated[WireCliQuotaState, Field(description="Availability of Antigravity quotas.")]
    windows: Annotated[
        list[AntigravityQuotaWindow], Field(description="Reported quota windows.", max_length=4)
    ]
    observed_at_ms: Annotated[
        int | None,
        Field(
            description="Provider observation time in Unix milliseconds.",
            ge=0,
            le=253_402_300_799_000,
        ),
    ]
    rate_limit: Annotated[
        CliRateLimitDetail | None, Field(description="Passive rate-limit details when reported.")
    ]
    error_code: Annotated[
        WireCliErrorCode | None, Field(description="Passive CLI error code when reported.")
    ]
    issue: Annotated[
        WireCliQuotaIssue | None,
        Field(description="Provider-local quota observation issue, if one occurred."),
    ]


class ClaudeQuotaWindow(StrictSchemaModel):
    """One reported window for a Claude Code CLI subscription quota bucket."""

    bucket: Annotated[WireClaudeQuotaBucket, Field(description="Shared Claude Code quota bucket.")]
    duration_minutes: Annotated[int, Field(description="Window duration in minutes.", gt=0)]
    used_percent: Annotated[int, Field(description="Reported usage in percent.", ge=0, le=100)]
    resets_at_sec: Annotated[int | None, Field(description="Reset time as Unix seconds.", ge=0)]
    nearing_exhaustion: Annotated[
        bool, Field(description="Whether this Claude Code quota window is nearing exhaustion.")
    ]


class ClaudeQuotas(StrictSchemaModel):
    """Availability of the Claude Code CLI subscription quota."""

    state: Annotated[WireCliQuotaState, Field(description="Availability of Claude Code quotas.")]
    windows: Annotated[
        list[ClaudeQuotaWindow], Field(description="Reported quota windows.", max_length=8)
    ]
    observed_at_ms: Annotated[
        int | None,
        Field(
            description="Provider observation time in Unix milliseconds.",
            ge=0,
            le=253_402_300_799_000,
        ),
    ]
    rate_limit: Annotated[
        CliRateLimitDetail | None, Field(description="Passive rate-limit details when reported.")
    ]
    error_code: Annotated[
        WireCliErrorCode | None, Field(description="Passive CLI error code when reported.")
    ]
    issue: Annotated[
        WireCliQuotaIssue | None,
        Field(description="Provider-local quota observation issue, if one occurred."),
    ]


class CliQuotasResponse(StrictSchemaModel):
    """Redacted quota observation from Codex, Antigravity, and Claude Code CLIs."""

    codex_state: Annotated[WireCliQuotaState, Field(description="Availability of account limits.")]
    primary: Annotated[CodexQuotaWindow | None, Field(description="Codex primary limit window.")]
    secondary: Annotated[
        CodexQuotaWindow | None, Field(description="Codex secondary limit window.")
    ]
    codex_observed_at_ms: Annotated[
        int | None,
        Field(
            description="Codex observation time in Unix milliseconds.", ge=0, le=253_402_300_799_000
        ),
    ]
    codex_account_observed_at_ms: Annotated[
        int | None,
        Field(
            description="Codex numeric account-window observation time in Unix milliseconds.",
            ge=0,
            le=253_402_300_799_000,
        ),
    ]
    codex_rate_limit: Annotated[
        CliRateLimitDetail | None, Field(description="Passive Codex rate-limit details.")
    ]
    codex_error_code: Annotated[
        WireCliErrorCode | None, Field(description="Passive Codex CLI error code.")
    ]
    codex_issue: Annotated[
        WireCliQuotaIssue | None,
        Field(description="Codex-local quota observation issue, if one occurred."),
    ]
    antigravity: Annotated[AntigravityQuotas, Field(description="Antigravity model group limits.")]
    claude: Annotated[
        ClaudeQuotas | None,
        Field(description="Claude Code CLI subscription limits, or null when omitted upstream."),
    ]
    observed_at_ms: Annotated[
        int | None,
        Field(
            description="Read completion time in Unix milliseconds.", ge=0, le=253_402_300_799_000
        ),
    ]


class UpdateCliPathRequest(ConsoleInputModel):
    """Register or clear one CLI executable path."""

    tool: Annotated[
        str, Field(description="CLI tool key: codex, agy, or claude.", min_length=1, max_length=16)
    ]
    path: Annotated[
        str | None,
        Field(description="Absolute executable path, or null to clear.", max_length=4096),
    ] = None


class UpdateCliEnabledRequest(ConsoleInputModel):
    """Enable or disable one CLI tool for model selection and execution."""

    tool: Annotated[
        str, Field(description="CLI tool key: codex, agy, or claude.", min_length=1, max_length=16)
    ]
    enabled: Annotated[
        bool,
        Strict(),
        Field(description="Whether this CLI tool is enabled."),
    ]
