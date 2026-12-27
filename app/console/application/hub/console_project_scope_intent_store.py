"""Scope provisioning intent store persistence, DB fences, and readback helpers."""

import hashlib
import hmac
import logging
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.console_project_scope_intent_dto import (
    ScopeFenceSnapshotDto,
    ScopeProvisionIntentDto,
    transition_intent_to_confirmed,
    transition_intent_to_uncertain,
    with_intent_delete_requested,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import (
    ConsoleProjectORM,
    ConsoleScopeIntentORM,
)
from app.console.exceptions.console_exceptions import (
    console_conflict_error,
    console_not_found_error,
    console_unauthorized_error,
)
from app.console.schema.hub.console_project_scope_intent_schema import (
    SCOPE_INTENT_SCHEMA_VERSION,
    ScopeProvisionIntentItem,
    ScopeProvisionIntentRecord,
    ScopeProvisionIntentsFilter,
    ScopeProvisionIntentsResponse,
)
from app.console.utils.json_field_utils import (
    as_json_object,
    optional_strict_int,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.exception import BaseExcept, ForgeExcept
from app.shared.ingredient_element.forge.forge_enums import ForgeErrorCodeEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ScopeIntentUncertainReasonEnum,
    ScopeProvisionIntentStatusEnum,
    ScopeProvisionStageEnum,
)
from app.shared.settings_modules.gateway_settings import (
    LocalAuthConfig,
    LocalAuthDirectory,
)
from app.shared.types.json_contract import decode_json
from app.shared.utils.file_safety import is_non_symlink_directory, read_bounded_utf8_text

logger = logging.getLogger(__name__)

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


@dataclass(frozen=True, slots=True, kw_only=True)
class _ProvisionPhaseOneResult:
    """State carried from Forge provisioning into the closing T2 confirmation phase."""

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


def _compute_input_digest(*, project_id: str, host_path: str) -> str:
    """Compute a deterministic SHA-256 hex digest of the local provisioning input."""
    seed = f"scope-intent-input-v1:{project_id}:{host_path}".encode()
    return hashlib.sha256(seed).hexdigest()


def _serialize_intent_dto(*, dto: ScopeProvisionIntentDto) -> str:
    """Validate an intent DTO through its StrictSchemaModel and dump canonical JSON."""
    record = ScopeProvisionIntentRecord.model_validate(dto.to_dict())
    return record.model_dump_json()


def _validate_stored_intent_row(
    *,
    project_id: str,
    attempt_id: str,
    raw_value: str,
) -> tuple[ScopeProvisionIntentRecord | None, str | None]:
    """Validate one stored intent row; returns ``(record, None)`` or ``(None, issue_tag)``."""
    if not project_id or not attempt_id:
        return (None, "corrupted_key")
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
    if record.project_id != project_id or record.attempt_id != attempt_id:
        return (None, "corrupted_key_mismatch")
    return (record, None)


async def _read_db_fence_snapshot(
    *,
    session: AsyncSession,
    project_id: str,
    attempt_id: str | None,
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

    delete_requested = False
    if attempt_id is not None:
        raw_intent = await session.scalar(
            select(ConsoleScopeIntentORM.payload_json).where(
                ConsoleScopeIntentORM.project_id == project_id,
                ConsoleScopeIntentORM.attempt_id == attempt_id,
            )
        )
        if raw_intent is not None:
            parsed_intent, issue = _validate_stored_intent_row(
                project_id=project_id,
                attempt_id=attempt_id,
                raw_value=raw_intent,
            )
            if issue is not None:
                raise console_conflict_error(
                    message=(
                        "Durable scope intent record is corrupted or uses an unsupported "
                        "schema version"
                    )
                )
            if parsed_intent is not None and parsed_intent.delete_requested:
                delete_requested = True

    return ScopeFenceSnapshotDto(
        project_exists=project_row is not None,
        display_name=project_row[1] if project_row is not None else None,
        host_path=project_row[2] if project_row is not None else None,
        delete_requested=delete_requested,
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
            message=(
                "Durable scope intent record exceeds per-record byte limit; refusing remote mutation"
            )
        )

    budget_row = (
        await session.execute(
            select(
                func.count(),
                func.coalesce(
                    func.sum(func.octet_length(ConsoleScopeIntentORM.payload_json)),
                    0,
                ),
            ).select_from(ConsoleScopeIntentORM)
        )
    ).one()
    total_count = budget_row[0]
    total_bytes = int(budget_row[1])

    project_rows = (
        await session.execute(
            select(
                ConsoleScopeIntentORM.project_id,
                ConsoleScopeIntentORM.attempt_id,
                ConsoleScopeIntentORM.payload_json,
            ).where(ConsoleScopeIntentORM.project_id == project_id)
        )
    ).all()
    for row_project_id, row_attempt_id, raw_value in project_rows:
        _record, issue = _validate_stored_intent_row(
            project_id=row_project_id,
            attempt_id=row_attempt_id,
            raw_value=raw_value,
        )
        if issue is not None:
            raise console_conflict_error(
                message=(
                    "Durable scope intent record is corrupted or uses an unknown schema version; "
                    "refusing remote provisioning"
                )
            )

    if total_count + 1 > SCOPE_INTENT_MAX_RECORDS:
        raise console_conflict_error(
            message=(
                "Durable scope intent record count limit reached; refusing new remote provisioning"
            )
        )
    if total_bytes + planned_new_bytes > SCOPE_INTENT_MAX_TOTAL_BYTES:
        raise console_conflict_error(
            message=("Durable scope intent byte budget reached; refusing new remote provisioning")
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
            attempt_id=None,
        )
        if (
            not snapshot.project_exists
            or snapshot.host_path is None
            or snapshot.display_name is None
        ):
            raise console_not_found_error(message=f"Console project '{project_id}' was not found")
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
    serialized = _serialize_intent_dto(dto=intent)
    planned_bytes = (
        len(project_id.encode("utf-8"))
        + len(attempt_id.encode("utf-8"))
        + len(serialized.encode("utf-8"))
    )

    session = database.create_session()
    try:
        snapshot = await _read_db_fence_snapshot(
            session=session,
            project_id=project_id,
            attempt_id=None,
        )
        if not snapshot.project_exists or snapshot.host_path != host_path:
            raise console_conflict_error(
                message=(
                    f"Console project '{project_id}' changed or was deleted before "
                    "provisioning started"
                )
            )
        await _check_intent_store_health_and_budget(
            session=session,
            project_id=project_id,
            planned_new_bytes=planned_bytes,
        )
        session.add(
            ConsoleScopeIntentORM(
                project_id=project_id,
                attempt_id=attempt_id,
                status=intent.status.value,
                updated_at_ms=intent.updated_at_ms,
                payload_json=serialized,
            )
        )
        await session.commit()
    except SQLAlchemyError as error:
        await session.rollback()
        raise console_conflict_error(
            message="Failed to durably commit pre-mutation scope intent; refusing remote call"
        ) from error
    finally:
        await session.close()
    return intent


async def _merge_intent_row(*, session: AsyncSession, intent: ScopeProvisionIntentDto) -> None:
    """Insert or overwrite the stored row of one attempt inside the caller's transaction."""
    await session.merge(
        ConsoleScopeIntentORM(
            project_id=intent.project_id,
            attempt_id=intent.attempt_id,
            status=intent.status.value,
            updated_at_ms=intent.updated_at_ms,
            payload_json=_serialize_intent_dto(dto=intent),
        )
    )


async def _persist_intent_update(
    *,
    database: ConsoleDatabase,
    intent: ScopeProvisionIntentDto,
) -> ScopeProvisionIntentDto:
    """Persist an updated intent record in a short independent session, preserving delete flags."""
    session = database.create_session()
    try:
        existing = await session.get(ConsoleScopeIntentORM, (intent.project_id, intent.attempt_id))
        effective_delete = intent.delete_requested
        if existing is not None:
            parsed, issue = _validate_stored_intent_row(
                project_id=intent.project_id,
                attempt_id=intent.attempt_id,
                raw_value=existing.payload_json,
            )
            if issue is None and parsed is not None and parsed.delete_requested:
                effective_delete = True
        final_intent = with_intent_delete_requested(
            base=intent,
            delete_requested=effective_delete,
            now_ms=now_epoch_ms(),
        )
        await _merge_intent_row(session=session, intent=final_intent)
        await session.commit()
    except SQLAlchemyError:
        await session.rollback()
        raise
    finally:
        await session.close()
    return final_intent


async def _run_t2_fence_and_confirm_intent(
    *,
    database: ConsoleDatabase,
    phase_one: _ProvisionPhaseOneResult,
) -> None:
    """Confirm the intent only while the project still exists with the same host path."""
    project_id = phase_one.project_id
    session = database.create_session()
    try:
        snapshot = await _read_db_fence_snapshot(
            session=session,
            project_id=project_id,
            attempt_id=phase_one.intent.attempt_id,
        )
        reason: ScopeIntentUncertainReasonEnum | None = None
        if not snapshot.project_exists or snapshot.delete_requested:
            reason = ScopeIntentUncertainReasonEnum.DELAYED_COMMIT_AFTER_DELETE
        elif snapshot.host_path != phase_one.host_path:
            reason = ScopeIntentUncertainReasonEnum.HOST_PATH_CHANGED
        await _merge_intent_row(
            session=session,
            intent=(
                transition_intent_to_confirmed(base=phase_one.intent, now_ms=now_epoch_ms())
                if reason is None
                else transition_intent_to_uncertain(
                    base=phase_one.intent,
                    stage=phase_one.intent.stage,
                    reason=reason,
                    delete_requested=(
                        reason is ScopeIntentUncertainReasonEnum.DELAYED_COMMIT_AFTER_DELETE
                    ),
                    now_ms=now_epoch_ms(),
                )
            ),
        )
        await session.commit()
    except SQLAlchemyError:
        await session.rollback()
        raise
    finally:
        await session.close()
    if reason is not None:
        raise console_conflict_error(
            message=(
                f"Console project '{project_id}' was deleted or modified before scope "
                "confirmation completed"
            )
        )


async def _persist_adopted_workspace_alias(
    *,
    database: ConsoleDatabase,
    project_id: str,
    workspace_id: str,
) -> None:
    """Persist a distinct adopted workspace_id in a short transaction."""
    if workspace_id == project_id:
        return
    session = database.create_session()
    try:
        await session.execute(
            update(ConsoleProjectORM)
            .where(
                ConsoleProjectORM.project_id == project_id,
                ConsoleProjectORM.adopted_workspace_id.is_distinct_from(workspace_id),
            )
            .values(adopted_workspace_id=workspace_id)
        )
        await session.commit()
    except SQLAlchemyError:
        await session.rollback()
        raise
    finally:
        await session.close()


def _unconfirmed_reason(*, error: BaseException) -> ScopeIntentUncertainReasonEnum | None:
    """Return why an upstream outcome is unknown and must be read back, or None when it is known."""
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        return ScopeIntentUncertainReasonEnum.FORGE_TIMEOUT
    if isinstance(error, BaseExcept):
        if error.code == ForgeErrorCodeEnum.UNKNOWN_OUTCOME.value:
            return ScopeIntentUncertainReasonEnum.FORGE_UNCONFIRMED
        if error.status_code == status.HTTP_504_GATEWAY_TIMEOUT or error.code.endswith("_timeout"):
            return ScopeIntentUncertainReasonEnum.FORGE_TIMEOUT
        # A connection lost after the command was sent says nothing about the commit.
        if error.code.endswith("_transport_error"):
            return ScopeIntentUncertainReasonEnum.FORGE_TRANSPORT_ERROR
    return None


def _classify_uncertain_reason(*, error: BaseException) -> ScopeIntentUncertainReasonEnum:
    """Map an operational exception into a sanitized closed uncertain reason enum."""
    unconfirmed = _unconfirmed_reason(error=error)
    if unconfirmed is not None:
        return unconfirmed
    if isinstance(error, ForgeExcept):
        return ScopeIntentUncertainReasonEnum.FORGE_UPSTREAM_ERROR
    if isinstance(error, httpx.HTTPError):
        return ScopeIntentUncertainReasonEnum.FORGE_TRANSPORT_ERROR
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
    updated = transition_intent_to_uncertain(
        base=intent,
        stage=stage,
        reason=reason,
        delete_requested=mark_delete_requested,
        now_ms=now_epoch_ms(),
    )
    try:
        persisted = await _persist_intent_update(
            database=database,
            intent=updated,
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


def _extract_presented_bearer_token(*, authorization: str | None) -> str:
    """Extract the raw bearer token from an explicit Authorization header value."""
    if authorization is None:
        return ""
    scheme, sep, remainder = authorization.strip().partition(" ")
    if not sep or scheme.lower() != "bearer":
        return ""
    return remainder.strip()


def _read_expected_operator_token(*, local_auth: LocalAuthConfig) -> str | None:
    """Read the locally configured operator bearer token from immutable GatewayRuntimeSettings.

    Args:
        local_auth: Discriminated local auth configuration from GatewayRuntimeSettings.
    Return:
        Stripped raw operator bearer secret, or None when disabled/missing/unsafe.
    """
    if not isinstance(local_auth, LocalAuthDirectory):
        return None
    fallback_dir = local_auth.directory
    if not is_non_symlink_directory(path=fallback_dir):
        return None
    token_path = fallback_dir / "operator.token"
    raw_text = read_bounded_utf8_text(
        path=token_path, max_bytes=_OPERATOR_TOKEN_MAX_BYTES, allow_symlinks=False
    )
    if raw_text is None:
        return None
    cleaned = raw_text.strip()
    if cleaned.lower().startswith("bearer "):
        cleaned = cleaned[7:].strip()
    return cleaned if cleaned else None


async def verify_operator_bearer_authorization(
    *,
    authorization: str | None,
    local_auth: LocalAuthConfig,
) -> None:
    """Enforce operator authentication strictly via the configured host operator.token.

    Args:
        authorization: Explicit request Authorization / X-Orchestration-Authorization header value.
        local_auth: Discriminated local auth configuration from GatewayRuntimeSettings.
    Return:
        None when authenticated.
    Raises:
        HTTPException: 401 Unauthorized when operator bearer credentials are missing or invalid.
    """
    presented = _extract_presented_bearer_token(authorization=authorization)
    if not presented:
        raise console_unauthorized_error(
            message="Operator bearer authentication is required to inspect scope intents",
            challenge=_OPERATOR_AUTH_CHALLENGE,
        )
    expected_operator = _read_expected_operator_token(local_auth=local_auth)
    if expected_operator is not None and hmac.compare_digest(presented, expected_operator):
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
                select(
                    ConsoleScopeIntentORM.project_id,
                    ConsoleScopeIntentORM.attempt_id,
                    ConsoleScopeIntentORM.payload_json,
                ).order_by(
                    ConsoleScopeIntentORM.updated_at_ms.desc(),
                    ConsoleScopeIntentORM.project_id.asc(),
                    ConsoleScopeIntentORM.attempt_id.asc(),
                )
            )
        ).all()
    finally:
        await session.close()

    corrupted_count = 0
    matched: list[ScopeProvisionIntentRecord] = []
    target_status = filters.status.value if filters.status is not None else None
    for row_project_id, row_attempt_id, raw_value in rows:
        record, issue = _validate_stored_intent_row(
            project_id=row_project_id,
            attempt_id=row_attempt_id,
            raw_value=raw_value,
        )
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
