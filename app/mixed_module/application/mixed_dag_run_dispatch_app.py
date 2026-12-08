"""Resolve Forge authority before forwarding one Orchestration DAG-run dispatch."""

from time import time_ns
from uuid import UUID

from fastapi import status

from app.forge.application.forge_writer_lease_app import ForgeWriterLeaseApplication
from app.forge.application.inner_dto.types.forge_writer_lease_types import (
    ForgeWriterLeaseGetResultDict,
)
from app.forge.schema.writer_lease.forge_writer_lease_schema import (
    ForgeWriterLeaseGetRequest,
)
from app.mixed_module.application.mixed_application_utils import require_forge_success
from app.mixed_module.schema.mixed_dag_run_dispatch_schema import (
    ForgeDispatchDagRunTurnApprovalAndPermissionsRequest,
    ForgeDispatchDagRunTurnApprovalModeRequest,
    ForgeDispatchDagRunTurnPermissionsRequest,
    ForgeDispatchDagRunTurnRequest,
    ForgeDispatchDagRunTurnSubagentsFields,
)
from app.orchestration.application.dag_run.dag_run_turn_app import DagRunTurnApplication
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_turn_types import (
    DispatchDagRunTurnResponseDict,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_turn_schema import (
    DispatchDagRunTurnRequest,
    DispatchDagRunTurnWithSubagentsRequest,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPermissionsSchema,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import ForgeExcept
from app.shared.ingredient_element.forge.forge_enums import ForgeCommandOpEnum
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatApprovalModeEnum,
)

_STARTUP_MS = 5_000
_TERMINATION_MS = 2_000
_UNBOUNDED_EXECUTION_MS = 86_400_000


def _resolve_dispatch_permissions(
    *,
    request: ForgeDispatchDagRunTurnRequest,
) -> dict[str, bool]:
    """Resolve Orchestration execution permission flags from explicit flags or approval mode.

    Args:
        request: Validated Forge-fenced DAG-run dispatch request.
    Return:
        CamelCase permission flags for DispatchDagRunTurnRequest.
    """
    approval_mode: ConsoleChatApprovalModeEnum | None = None
    explicit_permissions: ExecutionPermissionsSchema | None = None
    if isinstance(request, ForgeDispatchDagRunTurnApprovalAndPermissionsRequest):
        approval_mode = request.approval_mode
        explicit_permissions = request.permissions
    elif isinstance(request, ForgeDispatchDagRunTurnApprovalModeRequest):
        approval_mode = request.approval_mode
    elif isinstance(request, ForgeDispatchDagRunTurnPermissionsRequest):
        explicit_permissions = request.permissions

    ceilings: dict[ConsoleChatApprovalModeEnum, tuple[bool, bool, bool]] = {
        ConsoleChatApprovalModeEnum.READ_ONLY: (False, False, False),
        ConsoleChatApprovalModeEnum.WORKSPACE_WRITE: (True, True, False),
        ConsoleChatApprovalModeEnum.FULL_ACCESS: (True, True, True),
    }
    if explicit_permissions is None:
        selected_mode = approval_mode or ConsoleChatApprovalModeEnum.READ_ONLY
        allow_write, allow_local_shell, allow_network = ceilings[selected_mode]
    else:
        allow_write = explicit_permissions.allow_workspace_write
        allow_local_shell = explicit_permissions.allow_local_shell
        allow_network = explicit_permissions.allow_network
        if approval_mode is not None:
            ceiling = ceilings[approval_mode]
            allow_write = allow_write and ceiling[0]
            allow_local_shell = allow_local_shell and ceiling[1]
            allow_network = allow_network and ceiling[2]
    result = {
        "allowWorkspaceWrite": allow_write,
        "allowLocalShell": allow_local_shell,
        "allowNetwork": allow_network,
    }
    return result


def _resolve_allow_subagents(*, request: ForgeDispatchDagRunTurnRequest) -> bool:
    """Normalize omitted allowSubagents to False at the Mixed dispatch boundary.

    Args:
        request: Validated Forge-fenced DAG-run dispatch request.
    Return:
        Explicit allowSubagents boolean, or False when omitted.
    """
    result = (
        request.allow_subagents
        if isinstance(request, ForgeDispatchDagRunTurnSubagentsFields)
        else False
    )
    return result


class MixedDagRunDispatchApplication:
    """Forward a read-only turn using current scope, activity and session evidence."""

    def __init__(
        self, forge_calling: ForgeCalling, orchestration_calling: OrchestrationCalling
    ) -> None:
        """Use callers bound to this request's credentials.

        Args:
            forge_calling: Incoming request's Forge caller.
            orchestration_calling: Incoming request's Orchestration caller.
        Return:
            None.
        """
        self._leases = ForgeWriterLeaseApplication(forge_calling=forge_calling)
        self._turns = DagRunTurnApplication(orchestration_calling=orchestration_calling)

    async def dispatch_turn(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        member_id: UUID,
        request: ForgeDispatchDagRunTurnRequest,
        timeout_floor_seconds: float,
    ) -> OrchestrationOutcomeDto[DispatchDagRunTurnResponseDict]:
        """Read the exact Forge lease, then submit one Orchestration mutation.

        Args:
            workspace_id: Route Workspace identity.
            dag_run_id: Run selected for dispatch.
            member_id: Member with a pending wakeup.
            request: Scope, lease fence and snapshot identity.
            timeout_floor_seconds: Configured upstream timeout floor.
        Return:
            Source dispatch receipt or typed source error.
        """
        if request.scope.workspace_id != workspace_id:
            raise ForgeExcept(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="forge_scope_mismatch",
                message="Forge lease scope must match the route workspace",
                request_id=request.snapshot_request_id,
            )

        lookup = ForgeWriterLeaseGetRequest.model_validate(
            {
                "forge_api": 1,
                "request_id": request.snapshot_request_id,
                "op": ForgeCommandOpEnum.WRITER_LEASE_GET,
                "payload": {
                    "scope": request.scope,
                    "writer_lease_id": request.writer_lease_id,
                    "expected_revision": request.expected_lease_revision,
                },
            }
        )
        outcome = await self._leases.read_writer_lease(request=lookup)
        lease_result = require_forge_success(outcome=outcome).result
        dispatch = _dispatch_request(request=request, lease=lease_result)
        result = await self._turns.dispatch_turn(
            workspace_id=workspace_id,
            dag_run_id=dag_run_id,
            member_id=member_id,
            request=dispatch,
            timeout_floor_seconds=timeout_floor_seconds,
        )
        return result


def _dispatch_request(
    request: ForgeDispatchDagRunTurnRequest,
    lease: ForgeWriterLeaseGetResultDict,
) -> DispatchDagRunTurnRequest:
    """Fence dispatch inputs against Forge readback and the remaining lease window."""
    if lease["found"] is False:
        raise ForgeExcept(
            status_code=status.HTTP_404_NOT_FOUND,
            code="forge_writer_lease_not_found",
            message="Forge Writer Lease was not found in the selected workspace",
            request_id=request.snapshot_request_id,
        )

    latest_ms = max(time_ns() // 1_000_000, lease["observed_at_ms"])
    remaining_lease_ms = lease["lease_until_ms"] - latest_ms - _STARTUP_MS - _TERMINATION_MS
    if (
        lease["status"] != "active"
        or lease["owner_session_id"] != request.expected_forge_session_id
        or remaining_lease_ms < 1
    ):
        raise ForgeExcept(
            status_code=status.HTTP_409_CONFLICT,
            code="forge_writer_lease_inactive",
            message="Dispatch requires an active Forge Writer Lease with its expected owner session and time remaining",
            request_id=request.snapshot_request_id,
        )

    dispatch = DispatchDagRunTurnWithSubagentsRequest.model_validate(
        {
            "snapshotRequestId": request.snapshot_request_id,
            "snapshotId": request.snapshot_id,
            "activityId": lease["activity_id"],
            "defaultWorktreePath": "",
            "leaseId": lease["writer_lease_id"],
            "leaseRevision": lease["revision"],
            "leaseExpiresAtMs": lease["lease_until_ms"],
            "mcpGrant": None,
            "permissions": _resolve_dispatch_permissions(request=request),
            "timeouts": {
                "startupTimeoutMs": _STARTUP_MS,
                "executionTimeoutMs": _UNBOUNDED_EXECUTION_MS,
                "terminationGraceMs": _TERMINATION_MS,
            },
            "dispatchedAtMs": None,
            "cleanExitOutputCommitOid": None,
            "cleanExitOutputTreeBlake3Hex": None,
            "forgeSessionId": lease["owner_session_id"],
            "allowSubagents": _resolve_allow_subagents(request=request),
        }
    )
    return dispatch
