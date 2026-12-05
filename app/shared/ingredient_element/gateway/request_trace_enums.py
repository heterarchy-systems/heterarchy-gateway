"""Shared StrEnum ingredient definitions for Gateway request diagnostics."""

from enum import IntEnum, StrEnum


class FailureScenario(StrEnum):
    FORGE_TIMEOUT = "forge_timeout"
    FORGE_500 = "forge_500"
    ORCHESTRATION_UNAVAILABLE = "orchestration_unavailable"
    INVALID_JSON = "invalid_json"
    SLOW_FORGE_3S = "slow_forge_3s"


class DaemonServiceEnum(StrEnum):
    """Managed local daemon identifiers exposed by diagnostics log tails."""

    GATEWAY = "gateway"
    FORGE = "forge"
    ORCHESTRATION = "orchestration"
    RUNNER = "runner"


class DiagnosticsBudgetEnum(IntEnum):
    """Bounded byte and line limits for diagnostics logs and trace snapshots."""

    MAX_LOG_TAIL_BYTES = 65_536
    DEFAULT_TAIL_LINES = 120
    MAX_TAIL_LINES = 500
    RECENT_TRACES_LIMIT = 25


class ContractName(StrEnum):
    """Concrete public operation response identities in the diagnostics catalog."""

    MIXED_SWARM_OVERVIEW = "mixed.swarm_overview"
    MIXED_SWARM_FORGE_DISPATCH = "mixed.swarm_forge_dispatch"
    MIXED_DAG_GOVERNANCE = "mixed.dag_governance"
    MIXED_WORKSPACE_SKILLS = "mixed.workspace_skills"

    FORGE_LOCATION_LIST = "forge.location_list"
    FORGE_WORKSPACE_LIST = "forge.workspace_list"
    FORGE_WORKSPACE_INVENTORY = "forge.workspace_inventory"
    FORGE_ACTIVITY_LIST = "forge.activity_list"
    FORGE_WRITER_LEASE_GET = "forge.writer_lease_get"
    FORGE_DAG_READ_CURRENT = "forge.dag_read_current"
    FORGE_DAG_SETTLE = "forge.dag_settle"
    FORGE_SWARM_WORKSPACE_PROVISION = "forge.swarm_workspace_provision"
    FORGE_SWARM_WORKSPACE_GET = "forge.swarm_workspace_get"
    FORGE_SWARM_MEMBER_CAPTURE = "forge.swarm_member_capture"
    FORGE_SWARM_CONVERGE = "forge.swarm_converge"
    FORGE_SWARM_SETTLE = "forge.swarm_settle"
    FORGE_SWARM_MATERIALIZE_HYBRID = "forge.swarm_materialize_hybrid"
    FORGE_SWARM_SETTLEMENT_GET = "forge.swarm_settlement_get"
    FORGE_SWARM_PURGE = "forge.swarm_purge"
    ORCHESTRATION_PROFILE_CREATE = "orchestration.profile_create"
    ORCHESTRATION_PROFILE_LIST = "orchestration.profile_list"
    ORCHESTRATION_PROFILE_GET = "orchestration.profile_get"
    ORCHESTRATION_PROFILE_UPDATE = "orchestration.profile_update"
    ORCHESTRATION_PROFILE_DISABLE = "orchestration.profile_disable"
    ORCHESTRATION_PROFILE_RETIRE = "orchestration.profile_retire"
    ORCHESTRATION_WORKSPACE_SCOPE_LIST = "orchestration.workspace_scope_list"
    ORCHESTRATION_WORKSPACE_SCOPE_REGISTER = "orchestration.workspace_scope_register"
    ORCHESTRATION_WORKSPACE_SCOPE_GET = "orchestration.workspace_scope_get"
    ORCHESTRATION_FORGE_GOAL_LIST = "orchestration.forge_goal_list"
    ORCHESTRATION_FORGE_DAG_PROGRESS = "orchestration.forge_dag_progress"
    ORCHESTRATION_REVIEWER_ASSIGN = "orchestration.reviewer_assign"
    ORCHESTRATION_REVIEWER_VERDICT = "orchestration.reviewer_verdict"
    ORCHESTRATION_NODE_COMPLETION_GATE = "orchestration.node_completion_gate"
    ORCHESTRATION_EXECUTION_SNAPSHOT_PREPARE = "orchestration.execution_snapshot_prepare"
    ORCHESTRATION_EXECUTION_SNAPSHOT_GET = "orchestration.execution_snapshot_get"
    ORCHESTRATION_EXECUTION_SNAPSHOT_OUTPUT_STREAM = (
        "orchestration.execution_snapshot_output_stream"
    )
    ORCHESTRATION_EXECUTION_SNAPSHOT_PURGE = "orchestration.execution_snapshot_purge"
    ORCHESTRATION_DAG_SETTLEMENT_AUTHORITY = "orchestration.dag_settlement_authority"
    ORCHESTRATION_DAG_SETTLEMENT_GOVERNANCE = "orchestration.dag_settlement_governance"
    ORCHESTRATION_SWARM_CREATE = "orchestration.swarm_create"
    ORCHESTRATION_SWARM_FORGE_CREATE = "orchestration.swarm_forge_create"
    ORCHESTRATION_SWARM_LAUNCH = "orchestration.swarm_launch"
    ORCHESTRATION_SWARM_PAUSE = "orchestration.swarm_pause"
    ORCHESTRATION_SWARM_RESUME = "orchestration.swarm_resume"
    ORCHESTRATION_SWARM_LIST = "orchestration.swarm_list"
    ORCHESTRATION_SWARM_GET = "orchestration.swarm_get"
    ORCHESTRATION_SWARM_CHANNEL_CREATE = "orchestration.swarm_channel_create"
    ORCHESTRATION_SWARM_CHANNEL_SUBSCRIBE = "orchestration.swarm_channel_subscribe"
    ORCHESTRATION_SWARM_MEMBER_ADD = "orchestration.swarm_member_add"
    ORCHESTRATION_SWARM_MEMBER_KILL = "orchestration.swarm_member_kill"
    ORCHESTRATION_SWARM_TURN_CLAIM = "orchestration.swarm_turn_claim"
    ORCHESTRATION_SWARM_TURN_COMPLETE = "orchestration.swarm_turn_complete"
    ORCHESTRATION_SWARM_TURN_FAIL = "orchestration.swarm_turn_fail"
    ORCHESTRATION_SWARM_TURN_DISPATCH = "orchestration.swarm_turn_dispatch"
    ORCHESTRATION_SWARM_MEMBER_MODEL_SWITCH = "orchestration.swarm_member_model_switch"
    ORCHESTRATION_SWARM_MESSAGE_POST = "orchestration.swarm_message_post"
    ORCHESTRATION_SWARM_MESSAGE_LIST = "orchestration.swarm_message_list"
    ORCHESTRATION_SWARM_PANEL_CREATE = "orchestration.swarm_panel_create"
    ORCHESTRATION_SWARM_VERDICT_RECORD = "orchestration.swarm_verdict_record"
    ORCHESTRATION_SWARM_CONVERGE = "orchestration.swarm_converge"
    ORCHESTRATION_SWARM_SETTLE = "orchestration.swarm_settle"
    ORCHESTRATION_SWARM_ABORT = "orchestration.swarm_abort"
    ORCHESTRATION_SWARM_STALL_CHECK = "orchestration.swarm_stall_check"

    ORCHESTRATION_SWARM_FORGE_CONVERGE = "orchestration.swarm_forge_converge"
    ORCHESTRATION_SWARM_FORGE_SETTLE = "orchestration.swarm_forge_settle"
    ORCHESTRATION_AUTONOMY_OUTBOX_SYNC = "orchestration.autonomy_outbox_sync"
    ORCHESTRATION_EVENTS = "orchestration.events"


class UpstreamOutcome(StrEnum):
    SUCCESS = "success"
    FAILED = "failed"
    UNKNOWN = "unknown"
