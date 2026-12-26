"""Bounded JSON exchange caller for the local heterarchy-runner daemon."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import httpx
from fastapi import status

from app.shared.api_calling_box.base_calling import BaseCalling
from app.shared.ingredient_element.gateway.runner_enums import RunnerCancelOutcomeEnum
from app.shared.types.base_types import JsonValue
from app.shared.types.upstream_exchange import UpstreamExchangePolicy, UpstreamJsonExchange

_RUN_RESPONSE_MAX_BYTES = 4 * 1024 * 1024
_SETTINGS_RESPONSE_MAX_BYTES = 256 * 1024
_CONTROL_RESPONSE_MAX_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True, kw_only=True)
class RunnerCancelReceipt:
    """Decoded Runner cancel response distinguishing signal acceptance from unconfirmed delivery."""

    outcome: RunnerCancelOutcomeEnum
    reason: str
    http_status: int | None
    run_id: str


def decode_runner_cancel_exchange(
    *,
    expected_run_id: str,
    exchange: UpstreamJsonExchange,
) -> RunnerCancelReceipt:
    """Classify one Runner cancel JSON exchange strictly into accepted or unconfirmed.

    Only HTTP 200 with ``cancelled is True`` and an exact ``run_id`` match produces
    ``CANCEL_SIGNAL_ACCEPTED`` (signal receipt only, never ``RUN_TERMINATION_CONFIRMED``).
    HTTP 200 with ``cancelled is False``, HTTP 404, 5xx, mismatched ``run_id``, or
    malformed payloads all classify as ``CANCEL_UNCONFIRMED``.

    Args:
        expected_run_id: Run identifier requested in ``POST /v1/runs/{run_id}/cancel``.
        exchange: Upstream HTTP status code and decoded JSON payload.
    Return:
        Immutable RunnerCancelReceipt describing the exact cancel classification.
    """
    http_status = exchange.status_code
    payload = exchange.payload
    outcome = RunnerCancelOutcomeEnum.CANCEL_UNCONFIRMED
    if http_status >= status.HTTP_500_INTERNAL_SERVER_ERROR:
        reason = "http_5xx"
    elif http_status != status.HTTP_200_OK:
        reason = f"http_{http_status}"
    elif (
        not isinstance(payload, dict)
        or not isinstance(payload.get("run_id"), str)
        or not isinstance(payload.get("cancelled"), bool)
    ):
        reason = "invalid_payload"
    elif payload["run_id"] != expected_run_id:
        reason = "run_id_mismatch"
    elif not payload["cancelled"]:
        reason = "cancelled_false"
    else:
        outcome = RunnerCancelOutcomeEnum.CANCEL_SIGNAL_ACCEPTED
        reason = "accepted"
    return RunnerCancelReceipt(
        outcome=outcome, reason=reason, http_status=http_status, run_id=expected_run_id
    )


class RunnerCalling(BaseCalling):
    """HTTP JSON upstream caller targeting the local heterarchy-runner daemon."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
    ) -> None:
        """Initialize a heterarchy-runner JSON caller over the shared pool.

        Args:
            client: Shared bounded asynchronous HTTP client from application lifespan.
            base_url: Validated loopback origin of heterarchy-runner.
        Return:
            None.
        """
        super().__init__(
            client=client,
            base_url=base_url,
            service_name="runner",
            trace=None,
            authorization=None,
        )

    async def execute_run(
        self,
        *,
        body: Mapping[str, JsonValue],
        timeout_seconds: float,
    ) -> UpstreamJsonExchange:
        """Submit one blocking CLI turn execution request to heterarchy-runner.

        Args:
            body: Serialized RunRequest payload matching Runner POST /v1/runs.
            timeout_seconds: Request-level HTTP read/write timeout in seconds.
        Return:
            Upstream JSON status code and decoded CliRunResponse payload.
        """
        result = await self.execute_json_exchange(
            method="POST",
            path="/v1/runs",
            body=body,
            policy=UpstreamExchangePolicy(
                max_response_bytes=_RUN_RESPONSE_MAX_BYTES,
                max_request_bytes=None,
                timeout_seconds=timeout_seconds,
                unbounded_read_timeout=False,
            ),
            params=None,
        )
        return result

    async def cancel_run(
        self,
        *,
        run_id: str,
        timeout_seconds: float,
    ) -> UpstreamJsonExchange:
        """Request immediate process-group cancellation for an active Runner run.

        Args:
            run_id: Runner run identifier returned or supplied when starting the turn.
            timeout_seconds: Short bounded timeout for best-effort cancellation delivery.
        Return:
            Upstream JSON status code and cancellation receipt payload.
        """
        result = await self.execute_json_exchange(
            method="POST",
            path=f"/v1/runs/{run_id}/cancel",
            policy=UpstreamExchangePolicy(
                max_response_bytes=_CONTROL_RESPONSE_MAX_BYTES,
                max_request_bytes=None,
                timeout_seconds=timeout_seconds,
                unbounded_read_timeout=False,
            ),
            params=None,
            body=None,
        )
        return result

    async def read_cli_settings(
        self,
        *,
        params: Mapping[str, str],
    ) -> UpstreamJsonExchange:
        """Fetch probed CLI tool availability and auth status from heterarchy-runner.

        Args:
            params: Configured codex_path, agy_path, and claude_path query overrides.
        Return:
            Upstream JSON status code and CliSettingsResponse payload.
        """
        result = await self.execute_json_exchange(
            method="GET",
            path="/v1/cli/settings",
            params=params,
            policy=UpstreamExchangePolicy(
                max_response_bytes=_SETTINGS_RESPONSE_MAX_BYTES,
                max_request_bytes=None,
                timeout_seconds=10.0,
                unbounded_read_timeout=False,
            ),
            body=None,
        )
        return result

    async def update_cli_config(
        self,
        *,
        body: Mapping[str, JsonValue],
    ) -> UpstreamJsonExchange:
        """Synchronize registered CLI executable overrides to heterarchy-runner.

        Args:
            body: Mapping containing codex_path, agy_path, and claude_path overrides.
        Return:
            Upstream JSON status code and echoed CLI configuration payload.
        """
        result = await self.execute_json_exchange(
            method="PUT",
            path="/v1/cli/config",
            body=body,
            policy=UpstreamExchangePolicy(
                max_response_bytes=_CONTROL_RESPONSE_MAX_BYTES,
                max_request_bytes=None,
                timeout_seconds=10.0,
                unbounded_read_timeout=False,
            ),
            params=None,
        )
        return result

    async def read_cli_quotas(
        self,
        *,
        params: Mapping[str, str] | None,
    ) -> UpstreamJsonExchange:
        """Fetch Codex, Antigravity, and Claude Code quota snapshots from heterarchy-runner.

        Args:
            params: Optional configured codex_path, agy_path, and claude_path query overrides.
        Return:
            Upstream JSON status code and CliQuotasResponse payload.
        """
        result = await self.execute_json_exchange(
            method="GET",
            path="/v1/cli/quotas",
            params=params,
            policy=UpstreamExchangePolicy(
                max_response_bytes=_SETTINGS_RESPONSE_MAX_BYTES,
                max_request_bytes=None,
                timeout_seconds=15.0,
                unbounded_read_timeout=False,
            ),
            body=None,
        )
        return result

    async def diagnostic_probe_mcp_server(
        self,
        *,
        server_id: str,
        workspace_id: str | None,
        body: Mapping[str, JsonValue],
    ) -> UpstreamJsonExchange:
        """Send one scoped, registration-matched MCP diagnostic request to Runner.

        Args:
            server_id: Exact persisted MCP server identifier.
            workspace_id: Optional selected workspace UUID for Runner scope checking.
            body: Sanitized one-server registration payload without environment values.
        Return:
            Runner HTTP status and its closed diagnostic response payload.
        """
        params = {"workspace_id": workspace_id} if workspace_id is not None else None
        result = await self.execute_json_exchange(
            method="POST",
            path=f"/v1/mcp/servers/{server_id}/diagnostic-probe",
            params=params,
            body=body,
            policy=UpstreamExchangePolicy(
                max_response_bytes=_CONTROL_RESPONSE_MAX_BYTES,
                max_request_bytes=_CONTROL_RESPONSE_MAX_BYTES,
                timeout_seconds=100.0,
                unbounded_read_timeout=False,
            ),
        )
        return result
