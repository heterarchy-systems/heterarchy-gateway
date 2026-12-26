"""Contract tests for shared file safety, wire validation, JSON, tracing, mapping, and SSE."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Annotated
from uuid import UUID

import pytest
from fastapi import FastAPI, status
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from app.shared.base_schema import StrictRootSchemaModel, StrictSchemaModel
from app.shared.ingredient_element.gateway.request_trace_enums import UpstreamOutcome
from app.shared.sse.sse_streaming import DeadlineStreamingResponse, encode_sse_frame
from app.shared.tracing.request_trace import RequestTrace
from app.shared.types.base_types import JsonValue
from app.shared.types.threaded_mapping import threaded_map
from app.shared.types.upstream_payload import model_to_json_value
from app.shared.types.wire_scalar_types import (
    reject_control_chars,
    require_clean_absolute_path,
    require_non_blank_str,
    require_non_nil_uuid,
)
from app.shared.utils.file_safety import (
    is_regular_non_symlink_file,
    read_bounded_bytes,
    read_bounded_tail_lines,
    read_bounded_utf8_text,
)
from app.shared.utils.wire_type_validation import (
    normalize_omitted_wire_fields,
    parse_wire_bool,
    parse_wire_int,
    parse_wire_uint32,
    parse_wire_uint64,
    parse_wire_uuid_tuple,
    require_wire_object,
)


class _AliasResponse(StrictSchemaModel):
    source_id: Annotated[UUID, Field(alias="sourceId", description="Source identity.")]
    nullable_value: Annotated[
        str | None, Field(alias="nullableValue", description="Explicit nullable value.")
    ]


class _RootResponse(StrictRootSchemaModel[list[str] | None]):
    root: Annotated[list[str] | None, Field(description="Source root value.")]


class _NumberResponse(StrictSchemaModel):
    value: Annotated[float, Field(description="Finite value for JSON serialization.")]


@dataclass(frozen=True, slots=True, kw_only=True)
class _ValueDto:
    value: int


def test_file_safety_rejects_symlinks_oversized_files_and_invalid_utf8(tmp_path: Path) -> None:
    regular = tmp_path / "regular.txt"
    regular.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    symlink = tmp_path / "link.txt"
    symlink.symlink_to(regular)
    invalid_utf8 = tmp_path / "bad.bin"
    invalid_utf8.write_bytes(b"\xff\xfehello")

    assert is_regular_non_symlink_file(path=regular) is True
    assert is_regular_non_symlink_file(path=symlink) is False
    assert read_bounded_bytes(path=regular, max_bytes=5, allow_symlinks=False) is None
    assert read_bounded_bytes(path=symlink, max_bytes=100, allow_symlinks=False) is None
    assert (
        read_bounded_bytes(path=symlink, max_bytes=100, allow_symlinks=True)
        == b"alpha\nbeta\ngamma\n"
    )
    assert read_bounded_utf8_text(path=invalid_utf8, max_bytes=64, allow_symlinks=False) is None
    assert (
        read_bounded_utf8_text(
            path=invalid_utf8, max_bytes=64, replace_errors=True, allow_symlinks=False
        )
        is not None
    )

    size_bytes = len(regular.read_bytes())
    assert read_bounded_tail_lines(path=regular, max_tail_bytes=11, tail_lines=2) == (
        True,
        size_bytes,
        ["beta", "gamma"],
    )
    assert read_bounded_tail_lines(path=regular, max_tail_bytes=10, tail_lines=2) == (
        True,
        size_bytes,
        ["eta", "gamma"],
    )
    assert read_bounded_tail_lines(path=symlink, max_tail_bytes=64, tail_lines=5) == (
        False,
        0,
        [],
    )


def test_wire_type_validation_and_scalar_guards_fail_closed() -> None:
    raw = require_wire_object(
        {"a": "ok", "b": 7},
        required_keys=("a",),
        optional_keys=("b", "c"),
    )
    assert normalize_omitted_wire_fields(raw, ("c", "b")) == {"a": "ok", "b": 7, "c": None}
    assert normalize_omitted_wire_fields("not-a-dict", ("c",)) == "not-a-dict"

    with pytest.raises(ValueError):
        require_wire_object({"a": "ok", "extra": 1}, required_keys=("a",))
    with pytest.raises(ValueError):
        parse_wire_int(True, label="field")
    with pytest.raises(ValueError):
        parse_wire_bool(1, label="field")

    assert parse_wire_uint32(0, label="field") == 0
    assert parse_wire_uint64(2**64 - 1, label="field") == 2**64 - 1
    uid = "11111111-1111-1111-1111-111111111111"
    assert parse_wire_uuid_tuple([uid], label="field") == (UUID(uid),)

    with pytest.raises(ValueError):
        require_non_nil_uuid(UUID(int=0))
    with pytest.raises(ValueError):
        require_non_blank_str("   ", label="String field")
    assert (
        reject_control_chars("hello\nworld", allow_newlines=True, label="String field")
        == "hello\nworld"
    )
    with pytest.raises(ValueError):
        reject_control_chars("hello\nworld", allow_newlines=False, label="String field")
    assert (
        require_clean_absolute_path("  /opt/heterarchy/work  ", label="Path")
        == "/opt/heterarchy/work"
    )
    with pytest.raises(ValueError):
        require_clean_absolute_path("relative/path", label="Path")


def test_model_json_conversion_preserves_aliases_nulls_and_rejects_nonfinite() -> None:
    identity = UUID("11111111-1111-1111-1111-111111111111")
    cases: dict[str, tuple[BaseModel, JsonValue]] = {
        "aliased_fields": (
            _AliasResponse(sourceId=identity, nullableValue=None),
            {"sourceId": str(identity), "nullableValue": None},
        ),
        "root_list": (_RootResponse(root=["alpha", "beta"]), ["alpha", "beta"]),
        "root_null": (_RootResponse(root=None), None),
    }
    for model, expected in cases.values():
        assert model_to_json_value(model) == expected

    for nonfinite in (float("nan"), float("inf")):
        with pytest.raises(ValueError):
            model_to_json_value(_NumberResponse(value=nonfinite))


def test_upstream_outcome_trace_and_threaded_map_contracts() -> None:
    trace = RequestTrace("outcome-trace")
    for service, code in (("forge", 200), ("forge", 202), ("orchestration", 200)):
        trace.record_upstream(service, perf_counter(), 1.0, code, None, None)
    trace.record_upstream_outcome("forge", UpstreamOutcome.UNKNOWN, "Command outcome is unknown")
    snapshot = trace.snapshot()
    assert [event.status for event in snapshot.events] == ["success", "unknown", "success"]
    trace.finish(202, None, None)
    assert [event.status for event in trace.snapshot().events if event.name == "BFF -> Client"] == [
        "unknown"
    ]

    def _double(item: _ValueDto) -> int:
        return item.value * 2

    def _fail_on_five(item: _ValueDto) -> int:
        if item.value == 5:
            raise ValueError("conversion failed")
        return item.value

    for size in (7, 8, 128):
        values = tuple(_ValueDto(value=i) for i in range(size))
        assert threaded_map(_double, values) == [i * 2 for i in range(size)]
    with pytest.raises(ValueError, match="conversion failed"):
        threaded_map(_fail_on_five, tuple(_ValueDto(value=i) for i in range(8)))


def test_sse_streaming_frame_bounds_and_close_callback() -> None:
    frame = encode_sse_frame(
        event="state_changed",
        data='{"ok":true}',
        event_id="1:2",
        retry_ms=2000,
        max_frame_bytes=None,
    )
    assert frame == b'event: state_changed\nid: 1:2\nretry: 2000\ndata: {"ok":true}\n\n'
    with pytest.raises(ValueError):
        encode_sse_frame(
            event="bad\nevent", data="{}", event_id=None, retry_ms=None, max_frame_bytes=None
        )
    with pytest.raises(ValueError):
        encode_sse_frame(
            event="big", data="abcdef", max_frame_bytes=10, event_id=None, retry_ms=None
        )

    closed = False
    test_app = FastAPI()

    @test_app.get("/stream")
    async def stream_route() -> DeadlineStreamingResponse:
        async def body() -> AsyncIterator[bytes]:
            yield encode_sse_frame(
                event="tick", data="{}", event_id=None, retry_ms=None, max_frame_bytes=None
            )

        async def on_close() -> None:
            nonlocal closed
            closed = True

        return DeadlineStreamingResponse(body(), send_timeout_seconds=1.0, on_close=on_close)

    with TestClient(test_app) as client:
        resp = client.get("/stream")
    assert resp.status_code == status.HTTP_200_OK
    assert resp.headers["cache-control"] == "no-cache"
    assert resp.headers["x-accel-buffering"] == "no"
    assert resp.content == b"event: tick\ndata: {}\n\n"
    assert closed is True
