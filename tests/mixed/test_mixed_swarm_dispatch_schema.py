"""Regression tests for mixed Forge-to-Swarm dispatch request validation."""

import pytest
from pydantic import JsonValue, TypeAdapter, ValidationError

from app.mixed_module.application.mixed_swarm_dispatch_app import (
    _resolve_allow_subagents,
    _resolve_dispatch_permissions,
)
from app.mixed_module.schema.mixed_swarm_dispatch_schema import ForgeDispatchSwarmTurnRequest

_DISPATCH_REQUEST_ADAPTER = TypeAdapter(ForgeDispatchSwarmTurnRequest)


def _dispatch_payload(*, approval_mode: str) -> dict[str, JsonValue]:
    """Build one complete dispatch payload at the public JSON boundary.

    Args:
        approval_mode: Wire approval mode value to validate.
    Return:
        Complete request payload with valid source identities.
    """
    result: dict[str, JsonValue] = {
        "scope": {
            "workspace_id": "11111111-1111-4111-8111-111111111111",
            "workspace_revision": 1,
            "locator": {
                "location_id": "22222222-2222-4222-8222-222222222222",
                "expected_revision": 1,
                "relative_root": "project",
            },
        },
        "writerLeaseId": "33333333-3333-4333-8333-333333333333",
        "expectedLeaseRevision": 1,
        "expectedForgeSessionId": "44444444-4444-4444-8444-444444444444",
        "snapshotRequestId": "55555555-5555-4555-8555-555555555555",
        "snapshotId": "66666666-6666-4666-8666-666666666666",
        "approvalMode": approval_mode,
    }
    return result


def test_dispatch_schema_accepts_declared_approval_mode_strings() -> None:
    """Parse declared modes and the legacy snake-case field spelling."""
    cases: dict[str, tuple[str, dict[str, bool]]] = {
        "read_only": (
            "read-only",
            {"allowWorkspaceWrite": False, "allowLocalShell": False, "allowNetwork": False},
        ),
        "workspace_write": (
            "workspace-write",
            {"allowWorkspaceWrite": True, "allowLocalShell": True, "allowNetwork": False},
        ),
        "full_access": (
            "full-access",
            {"allowWorkspaceWrite": True, "allowLocalShell": True, "allowNetwork": True},
        ),
    }
    for approval_mode, expected_permissions in cases.values():
        request = _DISPATCH_REQUEST_ADAPTER.validate_python(
            _dispatch_payload(approval_mode=approval_mode)
        )
        assert _resolve_dispatch_permissions(request=request) == expected_permissions

    snake_case = _dispatch_payload(approval_mode="workspace-write")
    snake_case["approval_mode"] = snake_case.pop("approvalMode")
    request = _DISPATCH_REQUEST_ADAPTER.validate_python(snake_case)
    assert _resolve_dispatch_permissions(request=request) == cases["workspace_write"][1]


def test_dispatch_schema_rejects_invalid_null_mode_and_missing_required_field() -> None:
    """Reject invalid modes, explicit null modes and incomplete source snapshots."""
    invalid_mode = _dispatch_payload(approval_mode="danger-full-access")
    with pytest.raises(ValidationError):
        _DISPATCH_REQUEST_ADAPTER.validate_python(invalid_mode)

    null_mode = _dispatch_payload(approval_mode="read-only")
    null_mode["approvalMode"] = None
    with pytest.raises(ValidationError):
        _DISPATCH_REQUEST_ADAPTER.validate_python(null_mode)

    missing_snapshot = _dispatch_payload(approval_mode="read-only")
    del missing_snapshot["snapshotId"]
    with pytest.raises(ValidationError):
        _DISPATCH_REQUEST_ADAPTER.validate_python(missing_snapshot)


def test_dispatch_permission_variants_preserve_least_privilege_and_mode_ceiling() -> None:
    """Honor Page omission and prevent explicit flags from widening a selected mode."""
    least_privilege = _dispatch_payload(approval_mode="read-only")
    del least_privilege["approvalMode"]
    request = _DISPATCH_REQUEST_ADAPTER.validate_python(least_privilege)
    assert _resolve_dispatch_permissions(request=request) == {
        "allowWorkspaceWrite": False,
        "allowLocalShell": False,
        "allowNetwork": False,
    }

    permissions_only = _dispatch_payload(approval_mode="read-only")
    del permissions_only["approvalMode"]
    permissions_only["permissions"] = {
        "allowWorkspaceWrite": True,
        "allowLocalShell": True,
        "allowNetwork": True,
    }
    request = _DISPATCH_REQUEST_ADAPTER.validate_python(permissions_only)
    assert _resolve_dispatch_permissions(request=request) == {
        "allowWorkspaceWrite": True,
        "allowLocalShell": True,
        "allowNetwork": True,
    }

    for approval_mode, expected_permissions in (
        (
            "read-only",
            {"allowWorkspaceWrite": False, "allowLocalShell": False, "allowNetwork": False},
        ),
        (
            "workspace-write",
            {"allowWorkspaceWrite": True, "allowLocalShell": True, "allowNetwork": False},
        ),
    ):
        conflicting = _dispatch_payload(approval_mode=approval_mode)
        conflicting["permissions"] = {
            "allowWorkspaceWrite": True,
            "allowLocalShell": True,
            "allowNetwork": True,
        }
        request = _DISPATCH_REQUEST_ADAPTER.validate_python(conflicting)
        assert _resolve_dispatch_permissions(request=request) == expected_permissions

    null_permissions = _dispatch_payload(approval_mode="workspace-write")
    null_permissions["permissions"] = None
    request = _DISPATCH_REQUEST_ADAPTER.validate_python(null_permissions)
    assert _resolve_dispatch_permissions(request=request) == {
        "allowWorkspaceWrite": True,
        "allowLocalShell": True,
        "allowNetwork": False,
    }


def test_dispatch_schema_normalizes_and_validates_allow_subagents() -> None:
    """Default omitted allowSubagents to False, preserve explicit bools, reject non-booleans."""
    base_shapes: dict[str, tuple[dict[str, JsonValue], dict[str, bool]]] = {
        "legacy": (
            {},
            {"allowWorkspaceWrite": False, "allowLocalShell": False, "allowNetwork": False},
        ),
        "approval_mode": (
            {"approvalMode": "workspace-write"},
            {"allowWorkspaceWrite": True, "allowLocalShell": True, "allowNetwork": False},
        ),
        "snake_approval_mode": (
            {"approval_mode": "full-access"},
            {"allowWorkspaceWrite": True, "allowLocalShell": True, "allowNetwork": True},
        ),
        "permissions": (
            {
                "permissions": {
                    "allowWorkspaceWrite": True,
                    "allowLocalShell": False,
                    "allowNetwork": True,
                }
            },
            {"allowWorkspaceWrite": True, "allowLocalShell": False, "allowNetwork": True},
        ),
        "approval_and_permissions": (
            {
                "approvalMode": "workspace-write",
                "permissions": {
                    "allowWorkspaceWrite": True,
                    "allowLocalShell": True,
                    "allowNetwork": True,
                },
            },
            {"allowWorkspaceWrite": True, "allowLocalShell": True, "allowNetwork": False},
        ),
    }

    for shape_name, (extra_fields, expected_permissions) in base_shapes.items():
        omitted_payload = _dispatch_payload(approval_mode="read-only")
        del omitted_payload["approvalMode"]
        omitted_payload.update(extra_fields)
        omitted_request = _DISPATCH_REQUEST_ADAPTER.validate_python(omitted_payload)
        assert _resolve_allow_subagents(request=omitted_request) is False, shape_name
        assert _resolve_dispatch_permissions(request=omitted_request) == expected_permissions

        for expected_allow in (True, False):
            explicit_payload = dict(omitted_payload)
            explicit_payload["allowSubagents"] = expected_allow
            explicit_request = _DISPATCH_REQUEST_ADAPTER.validate_python(explicit_payload)
            assert _resolve_allow_subagents(request=explicit_request) is expected_allow, (
                shape_name,
                expected_allow,
            )
            assert _resolve_dispatch_permissions(request=explicit_request) == expected_permissions

    invalid_values: dict[str, JsonValue] = {
        "string_true": "true",
        "integer_one": 1,
        "integer_zero": 0,
        "explicit_null": None,
    }
    for case_name, invalid_value in invalid_values.items():
        with_mode = _dispatch_payload(approval_mode="workspace-write")
        with_mode["allowSubagents"] = invalid_value
        with pytest.raises(ValidationError, match="allowSubagents"):
            _DISPATCH_REQUEST_ADAPTER.validate_python(with_mode)

        legacy = _dispatch_payload(approval_mode="read-only")
        del legacy["approvalMode"]
        legacy["allowSubagents"] = invalid_value
        with pytest.raises(ValidationError, match="allowSubagents"):
            _DISPATCH_REQUEST_ADAPTER.validate_python(legacy)
        assert case_name  # keep dict keys meaningful in failure tracebacks
