"""Contract tests for BaseFilter query, header, body, and diagnostics filter serialization."""

from typing import Annotated

import pytest
from pydantic import Field, ValidationError

from app.shared.filter_module.base_filter import BaseFilter
from app.shared.filter_module.diagnostics_filter import DaemonLogsFilter
from app.shared.filter_module.realtime_header_filter import RealtimeStreamHeaderFilter
from app.shared.ingredient_element.gateway.request_trace_enums import DiagnosticsBudgetEnum
from app.shared.types.base_types import JsonObject
from app.shared.types.wire_scalar_types import INT64_MAX


class _WireQueryFilter(BaseFilter):
    source_revision: Annotated[
        int | None, Field(alias="sourceRevision", description="Optional source revision.")
    ] = None
    include_done: Annotated[
        bool | None, Field(alias="includeDone", description="Include completed observations.")
    ] = None
    tags: Annotated[
        list[str] | None, Field(alias="tag", description="Optional repeated filter tags.")
    ] = None


def test_query_serialization_preserves_aliases_zero_false_and_omission() -> None:
    cases: dict[str, tuple[_WireQueryFilter, dict[str, str]]] = {
        "explicit_values": (
            _WireQueryFilter(sourceRevision=0, includeDone=False),
            {"sourceRevision": "0", "includeDone": "false"},
        ),
        "omitted_values": (_WireQueryFilter(), {}),
    }
    for filters, expected in cases.values():
        assert filters.to_query_params() == expected


def test_query_pairs_preserves_order_and_expands_repeated_list_values() -> None:
    cases: dict[str, tuple[_WireQueryFilter, tuple[tuple[str, str], ...]]] = {
        "scalar_and_list": (
            _WireQueryFilter(sourceRevision=7, includeDone=True, tag=["alpha", "beta"]),
            (
                ("sourceRevision", "7"),
                ("includeDone", "true"),
                ("tag", "alpha"),
                ("tag", "beta"),
            ),
        ),
        "empty": (_WireQueryFilter(), ()),
    }
    for filters, expected in cases.values():
        assert filters.to_query_pairs() == expected


def test_header_serialization_omits_none_and_preserves_wire_header_names() -> None:
    cases: dict[str, tuple[RealtimeStreamHeaderFilter, dict[str, str]]] = {
        "all_headers": (
            RealtimeStreamHeaderFilter(
                authorization="Bearer tok-1",
                last_event_id="12:34",
                session_id="sess-9",
            ),
            {
                "authorization": "Bearer tok-1",
                "last-event-id": "12:34",
                "x-orchestration-session-id": "sess-9",
            },
        ),
        "partial_headers": (
            RealtimeStreamHeaderFilter(last_event_id="1:0"),
            {"last-event-id": "1:0"},
        ),
        "empty": (RealtimeStreamHeaderFilter(), {}),
    }
    for filters, expected in cases.values():
        assert filters.to_headers() == expected


def test_body_serialization_retains_json_types_aliases_and_integer_bounds() -> None:
    cases: dict[str, tuple[_WireQueryFilter, JsonObject]] = {
        "typed_json": (
            _WireQueryFilter(sourceRevision=0, includeDone=False, tag=["one"]),
            {"sourceRevision": 0, "includeDone": False, "tag": ["one"]},
        ),
        "empty": (_WireQueryFilter(), {}),
    }
    for filters, expected in cases.values():
        assert filters.to_body() == expected

    oversized = _WireQueryFilter(sourceRevision=INT64_MAX + 1)
    assert oversized.to_body() == {"sourceRevision": INT64_MAX + 1}

    overflow = _WireQueryFilter(sourceRevision=2**64)
    with pytest.raises(ValueError, match="integer"):
        overflow.to_body()


def test_daemon_logs_filter_enforces_tail_line_alias_default_and_bounds() -> None:
    default_filter = DaemonLogsFilter()
    assert default_filter.tail_lines == int(DiagnosticsBudgetEnum.DEFAULT_TAIL_LINES)
    assert default_filter.to_query_params() == {
        "tailLines": str(int(DiagnosticsBudgetEnum.DEFAULT_TAIL_LINES))
    }

    explicit = DaemonLogsFilter.model_validate({"tailLines": "15"})
    assert explicit.tail_lines == 15
    assert explicit.to_query_params() == {"tailLines": "15"}

    for invalid_value in (0, -1, int(DiagnosticsBudgetEnum.MAX_TAIL_LINES) + 1):
        with pytest.raises(ValidationError):
            DaemonLogsFilter(tailLines=invalid_value)
