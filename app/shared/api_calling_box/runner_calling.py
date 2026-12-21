"""Bounded JSON exchange caller for the local heterarchy-runner daemon."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

import httpx
from fastapi import status
from typing_extensions import TypedDict

from app.shared.api_calling_box.base_calling import BaseCalling
from app.shared.ingredient_element.gateway.request_trace_enums import FailureScenario
from app.shared.tracing.request_trace import RequestTrace
from app.shared.types.base_types import JsonValue
from app.shared.types.upstream_exchange import UpstreamExchangePolicy, UpstreamJsonExchange

_RUN_RESPONSE_MAX_BYTES = 4 * 1024 * 1024
_SETTINGS_RESPONSE_MAX_BYTES = 256 * 1024
_CONTROL_RESPONSE_MAX_BYTES = 64 * 1024


class RunnerCancelOutcomeEnum(StrEnum):
    """Closed classification of Runner POST /v1/runs/{run_id}/cancel results.

    ``RUN_TERMINATION_CONFIRMED`` is reserved for stronger process-reclamation proof
    (e.g. protected-run receipts) and is intentionally never emitted by this decoder.
    """

    CANCEL_SIGNAL_ACCEPTED = "cancel_signal_accepted"
    RUN_TERMINATION_CONFIRMED = "run_termination_confirmed"
    CANCEL_UNCONFIRMED = "cancel_unconfirmed"


class RunnerCancelReceiptDict(TypedDict, total=True, closed=True):
    """Closed dict projection of a decoded Runner cancel exchange."""

    outcome: str
    reason: str
    http_status: int | None
    run_id: str
    run_id_matched: bool
    cancelled: bool | None


@dataclass(frozen=True, slots=True, kw_only=True)
class RunnerCancelReceipt:
    """Decoded Runner cancel response distinguishing signal acceptance from unconfirmed delivery."""

    outcome: RunnerCancelOutcomeEnum
    reason: str
    http_status: int | None
    run_id: str
    run_id_matched: bool
    cancelled: bool | None

    def to_dict(self) -> RunnerCancelReceiptDict:
        """Convert the decoded cancel receipt into a closed TypedDict.

        Args:
            None.
        Return:
            Closed dictionary summarizing the cancel receipt without raw payloads.
        """
        result = RunnerCancelReceiptDict(
            outcome=self.outcome.value,
            reason=self.reason,
            http_status=self.http_status,
            run_id=self.run_id,
            run_id_matched=self.run_id_matched,
            cancelled=self.cancelled,
        )
        return result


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
    if http_status == status.HTTP_404_NOT_FOUND:
        return RunnerCancelReceipt(
            outcome=RunnerCancelOutcomeEnum.CANCEL_UNCONFIRMED,
            reason="http_404",
            http_status=http_status,
            run_id=expected_run_id,
            run_id_matched=False,
            cancelled=None,
        )
    if http_status >= status.HTTP_500_INTERNAL_SERVER_ERROR:
        return RunnerCancelReceipt(
            outcome=RunnerCancelOutcomeEnum.CANCEL_UNCONFIRMED,
            reason="http_5xx",
            http_status=http_status,
            run_id=expected_run_id,
            run_id_matched=False,
            cancelled=None,
        )
    if http_status != status.HTTP_200_OK:
        return RunnerCancelReceipt(
            outcome=RunnerCancelOutcomeEnum.CANCEL_UNCONFIRMED,
            reason=f"http_{http_status}",
            http_status=http_status,
            run_id=expected_run_id,
            run_id_matched=False,
            cancelled=None,
        )

    payload = exchange.payload
    if not isinstance(payload, dict):
        return RunnerCancelReceipt(
            outcome=RunnerCancelOutcomeEnum.CANCEL_UNCONFIRMED,
            reason="invalid_payload",
            http_status=http_status,
            run_id=expected_run_id,
            run_id_matched=False,
            cancelled=None,
        )

    raw_run_id = payload.get("run_id")
    raw_cancelled = payload.get("cancelled")
    if not isinstance(raw_run_id, str) or not isinstance(raw_cancelled, bool):
        return RunnerCancelReceipt(
            outcome=RunnerCancelOutcomeEnum.CANCEL_UNCONFIRMED,
            reason="invalid_payload",
            http_status=http_status,
            run_id=expected_run_id,
            run_id_matched=isinstance(raw_run_id, str) and raw_run_id == expected_run_id,
            cancelled=raw_cancelled if isinstance(raw_cancelled, bool) else None,
        )

    if raw_run_id != expected_run_id:
        return RunnerCancelReceipt(
            outcome=RunnerCancelOutcomeEnum.CANCEL_UNCONFIRMED,
            reason="run_id_mismatch",
            http_status=http_status,
            run_id=expected_run_id,
            run_id_matched=False,
            cancelled=raw_cancelled,
        )

    if not raw_cancelled:
        return RunnerCancelReceipt(
            outcome=RunnerCancelOutcomeEnum.CANCEL_UNCONFIRMED,
            reason="cancelled_false",
            http_status=http_status,
            run_id=expected_run_id,
            run_id_matched=True,
            cancelled=False,
        )

    return RunnerCancelReceipt(
        outcome=RunnerCancelOutcomeEnum.CANCEL_SIGNAL_ACCEPTED,
        reason="accepted",
        http_status=http_status,
        run_id=expected_run_id,
        run_id_matched=True,
        cancelled=True,
    )


class RunnerCalling(BaseCalling):
    """HTTP JSON upstream caller targeting the local heterarchy-runner daemon."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        trace: RequestTrace | None = None,
        failure_scenario: FailureScenario | None = None,
    ) -> None:
        """Initialize a heterarchy-runner JSON caller over the shared pool.

        Args:
            client: Shared bounded asynchronous HTTP client from application lifespan.
            base_url: Validated loopback origin of heterarchy-runner.
            trace: Optional per-request trace sink.
            failure_scenario: Optional explicit BFF failure simulation selector.
        Return:
            None.
        """
        super().__init__(
            client=client,
            base_url=base_url,
            service_name="runner",
            trace=trace,
            failure_scenario=failure_scenario,
        )

    def with_trace(
        self,
        trace: RequestTrace,
        failure_scenario: FailureScenario | None = None,
    ) -> RunnerCalling:
        """Bind one per-request diagnostic trace to this Runner caller.

        Args:
            trace: Request-scoped diagnostic trace buffer.
            failure_scenario: Optional simulated failure mode for testing.
        Return:
            Trace-bound RunnerCalling sharing the underlying HTTP pool.
        """
        result = RunnerCalling(
            client=self._client,
            base_url=self._base_url,
            trace=trace,
            failure_scenario=failure_scenario,
        )
        return result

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
        )
        return result

    async def cancel_run(
        self,
        *,
        run_id: str,
        timeout_seconds: float = 5.0,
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
        )
        return result

    async def read_cli_settings(
        self,
        *,
        params: Mapping[str, str] | None = None,
        timeout_seconds: float = 10.0,
    ) -> UpstreamJsonExchange:
        """Fetch probed CLI tool availability and auth status from heterarchy-runner.

        Args:
            params: Optional configured codex_path, agy_path, and claude_path query overrides.
            timeout_seconds: Bounded upstream probe timeout in seconds.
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
                timeout_seconds=timeout_seconds,
                unbounded_read_timeout=False,
            ),
        )
        return result

    async def update_cli_config(
        self,
        *,
        body: Mapping[str, JsonValue],
        timeout_seconds: float = 10.0,
    ) -> UpstreamJsonExchange:
        """Synchronize registered CLI executable overrides to heterarchy-runner.

        Args:
            body: Mapping containing codex_path, agy_path, and claude_path overrides.
            timeout_seconds: Bounded upstream configuration timeout in seconds.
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
                timeout_seconds=timeout_seconds,
                unbounded_read_timeout=False,
            ),
        )
        return result

    async def read_cli_quotas(
        self,
        *,
        params: Mapping[str, str] | None = None,
        timeout_seconds: float = 15.0,
    ) -> UpstreamJsonExchange:
        """Fetch Codex, Antigravity, and Claude Code quota snapshots from heterarchy-runner.

        Args:
            params: Optional configured codex_path, agy_path, and claude_path query overrides.
            timeout_seconds: Bounded upstream quota probe timeout in seconds.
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
                timeout_seconds=timeout_seconds,
                unbounded_read_timeout=False,
            ),
        )
        return result

    async def diagnostic_probe_mcp_server(
        self,
        *,
        server_id: str,
        workspace_id: str | None,
        body: Mapping[str, JsonValue],
        timeout_seconds: float = 100.0,
    ) -> UpstreamJsonExchange:
        """Send one scoped, registration-matched MCP diagnostic request to Runner.

        Args:
            server_id: Exact persisted MCP server identifier.
            workspace_id: Optional selected workspace UUID for Runner scope checking.
            body: Sanitized one-server registration payload without environment values.
            timeout_seconds: Bounded initialization and tools/list deadline.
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
                timeout_seconds=timeout_seconds,
                unbounded_read_timeout=False,
            ),
        )
        return result
