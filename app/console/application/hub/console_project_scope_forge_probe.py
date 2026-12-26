"""Forge path/locator codecs, command execution, and workspace readback verification."""

import base64
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import status
from pydantic import ValidationError

from app.console.application.hub.console_project_scope_intent_store import (
    _ProvisionUncertainError,
    _ResolvedForgeWorkspace,
)
from app.console.exceptions.console_exceptions import (
    console_bad_request_error,
    console_conflict_error,
)
from app.console.utils.json_field_utils import (
    as_json_object,
    optional_non_empty_str,
    optional_strict_int,
)
from app.console.utils.runtime_settings_utils import is_forbidden_workspace_directory
from app.forge.application.forge_inventory_app import ForgeInventoryApplication
from app.forge.application.forge_workspace_app import ForgeWorkspaceApplication
from app.forge.application.inner_dto.forge_envelope_dto import (
    ForgeCommandFailureEnvelopeDto,
    ForgeCommandOutcomeDto,
    ForgeCommandSuccessEnvelopeDto,
)
from app.forge.application.inner_dto.types.forge_workspace_inventory_types import (
    ForgeWorkspaceInventoryResultDict,
)
from app.forge.application.inner_dto.types.forge_workspace_types import ForgeLocationEntryDict
from app.forge.exceptions.forge_exceptions import ForgeFailureEnvelope
from app.forge.schema.envelope.forge_envelope_schema import ForgeSuccessEnvelope
from app.forge.schema.location.forge_location_schema import (
    ForgeLocationListPayload,
    ForgeLocationListRequest,
)
from app.forge.schema.workspace.forge_workspace_inventory_schema import (
    ForgeWorkspaceInventoryPayload,
    ForgeWorkspaceInventoryRequest,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.exception import ForgeExcept
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    ForgeErrorCodeEnum,
    LocationStateEnum,
    WorkspaceInventoryEntryStatusEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScopeIntentUncertainReasonEnum,
    ScopeProvisionStageEnum,
)
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.wire_scalar_types import parse_wire_uuid, require_non_nil_uuid
from app.shared.utils.file_safety import decode_forge_root_path as _shared_decode_forge_root_path


def _resolve_project_directory(*, raw_path: str) -> tuple[Path, Path, str]:
    """Validate an existing non-symlink directory and split into parent Location and leaf name.

    Args:
        raw_path: Persisted ``ConsoleProjectORM.host_path`` value.
    Return:
        Tuple of ``(canonical_dir, parent_location_dir, relative_name)``.
    """
    candidate = Path(raw_path)
    if (
        not candidate.is_absolute()
        or candidate.is_symlink()
        or not candidate.exists()
        or not candidate.is_dir()
    ):
        raise console_bad_request_error(
            message="Console project host_path must be an existing non-symlink directory"
        )
    resolved_dir = candidate.resolve(strict=True)
    if (
        resolved_dir.parent == resolved_dir
        or not resolved_dir.name
        or is_forbidden_workspace_directory(resolved_dir=resolved_dir)
    ):
        raise console_bad_request_error(
            message=(
                "Console project host_path cannot target filesystem root, sensitive "
                "directories, or excluded build roots"
            )
        )
    return (resolved_dir, resolved_dir.parent, resolved_dir.name)


def _derive_location_id(*, parent_path: Path) -> UUID:
    """Derive a deterministic non-nil Location UUID for a parent directory."""
    derived = uuid5(NAMESPACE_URL, f"heterarchy-console-location:{parent_path}")
    return require_non_nil_uuid(value=derived)


def _derive_proposed_workspace_id(*, project_id: str, resolved_dir: Path) -> UUID:
    """Use ``project_id`` when it is a non-nil UUID, otherwise derive deterministically."""
    try:
        return require_non_nil_uuid(value=parse_wire_uuid(value=project_id))
    except ValueError:
        derived = uuid5(NAMESPACE_URL, f"heterarchy-console-workspace:{resolved_dir}")
        return require_non_nil_uuid(value=derived)


def _derive_orchestration_register_request_id(
    *,
    expected_revision: int,
    forge_ws: _ResolvedForgeWorkspace,
) -> UUID:
    """Derive deterministic request_id matching Orchestration register_digest inputs."""
    seed = (
        f"heterarchy-orch-scope-v1:{expected_revision}:{forge_ws.workspace_id}:"
        f"{forge_ws.location_id}:{forge_ws.location_revision}:"
        f"{forge_ws.workspace_revision}:{forge_ws.locator}"
    )
    derived = uuid5(NAMESPACE_URL, seed)
    return require_non_nil_uuid(value=derived)


def _encode_base64url_nopad(*, text: str) -> str:
    """Encode a UTF-8 relative path component using Forge's unpadded URL-safe base64."""
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_forge_root_path(*, encoded: str) -> Path | None:
    """Decode Forge URL-safe base64 root path using shared file_safety helper."""
    try:
        return _shared_decode_forge_root_path(encoded=encoded)
    except ValueError:
        return None


def _build_forge_locator(
    *,
    location_id: UUID,
    location_revision: int,
    relative_name: str,
) -> str:
    """Build Forge's canonical ``hf1:<location_id>:<location_revision>:<b64>`` locator."""
    encoded_relative = _encode_base64url_nopad(text=relative_name)
    return f"hf1:{location_id}:{location_revision}:{encoded_relative}"


def _require_forge_outcome_success[ResultDictT](
    *,
    outcome: ForgeCommandOutcomeDto[ResultDictT],
) -> ForgeCommandSuccessEnvelopeDto[ResultDictT]:
    """Extract a Forge success envelope or translate ForgeFailureEnvelope into ForgeExcept."""
    response = outcome.response
    if isinstance(response, ForgeCommandFailureEnvelopeDto):
        raise ForgeExcept(
            status_code=outcome.status_code,
            code=response.error.code.value,
            message=response.error.message,
            retryable=response.error.retryable,
            request_id=response.request_id,
        )
    return response


def _raise_forge_command_error(
    *,
    status_code: int,
    payload: JsonValue,
    request_id: UUID,
    op: ForgeCommandOpEnum,
) -> ForgeExcept:
    """Translate a non-200 Forge command response into ForgeExcept."""
    try:
        failure = ForgeFailureEnvelope.model_validate(payload)
    except (ValidationError, ValueError) as error:
        raise ForgeExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="forge_invalid_payload",
            message=f"Forge {op.value} returned an invalid error envelope",
            retryable=False,
            request_id=request_id,
        ) from error
    return ForgeExcept(
        status_code=status_code,
        code=failure.error.code,
        message=failure.error.message,
        retryable=failure.error.retryable,
        request_id=failure.request_id,
    )


async def _execute_forge_command(
    *,
    calling: ForgeCalling,
    op: ForgeCommandOpEnum,
    payload: JsonObject,
) -> JsonObject:
    """Execute one versioned Forge command and return its validated result object."""
    request_id = uuid4()
    envelope: JsonObject = {
        "forge_api": 1,
        "request_id": str(request_id),
        "op": op.value,
        "payload": payload,
    }
    exchange = await calling.call_command(op=op, request_id=request_id, envelope=envelope)
    if exchange.status_code != status.HTTP_200_OK:
        raise _raise_forge_command_error(
            status_code=exchange.status_code,
            payload=exchange.payload,
            request_id=request_id,
            op=op,
        )
    try:
        success = ForgeSuccessEnvelope[JsonValue].model_validate(exchange.payload)
    except (ValidationError, ValueError) as error:
        raise ForgeExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="forge_invalid_payload",
            message=f"Forge {op.value} returned an invalid command envelope",
            retryable=False,
            request_id=request_id,
        ) from error
    if success.request_id != request_id:
        raise ForgeExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="forge_invalid_payload",
            message=f"Forge {op.value} mismatched request_id",
            retryable=False,
            request_id=request_id,
        )
    result_obj = as_json_object(value=success.result)
    if result_obj is None:
        raise ForgeExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="forge_invalid_payload",
            message=f"Forge {op.value} result must be a JSON object",
            retryable=False,
            request_id=request_id,
        )
    return dict(result_obj)


async def _list_forge_locations(*, forge_calling: ForgeCalling) -> list[ForgeLocationEntryDict]:
    """List registered Forge locations via ForgeWorkspaceApplication."""
    request = ForgeLocationListRequest(
        forge_api=1,
        request_id=uuid4(),
        op=ForgeCommandOpEnum.LOCATION_LIST,
        payload=ForgeLocationListPayload(),
    )
    outcome = await ForgeWorkspaceApplication(forge_calling=forge_calling).list_locations(
        request=request
    )
    return _require_forge_outcome_success(outcome=outcome).result["entries"]


def _validate_forge_workspace_fields(
    *,
    ws_obj: JsonObject,
    expected_location_id: UUID,
    expected_resolved_dir: Path,
    expected_root_fingerprint: str,
    op: ForgeCommandOpEnum,
) -> tuple[UUID, int]:
    """Strictly verify all 5 Forge workspace identity fields."""
    try:
        workspace_id = require_non_nil_uuid(value=parse_wire_uuid(value=ws_obj.get("workspace_id")))
    except ValueError as error:
        raise ForgeExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="forge_invalid_payload",
            message=f"Forge {op.value} returned an invalid workspace_id",
            retryable=False,
            request_id=None,
        ) from error

    workspace_revision = optional_strict_int(value=ws_obj.get("workspace_revision"))
    if workspace_revision is None or workspace_revision < 1:
        raise ForgeExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="forge_invalid_payload",
            message=f"Forge {op.value} returned an invalid workspace_revision",
            retryable=False,
            request_id=None,
        )

    try:
        reported_loc_id = require_non_nil_uuid(
            value=parse_wire_uuid(value=ws_obj.get("location_id"))
        )
    except ValueError as error:
        raise ForgeExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="forge_invalid_payload",
            message=f"Forge {op.value} returned an invalid location_id",
            retryable=False,
            request_id=None,
        ) from error
    if reported_loc_id != expected_location_id:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.FORGE_READBACK_MISMATCH,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            public_error=console_conflict_error(
                message=(
                    f"Forge {op.value} workspace location_id does not match the expected location"
                )
            ),
            mark_delete_requested=False,
        )

    raw_root_b64 = optional_non_empty_str(value=ws_obj.get("root_path_base64"))
    decoded_root = (
        _decode_forge_root_path(encoded=raw_root_b64) if raw_root_b64 is not None else None
    )
    if decoded_root is None or decoded_root != expected_resolved_dir:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.FORGE_READBACK_MISMATCH,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            public_error=console_conflict_error(
                message=(
                    f"Forge {op.value} decoded workspace root_path does not match project host_path"
                )
            ),
            mark_delete_requested=False,
        )

    root_fingerprint = optional_non_empty_str(value=ws_obj.get("root_fingerprint"))
    if root_fingerprint is None or root_fingerprint != expected_root_fingerprint:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.FORGE_READBACK_MISMATCH,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            public_error=console_conflict_error(
                message=(
                    f"Forge {op.value} workspace root_fingerprint does not match probed "
                    "root_fingerprint"
                )
            ),
            mark_delete_requested=False,
        )

    return (workspace_id, workspace_revision)


async def _probe_and_verify_forge_workspace(
    *,
    forge_calling: ForgeCalling,
    location_id: UUID,
    location_revision: int,
    locator: str,
    resolved_dir: Path,
    expected_root_fingerprint: str | None,
) -> tuple[_ResolvedForgeWorkspace | None, str]:
    """Probe Forge workspace registration and validate all 5 workspace fields when registered."""
    probe_result = await _execute_forge_command(
        calling=forge_calling,
        op=ForgeCommandOpEnum.WORKSPACE_REGISTRATION_PROBE,
        payload={"locator": locator},
    )
    reported_locator = optional_non_empty_str(value=probe_result.get("locator"))
    if reported_locator is not None and reported_locator != locator:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.FORGE_READBACK_MISMATCH,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            public_error=console_conflict_error(
                message="Forge workspace.registration_probe returned a mismatched locator"
            ),
            mark_delete_requested=False,
        )
    probe_fingerprint = optional_non_empty_str(value=probe_result.get("root_fingerprint"))
    if probe_fingerprint is None:
        raise ForgeExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="forge_invalid_payload",
            message="Forge workspace.registration_probe omitted root_fingerprint",
            retryable=False,
            request_id=None,
        )
    if expected_root_fingerprint is not None and probe_fingerprint != expected_root_fingerprint:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.FORGE_READBACK_MISMATCH,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            public_error=console_conflict_error(
                message=(
                    "Forge workspace.registration_probe root_fingerprint drifted during readback"
                )
            ),
            mark_delete_requested=False,
        )
    existing_ws = as_json_object(value=probe_result.get("workspace"))
    if existing_ws is None:
        return (None, probe_fingerprint)
    ws_id, ws_rev = _validate_forge_workspace_fields(
        ws_obj=existing_ws,
        expected_location_id=location_id,
        expected_resolved_dir=resolved_dir,
        expected_root_fingerprint=probe_fingerprint,
        op=ForgeCommandOpEnum.WORKSPACE_REGISTRATION_PROBE,
    )
    resolved = _ResolvedForgeWorkspace(
        location_id=location_id,
        location_revision=location_revision,
        workspace_id=ws_id,
        workspace_revision=ws_rev,
        locator=locator,
    )
    return (resolved, probe_fingerprint)


async def _find_registered_workspace_by_root(
    *,
    forge_calling: ForgeCalling,
    locations: list[ForgeLocationEntryDict],
    resolved_dir: Path,
) -> _ResolvedForgeWorkspace | None:
    """Scan enabled Forge location inventories and verify any match through registration_probe."""
    app = ForgeInventoryApplication(forge_calling=forge_calling)
    for location in locations:
        if location["state"] != LocationStateEnum.ENABLED:
            continue
        inv_req = ForgeWorkspaceInventoryRequest(
            forge_api=1,
            request_id=uuid4(),
            op=ForgeCommandOpEnum.WORKSPACE_INVENTORY,
            payload=ForgeWorkspaceInventoryPayload(
                location_id=location["location_id"],
                expected_revision=location["revision"],
            ),
        )
        outcome = await app.read_workspace_inventory(request=inv_req)
        if isinstance(
            outcome.response, ForgeCommandFailureEnvelopeDto
        ) and outcome.response.error.code in {
            ForgeErrorCodeEnum.FORGE_UNAVAILABLE,
            ForgeErrorCodeEnum.STALE_REVISION,
        }:
            continue
        inv: ForgeWorkspaceInventoryResultDict = _require_forge_outcome_success(
            outcome=outcome
        ).result
        for entry in inv["entries"]:
            if entry["status"] != WorkspaceInventoryEntryStatusEnum.REGISTERED:
                continue
            ws = entry["workspace"]
            decoded = _decode_forge_root_path(encoded=ws["root_path_base64"])
            if decoded is not None and decoded == resolved_dir:
                probed, _probe_fp = await _probe_and_verify_forge_workspace(
                    forge_calling=forge_calling,
                    location_id=inv["location_id"],
                    location_revision=inv["location_revision"],
                    locator=entry["locator"],
                    resolved_dir=resolved_dir,
                    expected_root_fingerprint=ws["root_fingerprint"],
                )
                if probed is None:
                    raise _ProvisionUncertainError(
                        reason=ScopeIntentUncertainReasonEnum.FORGE_READBACK_MISMATCH,
                        stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
                        public_error=console_conflict_error(
                            message=(
                                "Forge inventory workspace is no longer confirmed by "
                                "registration_probe"
                            )
                        ),
                        mark_delete_requested=False,
                    )
                if (
                    probed.workspace_id != ws["workspace_id"]
                    or probed.workspace_revision != ws["workspace_revision"]
                ):
                    raise _ProvisionUncertainError(
                        reason=ScopeIntentUncertainReasonEnum.FORGE_READBACK_MISMATCH,
                        stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
                        public_error=console_conflict_error(
                            message=(
                                "Forge registration_probe identity drifted from inventory entry"
                            )
                        ),
                        mark_delete_requested=False,
                    )
                return probed
    return None
