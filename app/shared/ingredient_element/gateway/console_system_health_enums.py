"""Closed vocabularies and budgets for S5 degraded-mode health isolation and Doctor playbooks."""

from enum import IntEnum, StrEnum


class HealthCheckStatusEnum(StrEnum):
    """Tri-state readiness probe status for Gateway-owned dependencies."""

    OK = "ok"
    DISABLED = "disabled"
    UNAVAILABLE = "unavailable"


class SubsystemTierEnum(StrEnum):
    """Authority separation tier distinguishing core backends from auxiliary channels."""

    CORE = "CORE"
    AUXILIARY = "AUXILIARY"


class SubsystemIdEnum(StrEnum):
    """Closed subsystem identifiers aggregated by the Console system-health BFF."""

    CORE_FORGE = "core_forge"
    CORE_ORCHESTRATION = "core_orchestration"
    AUX_NOTIFICATIONS = "aux_notifications"
    AUX_ALEXANDRIA = "aux_alexandria"
    AUX_CODEGRAPH = "aux_codegraph"
    AUX_RUNNER = "aux_runner"


class SubsystemHealthStateEnum(StrEnum):
    """Tri-state health classification for each subsystem and the overall console."""

    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    OFFLINE = "OFFLINE"


class SubsystemDiagnosticReasonEnum(StrEnum):
    """Stable machine-readable reason codes explaining subsystem health or degradation."""

    OK = "OK"
    UPSTREAM_UNREACHABLE = "UPSTREAM_UNREACHABLE"
    UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
    UPSTREAM_UNHEALTHY = "UPSTREAM_UNHEALTHY"
    REDIS_DISCONNECTED = "REDIS_DISCONNECTED"
    PENDING_NOTIFICATION_RETRIES = "PENDING_NOTIFICATION_RETRIES"
    VECTOR_FALLBACK_FTS_ONLY = "VECTOR_FALLBACK_FTS_ONLY"
    REINDEX_REQUIRED = "REINDEX_REQUIRED"
    BINARY_MISSING = "BINARY_MISSING"
    NO_ACTIVE_PROJECT = "NO_ACTIVE_PROJECT"
    READINESS_PARTIAL = "READINESS_PARTIAL"
    SCOPE_UNCERTAIN = "SCOPE_UNCERTAIN"
    SCOPE_MISSING = "SCOPE_MISSING"


class DoctorActionKindEnum(StrEnum):
    """Closed idempotent 1-click Doctor recovery and diagnostic playbook actions."""

    VERIFY_WORKSPACE_SCOPE = "verify_workspace_scope"
    RECONCILE_NOTIFICATIONS = "reconcile_notifications"
    PROBE_ALEXANDRIA_READINESS = "probe_alexandria_readiness"
    PROBE_CODEGRAPH_READINESS = "probe_codegraph_readiness"


class DoctorReceiptStatusEnum(StrEnum):
    """Terminal execution outcome for one Doctor playbook invocation or step."""

    SUCCEEDED = "SUCCEEDED"
    DEGRADED = "DEGRADED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class SystemHealthBudgetEnum(IntEnum):
    """Bounded timeouts, payload sizes, and receipt limits for S5 health and Doctor checks."""

    PROBE_TIMEOUT_MS = 2_000
    PROBE_MAX_RESPONSE_BYTES = 131_072
    MAX_DOCTOR_STEPS = 16
    MAX_RECOMMENDED_COMMANDS = 8
    MAX_DETAIL_CHARS = 500
