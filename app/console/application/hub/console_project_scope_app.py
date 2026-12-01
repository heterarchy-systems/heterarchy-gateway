"""Idempotent Forge Location/Workspace and Orchestration Scope provisioning for Console projects.

Database Fence Semantics (S1-4):
    Short independent sessions opened via ``ConsoleDatabase.create_session()`` perform
    column-projection observations at T0 (before upstream calls), T1 (before Orchestration
    ``register_scope``), and T2 (immediately after final ``fetch_workspace_scope`` readback).
    Zero database sessions remain open while awaiting upstream HTTP I/O. These fences
    guarantee point-in-time observation at each checkpoint only; physical blocking of a
    delayed in-flight remote commit after T1 is out of scope for S1-A (follow-up ADR).
"""

import asyncio
import base64
import hashlib
import hmac
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import httpx
from fastapi import HTTPException, status
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_app import (
    SCOPE_ALIAS_KEY_PREFIX,
    SCOPE_INTENT_KEY_PREFIX,
    resolve_project_lock_keys,
    resolve_upsert_lock_keys,
    upsert_console_project_db_with_target,
)
from app.console.application.hub.console_project_lock_registry import (
    KeyedProjectLockRegistry,
    canonical_id_lock_key,
)
from app.console.application.inner_dto.console_project_scope_intent_dto import (
    ScopeFenceSnapshotDto,
    ScopeProvisionIntentDto,
    ScopeWorkspaceAliasDto,
)
from app.console.application.oauth_mcp.console_oauth_mcp_store import access_token_is_active
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ConsoleItemMetaORM, ConsoleProjectORM, HubMetaORM
from app.console.exceptions.console_exceptions import (
    console_bad_request_error,
    console_conflict_error,
    console_not_found_error,
    console_unauthorized_error,
)
from app.console.schema.hub.console_hub_schema import (
    ConsoleProjectItem,
    ConsoleProjectsResponse,
    EnsureConsoleProjectScopeResponse,
    UpsertConsoleProjectRequest,
)
from app.console.schema.hub.console_project_scope_intent_schema import (
    SCOPE_INTENT_SCHEMA_VERSION,
    ScopeIntentUncertainReasonEnum,
    ScopeProvisionIntentItem,
    ScopeProvisionIntentRecord,
    ScopeProvisionIntentsFilter,
    ScopeProvisionIntentsResponse,
    ScopeProvisionIntentStatusEnum,
    ScopeProvisionStageEnum,
    ScopeWorkspaceAliasRecord,
)
from app.console.utils.json_field_utils import (
    as_json_object,
    optional_non_empty_str,
    optional_strict_int,
)
from app.console.utils.time_utils import now_epoch_ms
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
from app.orchestration.application.autonomy.autonomy_scope_app import AutonomyScopeApplication
from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.autonomy.autonomy_scope_types import (
    RegisteredWorkspaceScopeDict,
    WorkspaceScopeQueryResponseDict,
)
from app.orchestration.exceptions.orchestration_exceptions import (
    OrchestrationBackendErrorResponse,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
    WorkspaceScopeRegisterRequest,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept, ForgeExcept, OrchestrationExcept
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeCommandOpEnum,
    ForgeErrorCodeEnum,
    LocationStateEnum,
    WorkspaceInventoryEntryStatusEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import ConsoleItemKindEnum
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.types.base_types import JsonObject, JsonValue
from app.shared.types.json_contract import decode_json
from app.shared.types.wire_scalar_types import parse_wire_uuid, require_non_nil_uuid
from app.shared.utils.file_safety import read_bounded_utf8_text

logger = logging.getLogger(__name__)

_SCOPE_LIST_ADAPTER = TypeAdapter(list[RegisteredWorkspaceScopeDict])
_SCOPE_ITEM_ADAPTER = TypeAdapter(RegisteredWorkspaceScopeDict)
_SCOPE_QUERY_ADAPTER = TypeAdapter(WorkspaceScopeQueryResponseDict)
_MAX_FORGE_ROOT_BASE64_CHARS = 4_096
_OPERATOR_TOKEN_MAX_BYTES = 16_384
_OPERATOR_AUTH_CHALLENGE = 'Bearer realm="console-scope-intents"'

SCOPE_INTENT_MAX_RECORDS = 512
SCOPE_INTENT_MAX_TOTAL_BYTES = 512 * 1024
SCOPE_INTENT_MAX_RECORD_BYTES = 8_192


@dataclass(frozen=True, slots=True, kw_only=True)
class _ResolvedForgeWorkspace:
    """Provisioned or verified Forge Location and Workspace identity."""

    location_id: UUID
    location_revision: int
    workspace_id: UUID
    workspace_revision: int
    locator: str
    root_fingerprint: str


@dataclass(frozen=True, slots=True, kw_only=True)
class _ProvisionPhaseOneResult:
    """State carried from Forge provisioning into the Orchestration/T1/T2 phase."""

    project_id: str
    display_name: str
    host_path: str
    resolved_dir: Path
    forge_ws: _ResolvedForgeWorkspace
    intent: ScopeProvisionIntentDto
    needs_lock_upgrade: bool


class _ProvisionUncertainError(Exception):
    """Internal failure pairing a closed uncertain reason code with the public error to raise."""

    def __init__(
        self,
        *,
        reason: ScopeIntentUncertainReasonEnum,
        stage: ScopeProvisionStageEnum,
        public_error: HTTPException | BaseExcept,
        mark_delete_requested: bool,
    ) -> None:
        """Bind the uncertain transition metadata and public exception.

        Args:
            reason: Sanitized closed reason explaining why the attempt became UNCERTAIN.
            stage: Provisioning stage reached when the failure occurred.
            public_error: HTTPException or BaseExcept to propagate after persisting UNCERTAIN.
            mark_delete_requested: True when local delete/tombstone triggered the abort.
        Return:
            None.
        """
        super().__init__(reason.value)
        self.reason = reason
        self.stage = stage
        self.public_error = public_error
        self.mark_delete_requested = mark_delete_requested


def _intent_storage_key(*, project_id: str, attempt_id: str) -> str:
    """Build the canonical HubMetaORM key for a durable scope provisioning intent."""
    return f"{SCOPE_INTENT_KEY_PREFIX}{project_id}:{attempt_id}"


def _alias_storage_key(*, project_id: str) -> str:
    """Build the canonical HubMetaORM key for a persisted project_id -> workspace_id alias."""
    return f"{SCOPE_ALIAS_KEY_PREFIX}{project_id}"


def _compute_input_digest(*, project_id: str, host_path: str) -> str:
    """Compute a deterministic SHA-256 hex digest of the local provisioning input."""
    seed = f"scope-intent-input-v1:{project_id}:{host_path}".encode()
    return hashlib.sha256(seed).hexdigest()


def _serialize_intent_dto(*, dto: ScopeProvisionIntentDto) -> str:
    """Validate an intent DTO through its StrictSchemaModel and dump canonical JSON."""
    record = ScopeProvisionIntentRecord.model_validate(dto.to_dict())
    return record.model_dump_json()


def _serialize_alias_dto(*, dto: ScopeWorkspaceAliasDto) -> str:
    """Validate an alias DTO through its StrictSchemaModel and dump canonical JSON."""
    record = ScopeWorkspaceAliasRecord.model_validate(dto.to_dict())
    return record.model_dump_json()


def _intent_dto_from_record(*, record: ScopeProvisionIntentRecord) -> ScopeProvisionIntentDto:
    """Convert a validated ScopeProvisionIntentRecord into an immutable internal DTO."""
    reason = (
        ScopeIntentUncertainReasonEnum(record.uncertain_reason)
        if record.uncertain_reason is not None
        else None
    )
    return ScopeProvisionIntentDto(
        project_id=record.project_id,
        attempt_id=record.attempt_id,
        status=ScopeProvisionIntentStatusEnum(record.status),
        stage=ScopeProvisionStageEnum(record.stage),
        host_path=record.host_path,
        input_digest=record.input_digest,
        location_id=record.location_id,
        location_revision=record.location_revision,
        workspace_id=record.workspace_id,
        workspace_revision=record.workspace_revision,
        locator=record.locator,
        orchestration_request_id=record.orchestration_request_id,
        expected_scope_revision=record.expected_scope_revision,
        scope_revision=record.scope_revision,
        generation=record.generation,
        delete_requested=record.delete_requested,
        uncertain_reason=reason,
        created_at_ms=record.created_at_ms,
        updated_at_ms=record.updated_at_ms,
    )


def _with_intent_update(
    *,
    base: ScopeProvisionIntentDto,
    status_value: ScopeProvisionIntentStatusEnum,
    stage: ScopeProvisionStageEnum,
    location_id: str | None = None,
    location_revision: int | None = None,
    workspace_id: str | None = None,
    workspace_revision: int | None = None,
    locator: str | None = None,
    orchestration_request_id: str | None = None,
    expected_scope_revision: int | None = None,
    scope_revision: int | None = None,
    generation: int | None = None,
    delete_requested: bool | None = None,
    uncertain_reason: ScopeIntentUncertainReasonEnum | None = None,
    clear_uncertain_reason: bool = False,
) -> ScopeProvisionIntentDto:
    """Build an updated immutable ScopeProvisionIntentDto without mutating or using model_copy."""
    resolved_reason = (
        None
        if clear_uncertain_reason
        else (uncertain_reason if uncertain_reason is not None else base.uncertain_reason)
    )
    return ScopeProvisionIntentDto(
        project_id=base.project_id,
        attempt_id=base.attempt_id,
        status=status_value,
        stage=stage,
        host_path=base.host_path,
        input_digest=base.input_digest,
        location_id=location_id if location_id is not None else base.location_id,
        location_revision=(
            location_revision if location_revision is not None else base.location_revision
        ),
        workspace_id=workspace_id if workspace_id is not None else base.workspace_id,
        workspace_revision=(
            workspace_revision if workspace_revision is not None else base.workspace_revision
        ),
        locator=locator if locator is not None else base.locator,
        orchestration_request_id=(
            orchestration_request_id
            if orchestration_request_id is not None
            else base.orchestration_request_id
        ),
        expected_scope_revision=(
            expected_scope_revision
            if expected_scope_revision is not None
            else base.expected_scope_revision
        ),
        scope_revision=scope_revision if scope_revision is not None else base.scope_revision,
        generation=generation if generation is not None else base.generation,
        delete_requested=(
            delete_requested if delete_requested is not None else base.delete_requested
        ),
        uncertain_reason=resolved_reason,
        created_at_ms=base.created_at_ms,
        updated_at_ms=max(now_epoch_ms(), base.updated_at_ms),
    )


def _parse_intent_key_parts(*, key: str) -> tuple[str, str] | None:
    """Split ``scope_intent:{project_id}:{attempt_id}`` into ``(project_id, attempt_id)``."""
    if not key.startswith(SCOPE_INTENT_KEY_PREFIX):
        return None
    remainder = key[len(SCOPE_INTENT_KEY_PREFIX) :]
    project_id, sep, attempt_id = remainder.partition(":")
    if not sep or not project_id or not attempt_id or ":" in attempt_id:
        return None
    return (project_id, attempt_id)


def _validate_stored_intent_row(
    *,
    key: str,
    raw_value: str,
) -> tuple[ScopeProvisionIntentRecord | None, str | None]:
    """Validate one stored intent row; returns ``(record, None)`` or ``(None, issue_tag)``."""
    parts = _parse_intent_key_parts(key=key)
    if parts is None:
        return (None, "corrupted_key")
    key_project_id, key_attempt_id = parts
    try:
        decoded = decode_json(payload=raw_value.encode("utf-8"))
    except ValueError:
        return (None, "corrupted_json")
    obj = as_json_object(value=decoded)
    if obj is None:
        return (None, "corrupted_json")
    raw_version = optional_strict_int(value=obj.get("schema_version"))
    if raw_version is None:
        return (None, "corrupted_version")
    if raw_version != SCOPE_INTENT_SCHEMA_VERSION:
        return (None, "unknown_version")
    try:
        record = ScopeProvisionIntentRecord.model_validate(obj)
    except ValidationError:
        return (None, "corrupted_schema")
    if record.project_id != key_project_id or record.attempt_id != key_attempt_id:
        return (None, "corrupted_key_mismatch")
    return (record, None)


def _validate_stored_alias_row(
    *,
    key: str,
    raw_value: str,
) -> tuple[ScopeWorkspaceAliasRecord | None, str | None]:
    """Validate one stored scope_alias row; returns ``(record, None)`` or ``(None, issue_tag)``."""
    if not key.startswith(SCOPE_ALIAS_KEY_PREFIX):
        return (None, "corrupted_alias_key")
    key_project_id = key[len(SCOPE_ALIAS_KEY_PREFIX) :]
    if not key_project_id:
        return (None, "corrupted_alias_key")
    try:
        decoded = decode_json(payload=raw_value.encode("utf-8"))
    except ValueError:
        return (None, "corrupted_alias_json")
    obj = as_json_object(value=decoded)
    if obj is None:
        return (None, "corrupted_alias_json")
    raw_version = optional_strict_int(value=obj.get("schema_version"))
    if raw_version is None:
        return (None, "corrupted_alias_version")
    if raw_version != SCOPE_INTENT_SCHEMA_VERSION:
        return (None, "unknown_alias_version")
    try:
        record = ScopeWorkspaceAliasRecord.model_validate(obj)
    except ValidationError:
        return (None, "corrupted_alias_schema")
    if record.project_id != key_project_id:
        return (None, "corrupted_alias_mismatch")
    return (record, None)


async def _read_db_fence_snapshot(
    *,
    session: AsyncSession,
    project_id: str,
    workspace_id: str | None,
    intent_key: str | None,
) -> ScopeFenceSnapshotDto:
    """Read one point-in-time DB fence snapshot using column-projection selects only."""
    project_row = (
        await session.execute(
            select(
                ConsoleProjectORM.project_id,
                ConsoleProjectORM.display_name,
                ConsoleProjectORM.host_path,
            ).where(ConsoleProjectORM.project_id == project_id)
        )
    ).one_or_none()

    adopted_workspace_id: str | None = None
    alias_raw = await session.scalar(
        select(HubMetaORM.value).where(HubMetaORM.key == _alias_storage_key(project_id=project_id))
    )
    if alias_raw is not None:
        alias_rec, _issue = _validate_stored_alias_row(
            key=_alias_storage_key(project_id=project_id),
            raw_value=alias_raw,
        )
        if alias_rec is not None:
            adopted_workspace_id = alias_rec.workspace_id

    candidate_ids = sorted(
        {
            ident
            for ident in (project_id, workspace_id, adopted_workspace_id)
            if ident is not None and ident.strip()
        }
    )
    tombstoned_id = await session.scalar(
        select(ConsoleItemMetaORM.item_id)
        .where(
            ConsoleItemMetaORM.item_kind == ConsoleItemKindEnum.WORKSPACE.value,
            ConsoleItemMetaORM.item_id.in_(candidate_ids),
            ConsoleItemMetaORM.is_deleted.is_(True),
        )
        .limit(1)
    )

    delete_requested = False
    if intent_key is not None:
        raw_intent = await session.scalar(
            select(HubMetaORM.value).where(HubMetaORM.key == intent_key)
        )
        if raw_intent is not None:
            parsed_intent, issue = _validate_stored_intent_row(
                key=intent_key,
                raw_value=raw_intent,
            )
            if issue is not None:
                raise console_conflict_error(
                    "Durable scope intent record is corrupted or uses an unsupported schema version"
                )
            if parsed_intent is not None and parsed_intent.delete_requested:
                delete_requested = True

    return ScopeFenceSnapshotDto(
        project_id=project_id,
        project_exists=project_row is not None,
        display_name=project_row[1] if project_row is not None else None,
        host_path=project_row[2] if project_row is not None else None,
        tombstoned_id=tombstoned_id if tombstoned_id is not None else None,
        delete_requested=delete_requested,
        adopted_workspace_id=adopted_workspace_id,
    )


async def _check_intent_store_health_and_budget(
    *,
    session: AsyncSession,
    project_id: str,
    planned_new_bytes: int,
) -> None:
    """Enforce fail-closed corruption, unknown-version, and capacity bounds before remote calls."""
    if planned_new_bytes > SCOPE_INTENT_MAX_RECORD_BYTES:
        raise console_conflict_error(
            "Durable scope intent record exceeds per-record byte limit; refusing remote mutation"
        )

    alias_key = _alias_storage_key(project_id=project_id)
    alias_raw = await session.scalar(select(HubMetaORM.value).where(HubMetaORM.key == alias_key))
    if alias_raw is not None:
        _alias_rec, alias_issue = _validate_stored_alias_row(key=alias_key, raw_value=alias_raw)
        if alias_issue is not None:
            raise console_conflict_error(
                "Persisted workspace alias record is corrupted or uses an unknown schema version; "
                "refusing remote provisioning"
            )

    rows = (
        await session.execute(
            select(HubMetaORM.key, HubMetaORM.value).where(
                HubMetaORM.key.like(f"{SCOPE_INTENT_KEY_PREFIX}%")
            )
        )
    ).all()
    total_count = 0
    total_bytes = 0
    project_prefix = f"{SCOPE_INTENT_KEY_PREFIX}{project_id}:"
    for raw_key, raw_value in rows:
        key_str = raw_key
        val_str = raw_value
        total_count += 1
        total_bytes += len(key_str.encode("utf-8")) + len(val_str.encode("utf-8"))
        parts = _parse_intent_key_parts(key=key_str)
        is_related = parts is None or key_str.startswith(project_prefix)
        record, issue = _validate_stored_intent_row(key=key_str, raw_value=val_str)
        if is_related and issue is not None:
            raise console_conflict_error(
                "Durable scope intent record is corrupted or uses an unknown schema version; "
                "refusing remote provisioning"
            )
        if record is not None and record.project_id == project_id and issue is not None:
            raise console_conflict_error(
                "Durable scope intent record is corrupted or uses an unknown schema version; "
                "refusing remote provisioning"
            )

    if total_count + 1 > SCOPE_INTENT_MAX_RECORDS:
        raise console_conflict_error(
            "Durable scope intent record count limit reached; refusing new remote provisioning"
        )
    if total_bytes + planned_new_bytes > SCOPE_INTENT_MAX_TOTAL_BYTES:
        raise console_conflict_error(
            "Durable scope intent byte budget reached; refusing new remote provisioning"
        )


async def _run_t0_fence_and_validate_project(
    *,
    database: ConsoleDatabase,
    project_id: str,
) -> tuple[str, str]:
    """Execute T0 DB fence before directory validation or any remote call.

    Returns ``(display_name, host_path)`` after closing the short DB session.
    """
    await database.ensure_schema()
    session = database.create_session()
    try:
        snapshot = await _read_db_fence_snapshot(
            session=session,
            project_id=project_id,
            workspace_id=None,
            intent_key=None,
        )
        if (
            not snapshot.project_exists
            or snapshot.host_path is None
            or snapshot.display_name is None
        ):
            raise console_not_found_error(f"Console project '{project_id}' was not found")
        if snapshot.tombstoned_id is not None:
            raise console_conflict_error(
                f"Console project '{project_id}' or its workspace alias is tombstoned as deleted"
            )
        await _check_intent_store_health_and_budget(
            session=session,
            project_id=project_id,
            planned_new_bytes=0,
        )
        display_name = snapshot.display_name
        host_path = snapshot.host_path
    finally:
        await session.close()
    return (display_name, host_path)


async def _commit_in_flight_intent(
    *,
    database: ConsoleDatabase,
    project_id: str,
    host_path: str,
) -> ScopeProvisionIntentDto:
    """Commit the initial IN_FLIGHT intent durably before any upstream remote call."""
    attempt_id = str(uuid4())
    now_ms = now_epoch_ms()
    intent = ScopeProvisionIntentDto(
        project_id=project_id,
        attempt_id=attempt_id,
        status=ScopeProvisionIntentStatusEnum.IN_FLIGHT,
        stage=ScopeProvisionStageEnum.PRE_FORGE,
        host_path=host_path,
        input_digest=_compute_input_digest(project_id=project_id, host_path=host_path),
        location_id=None,
        location_revision=None,
        workspace_id=None,
        workspace_revision=None,
        locator=None,
        orchestration_request_id=None,
        expected_scope_revision=None,
        scope_revision=None,
        generation=None,
        delete_requested=False,
        uncertain_reason=None,
        created_at_ms=now_ms,
        updated_at_ms=now_ms,
    )
    key = _intent_storage_key(project_id=project_id, attempt_id=attempt_id)
    serialized = _serialize_intent_dto(dto=intent)
    planned_bytes = len(key.encode("utf-8")) + len(serialized.encode("utf-8"))

    session = database.create_session()
    try:
        snapshot = await _read_db_fence_snapshot(
            session=session,
            project_id=project_id,
            workspace_id=None,
            intent_key=None,
        )
        if not snapshot.project_exists or snapshot.host_path != host_path:
            raise console_conflict_error(
                f"Console project '{project_id}' changed or was deleted before provisioning started"
            )
        if snapshot.tombstoned_id is not None:
            raise console_conflict_error(
                f"Console project '{project_id}' or its workspace alias is tombstoned as deleted"
            )
        await _check_intent_store_health_and_budget(
            session=session,
            project_id=project_id,
            planned_new_bytes=planned_bytes,
        )
        session.add(HubMetaORM(key=key, value=serialized))
        await session.commit()
    except SQLAlchemyError as error:
        await session.rollback()
        raise console_conflict_error(
            "Failed to durably commit pre-mutation scope intent; refusing remote call"
        ) from error
    finally:
        await session.close()
    return intent


async def _persist_intent_update(
    *,
    database: ConsoleDatabase,
    intent: ScopeProvisionIntentDto,
    preserve_delete_requested: bool = True,
) -> ScopeProvisionIntentDto:
    """Persist an updated intent record in a short independent session, preserving delete flags."""
    key = _intent_storage_key(project_id=intent.project_id, attempt_id=intent.attempt_id)
    session = database.create_session()
    try:
        existing = await session.get(HubMetaORM, key)
        effective_delete = intent.delete_requested
        if preserve_delete_requested and existing is not None:
            parsed, issue = _validate_stored_intent_row(key=key, raw_value=existing.value)
            if issue is None and parsed is not None and parsed.delete_requested:
                effective_delete = True
        final_intent = _with_intent_update(
            base=intent,
            status_value=intent.status,
            stage=intent.stage,
            delete_requested=effective_delete,
        )
        serialized = _serialize_intent_dto(dto=final_intent)
        if existing is None:
            session.add(HubMetaORM(key=key, value=serialized))
        else:
            existing.value = serialized
        await session.commit()
    except SQLAlchemyError:
        await session.rollback()
        raise
    finally:
        await session.close()
    return final_intent


async def _persist_adopted_workspace_alias(
    *,
    database: ConsoleDatabase,
    project_id: str,
    workspace_id: str,
) -> None:
    """Persist a distinct project_id -> adopted workspace_id binding in HubMetaORM."""
    if workspace_id == project_id:
        return
    alias_dto = ScopeWorkspaceAliasDto(
        project_id=project_id,
        workspace_id=workspace_id,
        updated_at_ms=now_epoch_ms(),
    )
    key = _alias_storage_key(project_id=project_id)
    serialized = _serialize_alias_dto(dto=alias_dto)
    session = database.create_session()
    try:
        existing = await session.get(HubMetaORM, key)
        if existing is None:
            session.add(HubMetaORM(key=key, value=serialized))
        else:
            existing.value = serialized
        await session.commit()
    except SQLAlchemyError:
        await session.rollback()
        raise
    finally:
        await session.close()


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
            "Console project host_path must be an existing non-symlink directory"
        )
    resolved_dir = candidate.resolve(strict=True)
    if resolved_dir.parent == resolved_dir or not resolved_dir.name:
        return (resolved_dir, resolved_dir, ".")
    return (resolved_dir, resolved_dir.parent, resolved_dir.name)


def _derive_location_id(*, parent_path: Path) -> UUID:
    """Derive a deterministic non-nil Location UUID for a parent directory."""
    derived = uuid5(NAMESPACE_URL, f"heterarchy-console-location:{parent_path}")
    result = require_non_nil_uuid(value=derived)
    return result


def _derive_proposed_workspace_id(*, project_id: str, resolved_dir: Path) -> UUID:
    """Use ``project_id`` when it is a non-nil UUID, otherwise derive deterministically."""
    try:
        parsed = require_non_nil_uuid(value=parse_wire_uuid(value=project_id))
    except ValueError:
        derived = uuid5(NAMESPACE_URL, f"heterarchy-console-workspace:{resolved_dir}")
        result = require_non_nil_uuid(value=derived)
        return result
    return parsed


def _derive_orchestration_register_request_id(
    *,
    expected_revision: int,
    forge_ws: _ResolvedForgeWorkspace,
) -> UUID:
    """Derive deterministic request_id matching Orchestration register_digest's 6 inputs (S1-2)."""
    seed = (
        f"heterarchy-orch-scope-v1:{expected_revision}:{forge_ws.workspace_id}:"
        f"{forge_ws.location_id}:{forge_ws.location_revision}:"
        f"{forge_ws.workspace_revision}:{forge_ws.locator}"
    )
    derived = uuid5(NAMESPACE_URL, seed)
    result = require_non_nil_uuid(value=derived)
    return result


def _encode_base64url_nopad(*, text: str) -> str:
    """Encode a UTF-8 relative path component using Forge's unpadded URL-safe base64."""
    raw = text.encode("utf-8")
    result = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return result


def _decode_forge_root_path(*, encoded: str) -> Path | None:
    """Decode Forge ``root_path_base64`` into a Path when valid UTF-8, else None."""
    if not encoded or len(encoded) > _MAX_FORGE_ROOT_BASE64_CHARS:
        return None
    padding = "=" * (-len(encoded) % 4)
    try:
        raw_bytes = base64.urlsafe_b64decode(f"{encoded}{padding}".encode("ascii"))
        text = raw_bytes.decode("utf-8")
    except ValueError, UnicodeDecodeError:
        return None
    if not text or "\x00" in text:
        return None
    candidate = Path(text)
    if not candidate.is_absolute():
        return None
    return candidate


def _build_forge_locator(
    *,
    location_id: UUID,
    location_revision: int,
    relative_name: str,
) -> str:
    """Build Forge's canonical ``hf1:<location_id>:<location_revision>:<b64>`` locator."""
    encoded_relative = _encode_base64url_nopad(text=relative_name)
    result = f"hf1:{location_id}:{location_revision}:{encoded_relative}"
    return result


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
    envelope = _require_forge_outcome_success(outcome=outcome)
    return envelope.result["entries"]


def _is_timeout_error(*, error: BaseException) -> bool:
    """Return True when an upstream exception represents an ambiguous timeout."""
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        return True
    if isinstance(error, BaseExcept):
        return error.status_code == status.HTTP_504_GATEWAY_TIMEOUT or error.code.endswith(
            "_timeout"
        )
    return False


def _validate_forge_workspace_fields(
    *,
    ws_obj: JsonObject,
    expected_location_id: UUID,
    expected_resolved_dir: Path,
    expected_root_fingerprint: str,
    op: ForgeCommandOpEnum,
) -> tuple[UUID, int, str]:
    """Strictly verify all 5 Forge workspace identity fields (S1-1)."""
    try:
        workspace_id = require_non_nil_uuid(value=parse_wire_uuid(value=ws_obj.get("workspace_id")))
    except ValueError as error:
        raise ForgeExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="forge_invalid_payload",
            message=f"Forge {op.value} returned an invalid workspace_id",
            retryable=False,
        ) from error

    workspace_revision = optional_strict_int(value=ws_obj.get("workspace_revision"))
    if workspace_revision is None or workspace_revision < 1:
        raise ForgeExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="forge_invalid_payload",
            message=f"Forge {op.value} returned an invalid workspace_revision",
            retryable=False,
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
        ) from error
    if reported_loc_id != expected_location_id:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.FORGE_READBACK_MISMATCH,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            public_error=console_conflict_error(
                f"Forge {op.value} workspace location_id does not match the expected location"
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
                f"Forge {op.value} decoded workspace root_path does not match project host_path"
            ),
            mark_delete_requested=False,
        )

    root_fingerprint = optional_non_empty_str(value=ws_obj.get("root_fingerprint"))
    if root_fingerprint is None or root_fingerprint != expected_root_fingerprint:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.FORGE_READBACK_MISMATCH,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            public_error=console_conflict_error(
                f"Forge {op.value} workspace root_fingerprint does not match probed root_fingerprint"
            ),
            mark_delete_requested=False,
        )

    return (workspace_id, workspace_revision, root_fingerprint)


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
                "Forge workspace.registration_probe returned a mismatched locator"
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
        )
    if expected_root_fingerprint is not None and probe_fingerprint != expected_root_fingerprint:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.FORGE_READBACK_MISMATCH,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            public_error=console_conflict_error(
                "Forge workspace.registration_probe root_fingerprint drifted during readback"
            ),
            mark_delete_requested=False,
        )
    existing_ws = as_json_object(value=probe_result.get("workspace"))
    if existing_ws is None:
        return (None, probe_fingerprint)
    ws_id, ws_rev, verified_fp = _validate_forge_workspace_fields(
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
        root_fingerprint=verified_fp,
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
                            "Forge inventory workspace is no longer confirmed by registration_probe"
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
                            "Forge registration_probe identity drifted from inventory entry"
                        ),
                        mark_delete_requested=False,
                    )
                return probed
    return None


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
                "Registered Forge Location for this project is currently disabled"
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
    matched = _match_location_entry(locations=locations, target_location_id=target_location_id)
    if matched is not None:
        return (matched[0], matched[1], None, intent)

    intent = await _persist_intent_update(
        database=database,
        intent=_with_intent_update(
            base=intent,
            status_value=ScopeProvisionIntentStatusEnum.IN_FLIGHT,
            stage=ScopeProvisionStageEnum.FORGE_LOCATION,
            location_id=str(target_location_id),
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
        if _is_timeout_error(error=error):
            refreshed = await _list_forge_locations(forge_calling=forge_calling)
            re_matched = _match_location_entry(
                locations=refreshed,
                target_location_id=target_location_id,
            )
            if re_matched is not None:
                return (re_matched[0], re_matched[1], None, intent)
            raise _ProvisionUncertainError(
                reason=ScopeIntentUncertainReasonEnum.FORGE_TIMEOUT,
                stage=ScopeProvisionStageEnum.FORGE_LOCATION,
                public_error=console_conflict_error(
                    "Forge location.register timed out and readback did not confirm the location"
                ),
                mark_delete_requested=False,
            ) from error
        if (
            isinstance(error, ForgeExcept)
            and error.code == ForgeErrorCodeEnum.WORKSPACE_IDENTITY_CONFLICT.value
        ):
            refreshed = await _list_forge_locations(forge_calling=forge_calling)
            re_matched = _match_location_entry(
                locations=refreshed,
                target_location_id=target_location_id,
            )
            if re_matched is not None:
                return (re_matched[0], re_matched[1], None, intent)
        if (
            isinstance(error, ForgeExcept)
            and error.code == ForgeErrorCodeEnum.WORKSPACE_ROOT_CONFLICT.value
        ):
            refreshed = await _list_forge_locations(forge_calling=forge_calling)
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
    refreshed_locations = await _list_forge_locations(forge_calling=forge_calling)
    matched_location = _match_location_entry(
        locations=refreshed_locations,
        target_location_id=target_location_id,
    )
    if matched_location is None:
        raise _ProvisionUncertainError(
            reason=failure_reason,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            public_error=console_conflict_error(
                "Forge readback did not find an enabled location after unconfirmed registration"
            ),
            mark_delete_requested=False,
        )
    readback_loc_id, readback_loc_rev = matched_location
    readback_locator = _build_forge_locator(
        location_id=readback_loc_id,
        location_revision=readback_loc_rev,
        relative_name=relative_name,
    )
    probed, _fp = await _probe_and_verify_forge_workspace(
        forge_calling=forge_calling,
        location_id=readback_loc_id,
        location_revision=readback_loc_rev,
        locator=readback_locator,
        resolved_dir=resolved_dir,
        expected_root_fingerprint=expected_root_fingerprint,
    )
    if probed is None:
        raise _ProvisionUncertainError(
            reason=failure_reason,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            public_error=console_conflict_error(
                "Forge workspace registration was unconfirmed and readback probe found no workspace"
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
    """Ensure the Console project directory is registered and verified in Forge (S1-1)."""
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
        intent=_with_intent_update(
            base=intent,
            status_value=ScopeProvisionIntentStatusEnum.IN_FLIGHT,
            stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
            location_id=str(location_id),
            location_revision=location_revision,
            workspace_id=str(proposed_id),
            locator=locator,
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
        if _is_timeout_error(error=error):
            reconfirmed = await _reconfirm_forge_workspace_via_readback(
                forge_calling=forge_calling,
                target_location_id=location_id,
                relative_name=relative_name,
                resolved_dir=resolved_dir,
                expected_root_fingerprint=root_fingerprint,
                failure_reason=ScopeIntentUncertainReasonEnum.FORGE_TIMEOUT,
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
                "Forge workspace.register returned a mismatched locator"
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
        )
    ws_id, ws_rev, verified_fp = _validate_forge_workspace_fields(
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
        root_fingerprint=verified_fp,
    )
    return (resolved, intent)


def _require_orchestration_outcome_success[ResultDictT](
    *,
    outcome: OrchestrationOutcomeDto[ResultDictT],
    adapter: TypeAdapter[ResultDictT],
    workspace_id: UUID,
) -> ResultDictT:
    """Validate an Orchestration autonomy outcome or translate errors into OrchestrationExcept."""
    if outcome.body_kind is UpstreamReplyKind.ERROR:
        backend_error = OrchestrationBackendErrorResponse.model_validate(outcome.response)
        raise OrchestrationExcept(
            status_code=outcome.status_code,
            code=backend_error.code,
            message=backend_error.message,
            retryable=backend_error.retryable,
            workspace_id=workspace_id,
        )
    return adapter.validate_python(outcome.response, strict=True)


def _scope_matches_workspace(
    *,
    scope: RegisteredWorkspaceScopeDict,
    forge_ws: _ResolvedForgeWorkspace,
) -> bool:
    """Return True when an active Orchestration scope matches all 5 Forge identity fields."""
    return (
        scope["active"] is True
        and scope["workspaceId"] == str(forge_ws.workspace_id)
        and scope["locationId"] == str(forge_ws.location_id)
        and scope["locationRevision"] == forge_ws.location_revision
        and scope["workspaceRevision"] == forge_ws.workspace_revision
        and scope["locator"] == forge_ws.locator
    )


def _scope_matches_receipt(
    *,
    current_scope: RegisteredWorkspaceScopeDict,
    receipt: RegisteredWorkspaceScopeDict,
    forge_ws: _ResolvedForgeWorkspace,
) -> bool:
    """Verify current fetched scope matches active flag, 5 identity fields, revision, generation."""
    return (
        _scope_matches_workspace(scope=current_scope, forge_ws=forge_ws)
        and current_scope["revision"] == receipt["revision"]
        and current_scope["generation"] == receipt["generation"]
    )


async def _run_t1_fence_and_update_intent(
    *,
    database: ConsoleDatabase,
    project_id: str,
    expected_host_path: str,
    forge_ws: _ResolvedForgeWorkspace,
    intent: ScopeProvisionIntentDto,
    next_stage: ScopeProvisionStageEnum,
    request_id: UUID | None,
    expected_revision: int | None,
) -> ScopeProvisionIntentDto:
    """Execute T1 DB fence right before Orchestration register_scope / final verify."""
    intent_key = _intent_storage_key(project_id=project_id, attempt_id=intent.attempt_id)
    session = database.create_session()
    try:
        snapshot = await _read_db_fence_snapshot(
            session=session,
            project_id=project_id,
            workspace_id=str(forge_ws.workspace_id),
            intent_key=intent_key,
        )
    finally:
        await session.close()

    if not snapshot.project_exists:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.PROJECT_DELETED_DURING_PROVISIONING,
            stage=next_stage,
            public_error=console_conflict_error(
                f"Console project '{project_id}' was deleted before Orchestration registration"
            ),
            mark_delete_requested=True,
        )
    if snapshot.host_path != expected_host_path:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.HOST_PATH_CHANGED,
            stage=next_stage,
            public_error=console_conflict_error(
                f"Console project '{project_id}' host_path drifted before Orchestration registration"
            ),
            mark_delete_requested=False,
        )
    if snapshot.tombstoned_id is not None or snapshot.delete_requested:
        raise _ProvisionUncertainError(
            reason=ScopeIntentUncertainReasonEnum.WORKSPACE_TOMBSTONED,
            stage=next_stage,
            public_error=console_conflict_error(
                f"Console project '{project_id}' or adopted workspace is tombstoned as deleted"
            ),
            mark_delete_requested=True,
        )

    updated_intent = await _persist_intent_update(
        database=database,
        intent=_with_intent_update(
            base=intent,
            status_value=ScopeProvisionIntentStatusEnum.IN_FLIGHT,
            stage=next_stage,
            location_id=str(forge_ws.location_id),
            location_revision=forge_ws.location_revision,
            workspace_id=str(forge_ws.workspace_id),
            workspace_revision=forge_ws.workspace_revision,
            locator=forge_ws.locator,
            orchestration_request_id=str(request_id) if request_id is not None else None,
            expected_scope_revision=expected_revision,
        ),
    )
    return updated_intent


async def _run_t2_fence_and_confirm_intent(
    *,
    database: ConsoleDatabase,
    project_id: str,
    expected_host_path: str,
    forge_ws: _ResolvedForgeWorkspace,
    intent: ScopeProvisionIntentDto,
    confirmed_scope: RegisteredWorkspaceScopeDict,
) -> ScopeProvisionIntentDto:
    """Execute T2 DB fence immediately after fetch_workspace_scope readback and confirm intent."""
    intent_key = _intent_storage_key(project_id=project_id, attempt_id=intent.attempt_id)
    session = database.create_session()
    try:
        snapshot = await _read_db_fence_snapshot(
            session=session,
            project_id=project_id,
            workspace_id=str(forge_ws.workspace_id),
            intent_key=intent_key,
        )
        if (
            not snapshot.project_exists
            or snapshot.host_path != expected_host_path
            or snapshot.tombstoned_id is not None
            or snapshot.delete_requested
        ):
            reason = (
                ScopeIntentUncertainReasonEnum.HOST_PATH_CHANGED
                if (
                    snapshot.project_exists
                    and snapshot.tombstoned_id is None
                    and not snapshot.delete_requested
                    and snapshot.host_path != expected_host_path
                )
                else ScopeIntentUncertainReasonEnum.DELAYED_COMMIT_AFTER_DELETE
            )
            uncertain_dto = _with_intent_update(
                base=intent,
                status_value=ScopeProvisionIntentStatusEnum.UNCERTAIN,
                stage=ScopeProvisionStageEnum.ORCHESTRATION_VERIFY,
                location_id=str(forge_ws.location_id),
                location_revision=forge_ws.location_revision,
                workspace_id=str(forge_ws.workspace_id),
                workspace_revision=forge_ws.workspace_revision,
                locator=forge_ws.locator,
                scope_revision=confirmed_scope["revision"],
                generation=confirmed_scope["generation"],
                delete_requested=(
                    reason == ScopeIntentUncertainReasonEnum.DELAYED_COMMIT_AFTER_DELETE
                    or snapshot.delete_requested
                ),
                uncertain_reason=reason,
            )
            existing = await session.get(HubMetaORM, intent_key)
            serialized = _serialize_intent_dto(dto=uncertain_dto)
            if existing is None:
                session.add(HubMetaORM(key=intent_key, value=serialized))
            else:
                existing.value = serialized
            await session.commit()
            raise console_conflict_error(
                f"Console project '{project_id}' was deleted or modified before scope confirmation completed"
            )

        confirmed_dto = _with_intent_update(
            base=intent,
            status_value=ScopeProvisionIntentStatusEnum.CONFIRMED,
            stage=ScopeProvisionStageEnum.CONFIRMED,
            location_id=str(forge_ws.location_id),
            location_revision=forge_ws.location_revision,
            workspace_id=str(forge_ws.workspace_id),
            workspace_revision=forge_ws.workspace_revision,
            locator=forge_ws.locator,
            scope_revision=confirmed_scope["revision"],
            generation=confirmed_scope["generation"],
            delete_requested=False,
            clear_uncertain_reason=True,
        )
        existing = await session.get(HubMetaORM, intent_key)
        serialized = _serialize_intent_dto(dto=confirmed_dto)
        if existing is None:
            session.add(HubMetaORM(key=intent_key, value=serialized))
        else:
            existing.value = serialized
        await session.commit()
    except SQLAlchemyError:
        await session.rollback()
        raise
    finally:
        await session.close()
    return confirmed_dto


async def _ensure_orchestration_scope_with_fences(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    project_id: str,
    expected_host_path: str,
    forge_ws: _ResolvedForgeWorkspace,
    intent: ScopeProvisionIntentDto,
) -> tuple[RegisteredWorkspaceScopeDict, ScopeProvisionIntentDto]:
    """Ensure active Orchestration scope using deterministic request_id, T1 fence, and fetch readback."""
    scope_app = AutonomyScopeApplication(orchestration_calling=orchestration_calling)
    list_outcome = await scope_app.list_scopes()
    scopes = _require_orchestration_outcome_success(
        outcome=list_outcome,
        adapter=_SCOPE_LIST_ADAPTER,
        workspace_id=forge_ws.workspace_id,
    )
    target_ws_str = str(forge_ws.workspace_id)
    existing = next((item for item in scopes if item["workspaceId"] == target_ws_str), None)
    needs_register = existing is None or not _scope_matches_workspace(
        scope=existing,
        forge_ws=forge_ws,
    )

    if needs_register:
        expected_revision = existing["revision"] if existing is not None else 0
        request_id = _derive_orchestration_register_request_id(
            expected_revision=expected_revision,
            forge_ws=forge_ws,
        )
        intent = await _run_t1_fence_and_update_intent(
            database=database,
            project_id=project_id,
            expected_host_path=expected_host_path,
            forge_ws=forge_ws,
            intent=intent,
            next_stage=ScopeProvisionStageEnum.ORCHESTRATION_REGISTER,
            request_id=request_id,
            expected_revision=expected_revision,
        )
        reg_outcome = await scope_app.register_scope(
            request=WorkspaceScopeRegisterRequest(
                requestId=request_id,
                expectedRevision=expected_revision,
                scope=WorkspaceQueryScopeSchema(
                    workspaceId=forge_ws.workspace_id,
                    locationId=forge_ws.location_id,
                    locationRevision=forge_ws.location_revision,
                    workspaceRevision=forge_ws.workspace_revision,
                    locator=forge_ws.locator,
                ),
            )
        )
        receipt = _require_orchestration_outcome_success(
            outcome=reg_outcome,
            adapter=_SCOPE_ITEM_ADAPTER,
            workspace_id=forge_ws.workspace_id,
        )
    else:
        if existing is None:
            raise RuntimeError("Expected verified existing scope receipt")
        receipt = existing
        intent = await _run_t1_fence_and_update_intent(
            database=database,
            project_id=project_id,
            expected_host_path=expected_host_path,
            forge_ws=forge_ws,
            intent=intent,
            next_stage=ScopeProvisionStageEnum.ORCHESTRATION_VERIFY,
            request_id=None,
            expected_revision=None,
        )

    # S1-1: Mandatory current-row verification via fetch_workspace_scope before returning.
    # Historical replayed=true receipts alone are never accepted as completion.
    fetch_outcome = await scope_app.fetch_workspace_scope(workspace_id=forge_ws.workspace_id)
    query_response = _require_orchestration_outcome_success(
        outcome=fetch_outcome,
        adapter=_SCOPE_QUERY_ADAPTER,
        workspace_id=forge_ws.workspace_id,
    )
    current_scope = query_response["scope"]
    if current_scope is None or not _scope_matches_receipt(
        current_scope=current_scope,
        receipt=receipt,
        forge_ws=forge_ws,
    ):
        if receipt["replayed"]:
            reason = ScopeIntentUncertainReasonEnum.ORCHESTRATION_REPLAY_UNCONFIRMED
            detail = (
                "Orchestration returned a replayed scope receipt, but current active scope "
                "readback is missing or does not match"
            )
        elif current_scope is None:
            reason = ScopeIntentUncertainReasonEnum.ORCHESTRATION_READBACK_MISSING
            detail = "Orchestration scope readback returned no active scope after registration"
        else:
            reason = ScopeIntentUncertainReasonEnum.ORCHESTRATION_READBACK_MISMATCH
            detail = "Orchestration scope readback does not match the registered scope receipt"
        raise _ProvisionUncertainError(
            reason=reason,
            stage=ScopeProvisionStageEnum.ORCHESTRATION_VERIFY,
            public_error=console_conflict_error(detail),
            mark_delete_requested=False,
        )

    return (current_scope, intent)


def _classify_uncertain_reason(
    *,
    error: BaseException,
    stage: ScopeProvisionStageEnum,
) -> ScopeIntentUncertainReasonEnum:
    """Map an operational exception into a sanitized closed uncertain reason enum."""
    in_orch = stage in {
        ScopeProvisionStageEnum.ORCHESTRATION_REGISTER,
        ScopeProvisionStageEnum.ORCHESTRATION_VERIFY,
    }
    if _is_timeout_error(error=error):
        return (
            ScopeIntentUncertainReasonEnum.ORCHESTRATION_TIMEOUT
            if in_orch or isinstance(error, OrchestrationExcept)
            else ScopeIntentUncertainReasonEnum.FORGE_TIMEOUT
        )
    if isinstance(error, OrchestrationExcept):
        if error.code.endswith("_transport_error"):
            return ScopeIntentUncertainReasonEnum.ORCHESTRATION_TRANSPORT_ERROR
        return ScopeIntentUncertainReasonEnum.ORCHESTRATION_UPSTREAM_ERROR
    if isinstance(error, ForgeExcept):
        if error.code.endswith("_transport_error"):
            return ScopeIntentUncertainReasonEnum.FORGE_TRANSPORT_ERROR
        return ScopeIntentUncertainReasonEnum.FORGE_UPSTREAM_ERROR
    if isinstance(error, httpx.HTTPError):
        return (
            ScopeIntentUncertainReasonEnum.ORCHESTRATION_TRANSPORT_ERROR
            if in_orch
            else ScopeIntentUncertainReasonEnum.FORGE_TRANSPORT_ERROR
        )
    return ScopeIntentUncertainReasonEnum.UNEXPECTED_ERROR


async def _mark_intent_uncertain_safe(
    *,
    database: ConsoleDatabase,
    intent: ScopeProvisionIntentDto,
    stage: ScopeProvisionStageEnum,
    reason: ScopeIntentUncertainReasonEnum,
    mark_delete_requested: bool,
) -> ScopeProvisionIntentDto:
    """Best-effort durable transition of an IN_FLIGHT intent to UNCERTAIN."""
    updated = _with_intent_update(
        base=intent,
        status_value=ScopeProvisionIntentStatusEnum.UNCERTAIN,
        stage=stage,
        delete_requested=True if mark_delete_requested else None,
        uncertain_reason=reason,
    )
    try:
        persisted = await _persist_intent_update(
            database=database,
            intent=updated,
            preserve_delete_requested=True,
        )
    except SQLAlchemyError, ValueError:
        logger.warning(
            "Failed to persist UNCERTAIN intent transition project_id=%s attempt_id=%s stage=%s reason=%s",
            intent.project_id,
            intent.attempt_id,
            stage.value,
            reason.value,
        )
        return updated
    return persisted


async def _execute_phase_one_under_lock(
    *,
    database: ConsoleDatabase,
    forge_calling: ForgeCalling,
    project_id: str,
    held_lock_keys: tuple[str, ...],
) -> _ProvisionPhaseOneResult:
    """Run T0 fence, directory validation, IN_FLIGHT commit, Forge ensure, and alias recording."""
    cleaned_id = project_id.strip()
    if not cleaned_id:
        raise console_bad_request_error("Project identifier must not be blank")

    display_name, host_path = await _run_t0_fence_and_validate_project(
        database=database,
        project_id=cleaned_id,
    )
    resolved_dir, parent_path, relative_name = await asyncio.to_thread(
        _resolve_project_directory,
        raw_path=host_path,
    )
    intent = await _commit_in_flight_intent(
        database=database,
        project_id=cleaned_id,
        host_path=host_path,
    )

    try:
        forge_ws, intent = await _ensure_forge_workspace(
            database=database,
            forge_calling=forge_calling,
            project_id=cleaned_id,
            resolved_dir=resolved_dir,
            parent_path=parent_path,
            relative_name=relative_name,
            intent=intent,
        )
        if str(forge_ws.workspace_id) != cleaned_id:
            await _persist_adopted_workspace_alias(
                database=database,
                project_id=cleaned_id,
                workspace_id=str(forge_ws.workspace_id),
            )
            intent = await _persist_intent_update(
                database=database,
                intent=_with_intent_update(
                    base=intent,
                    status_value=ScopeProvisionIntentStatusEnum.IN_FLIGHT,
                    stage=ScopeProvisionStageEnum.FORGE_WORKSPACE,
                    location_id=str(forge_ws.location_id),
                    location_revision=forge_ws.location_revision,
                    workspace_id=str(forge_ws.workspace_id),
                    workspace_revision=forge_ws.workspace_revision,
                    locator=forge_ws.locator,
                ),
            )
    except asyncio.CancelledError:
        # Preserve IN_FLIGHT durable record intact on cancellation and propagate immediately.
        raise
    except _ProvisionUncertainError as error:
        await _mark_intent_uncertain_safe(
            database=database,
            intent=intent,
            stage=error.stage,
            reason=error.reason,
            mark_delete_requested=error.mark_delete_requested,
        )
        raise error.public_error from error
    except (
        BaseExcept,
        httpx.HTTPError,
        HTTPException,
        OSError,
        ValueError,
        ValidationError,
    ) as error:
        reason = _classify_uncertain_reason(error=error, stage=intent.stage)
        await _mark_intent_uncertain_safe(
            database=database,
            intent=intent,
            stage=intent.stage,
            reason=reason,
            mark_delete_requested=False,
        )
        raise

    ws_lock_key = canonical_id_lock_key(identifier=str(forge_ws.workspace_id))
    needs_lock_upgrade = bool(ws_lock_key and ws_lock_key not in held_lock_keys)
    return _ProvisionPhaseOneResult(
        project_id=cleaned_id,
        display_name=display_name,
        host_path=host_path,
        resolved_dir=resolved_dir,
        forge_ws=forge_ws,
        intent=intent,
        needs_lock_upgrade=needs_lock_upgrade,
    )


async def _execute_phase_two_under_lock(
    *,
    database: ConsoleDatabase,
    orchestration_calling: OrchestrationCalling,
    phase_one: _ProvisionPhaseOneResult,
) -> EnsureConsoleProjectScopeResponse:
    """Run T1 fence, Orchestration register/fetch readback, and T2 confirmation fence."""
    intent = phase_one.intent
    try:
        confirmed_scope, intent = await _ensure_orchestration_scope_with_fences(
            database=database,
            orchestration_calling=orchestration_calling,
            project_id=phase_one.project_id,
            expected_host_path=phase_one.host_path,
            forge_ws=phase_one.forge_ws,
            intent=intent,
        )
    except asyncio.CancelledError:
        # Preserve IN_FLIGHT durable record intact on cancellation and propagate immediately.
        raise
    except _ProvisionUncertainError as error:
        await _mark_intent_uncertain_safe(
            database=database,
            intent=intent,
            stage=error.stage,
            reason=error.reason,
            mark_delete_requested=error.mark_delete_requested,
        )
        raise error.public_error from error
    except (
        BaseExcept,
        httpx.HTTPError,
        HTTPException,
        OSError,
        ValueError,
        ValidationError,
    ) as error:
        stage = ScopeProvisionStageEnum.ORCHESTRATION_REGISTER
        reason = _classify_uncertain_reason(error=error, stage=stage)
        await _mark_intent_uncertain_safe(
            database=database,
            intent=intent,
            stage=stage,
            reason=reason,
            mark_delete_requested=False,
        )
        raise

    await _run_t2_fence_and_confirm_intent(
        database=database,
        project_id=phase_one.project_id,
        expected_host_path=phase_one.host_path,
        forge_ws=phase_one.forge_ws,
        intent=intent,
        confirmed_scope=confirmed_scope,
    )

    return EnsureConsoleProjectScopeResponse(
        projectId=phase_one.project_id,
        workspaceId=str(phase_one.forge_ws.workspace_id),
        displayName=phase_one.display_name,
        hostPath=str(phase_one.resolved_dir),
        locationId=str(phase_one.forge_ws.location_id),
        locationRevision=phase_one.forge_ws.location_revision,
        workspaceRevision=phase_one.forge_ws.workspace_revision,
        locator=phase_one.forge_ws.locator,
        scopeRevision=confirmed_scope["revision"],
        generation=confirmed_scope["generation"],
        active=confirmed_scope["active"],
    )


async def _provision_project_scope_locked(
    *,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
    project_id: str,
) -> EnsureConsoleProjectScopeResponse:
    """Acquire canonical APP locks and execute full two-phase fenced provisioning."""
    cleaned_id = project_id.strip()
    if not cleaned_id:
        raise console_bad_request_error("Project identifier must not be blank")

    async def _resolve() -> tuple[str, ...]:
        keys = await resolve_project_lock_keys(database=database, target_ids=(cleaned_id,))
        return keys

    phase_one: _ProvisionPhaseOneResult | None = None
    async with lock_registry.acquire_stable(resolve_keys=_resolve) as held_keys:
        phase_one = await _execute_phase_one_under_lock(
            database=database,
            forge_calling=forge_calling,
            project_id=cleaned_id,
            held_lock_keys=held_keys,
        )
        if not phase_one.needs_lock_upgrade:
            return await _execute_phase_two_under_lock(
                database=database,
                orchestration_calling=orchestration_calling,
                phase_one=phase_one,
            )

    # First-time adopted workspace_id != project_id: release and re-acquire in global sorted order
    # so both canonical project_id and adopted workspace_id are locked before T1/Orchestration.
    if phase_one is None:
        raise RuntimeError("Expected phase-one scope context before lock upgrade")
    async with lock_registry.acquire_stable(resolve_keys=_resolve):
        return await _execute_phase_two_under_lock(
            database=database,
            orchestration_calling=orchestration_calling,
            phase_one=phase_one,
        )


def _log_best_effort_provisioning_warning(
    *,
    project_id: str,
    error: BaseException,
) -> None:
    """Emit a structured sanitized warning without raw prompts, tokens, or upstream payloads."""
    status_code: int | None = None
    if isinstance(error, HTTPException):
        status_code = error.status_code
    elif isinstance(error, BaseExcept):
        status_code = error.status_code
    logger.warning(
        "Best-effort project scope provisioning failed project_id=%s error_type=%s status_code=%s",
        project_id,
        type(error).__name__,
        status_code,
    )


async def _upsert_and_try_ensure_locked(
    *,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    forge_calling: ForgeCalling,
    orchestration_calling: OrchestrationCalling,
    payload: UpsertConsoleProjectRequest,
) -> ConsoleProjectsResponse:
    """Hold canonical APP lock from local DB upsert through best-effort provisioning completion."""
    await database.ensure_schema()
    provisional_id = payload.project_id or str(uuid4())

    async def _resolve_for_upsert() -> tuple[str, ...]:
        keys = await resolve_upsert_lock_keys(
            database=database,
            payload=payload,
            provisional_project_id=provisional_id,
        )
        return keys

    projects: list[ConsoleProjectItem] = []
    resolved_project_id = ""
    pending_phase_one: _ProvisionPhaseOneResult | None = None

    async with lock_registry.acquire_stable(resolve_keys=_resolve_for_upsert) as held_keys:
        # Short local DB transaction closed BEFORE any upstream HTTP I/O (S1-4).
        session = database.create_session()
        try:
            projects, resolved_project_id = await upsert_console_project_db_with_target(
                session=session,
                payload=payload,
                provisional_project_id=provisional_id,
            )
        finally:
            await session.close()

        # Best-effort provisioning executes under the SAME APP lock with 0 open DB sessions.
        try:
            phase_one = await _execute_phase_one_under_lock(
                database=database,
                forge_calling=forge_calling,
                project_id=resolved_project_id,
                held_lock_keys=held_keys,
            )
            if not phase_one.needs_lock_upgrade:
                await _execute_phase_two_under_lock(
                    database=database,
                    orchestration_calling=orchestration_calling,
                    phase_one=phase_one,
                )
            else:
                pending_phase_one = phase_one
        except (
            BaseExcept,
            httpx.HTTPError,
            HTTPException,
            OSError,
            ValueError,
            ValidationError,
        ) as error:
            _log_best_effort_provisioning_warning(project_id=resolved_project_id, error=error)

    if pending_phase_one is not None:

        async def _resolve_for_upgrade() -> tuple[str, ...]:
            keys = await resolve_project_lock_keys(
                database=database,
                target_ids=(resolved_project_id,),
            )
            return keys

        try:
            async with lock_registry.acquire_stable(resolve_keys=_resolve_for_upgrade):
                await _execute_phase_two_under_lock(
                    database=database,
                    orchestration_calling=orchestration_calling,
                    phase_one=pending_phase_one,
                )
        except (
            BaseExcept,
            httpx.HTTPError,
            HTTPException,
            OSError,
            ValueError,
            ValidationError,
        ) as error:
            _log_best_effort_provisioning_warning(project_id=resolved_project_id, error=error)

    return ConsoleProjectsResponse(projects=projects)


def _extract_presented_bearer_token(*, authorization: str | None) -> str:
    """Extract the raw bearer token from an explicit Authorization header value."""
    if authorization is None:
        return ""
    scheme, sep, remainder = authorization.strip().partition(" ")
    if not sep or scheme.lower() != "bearer":
        return ""
    return remainder.strip()


def _read_expected_operator_token() -> str | None:
    """Read the locally configured operator bearer token from GATEWAY_LOCAL_AUTH_FALLBACK_DIR."""
    fallback_dir = os.environ.get("GATEWAY_LOCAL_AUTH_FALLBACK_DIR", "").strip()
    if not fallback_dir:
        return None
    token_path = Path(fallback_dir).expanduser() / "operator.token"
    raw_text = read_bounded_utf8_text(path=token_path, max_bytes=_OPERATOR_TOKEN_MAX_BYTES)
    if raw_text is None:
        return None
    cleaned = raw_text.strip()
    if cleaned.lower().startswith("bearer "):
        cleaned = cleaned[7:].strip()
    return cleaned if cleaned else None


async def verify_operator_bearer_authorization(
    *,
    database: ConsoleDatabase,
    authorization: str | None,
) -> None:
    """Enforce operator authentication via configured operator.token or active OAuth access token.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        authorization: Explicit request Authorization / X-Orchestration-Authorization header value.
    Return:
        None when authenticated.
    Raises:
        HTTPException: 401 Unauthorized when bearer credentials are missing or invalid.
    """
    presented = _extract_presented_bearer_token(authorization=authorization)
    if not presented:
        raise console_unauthorized_error(
            message="Operator bearer authentication is required to inspect scope intents",
            challenge=_OPERATOR_AUTH_CHALLENGE,
        )
    expected_operator = _read_expected_operator_token()
    if expected_operator is not None and hmac.compare_digest(presented, expected_operator):
        return
    await database.ensure_schema()
    session = database.create_session()
    try:
        is_active_oauth = await access_token_is_active(session=session, token=presented)
    finally:
        await session.close()
    if is_active_oauth:
        return
    raise console_unauthorized_error(
        message="Operator bearer credentials are invalid",
        challenge=_OPERATOR_AUTH_CHALLENGE,
    )


async def list_scope_intent_records(
    *,
    database: ConsoleDatabase,
    filters: ScopeProvisionIntentsFilter,
) -> ScopeProvisionIntentsResponse:
    """List durable scope provisioning intent records (including deleted projects) with pagination.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        filters: Validated bounded pagination and optional project_id/status filters.
    Return:
        Paginated ScopeProvisionIntentsResponse.
    """
    await database.ensure_schema()
    session = database.create_session()
    try:
        existing_project_ids = {
            pid for pid in await session.scalars(select(ConsoleProjectORM.project_id))
        }
        rows = (
            await session.execute(
                select(HubMetaORM.key, HubMetaORM.value).where(
                    HubMetaORM.key.like(f"{SCOPE_INTENT_KEY_PREFIX}%")
                )
            )
        ).all()
    finally:
        await session.close()

    corrupted_count = 0
    matched: list[ScopeProvisionIntentRecord] = []
    target_status = filters.status.value if filters.status is not None else None
    for raw_key, raw_value in rows:
        record, issue = _validate_stored_intent_row(key=raw_key, raw_value=raw_value)
        if issue is not None or record is None:
            corrupted_count += 1
            continue
        if filters.project_id is not None and record.project_id != filters.project_id:
            continue
        if target_status is not None and str(record.status) != target_status:
            continue
        matched.append(record)

    matched.sort(key=lambda item: (-item.updated_at_ms, item.project_id, item.attempt_id))
    total_count = len(matched)
    page_records = matched[filters.offset : filters.offset + filters.limit]
    items = [
        ScopeProvisionIntentItem(
            project_id=rec.project_id,
            attempt_id=rec.attempt_id,
            status=ScopeProvisionIntentStatusEnum(rec.status),
            stage=ScopeProvisionStageEnum(rec.stage),
            project_exists=rec.project_id in existing_project_ids,
            workspace_id=rec.workspace_id,
            location_id=rec.location_id,
            orchestration_request_id=rec.orchestration_request_id,
            delete_requested=rec.delete_requested,
            uncertain_reason=(
                ScopeIntentUncertainReasonEnum(rec.uncertain_reason)
                if rec.uncertain_reason is not None
                else None
            ),
            created_at_ms=rec.created_at_ms,
            updated_at_ms=rec.updated_at_ms,
        )
        for rec in page_records
    ]
    has_more = (filters.offset + len(items)) < total_count
    return ScopeProvisionIntentsResponse(
        items=items,
        total_count=total_count,
        limit=filters.limit,
        offset=filters.offset,
        has_more=has_more,
        corrupted_count=corrupted_count,
    )


def _select_upserted_project_id(
    *,
    projects: list[ConsoleProjectItem],
    payload: UpsertConsoleProjectRequest,
) -> str | None:
    """Resolve the persisted project_id matching an upsert request."""
    by_path = next(
        (item.project_id for item in projects if item.host_path == payload.host_path),
        None,
    )
    if by_path is not None:
        return by_path
    if payload.project_id is not None:
        return next(
            (item.project_id for item in projects if item.project_id == payload.project_id),
            None,
        )
    return None


class ConsoleProjectScopeApplication:
    """Coordinate locked, fenced Forge + Orchestration Workspace Scope provisioning for projects."""

    def __init__(
        self,
        *,
        database: ConsoleDatabase,
        lock_registry: KeyedProjectLockRegistry,
        forge_calling: ForgeCalling,
        orchestration_calling: OrchestrationCalling,
    ) -> None:
        """Bind ConsoleDatabase, Scope.APP lock registry, and upstream Forge/Orchestration callers.

        Args:
            database: Application-scoped ConsoleDatabase owner for short fenced sessions.
            lock_registry: Application-scoped canonical project/workspace lock registry.
            forge_calling: Request-scoped Forge upstream caller.
            orchestration_calling: Request-scoped Orchestration upstream caller.
        Return:
            None.
        """
        self._database = database
        self._lock_registry = lock_registry
        self._forge_calling = forge_calling
        self._orchestration_calling = orchestration_calling

    async def ensure_scope(self, *, project_id: str) -> EnsureConsoleProjectScopeResponse:
        """Ensure a persisted Console project has a verified Forge Workspace and active Scope.

        Args:
            project_id: Target ConsoleProjectORM identifier.
        Return:
            EnsureConsoleProjectScopeResponse containing verified Forge and Orchestration scope.
        """
        result = await _provision_project_scope_locked(
            database=self._database,
            lock_registry=self._lock_registry,
            forge_calling=self._forge_calling,
            orchestration_calling=self._orchestration_calling,
            project_id=project_id,
        )
        return result

    async def upsert_project_and_try_ensure_scope(
        self,
        *,
        payload: UpsertConsoleProjectRequest,
    ) -> ConsoleProjectsResponse:
        """Upsert a local project and run best-effort scope provisioning under one continuous APP lock.

        Args:
            payload: Validated project upsert request payload.
        Return:
            Unchanged ConsoleProjectsResponse containing persisted local projects.
        """
        result = await _upsert_and_try_ensure_locked(
            database=self._database,
            lock_registry=self._lock_registry,
            forge_calling=self._forge_calling,
            orchestration_calling=self._orchestration_calling,
            payload=payload,
        )
        return result

    async def try_ensure_scope_for_upserted_project(
        self,
        *,
        projects: list[ConsoleProjectItem],
        payload: UpsertConsoleProjectRequest,
    ) -> EnsureConsoleProjectScopeResponse | None:
        """Best-effort scope provisioning for an already-persisted project upsert result.

        Preserves durable intent persistence and structured warning logging when returning None.

        Args:
            projects: Refreshed persisted Console project list returned after upsert.
            payload: Original project upsert request payload.
        Return:
            EnsureConsoleProjectScopeResponse on success, or None when skipped or unavailable.
        """
        project_id = _select_upserted_project_id(projects=projects, payload=payload)
        if project_id is None:
            empty_result: EnsureConsoleProjectScopeResponse | None = None
            return empty_result
        try:
            result: (
                EnsureConsoleProjectScopeResponse | None
            ) = await _provision_project_scope_locked(
                database=self._database,
                lock_registry=self._lock_registry,
                forge_calling=self._forge_calling,
                orchestration_calling=self._orchestration_calling,
                project_id=project_id,
            )
        except (
            BaseExcept,
            httpx.HTTPError,
            HTTPException,
            OSError,
            ValueError,
            ValidationError,
        ) as error:
            _log_best_effort_provisioning_warning(project_id=project_id, error=error)
            result = None
        return result

    async def list_scope_intents(
        self,
        *,
        authorization: str | None,
        filters: ScopeProvisionIntentsFilter,
    ) -> ScopeProvisionIntentsResponse:
        """Authenticate operator credentials and return bounded durable scope intent diagnostics.

        Args:
            authorization: Explicit caller Authorization / X-Orchestration-Authorization header.
            filters: Validated pagination and project/status query filter.
        Return:
            Paginated ScopeProvisionIntentsResponse including deleted project records.
        """
        await verify_operator_bearer_authorization(
            database=self._database,
            authorization=authorization,
        )
        result = await list_scope_intent_records(
            database=self._database,
            filters=filters,
        )
        return result
