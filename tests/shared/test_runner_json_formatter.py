"""Unit contract tests for RunnerJsonLogFormatter matching heterarchy-runner tracing JSON."""

import json
import logging
import re
import sys

import pytest

from app.shared.health.runner_json_formatter import (
    RunnerJsonLogFormatter,
    format_runner_target,
)

_UTC_MICROS_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")


def _make_record(
    *,
    name: str,
    level: int,
    msg: str,
    args: tuple[int | str, ...] = (),
) -> logging.LogRecord:
    """Create a deterministic LogRecord without mutating global logger registries."""
    record = logging.LogRecord(
        name=name,
        level=level,
        pathname=__file__,
        lineno=42,
        msg=msg,
        args=args,
        exc_info=None,
    )
    record.created = 1_796_657_451.899004
    return record


def test_runner_json_formatter_emits_exact_key_order_timestamp_levels_and_extra_fields() -> None:
    """Verify exact top-level key order, UTC microsecond Z timestamp, level map, and extra merge."""
    formatter = RunnerJsonLogFormatter()
    cases: dict[str, tuple[int, str]] = {
        "debug": (logging.DEBUG, "DEBUG"),
        "info": (logging.INFO, "INFO"),
        "warning_to_warn": (logging.WARNING, "WARN"),
        "error": (logging.ERROR, "ERROR"),
        "critical_to_error": (logging.CRITICAL, "ERROR"),
    }
    for case_name, (py_level, expected_level) in cases.items():
        record = _make_record(
            name="app.console.application.console_cli_app",
            level=py_level,
            msg="updated CLI executable configuration",
        )
        record.__dict__["fields"] = {
            "message": "must-not-overwrite",
            "codex_configured": True,
            "agy_configured": True,
            "claude_configured": True,
            "excluded_build_root_configured": True,
        }
        record.__dict__["case_name"] = case_name

        raw_line = formatter.format(record)
        assert "\n" not in raw_line
        assert ": " not in raw_line
        parsed = json.loads(raw_line)
        assert list(parsed.keys()) == ["timestamp", "level", "fields", "target"]
        assert _UTC_MICROS_PATTERN.fullmatch(parsed["timestamp"]) is not None
        assert parsed["timestamp"] == "2026-12-07T15:30:51.899004Z"
        assert parsed["level"] == expected_level
        assert parsed["target"] == "heterarchy_gateway::console::application::console_cli_app"
        assert next(iter(parsed["fields"].keys())) == "message"
        assert parsed["fields"] == {
            "message": "updated CLI executable configuration",
            "codex_configured": True,
            "agy_configured": True,
            "claude_configured": True,
            "excluded_build_root_configured": True,
            "case_name": case_name,
        }


def test_runner_json_formatter_structures_uvicorn_access_and_exception_records() -> None:
    """Verify uvicorn.access 5-tuple formatting and exc_info error capture."""
    formatter = RunnerJsonLogFormatter()
    access_record = _make_record(
        name="uvicorn.access",
        level=logging.INFO,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:54321", "POST", "/diagnostics/console/cli/enabled", "1.1", 200),
    )
    access_parsed = json.loads(formatter.format(access_record))
    assert list(access_parsed.keys()) == ["timestamp", "level", "fields", "target"]
    assert access_parsed["level"] == "INFO"
    assert access_parsed["target"] == "heterarchy_gateway::access"
    assert access_parsed["fields"] == {
        "message": "completed HTTP request",
        "client_addr": "127.0.0.1:54321",
        "method": "POST",
        "path": "/diagnostics/console/cli/enabled",
        "http_version": "1.1",
        "status": 200,
    }

    try:
        raise RuntimeError("runner stream closed")
    except RuntimeError:
        exc_record = logging.LogRecord(
            name="uvicorn.error",
            level=logging.ERROR,
            pathname=__file__,
            lineno=99,
            msg="upstream failed",
            args=(),
            exc_info=sys.exc_info(),
        )
    exc_parsed = json.loads(formatter.format(exc_record))
    assert exc_parsed["level"] == "ERROR"
    assert exc_parsed["target"] == "heterarchy_gateway::uvicorn"
    assert exc_parsed["fields"]["message"] == "upstream failed"
    assert "RuntimeError: runner stream closed" in exc_parsed["fields"]["error"]


@pytest.mark.parametrize(
    ("logger_name", "expected_target"),
    [
        ("uvicorn.access", "heterarchy_gateway::access"),
        ("uvicorn.error", "heterarchy_gateway::uvicorn"),
        ("uvicorn", "heterarchy_gateway::uvicorn"),
        ("app", "heterarchy_gateway"),
        ("app.bootstrap", "heterarchy_gateway::bootstrap"),
        ("app.shared.redis.redis_store", "heterarchy_gateway::shared::redis::redis_store"),
        ("httpx.client", "httpx::client"),
    ],
)
def test_format_runner_target_maps_namespaces_deterministically(
    logger_name: str,
    expected_target: str,
) -> None:
    """Verify Rust tracing target mapping across gateway, uvicorn, and external logger names."""
    assert format_runner_target(logger_name=logger_name) == expected_target
