"""Forge-backed workspace root resolution and safe local skill catalog assembly."""

import asyncio
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import status

from app.forge.application.forge_inventory_app import ForgeInventoryApplication
from app.forge.application.forge_workspace_app import ForgeWorkspaceApplication
from app.forge.application.inner_dto.forge_envelope_dto import (
    ForgeCommandSuccessEnvelopeDto,
)
from app.forge.application.inner_dto.types.forge_workspace_inventory_types import (
    ForgeWorkspaceInventoryResultDict,
)
from app.forge.application.inner_dto.types.forge_workspace_types import (
    ForgeLocationEntryDict,
    ForgeLocationListResultDict,
)
from app.forge.schema.location.forge_location_schema import (
    ForgeLocationListPayload,
    ForgeLocationListRequest,
)
from app.forge.schema.workspace.forge_workspace_inventory_schema import (
    ForgeWorkspaceInventoryPayload,
    ForgeWorkspaceInventoryRequest,
)
from app.mixed_module.application.inner_dto.mixed_dependency_failure_inner_dto import (
    ForgeSourceFailureDto,
    MixedDependencyFailureSetDto,
)
from app.mixed_module.application.inner_dto.mixed_workspace_skills_inner_dto import (
    MixedWorkspaceSkillsResponseDto,
)
from app.mixed_module.application.mixed_application_utils import (
    dependency_failure_set,
    forge_gateway_failure,
    require_forge_success,
)
from app.mixed_module.exceptions.mixed_exceptions import MixedDependencyFailureError
from app.mixed_module.utils.skill_catalog_scanner import (
    decode_forge_root_path,
    scan_skills_catalog,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.exception import ForgeExcept
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    ForgeErrorCodeEnum,
    LocationStateEnum,
    WorkspaceInventoryEntryStatusEnum,
)


class MixedWorkspaceNotFoundError(Exception):
    """Raised when the requested Workspace ID is not registered in Forge inventory."""

    def __init__(self, *, workspace_id: UUID) -> None:
        """Store the missing Workspace UUID for honest 404 reporting.

        Args:
            workspace_id: Caller-selected Workspace UUID absent from Forge.
        Return:
            None.
        """
        self.workspace_id = workspace_id
        super().__init__(f"Workspace {workspace_id} was not found in Forge inventory")


async def _fetch_locations(*, calling: ForgeCalling) -> list[ForgeLocationEntryDict]:
    """Fetch registered Forge locations through the versioned location.list command."""
    request_id = uuid4()
    request = ForgeLocationListRequest(
        forge_api=1,
        request_id=request_id,
        op=ForgeCommandOpEnum.LOCATION_LIST,
        payload=ForgeLocationListPayload(),
    )
    try:
        outcome = await ForgeWorkspaceApplication(forge_calling=calling).list_locations(
            request=request
        )
        envelope: ForgeCommandSuccessEnvelopeDto[ForgeLocationListResultDict] = (
            require_forge_success(outcome=outcome)
        )
    except ForgeExcept as error:
        raise forge_gateway_failure(error=error) from error
    result = envelope.result["entries"]
    return result


async def _fetch_location_inventory(
    *,
    calling: ForgeCalling,
    location: ForgeLocationEntryDict,
) -> ForgeWorkspaceInventoryResultDict:
    """Fetch registered workspace inventory for one enabled Forge location."""
    request_id = uuid4()
    request = ForgeWorkspaceInventoryRequest(
        forge_api=1,
        request_id=request_id,
        op=ForgeCommandOpEnum.WORKSPACE_INVENTORY,
        payload=ForgeWorkspaceInventoryPayload(
            location_id=location["location_id"],
            expected_revision=location["revision"],
        ),
    )
    try:
        outcome = await ForgeInventoryApplication(forge_calling=calling).read_workspace_inventory(
            request=request
        )
        envelope = require_forge_success(outcome=outcome)
    except ForgeExcept as error:
        raise forge_gateway_failure(error=error) from error
    result = envelope.result
    return result


def _match_workspace_root(
    *,
    workspace_id: UUID,
    inventories: tuple[ForgeWorkspaceInventoryResultDict, ...],
) -> Path:
    """Find and decode the real root path for ``workspace_id`` across inventories."""
    for inventory in inventories:
        for entry in inventory["entries"]:
            if entry["status"] != WorkspaceInventoryEntryStatusEnum.REGISTERED:
                continue
            workspace = entry["workspace"]
            if workspace["workspace_id"] != workspace_id:
                continue
            try:
                decoded_root = decode_forge_root_path(encoded=workspace["root_path_base64"])
            except ValueError as error:
                invalid_root = ForgeExcept(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    code="forge_invalid_payload",
                    message="Forge workspace.inventory returned an invalid root path",
                    retryable=False,
                )
                raise forge_gateway_failure(error=invalid_root) from error
            if decoded_root.is_symlink():
                raise MixedWorkspaceNotFoundError(workspace_id=workspace_id)
            return decoded_root
    raise MixedWorkspaceNotFoundError(workspace_id=workspace_id)


async def _fetch_location_inventory_isolated(
    *,
    calling: ForgeCalling,
    location: ForgeLocationEntryDict,
) -> ForgeWorkspaceInventoryResultDict | MixedDependencyFailureError:
    """Fetch one location inventory without cancelling healthy sibling locations on failure."""
    try:
        inventory = await _fetch_location_inventory(calling=calling, location=location)
    except MixedDependencyFailureError as error:
        return error
    return inventory


async def _collect_location_inventories(
    *,
    calling: ForgeCalling,
    locations: list[ForgeLocationEntryDict],
) -> tuple[
    tuple[ForgeWorkspaceInventoryResultDict, ...],
    tuple[MixedDependencyFailureError, ...],
]:
    """Read enabled Forge location inventories concurrently with per-location isolation."""
    tasks: list[asyncio.Task[ForgeWorkspaceInventoryResultDict | MixedDependencyFailureError]] = []
    async with asyncio.TaskGroup() as task_group:
        for location in locations:
            tasks.append(
                task_group.create_task(
                    _fetch_location_inventory_isolated(calling=calling, location=location)
                )
            )
    inventories: list[ForgeWorkspaceInventoryResultDict] = []
    errors: list[MixedDependencyFailureError] = []
    for task in tasks:
        outcome = task.result()
        if isinstance(outcome, MixedDependencyFailureError):
            errors.append(outcome)
        else:
            inventories.append(outcome)
    return (tuple(inventories), tuple(errors))


def _is_recoverable_forge_location_failure(
    *,
    resolved: Path | MixedDependencyFailureSetDto,
) -> bool:
    """Report whether every Forge failure came from an unavailable or stale location."""
    if not isinstance(resolved, MixedDependencyFailureSetDto) or not resolved.failures:
        return False
    return all(
        isinstance(item, ForgeSourceFailureDto)
        and item.response.error.code
        in {ForgeErrorCodeEnum.FORGE_UNAVAILABLE, ForgeErrorCodeEnum.STALE_REVISION}
        for item in resolved.failures
    )


async def _resolve_workspace_root(
    *,
    forge_calling: ForgeCalling,
    workspace_id: UUID,
) -> Path | MixedDependencyFailureSetDto:
    """Resolve one Workspace root directory strictly via Forge location/inventory reads."""
    try:
        locations = await _fetch_locations(calling=forge_calling)
    except MixedDependencyFailureError as error:
        result = dependency_failure_set(errors=(error,))
        return result

    enabled_locations = [
        location for location in locations if location["state"] == LocationStateEnum.ENABLED
    ]
    if not enabled_locations:
        raise MixedWorkspaceNotFoundError(workspace_id=workspace_id)

    inventories, location_errors = await _collect_location_inventories(
        calling=forge_calling,
        locations=enabled_locations,
    )
    try:
        resolved_root = _match_workspace_root(workspace_id=workspace_id, inventories=inventories)
    except MixedWorkspaceNotFoundError:
        if location_errors:
            failure_set = dependency_failure_set(errors=location_errors)
            return failure_set
        raise
    return resolved_root


async def _resolve_forge_or_console_root(
    *,
    forge_calling: ForgeCalling,
    workspace_id: UUID,
    fallback_workspace_root: Path | None,
) -> Path | MixedDependencyFailureSetDto:
    """Resolve workspace root via Forge inventory or Console fallback when locations degrade."""
    try:
        resolved = await _resolve_workspace_root(
            forge_calling=forge_calling,
            workspace_id=workspace_id,
        )
    except MixedWorkspaceNotFoundError:
        if fallback_workspace_root is not None:
            return fallback_workspace_root
        raise
    if fallback_workspace_root is not None and _is_recoverable_forge_location_failure(
        resolved=resolved
    ):
        return fallback_workspace_root
    return resolved


class MixedWorkspaceSkillsApplication:
    """Resolve optional Forge or Console project root and scan local skills safely."""

    def __init__(self, *, forge_calling: ForgeCalling) -> None:
        """Initialize with request-scoped Forge caller.

        Args:
            forge_calling: Caller carrying Forge authorization when supplied.
        Return:
            None.
        """
        self._forge_calling = forge_calling

    async def _resolve_effective_root(
        self,
        *,
        workspace_id: UUID,
        fallback_workspace_root: Path | None,
        has_forge_auth: bool,
    ) -> Path | MixedDependencyFailureSetDto:
        """Resolve workspace root via Forge first when authorized, falling back to Console project.

        Args:
            workspace_id: Requested Workspace UUID.
            fallback_workspace_root: Validated Console local project path if registered.
            has_forge_auth: Whether caller supplied ``X-Forge-Authorization``.
        Return:
            Resolved Path or Forge dependency failure set.
        """
        if not has_forge_auth and fallback_workspace_root is not None:
            fallback_result = fallback_workspace_root
            return fallback_result
        result = await _resolve_forge_or_console_root(
            forge_calling=self._forge_calling,
            workspace_id=workspace_id,
            fallback_workspace_root=fallback_workspace_root,
        )
        return result

    async def execute(
        self,
        *,
        workspace_id: UUID | None,
        global_skill_roots: tuple[str, ...],
        plugin_skill_roots: tuple[str, ...],
        fallback_workspace_root: Path | None = None,
        has_forge_auth: bool = True,
    ) -> MixedWorkspaceSkillsResponseDto | MixedDependencyFailureSetDto:
        """Scan global/plugin skills and optional Forge or Console workspace skills.

        Args:
            workspace_id: Optional Workspace UUID resolved through Forge or Console.
            global_skill_roots: Safe configured user skill root paths.
            plugin_skill_roots: Safe configured plugin skill root paths.
            fallback_workspace_root: Optional Console-registered project path.
            has_forge_auth: Whether caller supplied ``X-Forge-Authorization``.
        Return:
            Sorted secret-free skill metadata catalog or Forge failure set.
        """
        workspace_root: Path | None = None
        if workspace_id is not None:
            resolved = await self._resolve_effective_root(
                workspace_id=workspace_id,
                fallback_workspace_root=fallback_workspace_root,
                has_forge_auth=has_forge_auth,
            )
            if isinstance(resolved, MixedDependencyFailureSetDto):
                return resolved
            workspace_root = resolved

        scan_outcome = await asyncio.to_thread(
            scan_skills_catalog,
            workspace_root=workspace_root,
            global_skill_roots=global_skill_roots,
            plugin_skill_roots=plugin_skill_roots,
        )
        result = MixedWorkspaceSkillsResponseDto(
            workspace_id=workspace_id,
            skills=scan_outcome.skills,
            truncated=scan_outcome.truncated,
        )
        return result
