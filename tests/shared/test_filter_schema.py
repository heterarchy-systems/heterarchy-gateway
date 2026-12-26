"""Contract tests for BaseFilter query, header, body, and diagnostics filter serialization."""

from typing import Annotated

import pytest
from pydantic import Field

from app.shared.filter_module.base_filter import BaseFilter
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
