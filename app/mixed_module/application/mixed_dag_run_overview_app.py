"""Request-owned Orchestration and Forge DAG-run overview composition."""

from uuid import UUID

from fastapi import status
from pydantic import TypeAdapter, ValidationError

from app.forge.application.forge_dag_run_app import ForgeDagRunSettlementApplication
from app.forge.application.inner_dto.forge_envelope_dto import (
    ForgeCommandSuccessEnvelopeDto,
)
from app.forge.application.inner_dto.types.forge_dag_run_types import (
    ForgeDagRunSettlementGetResponseDict,
)
from app.forge.schema.dag_run.settlement.forge_dag_run_settlement_schema import (
    ForgeDagRunSettlementGetCommandRequest,
    ForgeDagRunSettlementGetRequest,
    ForgeDagRunSettlementGetResponse,
)
from app.forge.schema.envelope.forge_envelope_schema import (
    ForgeLocator,
    ForgeWorkspaceScope,
)
from app.mixed_module.application.inner_dto.mixed_dag_run_overview_inner_dto import (
    MixedDagRunOverviewInnerDto,
)
from app.mixed_module.application.inner_dto.mixed_dependency_failure_inner_dto import (
    MixedDependencyFailureSetDto,
)
from app.mixed_module.application.mixed_application_utils import (
    forge_gateway_failure,
    orchestration_gateway_failure,
    require_forge_success,
    require_orchestration_success,
    run_mixed_fanout_pair,
)
from app.orchestration.application.dag_run.dag_run_run_app import DagRunApplication
from app.orchestration.application.inner_dto.types.dag_run.dag_run_run_types import (
    DagRunInspectionResponseDict,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_run_schema import (
    DagRunInspectionResponse,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import ForgeExcept, OrchestrationExcept
from app.shared.filter_module.mixed_module_filter import MixedDagRunOverviewFilter
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    SettlementJournalStateEnum,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import DagRunStateEnum

_INSPECTION_ADAPTER: TypeAdapter[DagRunInspectionResponseDict] = TypeAdapter(
    DagRunInspectionResponseDict
)


async def _fetch_forge_settlement(
    calling: ForgeCalling,
    request: ForgeDagRunSettlementGetCommandRequest,
) -> ForgeCommandSuccessEnvelopeDto[ForgeDagRunSettlementGetResponseDict]:
    """Fetch the exact caller-scoped Forge settlement observation.

    Args:
        calling: Request-scoped Forge caller carrying its separate credential.
        request: Forge request assembled solely from path and caller query values.
    Return:
        Validated Forge success envelope preserving the caller request identity.
    """
    try:
        outcome = await ForgeDagRunSettlementApplication(calling=calling).fetch_settlement(
            request=request
        )
        result = require_forge_success(outcome=outcome)
        ForgeDagRunSettlementGetResponse.model_validate(result.to_dict())
    except ForgeExcept as error:
        raise forge_gateway_failure(error=error) from error
    except (ValidationError, ValueError) as error:
        invalid_response = ForgeExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="forge_invalid_payload",
            message="Gateway could not validate the Forge settlement projection",
            retryable=False,
            request_id=request.request_id,
        )
        raise forge_gateway_failure(error=invalid_response) from error
    return result


async def _fetch_orchestration_inspection(
    calling: OrchestrationCalling,
    workspace_id: UUID,
    dag_run_id: UUID,
) -> DagRunInspectionResponseDict:
    """Fetch and type-check the matching Orchestration run inspection.

    Args:
        calling: Request-scoped Orchestration caller with its own credential.
        workspace_id: Workspace identity selected by the route path.
        dag_run_id: DAG-run identity selected by the route path.
    Return:
        Validated complete source inspection dictionary.
    """
    try:
        outcome = await DagRunApplication(calling=calling).inspect_dag_run(
            workspace_id=workspace_id,
            dag_run_id=dag_run_id,
        )
        result = require_orchestration_success(outcome=outcome, result_adapter=_INSPECTION_ADAPTER)
        DagRunInspectionResponse.model_validate(result)
    except OrchestrationExcept as error:
        raise orchestration_gateway_failure(error=error) from error
    except (ValidationError, ValueError) as error:
        invalid_response = OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="orchestration_invalid_payload",
            message="Gateway could not validate the DAG-run inspection projection",
            retryable=False,
            workspace_id=workspace_id,
        )
        raise orchestration_gateway_failure(error=invalid_response) from error
    return result


def _forge_settlement_request(
    workspace_id: UUID,
    dag_run_id: UUID,
    filters: MixedDagRunOverviewFilter,
) -> ForgeDagRunSettlementGetCommandRequest:
    """Build the strict Forge lookup request from explicit caller context.

    Args:
        workspace_id: Workspace identity selected by the route path.
        dag_run_id: DAG-run identity selected by the route path.
        filters: Required caller-supplied Forge request and locator values.
    Return:
        Complete source request with no synthesized locator or revision data.
    """
    scope = ForgeWorkspaceScope(
        workspace_id=workspace_id,
        workspace_revision=filters.workspace_revision,
        locator=ForgeLocator(
            location_id=filters.location_id,
            expected_revision=filters.expected_revision,
            relative_root=filters.relative_root,
        ),
    )
    payload = ForgeDagRunSettlementGetRequest(
        scope=scope,
        dag_run_id=dag_run_id,
    )
    result = ForgeDagRunSettlementGetCommandRequest(
        forge_api=1,
        request_id=filters.forge_request_id,
        op=ForgeCommandOpEnum.DAG_RUN_SETTLEMENT_GET,
        payload=payload,
    )
    return result


class MixedDagRunOverviewApplication:
    """Compose two validated DAG-run read projections under one request owner."""

    def __init__(
        self,
        forge_calling: ForgeCalling,
        orchestration_calling: OrchestrationCalling,
    ) -> None:
        """Bind request-scoped backend callers for the composition.

        Args:
            forge_calling: Caller carrying only the Forge request credential.
            orchestration_calling: Caller carrying only the Orchestration credential.
        Return:
            None.
        """
        self._forge_calling = forge_calling
        self._orchestration_calling = orchestration_calling

    async def execute(
        self,
        workspace_id: UUID,
        dag_run_id: UUID,
        filters: MixedDagRunOverviewFilter,
    ) -> MixedDagRunOverviewInnerDto | MixedDependencyFailureSetDto:
        """Read and compose the caller-scoped Forge and DAG-run observations.

        Args:
            workspace_id: Workspace identity selected by the route path.
            dag_run_id: DAG-run identity selected by the route path.
            filters: Required Forge scope plus optional observation filters.
        Return:
            Typed overview result or exact dependency failure collection.
        """
        forge_request = _forge_settlement_request(
            workspace_id=workspace_id, dag_run_id=dag_run_id, filters=filters
        )
        fanout = await run_mixed_fanout_pair(
            left=_fetch_forge_settlement(calling=self._forge_calling, request=forge_request),
            right=_fetch_orchestration_inspection(
                calling=self._orchestration_calling,
                workspace_id=workspace_id,
                dag_run_id=dag_run_id,
            ),
        )
        if isinstance(fanout, MixedDependencyFailureSetDto):
            result: MixedDagRunOverviewInnerDto | MixedDependencyFailureSetDto = fanout
            return result

        forge_result, orchestration_result = fanout
        receipt = forge_result.result["receipt"]
        settlement_state = (
            SettlementJournalStateEnum(receipt["state"]) if receipt is not None else None
        )
        run_state = DagRunStateEnum(orchestration_result["run"]["state"])
        matches_filter = filters.matches_observation(
            run_state=run_state, settlement_state=settlement_state
        )
        result = MixedDagRunOverviewInnerDto(
            workspace_id=workspace_id,
            dag_run_id=dag_run_id,
            forge=forge_result,
            orchestration=orchestration_result,
            matches_filter=matches_filter,
        )
        return result
