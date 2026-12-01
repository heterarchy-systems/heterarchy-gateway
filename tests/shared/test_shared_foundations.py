"""Contract tests for Stage 1 shared file safety, wire validation, scalar, HTTP, and SSE utilities."""

from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID

import pytest
from fastapi import FastAPI, status
from fastapi.testclient import TestClient

from app.shared.base_schema import StrictSchemaModel
from app.shared.sse.sse_streaming import (
    SSE_KEEPALIVE_BYTES,
    DeadlineStreamingResponse,
    build_sse_response_headers,
    encode_sse_frame,
)
from app.shared.types.http_types import (
    ResponseModelDefinition,
    build_response_models,
    build_sse_stream_responses,
    is_http_2xx_success,
    is_http_busy_status,
    is_http_error_status,
    merge_response_models,
)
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
    parse_wire_array,
    parse_wire_bool,
    parse_wire_int,
    parse_wire_str,
    parse_wire_str_tuple,
    parse_wire_uint8,
    parse_wire_uint32,
    parse_wire_uint64,
    parse_wire_uuid_tuple,
    require_wire_object,
    wire_optional,
)


class _DummyErrorModel(StrictSchemaModel):
    detail: str


def test_file_safety_rejects_symlinks_oversized_files_and_invalid_utf8(tmp_path: Path) -> None:
    regular = tmp_path / "regular.txt"
    regular.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    symlink = tmp_path / "link.txt"
    symlink.symlink_to(regular)
    invalid_utf8 = tmp_path / "bad.bin"
    invalid_utf8.write_bytes(b"\xff\xfehello")

    assert is_regular_non_symlink_file(path=regular) is True
    assert is_regular_non_symlink_file(path=symlink) is False
    assert is_regular_non_symlink_file(path=tmp_path) is False
    assert is_regular_non_symlink_file(path=tmp_path / "missing.txt") is False

    assert read_bounded_bytes(path=regular, max_bytes=100) == b"alpha\nbeta\ngamma\n"
    assert read_bounded_bytes(path=regular, max_bytes=5) is None
    assert read_bounded_bytes(path=symlink, max_bytes=100) is None
    assert (
        read_bounded_bytes(path=symlink, max_bytes=100, allow_symlinks=True)
        == b"alpha\nbeta\ngamma\n"
    )

    assert read_bounded_utf8_text(path=invalid_utf8, max_bytes=64) is None
    assert read_bounded_utf8_text(path=invalid_utf8, max_bytes=64, replace_errors=True) is not None

    available, size_bytes, lines = read_bounded_tail_lines(
        path=regular,
        max_tail_bytes=11,
        tail_lines=2,
    )
    assert available is True
    assert size_bytes == len(regular.read_bytes())
    assert lines == ["beta", "gamma"]
    assert read_bounded_tail_lines(
        path=regular,
        max_tail_bytes=10,
        tail_lines=2,
    ) == (True, size_bytes, ["eta", "gamma"])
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
    assert raw == {"a": "ok", "b": 7}
    assert normalize_omitted_wire_fields(raw, ("c", "b")) == {"a": "ok", "b": 7, "c": None}
    assert normalize_omitted_wire_fields("not-a-dict", ("c",)) == "not-a-dict"

    with pytest.raises(ValueError):
        require_wire_object({"a": "ok", "extra": 1}, required_keys=("a",))
    with pytest.raises(ValueError):
        parse_wire_int(True)
    with pytest.raises(ValueError):
        parse_wire_bool(1)
    with pytest.raises(ValueError):
        parse_wire_uint8(256)

    assert parse_wire_uint8(255) == 255
    assert parse_wire_uint32(0) == 0
    assert parse_wire_uint64(2**64 - 1) == 2**64 - 1
    assert parse_wire_str("x") == "x"
    assert parse_wire_bool(False) is False
    assert parse_wire_array([1, 2]) == [1, 2]
    assert parse_wire_str_tuple(["a", "b"]) == ("a", "b")
    assert wire_optional(None, parse_wire_str) is None
    assert wire_optional("hi", parse_wire_str) == "hi"
    uid = "11111111-1111-1111-1111-111111111111"
    assert parse_wire_uuid_tuple([uid]) == (UUID(uid),)

    with pytest.raises(ValueError):
        require_non_nil_uuid(UUID(int=0))
    assert require_non_blank_str("  ok  ") == "  ok  "
    with pytest.raises(ValueError):
        require_non_blank_str("   ")
    assert reject_control_chars("hello\nworld", allow_newlines=True) == "hello\nworld"
    with pytest.raises(ValueError):
        reject_control_chars("hello\nworld", allow_newlines=False)
    assert require_clean_absolute_path("  /opt/heterarchy/work  ") == "/opt/heterarchy/work"
    with pytest.raises(ValueError):
        require_clean_absolute_path("relative/path")


def test_http_types_and_sse_streaming_helpers() -> None:
    assert is_http_2xx_success(status_code=status.HTTP_200_OK) is True
    assert is_http_2xx_success(status_code=status.HTTP_302_FOUND) is False
    assert is_http_error_status(status_code=status.HTTP_302_FOUND) is False
    assert is_http_error_status(status_code=status.HTTP_400_BAD_REQUEST) is True
    assert is_http_busy_status(status_code=status.HTTP_429_TOO_MANY_REQUESTS) is True
    assert is_http_busy_status(status_code=status.HTTP_503_SERVICE_UNAVAILABLE) is True
    assert is_http_busy_status(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR) is False

    base_errors = build_response_models(
        definitions=(
            ResponseModelDefinition(status_code=status.HTTP_404_NOT_FOUND, model=_DummyErrorModel),
        )
    )
    merged = merge_response_models(
        base_errors,
        build_response_models(
            definitions=(
                ResponseModelDefinition(
                    status_code=status.HTTP_409_CONFLICT, model=_DummyErrorModel
                ),
            )
        ),
    )
    assert set(merged) == {status.HTTP_404_NOT_FOUND, status.HTTP_409_CONFLICT}
    sse_responses = build_sse_stream_responses(description="Test stream", error_responses=merged)
    assert status.HTTP_200_OK in sse_responses

    assert SSE_KEEPALIVE_BYTES == b": keepalive\n\n"
    headers = build_sse_response_headers()
    assert headers["cache-control"] == "no-cache"
    assert headers["x-accel-buffering"] == "no"

    frame = encode_sse_frame(
        event="state_changed",
        data='{"ok":true}',
        event_id="1:2",
        retry_ms=2000,
    )
    assert frame == b'event: state_changed\nid: 1:2\nretry: 2000\ndata: {"ok":true}\n\n'
    with pytest.raises(ValueError):
        encode_sse_frame(event="bad\nevent", data="{}")
    with pytest.raises(ValueError):
        encode_sse_frame(event="big", data="abcdef", max_frame_bytes=10)

    closed = False
    test_app = FastAPI()

    @test_app.get("/stream")
    async def stream_route() -> DeadlineStreamingResponse:
        async def body() -> AsyncIterator[bytes]:
            yield encode_sse_frame(event="tick", data="{}")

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
