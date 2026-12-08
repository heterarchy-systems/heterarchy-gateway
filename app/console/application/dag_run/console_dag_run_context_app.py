"""Shared Forge scope, Orchestration scope, and Writer Lease verification for Console DAG runs."""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from fastapi import status

from app.console.exceptions.console_exceptions import ConsoleDagRunPreflightError
from app.forge.application.forge_inventory_app import ForgeInventoryApplication
from app.forge.application.forge_workspace_app import ForgeWorkspaceApplication
from app.forge.application.forge_writer_lease_app import ForgeWriterLeaseApplication
from app.forge.application.inner_dto.forge_envelope_dto import ForgeCommandSuccessEnvelopeDto
from app.forge.application.inner_dto.types.forge_workspace_inventory_types import (
    ForgeRegisteredInventoryEntryDict,
)
from app.forge.schema.activity.forge_activity_schema import ForgeActivityListRequest
from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.forge.schema.location.forge_location_schema import ForgeLocationListRequest
from app.forge.schema.workspace.forge_workspace_inventory_schema import (
    ForgeWorkspaceInventoryPayload,
    ForgeWorkspaceInventoryRequest,
)
from app.forge.schema.writer_lease.forge_writer_lease_schema import ForgeWriterLeaseGetRequest
from app.orchestration.application.autonomy.autonomy_scope_app import AutonomyScopeApplication
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
    WorkspaceScopeRegisterRequest,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    WorkspaceInventoryEntryStatusEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind


@dataclass(frozen=True, slots=True, kw_only=True)
class PinnedForgeLeaseResult:
    """Verified active Forge Writer Lease attributes bound to an explicit launch or schedule."""

    activity_id: UUID
    lease_id: UUID
    lease_revision: int
    lease_expires_at_ms: int
    forge_session_id: UUID


def expected_forge_locator(*, scope: ForgeWorkspaceScope) -> str:
    """Encode the canonical hf1 Forge locator string for a declared workspace scope.

    Args:
        scope: Revision-pinned Forge workspace scope.
    Return:
        Canonical ``hf1:<location_id>:<expected_revision>:<base64url_root>`` string.
    """
    encoded_root = (
        base64.urlsafe_b64encode(scope.locator.relative_root.encode("utf-8"))
        .decode("ascii")
        .rstrip("=")
    )
    result = f"hf1:{scope.locator.location_id}:{scope.locator.expected_revision}:{encoded_root}"
    return result


def decode_forge_root_path(*, encoded: str) -> str | None:
    """Decode a Forge URL-safe unpadded base64 workspace root path strictly.

    Args:
        encoded: URL-safe unpadded base64 path produced by Forge workspace.inventory.
    Return:
        Validated absolute filesystem path string, or None when invalid.
    """
    if not encoded or "=" in encoded:
        return None
    padding = "=" * (-len(encoded) % 4)
    try:
        raw_bytes = base64.urlsafe_b64decode(f"{encoded}{padding}".encode("ascii"))
        decoded = raw_bytes.decode("utf-8", errors="strict")
    except binascii.Error, UnicodeDecodeError, ValueError:
        return None
    if not decoded or "\x00" in decoded or not Path(decoded).is_absolute():
        return None
    return decoded


async def verify_forge_workspace_scope(
    *,
    forge_calling: ForgeCalling,
    scope: ForgeWorkspaceScope,
    location_request_id: UUID,
    workspace_request_id: UUID,
) -> tuple[str, str | None]:
    """Verify that the target Forge location and workspace revisions remain current.

    Args:
        forge_calling: Authenticated Forge command caller.
        scope: Declared Forge workspace scope.
        location_request_id: Request UUID for ``location.list``.
        workspace_request_id: Request UUID for ``workspace.inventory``.
    Return:
        Tuple ``(expected_locator, decoded_root_path)`` verified against Forge inventory.
    """
    app = ForgeWorkspaceApplication(forge_calling=forge_calling)
    inventory_app = ForgeInventoryApplication(forge_calling=forge_calling)
    loc_outcome = await app.list_locations(
        request=ForgeLocationListRequest.model_validate(
            {
                "forge_api": 1,
                "request_id": location_request_id,
                "op": ForgeCommandOpEnum.LOCATION_LIST,
                "payload": {},
            }
        )
    )
    if not isinstance(loc_outcome.response, ForgeCommandSuccessEnvelopeDto):
        raise ConsoleDagRunPreflightError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="FORGE_UNAVAILABLE",
            message="Forge location readback is unavailable.",
            schedule_prefix="blocked_forge",
        )
    matched_locs = [
        entry
        for entry in loc_outcome.response.result["entries"]
        if str(entry["location_id"]) == str(scope.locator.location_id)
        and entry["state"] == "enabled"
        and entry["revision"] == scope.locator.expected_revision
    ]
    if not matched_locs:
        raise ConsoleDagRunPreflightError(
            status_code=status.HTTP_409_CONFLICT,
            code="SCOPE_STALE",
            message="Forge location changed or is disabled; refresh workspace scope.",
            schedule_prefix="stale_scope",
        )
    inv_outcome = await inventory_app.read_workspace_inventory(
        request=ForgeWorkspaceInventoryRequest(
            forge_api=1,
            request_id=workspace_request_id,
            op=ForgeCommandOpEnum.WORKSPACE_INVENTORY,
            payload=ForgeWorkspaceInventoryPayload(
                location_id=scope.locator.location_id,
                expected_revision=scope.locator.expected_revision,
            ),
        )
    )
    if not isinstance(inv_outcome.response, ForgeCommandSuccessEnvelopeDto):
        raise ConsoleDagRunPreflightError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="FORGE_UNAVAILABLE",
            message="Forge workspace readback is unavailable.",
            schedule_prefix="blocked_forge",
        )
    expected_locator = expected_forge_locator(scope=scope)
    matched_entry: ForgeRegisteredInventoryEntryDict | None = None
    for entry in inv_outcome.response.result["entries"]:
        if (
            entry["status"] == WorkspaceInventoryEntryStatusEnum.REGISTERED
            and str(entry["workspace"]["workspace_id"]) == str(scope.workspace_id)
            and entry["workspace"]["workspace_revision"] == scope.workspace_revision
            and entry["locator"] == expected_locator
        ):
            matched_entry = entry
            break
    if matched_entry is None:
        raise ConsoleDagRunPreflightError(
            status_code=status.HTTP_409_CONFLICT,
            code="SCOPE_STALE",
            message="Forge workspace revision changed; refresh workspace scope.",
            schedule_prefix="stale_scope",
        )
    decoded_root_path = decode_forge_root_path(
        encoded=matched_entry["workspace"]["root_path_base64"]
    )
    return (expected_locator, decoded_root_path)


async def verify_or_register_orchestration_scope(
    *,
    orchestration_calling: OrchestrationCalling,
    scope: ForgeWorkspaceScope,
    locator: str,
    allow_register: bool,
    register_request_id: UUID,
    expected_registered_revision: int | None,
) -> WorkspaceQueryScopeSchema:
    """Verify or register the matching active WorkspaceScope on Orchestration.

    Args:
        orchestration_calling: Authenticated Orchestration caller.
        scope: Verified Forge workspace scope.
        locator: Verified canonical Forge locator string.
        allow_register: Whether to register a missing Orchestration scope when absent.
        register_request_id: Idempotent request UUID used when registering a missing scope.
        expected_registered_revision: Optional client-observed scope revision to verify.
    Return:
        Validated WorkspaceQueryScopeSchema ready for DAG-run launch.
    """
    scope_app = AutonomyScopeApplication(orchestration_calling=orchestration_calling)
    query_outcome = await scope_app.fetch_workspace_scope(workspace_id=scope.workspace_id)
    query_response = query_outcome.response
    if (
        query_outcome.status_code != status.HTTP_200_OK
        or query_outcome.body_kind is not UpstreamReplyKind.RESULT
        or "scope" not in query_response
    ):
        raise ConsoleDagRunPreflightError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="SCOPE_UNAVAILABLE",
            message="Orchestration workspace scope readback failed.",
            schedule_prefix="blocked_authority",
        )
    existing = query_response["scope"]
    query_scope = WorkspaceQueryScopeSchema(
        workspaceId=scope.workspace_id,
        locationId=scope.locator.location_id,
        locationRevision=scope.locator.expected_revision,
        workspaceRevision=scope.workspace_revision,
        locator=locator,
    )
    if existing is None:
        if not allow_register:
            raise ConsoleDagRunPreflightError(
                status_code=status.HTTP_409_CONFLICT,
                code="SCOPE_STALE",
                message=(
                    "Workspace scope is not registered in Orchestration; refresh scope before "
                    "launching with an explicit lease."
                ),
                schedule_prefix="stale_scope",
            )
        reg = await scope_app.register_scope(
            request=WorkspaceScopeRegisterRequest(
                requestId=register_request_id,
                expectedRevision=0,
                scope=query_scope,
            )
        )
        if reg.status_code != status.HTTP_200_OK or reg.body_kind is not UpstreamReplyKind.RESULT:
            is_conflict = reg.status_code == status.HTTP_409_CONFLICT
            raise ConsoleDagRunPreflightError(
                status_code=(
                    status.HTTP_409_CONFLICT if is_conflict else status.HTTP_503_SERVICE_UNAVAILABLE
                ),
                code="SCOPE_STALE" if is_conflict else "SCOPE_UNAVAILABLE",
                message="Workspace is not registered with Orchestration.",
                schedule_prefix="blocked_authority",
            )
        return query_scope
    if (
        not existing["active"]
        or existing["locationId"] != str(scope.locator.location_id)
        or existing["locationRevision"] != scope.locator.expected_revision
        or existing["workspaceRevision"] != scope.workspace_revision
        or existing["locator"] != locator
    ):
        raise ConsoleDagRunPreflightError(
            status_code=status.HTTP_409_CONFLICT,
            code="SCOPE_STALE",
            message="Registered Orchestration workspace scope is stale; refresh workspace scope.",
            schedule_prefix="stale_scope",
        )
    if (
        expected_registered_revision is not None
        and existing["revision"] != expected_registered_revision
    ):
        raise ConsoleDagRunPreflightError(
            status_code=status.HTTP_409_CONFLICT,
            code="SCOPE_STALE",
            message="Client registered workspace scope revision is stale; refresh workspace scope.",
            schedule_prefix="stale_scope",
        )
    return query_scope


async def assert_no_conflicting_forge_lease(
    *,
    forge_calling: ForgeCalling,
    scope: ForgeWorkspaceScope,
    locator: str,
    now_ms: int,
    request_id: UUID,
) -> None:
    """Fail closed when another live Forge activity holds an active writer lease on this workspace.

    Args:
        forge_calling: Authenticated Forge command caller.
        scope: Verified Forge workspace scope.
        locator: Canonical Forge locator string.
        now_ms: Current server Unix epoch milliseconds.
        request_id: Request UUID for ``activity.list``.
    Return:
        None when no conflicting active writer lease exists.
    """
    outcome = await ForgeWorkspaceApplication(forge_calling=forge_calling).list_activities(
        request=ForgeActivityListRequest.model_validate(
            {
                "forge_api": 1,
                "request_id": request_id,
                "op": ForgeCommandOpEnum.ACTIVITY_LIST,
                "payload": {
                    "locator": locator,
                    "workspace_id": scope.workspace_id,
                    "workspace_revision": scope.workspace_revision,
                    "limit": 32,
                },
            }
        )
    )
    if not isinstance(outcome.response, ForgeCommandSuccessEnvelopeDto):
        raise ConsoleDagRunPreflightError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="FORGE_UNAVAILABLE",
            message="Could not verify active Forge activity leases before write run.",
            schedule_prefix="blocked_authority",
        )
    conflicting = [
        item
        for item in outcome.response.result["activities"]
        if item["state"] == "open"
        and item["liveness"] == "live"
        and item["lease_owner_id"] is not None
        and (item["lease_until_ms"] is None or item["lease_until_ms"] > now_ms)
    ]
    if conflicting:
        raise ConsoleDagRunPreflightError(
            status_code=status.HTTP_409_CONFLICT,
            code="LEASE_CONFLICT",
            message="Another active Forge writer lease currently owns this workspace.",
            schedule_prefix="blocked_authority",
        )


async def verify_pinned_forge_lease(
    *,
    forge_calling: ForgeCalling,
    scope: ForgeWorkspaceScope,
    writer_lease_id: UUID,
    expected_lease_revision: int,
    now_ms: int,
    request_id: UUID,
) -> PinnedForgeLeaseResult:
    """Revalidate an explicitly pinned Forge Writer Lease reference against server time.

    Args:
        forge_calling: Authenticated Forge command caller.
        scope: Verified Forge workspace scope.
        writer_lease_id: Claimed active Forge Writer Lease UUID.
        expected_lease_revision: Expected positive Writer Lease revision.
        now_ms: Current server Unix epoch milliseconds.
        request_id: Request UUID for ``writer_lease.get``.
    Return:
        Verified PinnedForgeLeaseResult carrying the active Forge session identity.
    """
    outcome = await ForgeWriterLeaseApplication(forge_calling=forge_calling).read_writer_lease(
        request=ForgeWriterLeaseGetRequest.model_validate(
            {
                "forge_api": 1,
                "request_id": request_id,
                "op": ForgeCommandOpEnum.WRITER_LEASE_GET,
                "payload": {
                    "scope": scope,
                    "writer_lease_id": writer_lease_id,
                    "expected_revision": expected_lease_revision,
                },
            }
        )
    )
    if (
        not isinstance(outcome.response, ForgeCommandSuccessEnvelopeDto)
        or outcome.response.result["found"] is False
    ):
        raise ConsoleDagRunPreflightError(
            status_code=status.HTTP_409_CONFLICT,
            code="LEASE_REQUIRED",
            message="Writer Lease is stale or expired.",
            schedule_prefix="blocked_authority",
        )
    lease = outcome.response.result
    owner_session_id = lease["owner_session_id"]
    if lease["status"] != "active" or lease["lease_until_ms"] <= now_ms or owner_session_id is None:
        raise ConsoleDagRunPreflightError(
            status_code=status.HTTP_409_CONFLICT,
            code="LEASE_REQUIRED",
            message="Writer Lease is stale or expired.",
            schedule_prefix="blocked_authority",
        )
    result = PinnedForgeLeaseResult(
        activity_id=UUID(str(lease["activity_id"])),
        lease_id=UUID(str(lease["writer_lease_id"])),
        lease_revision=int(lease["revision"]),
        lease_expires_at_ms=int(lease["lease_until_ms"]),
        forge_session_id=UUID(str(owner_session_id)),
    )
    return result
