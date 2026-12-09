"""Keep harness-declared response bounds aligned with the shared transport limits."""

import tomllib
from pathlib import Path

from app.orchestration.application.orchestration_command_utils import (
    ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY,
)
from app.shared.ingredient_element.gateway.request_trace_enums import ContractName
from app.shared.ingredient_element.orchestration.realtime_enums import (
    RealtimeFrameByteLimitEnum,
    RealtimeSourceReadTimeoutSecondsEnum,
)
from app.shared.types.upstream_exchange import DEFAULT_UPSTREAM_EXCHANGE_POLICY


def test_harness_response_bounds_match_the_shared_transport_limit() -> None:
    harness_path = Path(__file__).resolve().parents[2] / ".agents/python_bff_harness/HARNESS.toml"
    harness = tomllib.loads(harness_path.read_text(encoding="utf-8"))
    operations = harness["bff_operations"]

    for operation in operations:
        operation_id = operation["id"]
        if operation_id == ContractName.ORCHESTRATION_EVENTS.value:
            assert operation["kind"] == "stream"
            assert operation["max_response_bytes"] == RealtimeFrameByteLimitEnum.MAX_BYTES
            assert operation["response_budget_scope"] == "frame"
            assert operation["timeout_ms"] == (
                RealtimeSourceReadTimeoutSecondsEnum.IDLE_TIMEOUT_SECONDS * 1000
            )
            assert operation["timeout_scope"] == "read_phase"
        elif operation_id.startswith("orchestration.dag_run_") or (
            operation_id == ContractName.ORCHESTRATION_AUTONOMY_OUTBOX_SYNC.value
        ):
            assert (
                operation["max_response_bytes"]
                == ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY.max_response_bytes
            )
            if "max_request_bytes" in operation:
                assert (
                    operation["max_request_bytes"]
                    == ORCHESTRATION_DAG_RUN_EXCHANGE_POLICY.max_request_bytes
                )
        else:
            assert (
                operation["max_response_bytes"]
                == DEFAULT_UPSTREAM_EXCHANGE_POLICY.max_response_bytes
            )

    assert operations
