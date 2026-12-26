"""Authoritative Native Organization hard-delete preserving global profiles and presets."""

from uuid import UUID

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.database.console_hub_orm import (
    OrganizationCeoMessageORM,
    ScheduledOccurrenceORM,
    ScheduleORM,
)
from app.console.database.console_item_cleanup_db import (
    hard_delete_console_dag_run_rows,
    hard_delete_console_items,
)
from app.console.schema.hub.console_org_control_schema import DeleteOrganizationResponse
from app.orchestration.application.organization.organization_native_app import (
    OrganizationNativeApplication,
)
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationDeleteResponse,
)
from app.orchestration.utils.orchestration_route_utils import raise_on_orchestration_rejection
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_hub_enums import ConsoleItemKindEnum


async def hard_delete_organization(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    organization_id: UUID,
) -> DeleteOrganizationResponse:
    """Hard-delete one Organization in Orchestration and clean Console org/schedule/CEO/meta rows.

    Strictly preserves global ``agent_profiles``, ``organization_presets``, ``team_presets``,
    ``skill_packages``, and ``console_item_folders``.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
        organization_id: Target Native Organization UUID.
    Return:
        DeleteOrganizationResponse summarizing deleted Orchestration and Console records.
    """
    outcome = await OrganizationNativeApplication(
        calling=orchestration_calling
    ).delete_organization(organization_id=organization_id)
    raise_on_orchestration_rejection(outcome=outcome)
    receipt = OrganizationDeleteResponse.model_validate(outcome.response)
    org_id_str = str(organization_id)
    deleted_dag_run_ids = [str(run_id) for run_id in receipt.deleted_dag_run_ids]
    deleted_team_ids = [str(team_id) for team_id in receipt.deleted_team_ids]

    deleted_ceo_ids = list(
        await session.scalars(
            delete(OrganizationCeoMessageORM)
            .where(OrganizationCeoMessageORM.organization_id == org_id_str)
            .returning(OrganizationCeoMessageORM.message_id)
        )
    )
    schedule_condition = (
        or_(
            ScheduleORM.organization_id == org_id_str,
            ScheduleORM.team_id.in_(deleted_team_ids),
        )
        if deleted_team_ids
        else ScheduleORM.organization_id == org_id_str
    )
    deleted_schedule_ids = list(
        await session.scalars(select(ScheduleORM.schedule_id).where(schedule_condition))
    )
    if deleted_schedule_ids:
        await session.execute(
            delete(ScheduledOccurrenceORM).where(
                ScheduledOccurrenceORM.schedule_id.in_(deleted_schedule_ids)
            )
        )
        await session.execute(
            delete(ScheduleORM).where(ScheduleORM.schedule_id.in_(deleted_schedule_ids))
        )

    await hard_delete_console_items(
        session=session,
        items=[(ConsoleItemKindEnum.ORGANIZATION.value, org_id_str)],
    )
    if deleted_dag_run_ids:
        await hard_delete_console_dag_run_rows(
            session=session,
            dag_run_ids=deleted_dag_run_ids,
        )
    await session.commit()

    result = DeleteOrganizationResponse(
        organization_id=org_id_str,
        deleted=receipt.deleted,
        deleted_dag_run_ids=deleted_dag_run_ids,
        deleted_team_ids=deleted_team_ids,
        deleted_schedule_ids=deleted_schedule_ids,
        deleted_ceo_message_count=len(deleted_ceo_ids),
    )
    return result
