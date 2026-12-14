"""HTTP routes for G5 DAG settlement memory admission receipts and Decision Inbox promotion."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.memory.console_dag_memory_admission_app import (
    ConsoleDagMemoryAdmissionApplication,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.memory.console_dag_memory_schema import (
    AdmitDagSettlementMemoryRequest,
    AdmitDagSettlementMemoryResponse,
    DagMemoryAdmissionReceiptSchema,
    DecideDeferredMemoryRequest,
    PendingMemoryAdmissionsResponse,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.orchestration.schema.types.dag_run_types import NonNilCanonicalDagRunUUID
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-memory"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.post(
    "/workspaces/{workspace_id}/dag-runs/{dag_run_id}/memory-admissions",
    response_model=AdmitDagSettlementMemoryResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def admit_dag_settlement_memory_route(
    workspace_id: NonNilCanonicalDagRunUUID,
    dag_run_id: NonNilCanonicalDagRunUUID,
    payload: AdmitDagSettlementMemoryRequest,
    session: FromDishka[AsyncSession],
    alexandria_calling: FromDishka[AlexandriaCalling],
) -> AdmitDagSettlementMemoryResponse:
    """Admit, stage to Decision Inbox, or audit-reject DAG settlement memory candidates.

    Args:
        workspace_id: Target Workspace UUID from the URL path.
        dag_run_id: Settled DAG-run UUID from the URL path.
        payload: Validated three-tier memory candidate batch and provenance.
        session: Request-scoped Console database session.
        alexandria_calling: Pooled Alexandria HTTP caller.
    Return:
        AdmitDagSettlementMemoryResponse with idempotent per-candidate receipts.
    """
    result = await ConsoleDagMemoryAdmissionApplication(
        session=session,
        alexandria_calling=alexandria_calling,
    ).admit_settlement_memories(
        workspace_id=workspace_id,
        dag_run_id=dag_run_id,
        request=payload,
    )
    return result


@router.get(
    "/memory-admissions/pending",
    response_model=PendingMemoryAdmissionsResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_pending_memory_admissions_route(
    session: FromDishka[AsyncSession],
    alexandria_calling: FromDishka[AlexandriaCalling],
) -> PendingMemoryAdmissionsResponse:
    """List ADR-grade DAG settlement memories awaiting human Decision Inbox review.

    Args:
        session: Request-scoped Console database session.
        alexandria_calling: Pooled Alexandria HTTP caller.
    Return:
        PendingMemoryAdmissionsResponse listing pending/held entries and provenance.
    """
    result = await ConsoleDagMemoryAdmissionApplication(
        session=session,
        alexandria_calling=alexandria_calling,
    ).list_pending_decisions()
    return result


@router.post(
    "/memory-admissions/{decision_id}/decide",
    response_model=DagMemoryAdmissionReceiptSchema,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def decide_deferred_memory_admission_route(
    decision_id: str,
    payload: DecideDeferredMemoryRequest,
    session: FromDishka[AsyncSession],
    alexandria_calling: FromDishka[AlexandriaCalling],
) -> DagMemoryAdmissionReceiptSchema:
    """Promote, hold, or discard one deferred settlement memory candidate.

    Args:
        decision_id: Staged Decision Inbox identifier.
        payload: Operator action (``promote_to_alexandria``, ``hold``, or ``discard``).
        session: Request-scoped Console database session.
        alexandria_calling: Pooled Alexandria HTTP caller.
    Return:
        DagMemoryAdmissionReceiptSchema including Alexandria receipt when promoted.
    """
    result = await ConsoleDagMemoryAdmissionApplication(
        session=session,
        alexandria_calling=alexandria_calling,
    ).decide_deferred_memory(
        decision_id=decision_id,
        request=payload,
    )
    return result
