"""Workspace scope and execution permission resolution for scheduled DAG runs."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from app.console.application.dag_run.console_dag_run_context_app import (
    find_current_forge_scope,
    verify_forge_workspace_scope,
)
from app.console.exceptions.console_exceptions import ConsoleDagRunPreflightError
from app.console.schema.hub.console_schedule_schema import (
    ScheduledDagRequest,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.exception import ForgeExcept
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleComposerApprovalModeEnum,
)

__all__ = [
    "ResolvedScheduledDagContext",
    "ScheduleBlockedPreflightError",
    "is_write_approval_mode",
    "resolve_dag_permissions",
    "resolve_scheduled_dag_context",
]


class ScheduleBlockedPreflightError(Exception):
    """Raised when a scheduled action fails pre-effect scope or skill verification."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedScheduledDagContext:
    """Verified scope and execution permissions for one scheduled DAG run."""

    query_scope: WorkspaceQueryScopeSchema
    worktree_path: str
    participant_id: UUID
    permissions: ExecutionPermissionsSchema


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


async def resolve_scheduled_dag_context(
    *,
    forge_calling: ForgeCalling,
    request: ScheduledDagRequest,
    resolved_worktree_path: str,
) -> ResolvedScheduledDagContext:
    """Validate the workspace scope and resolve the scheduled DAG-run launch context.

    Args:
        forge_calling: Authenticated Forge command caller.
        request: Validated ScheduledDagRequest snapshot.
        resolved_worktree_path: Verified local host worktree path.
    Return:
        Immutable ResolvedScheduledDagContext ready for DAG-run launch.
    """
    try:
        try:
            query_scope, verified_root_path = await verify_forge_workspace_scope(
                forge_calling=forge_calling,
                scope=request.scope,
                location_request_id=uuid4(),
                workspace_request_id=uuid4(),
            )
        except ConsoleDagRunPreflightError as stale_error:
            if stale_error.code != "SCOPE_STALE":
                raise
            try:
                refreshed = await find_current_forge_scope(
                    forge_calling=forge_calling,
                    workspace_id=request.scope.workspace_id,
                )
            except ForgeExcept as error:
                raise ScheduleBlockedPreflightError(f"blocked_forge: {error.message}") from error
            if refreshed is None:
                raise
            query_scope, verified_root_path = await verify_forge_workspace_scope(
                forge_calling=forge_calling,
                scope=refreshed,
                location_request_id=uuid4(),
                workspace_request_id=uuid4(),
            )
        effective_worktree = (
            resolved_worktree_path.strip() or verified_root_path or resolved_worktree_path
        )
        permissions = resolve_dag_permissions(approval_mode=request.approval_mode)
    except ConsoleDagRunPreflightError as error:
        raise ScheduleBlockedPreflightError(f"{error.schedule_prefix}: {error.message}") from error

    return ResolvedScheduledDagContext(
        query_scope=query_scope,
        worktree_path=effective_worktree,
        participant_id=uuid4(),
        permissions=permissions,
    )
