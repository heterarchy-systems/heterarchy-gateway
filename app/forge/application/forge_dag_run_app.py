"""Typed command applications for Forge DAG-run workspace and settlement operations."""

from functools import partial

from app.forge.application.forge_command_utils import (
    execute_forge_operation,
    session_actor_dto,
    workspace_scope_dto,
)
from app.forge.application.forge_dag_run_parsers import (
    parse_converge,
    parse_member_capture,
    parse_purge,
    parse_settle,
    parse_settlement_get,
    parse_workspace_get,
    parse_workspace_provision,
)
from app.forge.application.inner_dto.forge_dag_run_command_dto import (
    ForgeDagRunConvergeCommandDto,
    ForgeDagRunMemberCaptureCommandDto,
    ForgeDagRunPurgeCommandDto,
    ForgeDagRunSettleCommandDto,
    ForgeDagRunSettlementGetCommandDto,
    ForgeDagRunWorkspaceGetCommandDto,
    ForgeDagRunWorkspaceProvisionCommandDto,
)
from app.forge.application.inner_dto.forge_envelope_dto import ForgeCommandOutcomeDto
from app.forge.application.inner_dto.types.forge_dag_run_types import (
    ForgeDagRunConvergenceResponseDict,
    ForgeDagRunMemberOutputResponseDict,
    ForgeDagRunPurgeResponseDict,
    ForgeDagRunSettlementGetResponseDict,
    ForgeDagRunSettleResponseDict,
    ForgeDagRunWorkspaceGetResponseDict,
    ForgeDagRunWorkspaceReceiptResponseDict,
)
from app.forge.schema.dag_run.capture.forge_dag_run_capture_schema import (
    ForgeDagRunMemberCaptureCommandRequest,
)
from app.forge.schema.dag_run.convergence.forge_dag_run_convergence_schema import (
    ForgeDagRunConvergeCommandRequest,
)
from app.forge.schema.dag_run.settlement.forge_dag_run_settlement_schema import (
    ForgeDagRunSettleCommandRequest,
    ForgeDagRunSettlementGetCommandRequest,
)
from app.forge.schema.dag_run.workspace.forge_dag_run_workspace_schema import (
    ForgeDagRunPurgeCommandRequest,
    ForgeDagRunWorkspaceGetCommandRequest,
    ForgeDagRunWorkspaceProvisionCommandRequest,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.ingredient_element.forge.forge_enums import ForgeCommandOpEnum


class ForgeDagRunWorkspaceApplication:
    """Execute Forge DAG-run member workspace commands without taking domain authority."""

    def __init__(self, calling: ForgeCalling) -> None:
        """Bind one request-scoped Forge caller.

        Args:
            calling: Request-scoped authenticated Forge caller.
        Return:
            None.
        """
        self._calling = calling

    async def provision_workspace(
        self,
        request: ForgeDagRunWorkspaceProvisionCommandRequest,
    ) -> ForgeCommandOutcomeDto[ForgeDagRunWorkspaceReceiptResponseDict]:
        """Provision a member workspace through the Forge command endpoint.

        Args:
            request: Complete versioned Forge request and typed payload.
        Return:
            Validated Forge response envelope with its source status.
        """
        payload = request.payload
        command = ForgeDagRunWorkspaceProvisionCommandDto.from_request(
            request=payload,
            scope=workspace_scope_dto(scope=payload.scope).to_dict(),
            actor=session_actor_dto(actor=payload.actor),
        )
        result = await execute_forge_operation(
            calling=self._calling,
            request=request,
            operation=ForgeCommandOpEnum.DAG_RUN_WORKSPACE_PROVISION,
            payload=command.to_dict(),
            parse_result=partial(parse_workspace_provision, payload),
        )
        return result

    async def fetch_workspace(
        self,
        request: ForgeDagRunWorkspaceGetCommandRequest,
    ) -> ForgeCommandOutcomeDto[ForgeDagRunWorkspaceGetResponseDict]:
        """Read a member workspace receipt through Forge.

        Args:
            request: Complete versioned Forge request and typed payload.
        Return:
            Validated Forge response envelope with its source status.
        """
        payload = request.payload
        command = ForgeDagRunWorkspaceGetCommandDto.from_request(
            request=payload,
            scope=workspace_scope_dto(scope=payload.scope).to_dict(),
        )
        result = await execute_forge_operation(
            calling=self._calling,
            request=request,
            operation=ForgeCommandOpEnum.DAG_RUN_WORKSPACE_GET,
            payload=command.to_dict(),
            parse_result=partial(parse_workspace_get, payload),
        )
        return result

    async def capture_member(
        self,
        request: ForgeDagRunMemberCaptureCommandRequest,
    ) -> ForgeCommandOutcomeDto[ForgeDagRunMemberOutputResponseDict]:
        """Capture a member workspace result through Forge.

        Args:
            request: Complete versioned Forge request and typed payload.
        Return:
            Validated Forge response envelope with its source status.
        """
        payload = request.payload
        command = ForgeDagRunMemberCaptureCommandDto.from_request(
            request=payload,
            scope=workspace_scope_dto(scope=payload.scope).to_dict(),
            actor=session_actor_dto(actor=payload.actor),
        )
        result = await execute_forge_operation(
            calling=self._calling,
            request=request,
            operation=ForgeCommandOpEnum.DAG_RUN_MEMBER_CAPTURE,
            payload=command.to_dict(),
            parse_result=partial(parse_member_capture, payload),
        )
        return result

    async def purge(
        self,
        request: ForgeDagRunPurgeCommandRequest,
    ) -> ForgeCommandOutcomeDto[ForgeDagRunPurgeResponseDict]:
        """Purge a DAG-run workspace projection through Forge.

        Args:
            request: Complete versioned Forge request and typed payload.
        Return:
            Validated Forge response envelope with its source status.
        """
        payload = request.payload
        command = ForgeDagRunPurgeCommandDto.from_request(
            request=payload,
            scope=workspace_scope_dto(scope=payload.scope).to_dict(),
            actor=session_actor_dto(actor=payload.actor),
        )
        result = await execute_forge_operation(
            calling=self._calling,
            request=request,
            operation=ForgeCommandOpEnum.DAG_RUN_PURGE,
            payload=command.to_dict(),
            parse_result=partial(parse_purge, payload),
        )
        return result


class ForgeDagRunSettlementApplication:
    """Execute Forge DAG-run convergence and settlement commands without taking domain authority."""

    def __init__(self, calling: ForgeCalling) -> None:
        """Bind one request-scoped Forge caller.

        Args:
            calling: Request-scoped authenticated Forge caller.
        Return:
            None.
        """
        self._calling = calling

    async def converge(
        self,
        request: ForgeDagRunConvergeCommandRequest,
    ) -> ForgeCommandOutcomeDto[ForgeDagRunConvergenceResponseDict]:
        """Compare captured member outputs through Forge.

        Args:
            request: Complete versioned Forge request and typed payload.
        Return:
            Validated Forge response envelope with its source status.
        """
        payload = request.payload
        command = ForgeDagRunConvergeCommandDto.from_request(
            request=payload,
            scope=workspace_scope_dto(scope=payload.scope).to_dict(),
            actor=session_actor_dto(actor=payload.actor),
        )
        result = await execute_forge_operation(
            calling=self._calling,
            request=request,
            operation=ForgeCommandOpEnum.DAG_RUN_CONVERGE,
            payload=command.to_dict(),
            parse_result=partial(parse_converge, payload),
        )
        return result

    async def settle(
        self,
        request: ForgeDagRunSettleCommandRequest,
    ) -> ForgeCommandOutcomeDto[ForgeDagRunSettleResponseDict]:
        """Settle a converged DAG run through Forge.

        Args:
            request: Complete versioned Forge request and typed payload.
        Return:
            Validated Forge response envelope with its source status.
        """
        payload = request.payload
        command = ForgeDagRunSettleCommandDto.from_request(
            request=payload,
            scope=workspace_scope_dto(scope=payload.scope).to_dict(),
            actor=session_actor_dto(actor=payload.actor),
        )
        result = await execute_forge_operation(
            calling=self._calling,
            request=request,
            operation=ForgeCommandOpEnum.DAG_RUN_SETTLE,
            payload=command.to_dict(),
            parse_result=partial(parse_settle, payload),
        )
        return result

    async def fetch_settlement(
        self,
        request: ForgeDagRunSettlementGetCommandRequest,
    ) -> ForgeCommandOutcomeDto[ForgeDagRunSettlementGetResponseDict]:
        """Read the settlement and outbox projection through Forge.

        Args:
            request: Complete versioned Forge request and typed payload.
        Return:
            Validated Forge response envelope with its source status.
        """
        payload = request.payload
        command = ForgeDagRunSettlementGetCommandDto.from_request(
            request=payload,
            scope=workspace_scope_dto(scope=payload.scope).to_dict(),
        )
        result = await execute_forge_operation(
            calling=self._calling,
            request=request,
            operation=ForgeCommandOpEnum.DAG_RUN_SETTLEMENT_GET,
            payload=command.to_dict(),
            parse_result=partial(parse_settlement_get, payload),
        )
        return result
