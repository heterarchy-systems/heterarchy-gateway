"""Forge Location and Workspace registration state machine for Console project scoping."""

from collections.abc import Awaitable
from pathlib import Path
from uuid import UUID

import httpx
from fastapi import status

from app.console.application.hub.console_project_scope_forge_probe import (
    _build_forge_locator,
    _derive_location_id,
    _derive_proposed_workspace_id,
    _execute_forge_command,
    _find_registered_workspace_by_root,
    _list_forge_locations,
    _probe_and_verify_forge_workspace,
    _validate_forge_workspace_fields,
)
from app.console.application.hub.console_project_scope_intent_store import (
    _persist_intent_update,
    _ProvisionUncertainError,
    _ResolvedForgeWorkspace,
    _unconfirmed_reason,
)
from app.console.application.inner_dto.console_project_scope_intent_dto import (
    ScopeProvisionIntentDto,
    transition_intent_for_location_register,
    transition_intent_for_workspace_register,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.exceptions.console_exceptions import console_conflict_error
from app.console.utils.json_field_utils import (
    as_json_object,
    optional_non_empty_str,
    optional_strict_int,
)
from app.console.utils.time_utils import now_epoch_ms
from app.forge.application.inner_dto.types.forge_workspace_types import ForgeLocationEntryDict
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.exception import ForgeExcept
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    ForgeErrorCodeEnum,
    LocationStateEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScopeIntentUncertainReasonEnum,
    ScopeProvisionStageEnum,
)
from app.shared.types.base_types import JsonObject
from app.shared.types.wire_scalar_types import parse_wire_uuid, require_non_nil_uuid


async def _read_back[T](
    readback: Awaitable[T],
    *,
    reason: ScopeIntentUncertainReasonEnum,
    stage: ScopeProvisionStageEnum,
) -> T:
    """Await a readback; when it fails as well, the registration outcome stays unknown."""
    try:
        return await readback
    except (ForgeExcept, httpx.TimeoutException, TimeoutError) as error:
        raise _ProvisionUncertainError(
            reason=reason,
            stage=stage,
            public_error=console_conflict_error(
                message="Forge registration was unconfirmed and the readback failed"
            ),
            mark_delete_requested=False,
        ) from error


def _extract_location_identity(
    *,
    result_obj: JsonObject,
    default_location_id: UUID,
) -> tuple[UUID, int]:
    """Extract location_id and positive revision from Forge location.register output."""
    raw_id = result_obj.get("location_id")
    if raw_id is not None:
        try:
            location_id = require_non_nil_uuid(value=parse_wire_uuid(value=raw_id))
        except ValueError as error:
            raise ForgeExcept(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="forge_invalid_payload",
                message="Forge location.register returned an invalid location_id",
                retryable=False,
                request_id=None,
            ) from error
    else:
        location_id = default_location_id
    raw_revision = optional_strict_int(value=result_obj.get("revision"))
    revision = raw_revision if raw_revision is not None and raw_revision >= 1 else 1
    return (location_id, revision)


def _match_location_entry(
    *,
    locations: list[ForgeLocationEntryDict],
    target_location_id: UUID,
) -> tuple[UUID, int] | None:
    """Locate ``target_location_id`` in location.list entries and reject disabled states."""
    for entry in locations:
        if entry["location_id"] != target_location_id:
            continue
        if entry["state"] != LocationStateEnum.ENABLED:
            raise console_conflict_error(
                message="Registered Forge Location for this project is currently disabled"
            )
        revision = entry["revision"] if entry["revision"] >= 1 else 1
        return (entry["location_id"], revision)
    return None


async def _ensure_forge_location(
    *,
    database: ConsoleDatabase,
    forge_calling: ForgeCalling,
    parent_path: Path,
    resolved_dir: Path,
    intent: ScopeProvisionIntentDto,
) -> tuple[UUID, int, _ResolvedForgeWorkspace | None, ScopeProvisionIntentDto]:
    """Ensure the parent directory is registered as an enabled Forge Location."""
    target_location_id = _derive_location_id(parent_path=parent_path)
    locations = await _list_forge_locations(forge_calling=forge_calling)
    disabled_parent = any(
        entry["location_id"] == target_location_id and entry["state"] != LocationStateEnum.ENABLED
        for entry in locations
    )
    if disabled_parent:
        existing_ws = await _find_registered_workspace_by_root(
            forge_calling=forge_calling,
            locations=locations,
            resolved_dir=resolved_dir,
        )
        if existing_ws is not None:
            return (
                existing_ws.location_id,
                existing_ws.location_revision,
                existing_ws,
                intent,
            )
    matched = _match_location_entry(locations=locations, target_location_id=target_location_id)
    if matched is not None:
        return (matched[0], matched[1], None, intent)

    intent = await _persist_intent_update(
        database=database,
        intent=transition_intent_for_location_register(
            base=intent,
            location_id=str(target_location_id),
            now_ms=now_epoch_ms(),
        ),
    )

    register_payload: JsonObject = {
        "location_id": str(target_location_id),
        "name": f"Console Root ({parent_path.name or 'root'})",
        "path": str(parent_path),
        "observed_at_ms": now_epoch_ms(),
    }
    try:
        reg_result = await _execute_forge_command(
            calling=forge_calling,
            op=ForgeCommandOpEnum.LOCATION_REGISTER,
            payload=register_payload,
        )
    except (ForgeExcept, httpx.TimeoutException, TimeoutError) as error:
        unconfirmed = _unconfirmed_reason(error=error)
        if unconfirmed is not None:
            refreshed = await _read_back(
                _list_forge_locations(forge_calling=forge_calling),
                reason=unconfirmed,
                stage=ScopeProvisionStageEnum.FORGE_LOCATION,
            )
            re_matched = _match_location_entry(
                locations=refreshed,
                target_location_id=target_location_id,
            )
            if re_matched is not None:
                return (re_matched[0], re_matched[1], None, intent)
            raise _ProvisionUncertainError(
                reason=unconfirmed,
                stage=ScopeProvisionStageEnum.FORGE_LOCATION,
                public_error=console_conflict_error(
                    message=(
                        "Forge location.register "
                        + (
                            "timed out"
                            if unconfirmed is ScopeIntentUncertainReasonEnum.FORGE_TIMEOUT
                            else "was unconfirmed"
                        )
                        + " and readback did not confirm the location"
                    )
                ),
                mark_delete_requested=False,
            ) from error
        root_conflict = ForgeErrorCodeEnum.WORKSPACE_ROOT_CONFLICT.value
        if isinstance(error, ForgeExcept) and error.code in (
            ForgeErrorCodeEnum.WORKSPACE_IDENTITY_CONFLICT.value,
            root_conflict,
        ):
            refreshed = await _list_forge_locations(forge_calling=forge_calling)
            # Forge reports a taken root before a taken id, so a parallel ensure of another
            # project under this parent shows up here as a root conflict too.
            re_matched = _match_location_entry(
                locations=refreshed,
                target_location_id=target_location_id,
            )
            if re_matched is not None:
                return (re_matched[0], re_matched[1], None, intent)
            if error.code == root_conflict:
                existing_ws = await _find_registered_workspace_by_root(
                    forge_calling=forge_calling,
                    locations=refreshed,
                    resolved_dir=resolved_dir,
                )
                if existing_ws is not None:
                    return (
                        existing_ws.location_id,
                        existing_ws.location_revision,
                        existing_ws,
                        intent,
                    )
        raise
    loc_id, loc_rev = _extract_location_identity(
        result_obj=reg_result,
        default_location_id=target_location_id,
    )
    return (loc_id, loc_rev, None, intent)


async def _reconfirm_forge_workspace_via_readback(
    *,
    forge_calling: ForgeCalling,
    target_location_id: UUID,
    relative_name: str,
    resolved_dir: Path,
    expected_root_fingerprint: str,
    failure_reason: ScopeIntentUncertainReasonEnum,
) -> _ResolvedForgeWorkspace:
    """Re-read Forge via location.list + workspace.registration_probe after unconfirmed/timeout."""
    refreshed_locations = await _read_back(
        _list_forge_locations(forge_calling=forge_calling),
        reason=failure_reason,
        stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
    )
    matched_location = _match_location_entry(
        locations=refreshed_locations,
        target_location_id=target_location_id,
    )
    if matched_location is None:
        raise _ProvisionUncertainError(
            reason=failure_reason,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            public_error=console_conflict_error(
                message=(
                    "Forge readback did not find an enabled location after unconfirmed registration"
                )
            ),
            mark_delete_requested=False,
        )
    readback_loc_id, readback_loc_rev = matched_location
    readback_locator = _build_forge_locator(
        location_id=readback_loc_id,
        location_revision=readback_loc_rev,
        relative_name=relative_name,
    )
    probed, _fp = await _read_back(
        _probe_and_verify_forge_workspace(
            forge_calling=forge_calling,
            location_id=readback_loc_id,
            location_revision=readback_loc_rev,
            locator=readback_locator,
            resolved_dir=resolved_dir,
            expected_root_fingerprint=expected_root_fingerprint,
        ),
        reason=failure_reason,
        stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
    )
    if probed is None:
        raise _ProvisionUncertainError(
            reason=failure_reason,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            public_error=console_conflict_error(
                message=(
                    "Forge workspace registration was unconfirmed and readback probe found "
                    "no workspace"
                )
            ),
            mark_delete_requested=False,
        )
    return probed


async def _ensure_forge_workspace(
    *,
    database: ConsoleDatabase,
    forge_calling: ForgeCalling,
    project_id: str,
    resolved_dir: Path,
    parent_path: Path,
    relative_name: str,
    intent: ScopeProvisionIntentDto,
) -> tuple[_ResolvedForgeWorkspace, ScopeProvisionIntentDto]:
    """Ensure the Console project directory is registered and verified in Forge."""
    location_id, location_revision, already_resolved, intent = await _ensure_forge_location(
        database=database,
        forge_calling=forge_calling,
        parent_path=parent_path,
        resolved_dir=resolved_dir,
        intent=intent,
    )
    if already_resolved is not None:
        return (already_resolved, intent)

    locator = _build_forge_locator(
        location_id=location_id,
        location_revision=location_revision,
        relative_name=relative_name,
    )
    probed_existing, root_fingerprint = await _probe_and_verify_forge_workspace(
        forge_calling=forge_calling,
        location_id=location_id,
        location_revision=location_revision,
        locator=locator,
        resolved_dir=resolved_dir,
        expected_root_fingerprint=None,
    )
    if probed_existing is not None:
        return (probed_existing, intent)

    proposed_id = _derive_proposed_workspace_id(
        project_id=project_id,
        resolved_dir=resolved_dir,
    )
    intent = await _persist_intent_update(
        database=database,
        intent=transition_intent_for_workspace_register(
            base=intent,
            location_id=str(location_id),
            location_revision=location_revision,
            workspace_id=str(proposed_id),
            locator=locator,
            now_ms=now_epoch_ms(),
        ),
    )

    try:
        register_result = await _execute_forge_command(
            calling=forge_calling,
            op=ForgeCommandOpEnum.WORKSPACE_REGISTER,
            payload={
                "locator": locator,
                "proposed_workspace_id": str(proposed_id),
                "expected_root_fingerprint": root_fingerprint,
                "observed_at_ms": now_epoch_ms(),
            },
        )
    except (ForgeExcept, httpx.TimeoutException, TimeoutError) as error:
        unconfirmed = _unconfirmed_reason(error=error)
        if unconfirmed is not None:
            reconfirmed = await _reconfirm_forge_workspace_via_readback(
                forge_calling=forge_calling,
                target_location_id=location_id,
                relative_name=relative_name,
                resolved_dir=resolved_dir,
                expected_root_fingerprint=root_fingerprint,
                failure_reason=unconfirmed,
            )
            return (reconfirmed, intent)
        raise

    confirmed = register_result.get("confirmed")
    if confirmed is not True:
        reconfirmed = await _reconfirm_forge_workspace_via_readback(
            forge_calling=forge_calling,
            target_location_id=location_id,
            relative_name=relative_name,
            resolved_dir=resolved_dir,
            expected_root_fingerprint=root_fingerprint,
            failure_reason=ScopeIntentUncertainReasonEnum.FORGE_UNCONFIRMED,
        )
        return (reconfirmed, intent)

    reported_locator = optional_non_empty_str(value=register_result.get("locator"))
    if reported_locator is not None and reported_locator != locator:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.FORGE_READBACK_MISMATCH,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            public_error=console_conflict_error(
                message="Forge workspace.register returned a mismatched locator"
            ),
            mark_delete_requested=False,
        )
    registered_ws = as_json_object(value=register_result.get("workspace"))
    if registered_ws is None:
        raise ForgeExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="forge_invalid_payload",
            message="Forge workspace.register omitted workspace object",
            retryable=False,
            request_id=None,
        )
    ws_id, ws_rev = _validate_forge_workspace_fields(
        ws_obj=registered_ws,
        expected_location_id=location_id,
        expected_resolved_dir=resolved_dir,
        expected_root_fingerprint=root_fingerprint,
        op=ForgeCommandOpEnum.WORKSPACE_REGISTER,
    )
    resolved = _ResolvedForgeWorkspace(
        location_id=location_id,
        location_revision=location_revision,
        workspace_id=ws_id,
        workspace_revision=ws_rev,
        locator=locator,
    )
    return (resolved, intent)
