"""Isolated S5 probes for Auxiliary channels (Notifications, Alexandria, CodeGraph, Runner)."""

from __future__ import annotations

import asyncio
import shutil
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

from fastapi import status

from app.console.application.notifications.console_notification_reconciler import (
    ConsoleNotificationReconciler,
)
from app.console.schema.system_health.console_system_health_schema import SubsystemHealthEntry
from app.console.utils.json_field_utils import as_json_object, optional_non_empty_str
from app.console.utils.redis_resp_client import (
    RedisRespError,
    execute_redis_pipeline,
    parse_redis_endpoint,
)
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_system_health_enums import (
    DoctorActionKindEnum,
    SubsystemDiagnosticReasonEnum,
    SubsystemHealthStateEnum,
    SubsystemIdEnum,
    SubsystemTierEnum,
    SystemHealthBudgetEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.types.base_types import JsonValue
from app.shared.types.upstream_exchange import UpstreamExchangePolicy
from app.shared.utils.file_safety import is_non_symlink_directory


@dataclass(frozen=True, slots=True, kw_only=True)
class AlexandriaReadinessDetail:
    """Immutable structured summary extracted from Alexandria /operations/readiness."""

    database_reachable: bool
    vault_ready: bool
    fts_status: str
    embedding_status: str
    vector_status: str
    effective_strategy: str


def probe_timeout_seconds() -> float:
    """Return bounded S5 probe timeout duration in seconds.

    Args:
        None.
    Return:
        Positive probe timeout in seconds.
    """
    return float(SystemHealthBudgetEnum.PROBE_TIMEOUT_MS) / 1000.0


def elapsed_probe_ms(*, started: float) -> int:
    """Compute non-negative elapsed milliseconds from a perf_counter anchor.

    Args:
        started: Monotonic perf_counter timestamp recorded before probing.
    Return:
        Elapsed integer milliseconds (>= 0).
    """
    return max(0, int((perf_counter() - started) * 1000))


def classify_transport_reason(*, error: BaseExcept) -> SubsystemDiagnosticReasonEnum:
    """Map an upstream BaseExcept status/code into a closed S5 timeout or unreachable reason.

    Args:
        error: Caught BaseExcept raised by a shared upstream caller.
    Return:
        UPSTREAM_TIMEOUT for 504/timeout codes, else UPSTREAM_UNREACHABLE.
    """
    if error.status_code == status.HTTP_504_GATEWAY_TIMEOUT or "timeout" in error.code:
        return SubsystemDiagnosticReasonEnum.UPSTREAM_TIMEOUT
    return SubsystemDiagnosticReasonEnum.UPSTREAM_UNREACHABLE


def build_subsystem_health_entry(
    *,
    subsystem: SubsystemIdEnum,
    tier: SubsystemTierEnum,
    state: SubsystemHealthStateEnum,
    reason_code: SubsystemDiagnosticReasonEnum,
    summary: str,
    impact: str | None,
    latency_ms: int | None,
    recommended_action: DoctorActionKindEnum | None,
) -> SubsystemHealthEntry:
    """Construct a strict SubsystemHealthEntry with bounded detail text.

    Args:
        subsystem: Closed subsystem identifier.
        tier: CORE or AUXILIARY authority tier.
        state: Tri-state health status.
        reason_code: Machine-readable diagnostic reason code.
        summary: Human-readable status summary.
        impact: Non-intrusive impact label when impaired, else None.
        latency_ms: Observed probe latency in milliseconds or None.
        recommended_action: Optional 1-click Doctor action suggestion.
    Return:
        Validated SubsystemHealthEntry model.
    """
    max_chars = int(SystemHealthBudgetEnum.MAX_DETAIL_CHARS)
    clean_impact = impact[:max_chars] if impact is not None else None
    entry = SubsystemHealthEntry(
        subsystem=subsystem,
        tier=tier,
        status=state,
        reasonCode=reason_code,
        summary=summary[:max_chars],
        impact=clean_impact,
        latencyMs=latency_ms,
        recommendedAction=recommended_action,
    )
    return entry


async def probe_aux_notifications(
    *,
    redis_url: str,
    redis_pool: RedisConnectionPool,
    reconciler: ConsoleNotificationReconciler,
) -> SubsystemHealthEntry:
    """Probe Redis Pub/Sub connectivity and pending notification retry backlog safely.

    Args:
        redis_url: Configured Redis TCP endpoint string.
        redis_pool: Shared RedisConnectionPool.
        reconciler: Application-scoped notification reconciler tracking failed writes.
    Return:
        SubsystemHealthEntry classifying aux_notifications without raising.
    """
    started = perf_counter()
    pending_retries = reconciler.pending_retry_count()
    try:
        endpoint = parse_redis_endpoint(redis_url=redis_url)
        await execute_redis_pipeline(
            endpoint=endpoint,
            commands=(("PING",),),
            timeout_seconds=probe_timeout_seconds(),
            redis_pool=redis_pool,
        )
    except RedisRespError, OSError, TimeoutError, ValueError:
        return build_subsystem_health_entry(
            subsystem=SubsystemIdEnum.AUX_NOTIFICATIONS,
            tier=SubsystemTierEnum.AUXILIARY,
            state=SubsystemHealthStateEnum.OFFLINE,
            reason_code=SubsystemDiagnosticReasonEnum.REDIS_DISCONNECTED,
            summary="Notification Redis store is unreachable; core workflows remain unaffected.",
            impact="실시간 알림 스트림 오프라인(코어 작업 정상 작동 중)",
            latency_ms=elapsed_probe_ms(started=started),
            recommended_action=DoctorActionKindEnum.RECONCILE_NOTIFICATIONS,
        )
    latency = elapsed_probe_ms(started=started)
    if pending_retries > 0:
        return build_subsystem_health_entry(
            subsystem=SubsystemIdEnum.AUX_NOTIFICATIONS,
            tier=SubsystemTierEnum.AUXILIARY,
            state=SubsystemHealthStateEnum.DEGRADED,
            reason_code=SubsystemDiagnosticReasonEnum.PENDING_NOTIFICATION_RETRIES,
            summary=f"Redis connected with {pending_retries} pending notification retry target(s).",
            impact=f"알림 재동기화 대기 중({pending_retries}건)",
            latency_ms=latency,
            recommended_action=DoctorActionKindEnum.RECONCILE_NOTIFICATIONS,
        )
    return build_subsystem_health_entry(
        subsystem=SubsystemIdEnum.AUX_NOTIFICATIONS,
        tier=SubsystemTierEnum.AUXILIARY,
        state=SubsystemHealthStateEnum.HEALTHY,
        reason_code=SubsystemDiagnosticReasonEnum.OK,
        summary="Notification Redis store and reconciler backlog are healthy.",
        impact=None,
        latency_ms=latency,
        recommended_action=None,
    )


def parse_alexandria_readiness_detail(*, payload: JsonValue) -> AlexandriaReadinessDetail | None:
    """Decode Alexandria ``/operations/readiness`` payload into a typed immutable summary.

    Args:
        payload: Raw decoded JSON value returned by Alexandria.
    Return:
        AlexandriaReadinessDetail when core readiness tables are present, else None.
    """
    root = as_json_object(value=payload)
    if root is None:
        return None
    db_obj = as_json_object(value=root.get("database"))
    vault_obj = as_json_object(value=root.get("vault"))
    rag_obj = as_json_object(value=root.get("rag"))
    if db_obj is None or vault_obj is None or rag_obj is None:
        return None
    return AlexandriaReadinessDetail(
        database_reachable=db_obj.get("reachable") is True,
        vault_ready=vault_obj.get("exists") is True and vault_obj.get("readable") is True,
        fts_status=optional_non_empty_str(value=rag_obj.get("fts")) or "UNKNOWN",
        embedding_status=optional_non_empty_str(value=rag_obj.get("embedding")) or "UNKNOWN",
        vector_status=optional_non_empty_str(value=rag_obj.get("vector")) or "UNKNOWN",
        effective_strategy=(
            optional_non_empty_str(value=rag_obj.get("effective_strategy")) or "UNKNOWN"
        ),
    )


async def probe_aux_alexandria_with_detail(
    *,
    alexandria_calling: AlexandriaCalling,
) -> tuple[SubsystemHealthEntry, AlexandriaReadinessDetail | None]:
    """Probe Alexandria operational readiness and return both health entry and parsed detail.

    Args:
        alexandria_calling: Pooled Alexandria HTTP API caller.
    Return:
        Tuple ``(SubsystemHealthEntry, AlexandriaReadinessDetail | None)``.
    """
    started = perf_counter()
    try:
        exchange = await alexandria_calling.read_operational_readiness(
            timeout_seconds=probe_timeout_seconds(),
            max_response_bytes=int(SystemHealthBudgetEnum.PROBE_MAX_RESPONSE_BYTES),
        )
    except BaseExcept as error:
        return (
            build_subsystem_health_entry(
                subsystem=SubsystemIdEnum.AUX_ALEXANDRIA,
                tier=SubsystemTierEnum.AUXILIARY,
                state=SubsystemHealthStateEnum.OFFLINE,
                reason_code=classify_transport_reason(error=error),
                summary=f"Alexandria readiness probe failed ({error.code}).",
                impact="Alexandria 지식 저장소 오프라인(코어 작업 정상 작동 중)",
                latency_ms=elapsed_probe_ms(started=started),
                recommended_action=DoctorActionKindEnum.PROBE_ALEXANDRIA_READINESS,
            ),
            None,
        )
    latency = elapsed_probe_ms(started=started)
    if exchange.status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR:
        return (
            build_subsystem_health_entry(
                subsystem=SubsystemIdEnum.AUX_ALEXANDRIA,
                tier=SubsystemTierEnum.AUXILIARY,
                state=SubsystemHealthStateEnum.OFFLINE,
                reason_code=SubsystemDiagnosticReasonEnum.UPSTREAM_UNHEALTHY,
                summary=f"Alexandria readiness returned HTTP {exchange.status_code}.",
                impact="Alexandria 지식 저장소 응답 오류(코어 작업 정상 작동 중)",
                latency_ms=latency,
                recommended_action=DoctorActionKindEnum.PROBE_ALEXANDRIA_READINESS,
            ),
            None,
        )
    detail = parse_alexandria_readiness_detail(payload=exchange.payload)
    if detail is None or exchange.status_code != status.HTTP_200_OK:
        return (
            build_subsystem_health_entry(
                subsystem=SubsystemIdEnum.AUX_ALEXANDRIA,
                tier=SubsystemTierEnum.AUXILIARY,
                state=SubsystemHealthStateEnum.DEGRADED,
                reason_code=SubsystemDiagnosticReasonEnum.READINESS_PARTIAL,
                summary=f"Alexandria readiness payload incomplete (HTTP {exchange.status_code}).",
                impact="Alexandria 준비 상태 부분 확인됨",
                latency_ms=latency,
                recommended_action=DoctorActionKindEnum.PROBE_ALEXANDRIA_READINESS,
            ),
            detail,
        )
    if not (detail.database_reachable and detail.vault_ready and detail.fts_status == "HEALTHY"):
        return (
            build_subsystem_health_entry(
                subsystem=SubsystemIdEnum.AUX_ALEXANDRIA,
                tier=SubsystemTierEnum.AUXILIARY,
                state=SubsystemHealthStateEnum.DEGRADED,
                reason_code=SubsystemDiagnosticReasonEnum.REINDEX_REQUIRED,
                summary=(
                    f"Alexandria core index degraded (db={detail.database_reachable}, "
                    f"vault={detail.vault_ready}, fts={detail.fts_status})."
                ),
                impact="Alexandria 핵심 인덱스 복구 필요(코어 작업 정상 작동 중)",
                latency_ms=latency,
                recommended_action=DoctorActionKindEnum.PROBE_ALEXANDRIA_READINESS,
            ),
            detail,
        )
    if not (
        detail.effective_strategy == "HYBRID"
        and detail.embedding_status == "HEALTHY"
        and detail.vector_status == "HEALTHY"
    ):
        return (
            build_subsystem_health_entry(
                subsystem=SubsystemIdEnum.AUX_ALEXANDRIA,
                tier=SubsystemTierEnum.AUXILIARY,
                state=SubsystemHealthStateEnum.DEGRADED,
                reason_code=SubsystemDiagnosticReasonEnum.VECTOR_FALLBACK_FTS_ONLY,
                summary=(
                    f"Alexandria operating in {detail.effective_strategy} fallback "
                    f"(embedding={detail.embedding_status}, vector={detail.vector_status})."
                ),
                impact="벡터 검색 폴백(FTS 전용 작동 중)",
                latency_ms=latency,
                recommended_action=DoctorActionKindEnum.PROBE_ALEXANDRIA_READINESS,
            ),
            detail,
        )
    return (
        build_subsystem_health_entry(
            subsystem=SubsystemIdEnum.AUX_ALEXANDRIA,
            tier=SubsystemTierEnum.AUXILIARY,
            state=SubsystemHealthStateEnum.HEALTHY,
            reason_code=SubsystemDiagnosticReasonEnum.OK,
            summary="Alexandria database, vault, FTS, and hybrid vector search are healthy.",
            impact=None,
            latency_ms=latency,
            recommended_action=None,
        ),
        detail,
    )


def _inspect_codegraph_filesystem(*, project_host_path: Path | None) -> tuple[bool, bool, int]:
    """Check CodeGraph binary presence and project `.codegraph/codegraph.db` off the event loop.

    Args:
        project_host_path: Optional validated non-symlink project root directory.
    Return:
        Tuple ``(binary_available, db_ready, db_size_bytes)``.
    """
    binary_available = shutil.which("codegraph") is not None
    if project_host_path is None:
        return (binary_available, False, 0)
    index_dir = project_host_path / ".codegraph"
    if not is_non_symlink_directory(path=index_dir):
        return (binary_available, False, 0)
    db_file = index_dir / "codegraph.db"
    if not db_file.is_file() or db_file.is_symlink():
        return (binary_available, False, 0)
    try:
        db_size = db_file.stat().st_size
    except OSError:
        return (binary_available, False, 0)
    return (binary_available, db_size > 0, db_size)


async def probe_aux_codegraph(*, project_host_path: Path | None) -> SubsystemHealthEntry:
    """Probe local CodeGraph CLI availability and active project SQLite index safely.

    Args:
        project_host_path: Optional validated non-symlink project directory path.
    Return:
        SubsystemHealthEntry classifying aux_codegraph without blocking the event loop.
    """
    started = perf_counter()
    binary_ok, db_ready, db_size = await asyncio.to_thread(
        _inspect_codegraph_filesystem,
        project_host_path=project_host_path,
    )
    latency = elapsed_probe_ms(started=started)
    if not binary_ok:
        return build_subsystem_health_entry(
            subsystem=SubsystemIdEnum.AUX_CODEGRAPH,
            tier=SubsystemTierEnum.AUXILIARY,
            state=SubsystemHealthStateEnum.OFFLINE,
            reason_code=SubsystemDiagnosticReasonEnum.BINARY_MISSING,
            summary="CodeGraph CLI binary was not found on PATH.",
            impact="CodeGraph CLI 미설치(텍스트 검색 폴백)",
            latency_ms=latency,
            recommended_action=DoctorActionKindEnum.PROBE_CODEGRAPH_READINESS,
        )
    if project_host_path is None:
        return build_subsystem_health_entry(
            subsystem=SubsystemIdEnum.AUX_CODEGRAPH,
            tier=SubsystemTierEnum.AUXILIARY,
            state=SubsystemHealthStateEnum.HEALTHY,
            reason_code=SubsystemDiagnosticReasonEnum.NO_ACTIVE_PROJECT,
            summary="CodeGraph CLI is installed; pass projectId to verify a repository index.",
            impact=None,
            latency_ms=latency,
            recommended_action=None,
        )
    if not db_ready:
        return build_subsystem_health_entry(
            subsystem=SubsystemIdEnum.AUX_CODEGRAPH,
            tier=SubsystemTierEnum.AUXILIARY,
            state=SubsystemHealthStateEnum.DEGRADED,
            reason_code=SubsystemDiagnosticReasonEnum.REINDEX_REQUIRED,
            summary=f"No CodeGraph index database found under {project_host_path.name}/.codegraph.",
            impact="CodeGraph 인덱스 미생성(codegraph init 필요)",
            latency_ms=latency,
            recommended_action=DoctorActionKindEnum.PROBE_CODEGRAPH_READINESS,
        )
    return build_subsystem_health_entry(
        subsystem=SubsystemIdEnum.AUX_CODEGRAPH,
        tier=SubsystemTierEnum.AUXILIARY,
        state=SubsystemHealthStateEnum.HEALTHY,
        reason_code=SubsystemDiagnosticReasonEnum.OK,
        summary=f"CodeGraph index ready ({db_size} bytes).",
        impact=None,
        latency_ms=latency,
        recommended_action=None,
    )


async def probe_aux_runner(*, runner_calling: RunnerCalling) -> SubsystemHealthEntry:
    """Probe local heterarchy-runner ``GET /healthz`` in isolation.

    Args:
        runner_calling: Pooled heterarchy-runner caller.
    Return:
        SubsystemHealthEntry classifying aux_runner as HEALTHY, DEGRADED, or OFFLINE.
    """
    started = perf_counter()
    try:
        exchange = await runner_calling.execute_json_exchange(
            method="GET",
            path="/healthz",
            policy=UpstreamExchangePolicy(
                max_response_bytes=int(SystemHealthBudgetEnum.PROBE_MAX_RESPONSE_BYTES),
                max_request_bytes=None,
                timeout_seconds=probe_timeout_seconds(),
                unbounded_read_timeout=False,
            ),
        )
    except BaseExcept as error:
        return build_subsystem_health_entry(
            subsystem=SubsystemIdEnum.AUX_RUNNER,
            tier=SubsystemTierEnum.AUXILIARY,
            state=SubsystemHealthStateEnum.OFFLINE,
            reason_code=classify_transport_reason(error=error),
            summary=f"Runner health probe failed ({error.code}).",
            impact="로컬 CLI Runner 오프라인 — CLI 턴 실행 불가",
            latency_ms=elapsed_probe_ms(started=started),
            recommended_action=None,
        )
    latency = elapsed_probe_ms(started=started)
    payload = as_json_object(value=exchange.payload)
    alive_status = optional_non_empty_str(value=payload.get("status")) if payload else None
    state_mode = optional_non_empty_str(value=payload.get("state_mode")) if payload else None
    receipt_recovery_blocked = (
        payload.get("receipt_recovery_blocked") is True if payload is not None else False
    )
    if exchange.status_code == status.HTTP_200_OK and alive_status == "alive":
        if receipt_recovery_blocked:
            mode_note = f" (state_mode={state_mode})" if state_mode is not None else ""
            return build_subsystem_health_entry(
                subsystem=SubsystemIdEnum.AUX_RUNNER,
                tier=SubsystemTierEnum.AUXILIARY,
                state=SubsystemHealthStateEnum.DEGRADED,
                reason_code=SubsystemDiagnosticReasonEnum.UPSTREAM_UNHEALTHY,
                summary=f"Local heterarchy-runner receipt recovery is blocked{mode_note}.",
                impact="로컬 CLI Runner 영수증 복구 차단됨(receipt_recovery_blocked)",
                latency_ms=latency,
                recommended_action=None,
            )
        mode_note = f" (state_mode={state_mode})" if state_mode is not None else ""
        return build_subsystem_health_entry(
            subsystem=SubsystemIdEnum.AUX_RUNNER,
            tier=SubsystemTierEnum.AUXILIARY,
            state=SubsystemHealthStateEnum.HEALTHY,
            reason_code=SubsystemDiagnosticReasonEnum.OK,
            summary=f"Local heterarchy-runner daemon is alive{mode_note}.",
            impact=None,
            latency_ms=latency,
            recommended_action=None,
        )
    return build_subsystem_health_entry(
        subsystem=SubsystemIdEnum.AUX_RUNNER,
        tier=SubsystemTierEnum.AUXILIARY,
        state=SubsystemHealthStateEnum.DEGRADED,
        reason_code=SubsystemDiagnosticReasonEnum.UPSTREAM_UNHEALTHY,
        summary=f"Runner health probe returned HTTP {exchange.status_code}.",
        impact="로컬 CLI Runner 상태 이상",
        latency_ms=latency,
        recommended_action=None,
    )
