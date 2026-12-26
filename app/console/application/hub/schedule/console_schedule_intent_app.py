"""Schedule intent, workspace binding, and just-in-time skill validation."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from fastapi import status
from pydantic import TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.database.console_hub_orm import ScheduleORM, SkillPackageORM
from app.console.exceptions.console_exceptions import console_invalid_error
from app.console.schema.hub.console_schedule_schema import (
    ScheduledAction,
    ScheduledChatAction,
    ScheduledDagAction,
    ScheduledDiscussionAction,
    ScheduleTrigger,
)
from app.console.utils.chat_context_utils import resolve_attached_skill_instructions
from app.console.utils.schedule_time_utils import next_cron_run_at_ms
from app.console.utils.time_utils import now_epoch_ms
from app.orchestration.application.organization.organization_native_app import (
    OrganizationNativeApplication,
)
from app.orchestration.utils.orchestration_route_utils import raise_on_orchestration_rejection
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept


@dataclass(frozen=True, slots=True, kw_only=True)
class PreparedScheduleIntent:
    """Validated inline schedule intent columns ready to persist on ScheduleORM."""

    trigger_json: str
    action_json: str
    skill_ids_json: tuple[str, ...]
    package_skill_ids_json: tuple[str, ...]
    next_run_at_ms: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ScheduleTeamTarget:
    """Normalized schedule team target: none, legacy workspace team, or native Organization team."""

    team_id: str | None
    organization_id: str | None


def is_canonical_non_nil_uuid(*, value: str) -> bool:
    """Report whether a value is a canonical lowercase hyphenated non-nil UUID.

    Args:
        value: Trimmed identifier candidate.
    Return:
        True when the value round-trips as a canonical non-nil UUID.
    """
    try:
        parsed = UUID(value)
    except ValueError:
        return False
    return parsed.int != 0 and str(parsed) == value


def resolve_schedule_team_target(
    *, team_id: str | None, organization_id: str | None
) -> ScheduleTeamTarget:
    """Normalize and validate the exactly-one team target of a schedule.

    Args:
        team_id: Optional raw Team identifier.
        organization_id: Optional raw native Organization identifier.
    Return:
        ScheduleTeamTarget with blank values collapsed to None.
    """
    cleaned_team = team_id.strip() if team_id is not None and team_id.strip() else None
    cleaned_org = (
        organization_id.strip() if organization_id is not None and organization_id.strip() else None
    )
    if cleaned_org is None:
        return ScheduleTeamTarget(team_id=cleaned_team, organization_id=None)
    if cleaned_team is None:
        raise console_invalid_error(message="organization_id requires team_id")
    if not (
        is_canonical_non_nil_uuid(value=cleaned_org)
        and is_canonical_non_nil_uuid(value=cleaned_team)
    ):
        raise console_invalid_error(
            message="Native Organization team targets require canonical lowercase UUIDs"
        )
    return ScheduleTeamTarget(team_id=cleaned_team, organization_id=cleaned_org)


async def require_schedule_organization_in_project(
    *,
    orchestration_calling: OrchestrationCalling,
    workspace_id: str | None,
    organization_id: str | None,
) -> None:
    """Refuse a schedule naming an Organization that is not an ACTIVE one of its workspace.

    Args:
        orchestration_calling: Request-scoped Orchestration caller.
        workspace_id: Workspace the written schedule row will carry.
        organization_id: Normalized Organization the written schedule row will carry.
    Return:
        None when the schedule names no Organization or names any active Organization of the workspace.
    """
    if organization_id is None:
        return
    cleaned = workspace_id.strip() if workspace_id is not None else ""
    if is_canonical_non_nil_uuid(value=cleaned):
        outcome = await OrganizationNativeApplication(
            calling=orchestration_calling
        ).fetch_workspace_organizations(workspace_id=UUID(cleaned))
        raise_on_orchestration_rejection(outcome=outcome)
        read = outcome.response
        if "organizations" in read and any(
            entry["organization"]["organizationId"] == organization_id
            for entry in read["organizations"]
        ):
            return
    raise BaseExcept(
        status_code=status.HTTP_409_CONFLICT,
        code="SCHEDULE_ORGANIZATION_NOT_IN_PROJECT",
        message=(
            f"Organization {organization_id} is not an active Organization of workspace "
            f"{workspace_id}"
        ),
        retryable=False,
    )


def _prompt_text(*, action: ScheduledAction) -> str:
    """Select the user-provided objective from the explicit action variant.

    Args:
        action: Validated ScheduledAction union variant.
    Return:
        Objective prompt text associated with the action.
    """
    if isinstance(action, ScheduledChatAction):
        result = action.request.message
    elif isinstance(action, ScheduledDiscussionAction):
        result = action.request.goal
    elif isinstance(action, ScheduledDagAction):
        result = action.request.prompt
    else:
        raise console_invalid_error(message="Unsupported schedule action")
    return result


def _action_attached_skills(*, action: ScheduledAction) -> list[str]:
    """Read skill identifiers already declared inside a typed chat or Discussion action.

    Args:
        action: Validated ScheduledAction union variant.
    Return:
        Deduplicated list of trimmed skill identifiers.
    """
    if isinstance(action, ScheduledChatAction):
        source = action.request.attached_skills
    elif isinstance(action, ScheduledDiscussionAction):
        source = action.request.attached_skills
    else:
        source = ()
    result = list(dict.fromkeys(skill.strip() for skill in source if skill.strip()))
    return result


def _workspace_root_for_action(*, action: ScheduledAction) -> Path | None:
    """Select the action's declared local root for workspace-scoped skill lookup.

    Args:
        action: Validated ScheduledAction union variant.
    Return:
        Declared workspace Path when configured, otherwise None.
    """
    if isinstance(action, ScheduledChatAction):
        raw_path = action.request.workspace_path
    elif isinstance(action, ScheduledDiscussionAction):
        raw_path = action.request.workspace_path
    else:
        raw_path = action.request.workspace_host_path
    if raw_path is None or not raw_path.strip():
        return None
    return Path(raw_path)


def _resolve_explicit_workspace_root(
    *,
    path: Path,
) -> tuple[Path | None, str | None]:
    """Require an explicitly configured local workspace directory to remain available.

    Args:
        path: Declared workspace directory path.
    Return:
        Tuple of ``(resolved_directory, error_detail)``.
    """
    if not path.is_absolute() or path.is_symlink():
        return (None, "Configured workspace path is not a valid absolute directory")
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        return (None, "Configured workspace directory is no longer available")
    if resolved.is_symlink() or not resolved.is_dir():
        return (None, "Configured workspace path is not a valid directory")
    return (resolved, None)


async def _preflight_schedule_skills(
    *,
    session: AsyncSession,
    schedule: ScheduleORM,
    action: ScheduledAction,
) -> tuple[list[str], str | None]:
    """Resolve the immutable package/action skill set before any executor effect is permitted.

    Args:
        session: Open async console database session.
        schedule: Persisted ScheduleORM row under evaluation.
        action: Validated ScheduledAction payload.
    Return:
        Tuple of ``(resolved_skill_ids, preflight_error_detail)``.
    """
    if schedule.skill_package_id is not None:
        package = await session.get(SkillPackageORM, schedule.skill_package_id)
        if package is None:
            return ([], "Selected skill package was removed; recreate this schedule")
        current_package_ids = list(package.skill_ids)
        if current_package_ids != list(schedule.package_skill_ids_json):
            return ([], "Selected skill package changed; recreate this schedule")
    root = _workspace_root_for_action(action=action)
    workspace_root: Path | None = None
    if root is not None:
        workspace_root, path_error = await asyncio.to_thread(
            _resolve_explicit_workspace_root,
            path=root,
        )
        if path_error is not None:
            return ([], path_error)
    skill_ids = list(schedule.skill_ids_json)
    if not skill_ids:
        return ([], None)
    _loaded, unresolved = await asyncio.to_thread(
        resolve_attached_skill_instructions,
        raw_skills=tuple(skill_ids),
        workspace_root=workspace_root,
    )
    if unresolved:
        return (
            [],
            f"Scheduled skills are unavailable: {', '.join(unresolved[:8])}",
        )
    return (skill_ids, None)


def _validate_action_workspace(*, action: ScheduledAction, workspace_id: str | None) -> None:
    """Reject an action whose declared target conflicts with the schedule workspace.

    Args:
        action: Validated ScheduledAction union variant.
        workspace_id: Schedule-level target workspace identifier.
    Return:
        None.
    """
    action_workspace: str | None
    if isinstance(action, ScheduledChatAction):
        action_workspace = action.request.workspace_id
    elif isinstance(action, ScheduledDiscussionAction):
        action_workspace = action.request.workspace_id
    elif isinstance(action, ScheduledDagAction):
        action_workspace = str(action.request.scope.workspace_id)
    else:
        raise console_invalid_error(message="Unsupported schedule action")
    if action_workspace != workspace_id:
        raise console_invalid_error(
            message="Scheduled action workspace must match the selected workspace"
        )


def _trigger_values(*, trigger: ScheduleTrigger) -> tuple[str, str, int | None, str, str]:
    """Return trigger JSON, display cron, initial due instant, timezone, and label.

    Args:
        trigger: Validated one-shot or cron ScheduleTrigger.
    Return:
        Tuple of ``(trigger_json, cron_expression, due_at_ms, timezone, frequency_label)``.
    """
    trigger_json = trigger.model_dump_json(by_alias=True)
    if trigger.kind == "once":
        due_at_ms = trigger.run_at_ms
        cron_expression = ""
        frequency_label = f"Once · {trigger.run_at_ms} ({trigger.timezone})"
        timezone = trigger.timezone
    else:
        due_at_ms = next_cron_run_at_ms(
            expression=trigger.cron_expression,
            timezone=trigger.timezone,
            after_ms=now_epoch_ms(),
        )
        cron_expression = trigger.cron_expression
        frequency_label = f"{trigger.cron_expression} ({trigger.timezone})"
        timezone = trigger.timezone
    return (trigger_json, cron_expression, due_at_ms, timezone, frequency_label)


def _schedule_action(*, schedule: ScheduleORM) -> ScheduledAction:
    """Re-validate the persisted action snapshot before exposing it to the executor.

    Args:
        schedule: ScheduleORM row containing serialized action_json.
    Return:
        Validated ScheduledAction union instance.
    """
    if schedule.action_json is None:
        raise ValueError("Schedule is missing action_json configuration")
    result = TypeAdapter(ScheduledAction).validate_json(schedule.action_json)
    return result


async def prepare_schedule_intent(
    *,
    session: AsyncSession,
    trigger: ScheduleTrigger,
    action: ScheduledAction,
    skill_package_id: str | None,
    now_ms: int,
    allow_past_once: bool = False,
) -> PreparedScheduleIntent:
    """Validate and prepare immutable trigger/action/skill columns for a ScheduleORM row.

    Args:
        session: Open async console database session.
        trigger: Validated ScheduleTrigger model.
        action: Validated ScheduledAction model.
        skill_package_id: Optional referenced SkillPackageORM identifier.
        now_ms: Current Unix epoch timestamp in milliseconds.
        allow_past_once: Allow past run_at_ms when saving a disabled one-shot schedule.
    Return:
        PreparedScheduleIntent ready for ORM persistence.
    """
    package_skill_ids: list[str] = []
    if skill_package_id is not None:
        package = await session.get(SkillPackageORM, skill_package_id)
        if package is None:
            raise console_invalid_error(message="Selected skill package no longer exists")
        package_skill_ids = list(package.skill_ids)
    skill_ids = list(dict.fromkeys([*package_skill_ids, *_action_attached_skills(action=action)]))
    trigger_json, _, first_due_ms, _, _ = _trigger_values(trigger=trigger)
    if trigger.kind == "once" and trigger.run_at_ms <= now_ms:
        if not allow_past_once:
            raise console_invalid_error(message="One-shot schedule time must be in the future")
        first_due_ms = None
    result = PreparedScheduleIntent(
        trigger_json=trigger_json,
        action_json=action.model_dump_json(by_alias=True),
        skill_ids_json=tuple(skill_ids),
        package_skill_ids_json=tuple(package_skill_ids),
        next_run_at_ms=first_due_ms,
    )
    return result
