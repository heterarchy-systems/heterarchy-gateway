"""One-time local executor claim and scheduled occurrence receipt transitions."""

from __future__ import annotations

import hmac
from uuid import uuid4

from sqlalchemy import (
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_scheduled_run_app import _occurrence_item
from app.console.application.hub.schedule.console_schedule_intent_app import (
    _preflight_schedule_skills,
)
from app.console.application.hub.schedule.console_schedule_source_app import (
    _action_from_json,
    _resolve_failure_report,
    _verify_source_execution,
)
from app.console.application.hub.schedule.liveness.console_schedule_liveness_app import (
    apply_occurrence_liveness_outcome,
)
from app.console.application.hub.schedule.liveness.console_schedule_tier0_triage_app import (
    record_forced_audit_completion,
)
from app.console.database.console_hub_orm import (
    ScheduledOccurrenceORM,
    ScheduleORM,
)
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
    console_forbidden_error,
    console_invalid_error,
    console_not_found_error,
)
from app.console.schema.hub.console_schedule_schema import (
    ClaimScheduleOccurrenceRequest,
    ClaimScheduleOccurrenceResponse,
    ReportScheduleOccurrenceRequest,
    ScheduledAction,
    ScheduledOccurrenceItem,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScheduleApprovalStateEnum,
    ScheduleBudgetEnum,
    ScheduleOccurrenceStatusEnum,
    ScheduleReportStatusEnum,
)


def _claim_result(
    *,
    row: ScheduledOccurrenceORM,
    claimed: bool,
    claim_token: str | None,
    action: ScheduledAction | None,
) -> ClaimScheduleOccurrenceResponse:
    """Build the strict one-time desktop claim response.

    Args:
        row: Persisted ScheduledOccurrenceORM row.
        claimed: Whether this caller won the dispatch claim.
        claim_token: Secret claim token when claimed, else None.
        action: Validated ScheduledAction when claimed, else None.
    Return:
        ClaimScheduleOccurrenceResponse.
    """
    result = ClaimScheduleOccurrenceResponse(
        claimed=claimed,
        occurrence=_occurrence_item(row=row),
        claim_token=claim_token,
        action=action,
    )
    return result


async def _block_waiting_occurrence(
    *,
    session: AsyncSession,
    row: ScheduledOccurrenceORM,
    error: str,
    now_ms: int,
) -> ClaimScheduleOccurrenceResponse:
    """Record a proven pre-effect validation failure without granting a claim.

    Args:
        session: Open async console database session.
        row: Waiting ScheduledOccurrenceORM row that failed skill preflight.
        error: Sanitized pre-effect block reason.
        now_ms: Current Unix epoch timestamp in milliseconds.
    Return:
        Unclaimed ClaimScheduleOccurrenceResponse reflecting the blocked row.
    """
    changed_id = await session.scalar(
        update(ScheduledOccurrenceORM)
        .where(
            ScheduledOccurrenceORM.occurrence_id == row.occurrence_id,
            ScheduledOccurrenceORM.status == ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value,
            ScheduledOccurrenceORM.revision == row.revision,
        )
        .values(
            status=ScheduleOccurrenceStatusEnum.BLOCKED.value,
            error=error[:1_000],
            updated_at_ms=now_ms,
            revision=ScheduledOccurrenceORM.revision + 1,
        )
        .returning(ScheduledOccurrenceORM.occurrence_id)
        .execution_options(synchronize_session=False)
    )
    if changed_id is not None:
        schedule = await session.get(ScheduleORM, row.schedule_id)
        if schedule is not None:
            schedule.last_run_at_ms = now_ms
            schedule.last_run_status = ScheduleOccurrenceStatusEnum.BLOCKED.value
            schedule.updated_at_ms = now_ms
    await session.commit()
    current = await session.get(
        ScheduledOccurrenceORM,
        row.occurrence_id,
        populate_existing=True,
    )
    if current is None:
        raise console_not_found_error(
            message=f"Schedule occurrence '{row.occurrence_id}' was not found"
        )
    return _claim_result(row=current, claimed=False, claim_token=None, action=None)


async def claim_schedule_occurrence(
    *,
    session: AsyncSession,
    occurrence_id: str,
    payload: ClaimScheduleOccurrenceRequest,
    now_ms: int,
) -> ClaimScheduleOccurrenceResponse:
    """Preflight skills then grant one desktop executor a dispatch transition via database CAS.

    Args:
        session: Open async console database session.
        occurrence_id: Target occurrence identifier.
        payload: Claim request identifying the executor.
        now_ms: Current Unix epoch timestamp in milliseconds.
    Return:
        ClaimScheduleOccurrenceResponse indicating claim ownership and action payload.
    """
    row = await session.get(ScheduledOccurrenceORM, occurrence_id)
    if row is None:
        raise console_not_found_error(
            message=f"Schedule occurrence '{occurrence_id}' was not found"
        )
    if row.status != ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value:
        return _claim_result(row=row, claimed=False, claim_token=None, action=None)
    schedule = await session.get(ScheduleORM, row.schedule_id)
    if (
        schedule is None
        or not schedule.enabled
        or schedule.approval_state != ScheduleApprovalStateEnum.APPROVED.value
        or schedule.trigger_json is None
        or schedule.action_json is None
    ):
        return _claim_result(row=row, claimed=False, claim_token=None, action=None)
    action = _action_from_json(action_json=row.action_json)
    _resolved_skill_ids, skill_error = await _preflight_schedule_skills(
        session=session,
        schedule=schedule,
        action=action,
    )
    if skill_error is not None:
        return await _block_waiting_occurrence(
            session=session,
            row=row,
            error=skill_error,
            now_ms=now_ms,
        )
    schedule_lock_id = await session.scalar(
        update(ScheduleORM)
        .where(
            ScheduleORM.schedule_id == row.schedule_id,
            ScheduleORM.admission_revision == schedule.admission_revision,
        )
        .values(admission_revision=ScheduleORM.admission_revision + 1)
        .returning(ScheduleORM.schedule_id)
        .execution_options(synchronize_session=False)
    )
    if schedule_lock_id is None:
        await session.commit()
        current = await session.get(
            ScheduledOccurrenceORM,
            occurrence_id,
            populate_existing=True,
        )
        if current is None:
            raise console_not_found_error(
                message=f"Schedule occurrence '{occurrence_id}' was not found"
            )
        return _claim_result(row=current, claimed=False, claim_token=None, action=None)
    current_schedule = await session.get(ScheduleORM, row.schedule_id, populate_existing=True)
    if (
        current_schedule is None
        or not current_schedule.enabled
        or current_schedule.approval_state != ScheduleApprovalStateEnum.APPROVED.value
    ):
        await session.commit()
        current = await session.get(
            ScheduledOccurrenceORM,
            occurrence_id,
            populate_existing=True,
        )
        if current is None:
            raise console_not_found_error(
                message=f"Schedule occurrence '{occurrence_id}' was not found"
            )
        return _claim_result(row=current, claimed=False, claim_token=None, action=None)
    claim_token = str(uuid4())
    changed_id = await session.scalar(
        update(ScheduledOccurrenceORM)
        .where(
            ScheduledOccurrenceORM.occurrence_id == occurrence_id,
            ScheduledOccurrenceORM.status == ScheduleOccurrenceStatusEnum.WAITING_EXECUTOR.value,
            ScheduledOccurrenceORM.revision == row.revision,
        )
        .values(
            status=ScheduleOccurrenceStatusEnum.DISPATCHING.value,
            executor_id=str(payload.executor_id),
            claim_token=claim_token,
            dispatch_started_at_ms=now_ms,
            updated_at_ms=now_ms,
            revision=ScheduledOccurrenceORM.revision + 1,
            error=None,
        )
        .returning(ScheduledOccurrenceORM.occurrence_id)
        .execution_options(synchronize_session=False)
    )
    if changed_id is None:
        await session.commit()
        current = await session.get(
            ScheduledOccurrenceORM,
            occurrence_id,
            populate_existing=True,
        )
        if current is None:
            raise console_not_found_error(
                message=f"Schedule occurrence '{occurrence_id}' was not found"
            )
        return _claim_result(row=current, claimed=False, claim_token=None, action=None)
    await session.commit()
    claimed_row = await session.get(
        ScheduledOccurrenceORM,
        occurrence_id,
        populate_existing=True,
    )
    if claimed_row is None:
        raise console_not_found_error(
            message=f"Schedule occurrence '{occurrence_id}' was not found"
        )
    result = _claim_result(
        row=claimed_row,
        claimed=True,
        claim_token=claim_token,
        action=action,
    )
    return result


async def report_schedule_occurrence(
    *,
    session: AsyncSession,
    occurrence_id: str,
    payload: ReportScheduleOccurrenceRequest,
    now_ms: int,
    orchestration_calling: OrchestrationCalling | None,
) -> ScheduledOccurrenceItem:
    """Reconcile source evidence from the original executor with a revision CAS.

    Args:
        session: Open async console database session.
        occurrence_id: Claimed schedule occurrence identifier.
        payload: Executor receipt status, source execution ID, and optional error.
        now_ms: Current Unix epoch timestamp in milliseconds.
        orchestration_calling: Optional Orchestration caller for DAG-run source verification.
    Return:
        Updated ScheduledOccurrenceItem projection.
    """
    row = await session.get(ScheduledOccurrenceORM, occurrence_id)
    if row is None:
        raise console_not_found_error(
            message=f"Schedule occurrence '{occurrence_id}' was not found"
        )
    claim_token = str(payload.claim_token)
    if row.claim_token is None or not hmac.compare_digest(row.claim_token, claim_token):
        raise console_forbidden_error(message="Schedule occurrence claim token is invalid")
    requested_status = str(payload.status)
    execution_id = payload.execution_id.strip() if payload.execution_id is not None else None
    error = payload.error.strip() if payload.error is not None else None
    if error is not None and len(error) > 1_000:
        error = error[:1_000]
    if (
        row.execution_id is not None
        and execution_id is not None
        and row.execution_id != execution_id
    ):
        raise console_conflict_error(
            message="Schedule occurrence source execution ID cannot be replaced"
        )
    execution_id = execution_id or row.execution_id
    if (
        requested_status
        in {
            ScheduleReportStatusEnum.RUN_CREATED.value,
            ScheduleReportStatusEnum.RUNNING.value,
            ScheduleReportStatusEnum.COMPLETED.value,
            ScheduleReportStatusEnum.PARKED.value,
        }
        and execution_id is None
    ):
        raise console_invalid_error(message="This schedule status requires a source execution ID")
    if row.status in {
        ScheduleOccurrenceStatusEnum.COMPLETED.value,
        ScheduleOccurrenceStatusEnum.FAILED.value,
        ScheduleOccurrenceStatusEnum.BLOCKED.value,
        ScheduleOccurrenceStatusEnum.PARKED.value,
    }:
        if (
            row.status == requested_status
            and row.execution_id == execution_id
            and row.error == error
        ):
            return _occurrence_item(row=row)
        raise console_conflict_error(
            message="Terminal schedule occurrence receipt cannot be changed"
        )
    allowed_prior_states = {
        ScheduleOccurrenceStatusEnum.DISPATCHING.value,
        ScheduleOccurrenceStatusEnum.RUN_CREATED.value,
        ScheduleOccurrenceStatusEnum.RUNNING.value,
        ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value,
    }
    if row.status not in allowed_prior_states:
        raise console_conflict_error(
            message="Schedule occurrence is not owned by a desktop executor"
        )
    allowed_transitions = {
        ScheduleOccurrenceStatusEnum.DISPATCHING.value: {
            ScheduleReportStatusEnum.RUN_CREATED.value,
            ScheduleReportStatusEnum.RUNNING.value,
            ScheduleReportStatusEnum.COMPLETED.value,
            ScheduleReportStatusEnum.FAILED.value,
            ScheduleReportStatusEnum.BLOCKED.value,
            ScheduleReportStatusEnum.PARKED.value,
            ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
        },
        ScheduleOccurrenceStatusEnum.RUN_CREATED.value: {
            ScheduleReportStatusEnum.RUN_CREATED.value,
            ScheduleReportStatusEnum.RUNNING.value,
            ScheduleReportStatusEnum.COMPLETED.value,
            ScheduleReportStatusEnum.FAILED.value,
            ScheduleReportStatusEnum.PARKED.value,
            ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
        },
        ScheduleOccurrenceStatusEnum.RUNNING.value: {
            ScheduleReportStatusEnum.RUNNING.value,
            ScheduleReportStatusEnum.COMPLETED.value,
            ScheduleReportStatusEnum.FAILED.value,
            ScheduleReportStatusEnum.PARKED.value,
            ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
        },
        ScheduleOccurrenceStatusEnum.DISPATCH_UNKNOWN.value: {
            ScheduleReportStatusEnum.RUN_CREATED.value,
            ScheduleReportStatusEnum.RUNNING.value,
            ScheduleReportStatusEnum.COMPLETED.value,
            ScheduleReportStatusEnum.FAILED.value,
            ScheduleReportStatusEnum.PARKED.value,
            ScheduleReportStatusEnum.DISPATCH_UNKNOWN.value,
        },
    }
    if requested_status not in allowed_transitions[row.status]:
        raise console_conflict_error(
            message="Schedule occurrence report would move its state backwards"
        )
    if requested_status == ScheduleReportStatusEnum.BLOCKED.value and (
        row.status != ScheduleOccurrenceStatusEnum.DISPATCHING.value
        or row.execution_id is not None
        or execution_id is not None
        or error is None
    ):
        raise console_conflict_error(
            message="Blocked is valid only for a proven pre-effect failure with no source ID"
        )
    observed_revision = row.revision
    action = _action_from_json(action_json=row.action_json)
    if requested_status in {
        ScheduleReportStatusEnum.RUN_CREATED.value,
        ScheduleReportStatusEnum.RUNNING.value,
        ScheduleReportStatusEnum.COMPLETED.value,
        ScheduleReportStatusEnum.PARKED.value,
    }:
        await _verify_source_execution(
            session=session,
            row=row,
            action=action,
            execution_id=execution_id,
            requested_status=requested_status,
            orchestration_calling=orchestration_calling,
        )
        row = await session.get(ScheduledOccurrenceORM, occurrence_id, populate_existing=True)
        if row is None:
            raise console_not_found_error(
                message=f"Schedule occurrence '{occurrence_id}' was not found"
            )
        if (
            row.revision != observed_revision
            or row.claim_token is None
            or not hmac.compare_digest(row.claim_token, claim_token)
        ):
            raise console_conflict_error(
                message="Schedule occurrence changed during source readback"
            )
    target_status = requested_status
    if requested_status == ScheduleReportStatusEnum.FAILED.value:
        target_status, error = await _resolve_failure_report(
            session=session,
            row=row,
            action=action,
            execution_id=execution_id,
            error=error,
            orchestration_calling=orchestration_calling,
        )
        row = await session.get(
            ScheduledOccurrenceORM,
            occurrence_id,
            populate_existing=True,
        )
        if row is None:
            raise console_not_found_error(
                message=f"Schedule occurrence '{occurrence_id}' was not found"
            )
        if (
            row.revision != observed_revision
            or row.claim_token is None
            or not hmac.compare_digest(row.claim_token, claim_token)
        ):
            raise console_conflict_error(
                message="Schedule occurrence changed during source readback"
            )
    raw_summary = payload.result_summary
    cleaned_summary = (
        raw_summary.strip()[: int(ScheduleBudgetEnum.RESULT_SUMMARY_MAX_CHARS)]
        if raw_summary is not None and raw_summary.strip()
        else None
    )
    persisted_summary = (
        cleaned_summary
        if target_status == ScheduleOccurrenceStatusEnum.COMPLETED.value
        else row.result_summary
    )
    changed_id = await session.scalar(
        update(ScheduledOccurrenceORM)
        .where(
            ScheduledOccurrenceORM.occurrence_id == occurrence_id,
            ScheduledOccurrenceORM.revision == observed_revision,
            ScheduledOccurrenceORM.claim_token == claim_token,
        )
        .values(
            status=target_status,
            execution_id=execution_id,
            error=error,
            result_summary=persisted_summary,
            updated_at_ms=now_ms,
            revision=ScheduledOccurrenceORM.revision + 1,
        )
        .returning(ScheduledOccurrenceORM.occurrence_id)
        .execution_options(synchronize_session=False)
    )
    if changed_id is None:
        await session.rollback()
        raise console_conflict_error(message="Schedule occurrence receipt raced another report")
    schedule = await session.get(ScheduleORM, row.schedule_id)
    if schedule is not None:
        schedule.last_run_at_ms = now_ms
        schedule.last_run_status = target_status
        schedule.updated_at_ms = now_ms
        apply_occurrence_liveness_outcome(
            schedule=schedule,
            target_status=target_status,
            error=error,
            settlement_quality=(
                str(payload.settlement_quality) if payload.settlement_quality is not None else None
            ),
            now_ms=now_ms,
        )
        if target_status == ScheduleOccurrenceStatusEnum.COMPLETED.value:
            record_forced_audit_completion(
                schedule=schedule,
                occurrence=row,
                result_summary=persisted_summary,
            )
    await session.commit()
    updated = await session.get(ScheduledOccurrenceORM, occurrence_id, populate_existing=True)
    if updated is None:
        raise console_not_found_error(
            message=f"Schedule occurrence '{occurrence_id}' was not found"
        )
    result = _occurrence_item(row=updated)
    return result
