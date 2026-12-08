"""Closed execution contract vocabulary shared across Gateway, Orchestration, and Console."""

from enum import IntEnum, StrEnum


class ExecutionPlanKindEnum(StrEnum):
    """Closed execution plan kinds persisted for DAG runs."""

    GRAPH = "GRAPH"


class StaffingPolicyKindEnum(StrEnum):
    """Closed staffing policy kinds persisted for DAG runs."""

    AUTO = "AUTO"
    MANUAL = "MANUAL"


class OrchestrationRunLifecycleEnum(StrEnum):
    """Extended orchestration run lifecycle milestones shared across services."""

    REPLAN_REQUESTED = "REPLAN_REQUESTED"
    HUMAN_REVIEW = "HUMAN_REVIEW"


class ExecutionPolicyLimitIntEnum(IntEnum):
    """Bounded execution policy limits mirrored from Orchestration contracts."""

    MAX_LAUNCH_AGENTS = 12
    MIN_AUTONOMOUS_WRITE_QUORUM_ROSTER = 3
    LEASE_TTL_MS = 90_000
    LEASE_HEARTBEAT_MS = 20_000
    MAX_REPLANS_PER_RUN = 2
    MAX_ATTEMPTS_PER_NODE = 3
