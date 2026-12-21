"""Workspace scope, lease-free/ephemeral lease policy, and profile resolution for scheduled DAG runs."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from app.console.application.dag_run.console_dag_run_context_app import (
    assert_no_conflicting_forge_lease,
    expected_forge_locator,
    verify_forge_workspace_scope,
    verify_or_register_orchestration_scope,
    verify_pinned_forge_lease,
)
from app.console.exceptions.console_exceptions import ConsoleDagRunPreflightError
from app.console.schema.hub.console_schedule_schema import (
    ScheduledDagRequest,
)
from app.forge.application.forge_inventory_app import ForgeInventoryApplication
from app.forge.application.forge_workspace_app import ForgeWorkspaceApplication
from app.forge.application.inner_dto.forge_envelope_dto import ForgeCommandFailureEnvelopeDto
from app.forge.schema.envelope.forge_envelope_schema import ForgeLocator, ForgeWorkspaceScope
from app.forge.schema.location.forge_location_schema import (
    ForgeLocationListPayload,
    ForgeLocationListRequest,
)
from app.forge.schema.workspace.forge_workspace_inventory_schema import (
    ForgeWorkspaceInventoryPayload,
    ForgeWorkspaceInventoryRequest,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    WorkspaceInventoryEntryStatusEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleBudgetEnum,
    ScheduleComposerApprovalModeEnum,
)

__all__ = [
    "ResolvedScheduledDagContext",
    "ScheduleBlockedPreflightError",
    "expected_forge_locator",
    "is_write_approval_mode",
    "resolve_dag_permissions",
    "resolve_scheduled_dag_context",
]


class ScheduleBlockedPreflightError(Exception):
    """Raised when a scheduled action fails pre-effect scope, skill, or lease verification."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedScheduledDagContext:
    """Verified scope, execution permissions, and lease context for one scheduled DAG run."""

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


def is_write_approval_mode(*, approval_mode: ScheduleComposerApprovalModeEnum | None) -> bool:
    """Report whether the configured approval mode grants workspace write capability.

    Args:
        approval_mode: Optional DAG-run approval mode.
    Return:
        True when workspace writes are permitted.
    """
    result = approval_mode in {
        ScheduleComposerApprovalModeEnum.APPROVE_FOR_ME,
        ScheduleComposerApprovalModeEnum.FULL_ACCESS,
    }
    return result


def resolve_dag_permissions(
    *,
    approval_mode: ScheduleComposerApprovalModeEnum | None,
) -> ExecutionPermissionsSchema:
    """Map scheduled DAG-run approval mode to explicit CLI execution permission flags.

    Args:
        approval_mode: Optional DAG-run approval mode.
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


def _decode_relative_root(*, locator: str, fallback_path: str) -> str:
    """Decode the relative_root token from an hf1 Forge locator string.

    Args:
        locator: Canonical Forge locator string.
        fallback_path: Resolved local workspace path used when locator lacks an hf1 suffix.
    Return:
        Non-empty relative root token.
    """
    parts = locator.split(":", 3)
    if len(parts) == 4 and parts[0] == "hf1" and parts[3]:
        encoded = parts[3]
        padding = "=" * (-len(encoded) % 4)
        try:
            decoded = base64.urlsafe_b64decode(f"{encoded}{padding}".encode("ascii")).decode(
                "utf-8"
            )
            if decoded.strip():
                return decoded
        except ValueError, UnicodeDecodeError:
            pass
    return Path(fallback_path).name or "repo"


async def _refresh_current_forge_scope(
    *,
    forge_calling: ForgeCalling,
    workspace_id: UUID,
    fallback_path: str,
) -> ForgeWorkspaceScope | None:
    """Query Forge inventory for the current location and workspace revisions of workspace_id.

    Args:
        forge_calling: Authenticated Forge command caller.
        workspace_id: Target registered workspace UUID.
        fallback_path: Local host path used as relative_root fallback.
    Return:
        Refreshed ForgeWorkspaceScope if found enabled and registered, else None.
    """
    loc_outcome = await ForgeWorkspaceApplication(forge_calling=forge_calling).list_locations(
        request=ForgeLocationListRequest(
            forge_api=1,
            request_id=uuid4(),
            op=ForgeCommandOpEnum.LOCATION_LIST,
            payload=ForgeLocationListPayload(),
        )
    )
    if isinstance(loc_outcome.response, ForgeCommandFailureEnvelopeDto):
        return None
    inv_app = ForgeInventoryApplication(forge_calling=forge_calling)
    for loc in loc_outcome.response.result["entries"]:
        if loc["state"] != "enabled":
            continue
        loc_uuid = loc["location_id"]
        loc_rev = loc["revision"]
        inv_outcome = await inv_app.read_workspace_inventory(
            request=ForgeWorkspaceInventoryRequest(
                forge_api=1,
                request_id=uuid4(),
                op=ForgeCommandOpEnum.WORKSPACE_INVENTORY,
                payload=ForgeWorkspaceInventoryPayload(
                    location_id=loc_uuid,
                    expected_revision=loc_rev,
                ),
            )
        )
        if isinstance(inv_outcome.response, ForgeCommandFailureEnvelopeDto):
            continue
        inv_res = inv_outcome.response.result
        for entry in inv_res["entries"]:
            if (
                entry["status"] == WorkspaceInventoryEntryStatusEnum.REGISTERED
                and entry["workspace"]["workspace_id"] == workspace_id
            ):
                rel_root = _decode_relative_root(
                    locator=entry["locator"], fallback_path=fallback_path
                )
                return ForgeWorkspaceScope(
                    workspace_id=workspace_id,
                    workspace_revision=entry["workspace"]["workspace_revision"],
                    locator=ForgeLocator(
                        location_id=loc_uuid,
                        expected_revision=inv_res["location_revision"],
                        relative_root=rel_root,
                    ),
                )
    return None


async def resolve_scheduled_dag_context(
    *,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
    request: ScheduledDagRequest,
    resolved_worktree_path: str,
    now_ms: int,
) -> ResolvedScheduledDagContext:
    """Validate scope and resolve lease-free, ephemeral write-lease, or pinned lease context.

    Args:
        forge_calling: Authenticated Forge command caller.
        orchestration_calling: Authenticated Orchestration caller.
        request: Validated ScheduledDagRequest snapshot.
        resolved_worktree_path: Verified local host worktree path.
        now_ms: Current Unix epoch milliseconds.
    Return:
        Immutable ResolvedScheduledDagContext ready for DAG-run launch.
    """
    active_scope = request.scope
    try:
        try:
            locator, verified_root_path = await verify_forge_workspace_scope(
                forge_calling=forge_calling,
                scope=active_scope,
                location_request_id=uuid4(),
                workspace_request_id=uuid4(),
            )
        except ConsoleDagRunPreflightError as stale_error:
            if request.authority is not None or stale_error.code != "SCOPE_STALE":
                raise
            refreshed = await _refresh_current_forge_scope(
                forge_calling=forge_calling,
                workspace_id=request.scope.workspace_id,
                fallback_path=resolved_worktree_path,
            )
            if refreshed is None:
                raise
            active_scope = refreshed
            locator, verified_root_path = await verify_forge_workspace_scope(
                forge_calling=forge_calling,
                scope=active_scope,
                location_request_id=uuid4(),
                workspace_request_id=uuid4(),
            )
        effective_worktree = (
            resolved_worktree_path.strip() or verified_root_path or resolved_worktree_path
        )
        query_scope = await verify_or_register_orchestration_scope(
            orchestration_calling=orchestration_calling,
            scope=active_scope,
            locator=locator,
            allow_register=True,
            register_request_id=uuid4(),
            expected_registered_revision=None,
        )
        permissions = resolve_dag_permissions(approval_mode=request.approval_mode)
        write_requested = is_write_approval_mode(approval_mode=request.approval_mode)
        if request.authority is not None:
            pinned = await verify_pinned_forge_lease(
                forge_calling=forge_calling,
                scope=active_scope,
                writer_lease_id=request.authority.writer_lease_id,
                expected_lease_revision=request.authority.expected_lease_revision,
                now_ms=now_ms,
                request_id=uuid4(),
            )
            return ResolvedScheduledDagContext(
                query_scope=query_scope,
                worktree_path=effective_worktree,
                activity_id=pinned.activity_id,
                lease_id=pinned.lease_id,
                lease_revision=pinned.lease_revision,
                lease_expires_at_ms=pinned.lease_expires_at_ms,
                forge_session_id=pinned.forge_session_id,
                participant_id=request.authority.participant_id,
                permissions=permissions,
                requires_workspace_lock=write_requested,
            )
        if write_requested:
            await assert_no_conflicting_forge_lease(
                forge_calling=forge_calling,
                scope=active_scope,
                locator=locator,
                now_ms=now_ms,
                request_id=uuid4(),
            )
    except ConsoleDagRunPreflightError as error:
        raise ScheduleBlockedPreflightError(f"{error.schedule_prefix}: {error.message}") from error

    ttl_ms = int(ScheduleBudgetEnum.EPHEMERAL_WRITE_LEASE_TTL_MS)
    return ResolvedScheduledDagContext(
        query_scope=query_scope,
        worktree_path=effective_worktree,
        activity_id=uuid4(),
        lease_id=uuid4(),
        lease_revision=1,
        lease_expires_at_ms=now_ms + ttl_ms,
        forge_session_id=None,
        participant_id=uuid4(),
        permissions=permissions,
        requires_workspace_lock=write_requested,
    )
