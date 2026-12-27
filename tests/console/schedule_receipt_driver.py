"""Drive the occurrence queue the way the schedule daemon does: read, claim, report."""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import uuid4

import httpx
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_schedule_receipt_app import (
    claim_schedule_occurrence,
    report_schedule_occurrence,
)
from app.console.application.hub.console_scheduled_run_app import load_pending_occurrences
from app.console.schema.hub.console_schedule_schema import (
    ClaimScheduleOccurrenceRequest,
    ClaimScheduleOccurrenceResponse,
    PendingScheduleRun,
    ReportScheduleOccurrenceRequest,
    ScheduledOccurrenceItem,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_hub_enums import ScheduleReportStatusEnum
from tests.shared.scheduled_test_builder import ScheduledTestBuilder


def no_upstream(_request: httpx.Request) -> httpx.Response:
    """Answer every Orchestration read with 404."""
    return httpx.Response(status.HTTP_404_NOT_FOUND, json={"error": "unexpected upstream request"})


def _in_session[ResultT](
    *, builder: ScheduledTestBuilder, work: Callable[[AsyncSession], Awaitable[ResultT]]
) -> ResultT:
    """Run one unit of work in its own database session and event loop."""

    async def run() -> ResultT:
        database = builder.database()
        try:
            async with database.create_session() as session:
                return await work(session)
        finally:
            await database.dispose()

    return asyncio.run(run())


def pending_runs(*, builder: ScheduledTestBuilder) -> list[PendingScheduleRun]:
    """Read the occurrences that wait for an executor."""
    return _in_session(
        builder=builder,
        work=lambda session: load_pending_occurrences(
            session=session, limit=32, now_ms=now_epoch_ms()
        ),
    ).runs


def claim_occurrence(
    *, builder: ScheduledTestBuilder, occurrence_id: str
) -> ClaimScheduleOccurrenceResponse:
    """Try to claim one occurrence as a new executor."""
    return _in_session(
        builder=builder,
        work=lambda session: claim_schedule_occurrence(
            session=session,
            occurrence_id=occurrence_id,
            payload=ClaimScheduleOccurrenceRequest(executor_id=uuid4()),
            now_ms=now_epoch_ms(),
        ),
    )


class ClaimedOccurrence:
    """Report as the executor that holds the claim on one occurrence."""

    def __init__(
        self,
        *,
        builder: ScheduledTestBuilder,
        occurrence_id: str,
        handler: Callable[[httpx.Request], httpx.Response],
    ) -> None:
        claim = claim_occurrence(builder=builder, occurrence_id=occurrence_id)
        assert claim.claimed and claim.claim_token is not None
        self._builder = builder
        self._occurrence_id = occurrence_id
        self._handler = handler
        self._claim_token = claim.claim_token

    def report(
        self, *, report_status: str, execution_id: str, error: str | None
    ) -> ScheduledOccurrenceItem | None:
        """Report one status; None means that it was refused with 409."""
        payload = ReportScheduleOccurrenceRequest.model_validate(
            {
                "claim_token": self._claim_token,
                "status": ScheduleReportStatusEnum(report_status),
                "execution_id": execution_id,
                "error": error,
                "result_summary": None,
                "settlement_quality": None,
            }
        )

        async def send(session: AsyncSession) -> ScheduledOccurrenceItem:
            async with httpx.AsyncClient(transport=httpx.MockTransport(self._handler)) as client:
                return await report_schedule_occurrence(
                    session=session,
                    occurrence_id=self._occurrence_id,
                    payload=payload,
                    now_ms=now_epoch_ms(),
                    orchestration_calling=OrchestrationCalling(
                        client=client,
                        base_url="https://orch.test",
                        authorization=None,
                        trace=None,
                        session_id=None,
                    ),
                )

        try:
            return _in_session(builder=self._builder, work=send)
        except HTTPException as refused:
            if refused.status_code != status.HTTP_409_CONFLICT:
                raise
            return None
