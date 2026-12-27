"""HTTP routes for the Decision Inbox review of deferred DAG settlement memories."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.memory.console_dag_memory_admission_app import (
    ConsoleDagMemoryAdmissionApplication,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.memory.console_dag_memory_schema import (
    DagMemoryAdmissionReceiptSchema,
    DecideDeferredMemoryRequest,
    PendingMemoryAdmissionsResponse,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-memory"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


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
