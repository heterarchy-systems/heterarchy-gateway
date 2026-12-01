"""Workspace scope, lease-free/ephemeral lease policy, and profile resolution for scheduled Swarms."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import status

from app.console.schema.hub.console_schedule_schema import (
    ScheduledSwarmAuthority,
    ScheduledSwarmRequest,
)
from app.forge.application.forge_workspace_app import ForgeWorkspaceApplication
from app.forge.application.forge_writer_lease_app import ForgeWriterLeaseApplication
from app.forge.application.inner_dto.forge_envelope_dto import ForgeCommandSuccessEnvelopeDto
from app.forge.schema.activity.forge_activity_schema import ForgeActivityListRequest
from app.forge.schema.envelope.forge_envelope_schema import ForgeWorkspaceScope
from app.forge.schema.location.forge_location_schema import ForgeLocationListRequest
from app.forge.schema.workspace.forge_workspace_schema import ForgeWorkspaceListRequest
from app.forge.schema.writer_lease.forge_writer_lease_schema import ForgeWriterLeaseGetRequest
from app.orchestration.application.autonomy.autonomy_scope_app import AutonomyScopeApplication
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
    WorkspaceScopeRegisterRequest,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.forge.forge_enums import ForgeCommandOpEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleBudgetEnum,
    ScheduleComposerApprovalModeEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind


class ScheduleBlockedPreflightError(Exception):
    """Raised when a scheduled action fails pre-effect scope, skill, or lease verification."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedScheduledSwarmContext:
    """Verified scope, execution permissions, and lease context for one scheduled Swarm run."""

    query_scope: WorkspaceQueryScopeSchema
    worktree_path: str
    activity_id: UUID
    lease_id: UUID
    lease_revision: int
    lease_expires_at_ms: int
    forge_session_id: UUID | None
    participant_id: UUID
    permissions: ExecutionPermissionsSchema
    requires_workspace_lock: bool


def expected_forge_locator(*, scope: ForgeWorkspaceScope) -> str:
    """Encode the canonical hf1 Forge locator string for a declared workspace scope.

    Args:
        scope: Revision-pinned Forge workspace scope.
    Return:
        Canonical hf1:<location_id>:<expected_revision>:<base64url_root> string.
    """
    encoded_root = (
        base64.urlsafe_b64encode(scope.locator.relative_root.encode("utf-8"))
        .decode("ascii")
        .rstrip("=")
    )
    result = f"hf1:{scope.locator.location_id}:{scope.locator.expected_revision}:{encoded_root}"
    return result


def is_write_approval_mode(*, approval_mode: ScheduleComposerApprovalModeEnum | None) -> bool:
    """Report whether the configured approval mode grants workspace write capability.

    Args:
        approval_mode: Optional Swarm approval mode.
    Return:
        True when workspace writes are permitted.
    """
    result = approval_mode in {
        ScheduleComposerApprovalModeEnum.APPROVE_FOR_ME,
        ScheduleComposerApprovalModeEnum.FULL_ACCESS,
    }
    return result


def resolve_swarm_permissions(
    *,
    approval_mode: ScheduleComposerApprovalModeEnum | None,
) -> ExecutionPermissionsSchema:
    """Map scheduled Swarm approval mode to explicit CLI execution permission flags.

    Args:
        approval_mode: Optional Swarm approval mode.
    Return:
        Validated ExecutionPermissionsSchema.
    """
    if approval_mode == ScheduleComposerApprovalModeEnum.FULL_ACCESS:
        return ExecutionPermissionsSchema(
            allowWorkspaceWrite=True,
            allowLocalShell=True,
            allowNetwork=True,
        )
    if approval_mode == ScheduleComposerApprovalModeEnum.APPROVE_FOR_ME:
        return ExecutionPermissionsSchema(
            allowWorkspaceWrite=True,
            allowLocalShell=True,
            allowNetwork=False,
        )
    return ExecutionPermissionsSchema(
        allowWorkspaceWrite=False,
        allowLocalShell=False,
        allowNetwork=False,
    )


async def _verify_forge_workspace_scope(
    *,
    forge_calling: ForgeCalling,
    scope: ForgeWorkspaceScope,
) -> str:
    """Verify that the scheduled Forge location and workspace revisions remain current.

    Args:
        forge_calling: Authenticated Forge command caller.
        scope: Declared Forge workspace scope.
    Return:
        Verified canonical Forge locator string.
    """
    app = ForgeWorkspaceApplication(forge_calling=forge_calling)
    loc_outcome = await app.list_locations(
        request=ForgeLocationListRequest.model_validate(
            {
                "forge_api": 1,
                "request_id": uuid4(),
                "op": ForgeCommandOpEnum.LOCATION_LIST,
                "payload": {},
            }
        )
    )
    if not isinstance(loc_outcome.response, ForgeCommandSuccessEnvelopeDto):
        raise ScheduleBlockedPreflightError("blocked_forge: Forge location readback is unavailable")
    matched_locs = [
        entry
        for entry in loc_outcome.response.result["entries"]
        if str(entry["location_id"]) == str(scope.locator.location_id)
        and entry["state"] == "enabled"
        and entry["revision"] == scope.locator.expected_revision
    ]
    if not matched_locs:
        raise ScheduleBlockedPreflightError(
            "stale_scope: scheduled Forge location changed; recreate this schedule."
        )
    ws_outcome = await app.list_workspaces(
        request=ForgeWorkspaceListRequest.model_validate(
            {
                "forge_api": 1,
                "request_id": uuid4(),
                "op": ForgeCommandOpEnum.WORKSPACE_LIST,
                "payload": {
                    "location_id": scope.locator.location_id,
                    "expected_revision": scope.locator.expected_revision,
                },
            }
        )
    )
    if not isinstance(ws_outcome.response, ForgeCommandSuccessEnvelopeDto):
        raise ScheduleBlockedPreflightError(
            "blocked_forge: Forge workspace readback is unavailable"
        )
    expected_locator = expected_forge_locator(scope=scope)
    matched_ws = [
        entry
        for entry in ws_outcome.response.result["entries"]
        if str(entry["workspace_id"]) == str(scope.workspace_id)
        and entry["workspace_revision"] == scope.workspace_revision
        and entry["locator"] == expected_locator
    ]
    if not matched_ws:
        raise ScheduleBlockedPreflightError(
            "stale_scope: scheduled Forge workspace changed; recreate this schedule."
        )
    return expected_locator


async def _ensure_orchestration_scope(
    *,
    orchestration_calling: OrchestrationCalling,
    scope: ForgeWorkspaceScope,
    locator: str,
) -> WorkspaceQueryScopeSchema:
    """Verify or register the matching active WorkspaceScope on Orchestration.

    Args:
        orchestration_calling: Authenticated Orchestration caller.
        scope: Verified Forge workspace scope.
        locator: Verified canonical Forge locator string.
    Return:
        Validated WorkspaceQueryScopeSchema ready for Swarm creation.
    """
    scope_app = AutonomyScopeApplication(orchestration_calling=orchestration_calling)
    query_outcome = await scope_app.fetch_workspace_scope(workspace_id=scope.workspace_id)
    query_response = query_outcome.response
    if (
        query_outcome.status_code != status.HTTP_200_OK
        or query_outcome.body_kind is not UpstreamReplyKind.RESULT
        or "scope" not in query_response
    ):
        raise ScheduleBlockedPreflightError(
            "blocked_authority: Orchestration workspace scope readback failed"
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
        reg = await scope_app.register_scope(
            request=WorkspaceScopeRegisterRequest(
                requestId=uuid4(),
                expectedRevision=0,
                scope=query_scope,
            )
        )
        if reg.status_code != status.HTTP_200_OK or reg.body_kind is not UpstreamReplyKind.RESULT:
            raise ScheduleBlockedPreflightError(
                "blocked_authority: Workspace is not registered with Orchestration."
            )
        return query_scope
    if (
        not existing["active"]
        or existing["locationRevision"] != scope.locator.expected_revision
        or existing["workspaceRevision"] != scope.workspace_revision
        or existing["locator"] != locator
    ):
        raise ScheduleBlockedPreflightError(
            "stale_scope: registered Orchestration scope changed; recreate this schedule."
        )
    return query_scope


async def _assert_no_conflicting_forge_lease(
    *,
    forge_calling: ForgeCalling,
    scope: ForgeWorkspaceScope,
    locator: str,
    now_ms: int,
) -> None:
    """Fail closed when another live Forge activity holds an active writer lease on this workspace.

    Args:
        forge_calling: Authenticated Forge command caller.
        scope: Verified Forge workspace scope.
        locator: Canonical Forge locator string.
        now_ms: Current Unix epoch milliseconds.
    Return:
        None when no conflicting active writer lease exists.
    """
    outcome = await ForgeWorkspaceApplication(forge_calling=forge_calling).list_activities(
        request=ForgeActivityListRequest.model_validate(
            {
                "forge_api": 1,
                "request_id": uuid4(),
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
        raise ScheduleBlockedPreflightError(
            "blocked_authority: could not verify active Forge activity leases before write run"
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
        raise ScheduleBlockedPreflightError(
            "blocked_authority: another active Forge writer lease currently owns this workspace."
        )


async def _resolve_pinned_authority(
    *,
    forge_calling: ForgeCalling,
    scope: ForgeWorkspaceScope,
    authority: ScheduledSwarmAuthority,
    now_ms: int,
) -> tuple[UUID, UUID, int, int, UUID]:
    """Revalidate an explicitly pinned Forge Writer Lease reference.

    Args:
        forge_calling: Authenticated Forge command caller.
        scope: Verified Forge workspace scope.
        authority: Pinned lease and participant identity.
        now_ms: Current Unix epoch milliseconds.
    Return:
        Tuple of (activity_id, lease_id, revision, lease_until_ms, forge_session_id).
    """
    outcome = await ForgeWriterLeaseApplication(forge_calling=forge_calling).read_writer_lease(
        request=ForgeWriterLeaseGetRequest.model_validate(
            {
                "forge_api": 1,
                "request_id": uuid4(),
                "op": ForgeCommandOpEnum.WRITER_LEASE_GET,
                "payload": {
                    "scope": scope,
                    "writer_lease_id": authority.writer_lease_id,
                    "expected_revision": authority.expected_lease_revision,
                },
            }
        )
    )
    if (
        not isinstance(outcome.response, ForgeCommandSuccessEnvelopeDto)
        or outcome.response.result["found"] is False
    ):
        raise ScheduleBlockedPreflightError(
            "blocked_authority: scheduled Writer Lease is stale or expired."
        )
    lease = outcome.response.result
    owner_session_id = lease["owner_session_id"]
    if lease["status"] != "active" or lease["lease_until_ms"] <= now_ms or owner_session_id is None:
        raise ScheduleBlockedPreflightError(
            "blocked_authority: scheduled Writer Lease is stale or expired."
        )
    return (
        UUID(str(lease["activity_id"])),
        UUID(str(lease["writer_lease_id"])),
        int(lease["revision"]),
        int(lease["lease_until_ms"]),
        UUID(str(owner_session_id)),
    )


async def resolve_scheduled_swarm_context(
    *,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
    request: ScheduledSwarmRequest,
    resolved_worktree_path: str,
    now_ms: int,
) -> ResolvedScheduledSwarmContext:
    """Validate scope and resolve lease-free, ephemeral write-lease, or pinned lease context.

    Args:
        forge_calling: Authenticated Forge command caller.
        orchestration_calling: Authenticated Orchestration caller.
        request: Validated ScheduledSwarmRequest snapshot.
        resolved_worktree_path: Verified local host worktree path.
        now_ms: Current Unix epoch milliseconds.
    Return:
        Immutable ResolvedScheduledSwarmContext ready for Swarm creation.
    """
    locator = await _verify_forge_workspace_scope(
        forge_calling=forge_calling,
        scope=request.scope,
    )
    query_scope = await _ensure_orchestration_scope(
        orchestration_calling=orchestration_calling,
        scope=request.scope,
        locator=locator,
    )
    permissions = resolve_swarm_permissions(approval_mode=request.approval_mode)
    write_requested = is_write_approval_mode(approval_mode=request.approval_mode)
    if request.authority is not None:
        act_id, lease_id, lease_rev, lease_until, session_id = await _resolve_pinned_authority(
            forge_calling=forge_calling,
            scope=request.scope,
            authority=request.authority,
            now_ms=now_ms,
        )
        return ResolvedScheduledSwarmContext(
            query_scope=query_scope,
            worktree_path=resolved_worktree_path,
            activity_id=act_id,
            lease_id=lease_id,
            lease_revision=lease_rev,
            lease_expires_at_ms=lease_until,
            forge_session_id=session_id,
            participant_id=request.authority.participant_id,
            permissions=permissions,
            requires_workspace_lock=write_requested,
        )
    if write_requested:
        await _assert_no_conflicting_forge_lease(
            forge_calling=forge_calling,
            scope=request.scope,
            locator=locator,
            now_ms=now_ms,
        )
    ttl_ms = int(ScheduleBudgetEnum.EPHEMERAL_WRITE_LEASE_TTL_MS)
    return ResolvedScheduledSwarmContext(
        query_scope=query_scope,
        worktree_path=resolved_worktree_path,
        activity_id=uuid4(),
        lease_id=uuid4(),
        lease_revision=1,
        lease_expires_at_ms=now_ms + ttl_ms,
        forge_session_id=None,
        participant_id=uuid4(),
        permissions=permissions,
        requires_workspace_lock=write_requested,
    )
