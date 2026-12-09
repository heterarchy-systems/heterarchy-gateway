"""Fail closed when the private harness these conformance tests read is absent."""

from pathlib import Path

import pytest

_HARNESS_DIR = Path(__file__).resolve().parents[2] / ".agents" / "python_bff_harness"


def pytest_configure() -> None:
    """Stop the run before collection instead of skipping harness conformance."""
    if not _HARNESS_DIR.is_dir():
        raise pytest.UsageError(
            "tests/harness requires the private harness at .agents/python_bff_harness; "
            "it is missing, so harness conformance cannot be checked"
        )
