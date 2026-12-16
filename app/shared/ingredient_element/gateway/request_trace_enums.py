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

    MIXED_DAG_RUN_OVERVIEW = "mixed.dag_run_overview"
    MIXED_DAG_RUN_FORGE_DISPATCH = "mixed.dag_run_forge_dispatch"
    MIXED_DAG_GOVERNANCE = "mixed.dag_governance"
    MIXED_WORKSPACE_SKILLS = "mixed.workspace_skills"

    FORGE_LOCATION_LIST = "forge.location_list"
    FORGE_WORKSPACE_LIST = "forge.workspace_list"
    FORGE_WORKSPACE_SCOPE_SNAPSHOT = "forge.workspace_scope_snapshot"
    FORGE_WORKSPACE_INVENTORY = "forge.workspace_inventory"
    FORGE_ACTIVITY_LIST = "forge.activity_list"
    FORGE_WRITER_LEASE_GET = "forge.writer_lease_get"
    FORGE_DAG_READ_CURRENT = "forge.dag_read_current"
    FORGE_DAG_SETTLE = "forge.dag_settle"
    FORGE_DAG_RUN_WORKSPACE_PROVISION = "forge.dag_run_workspace_provision"
    FORGE_DAG_RUN_WORKSPACE_GET = "forge.dag_run_workspace_get"
    FORGE_DAG_RUN_MEMBER_CAPTURE = "forge.dag_run_member_capture"
    FORGE_DAG_RUN_CONVERGE = "forge.dag_run_converge"
    FORGE_DAG_RUN_SETTLE = "forge.dag_run_settle"
    FORGE_DAG_RUN_SETTLEMENT_GET = "forge.dag_run_settlement_get"
    FORGE_DAG_RUN_PURGE = "forge.dag_run_purge"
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
    ORCHESTRATION_TEAM_LIST = "orchestration.team_list"
    ORCHESTRATION_TEAM_MEMBER_LIST = "orchestration.team_member_list"
    ORCHESTRATION_TEAM_RETIRE = "orchestration.team_retire"
    ORCHESTRATION_LEADERSHIP_GET = "orchestration.leadership_get"
    ORCHESTRATION_LEADERSHIP_FAILOVER = "orchestration.leadership_failover"
    ORCHESTRATION_LEADERSHIP_VACATE = "orchestration.leadership_vacate"
    ORCHESTRATION_WORK_CREDIT_SCORES = "orchestration.work_credit_scores"
    ORCHESTRATION_WORK_CREDIT_TEAM_SCORES = "orchestration.work_credit_team_scores"
    ORCHESTRATION_ORGANIZATION_LIST = "orchestration.organization_list"
    ORCHESTRATION_ORGANIZATION_CREATE = "orchestration.organization_create"
    ORCHESTRATION_ORGANIZATION_ARCHIVE = "orchestration.organization_archive"
    ORCHESTRATION_WORKSPACE_ORGANIZATION_READ = "orchestration.workspace_organization_read"
    ORCHESTRATION_PROJECT_ORGANIZATION_READ = "orchestration.project_organization_read"
    ORCHESTRATION_ORGANIZATION_LEDGER = "orchestration.organization_ledger"
    ORCHESTRATION_ORGANIZATION_TEAM_CREATE = "orchestration.organization_team_create"
    ORCHESTRATION_ORGANIZATION_TEAM_MEMBER_ADD = "orchestration.organization_team_member_add"
    ORCHESTRATION_ORGANIZATION_TEAM_MEMBER_REMOVE = "orchestration.organization_team_member_remove"
    ORCHESTRATION_ORGANIZATION_TEAM_RETIRE = "orchestration.organization_team_retire"
    ORCHESTRATION_ORGANIZATION_MISSION_LIST = "orchestration.organization_mission_list"
    ORCHESTRATION_ORGANIZATION_MISSION_READ = "orchestration.organization_mission_read"
    ORCHESTRATION_ORGANIZATION_MISSION_CREATE = "orchestration.organization_mission_create"
    ORCHESTRATION_ORGANIZATION_MISSION_CLOSE = "orchestration.organization_mission_close"
    ORCHESTRATION_ORGANIZATION_MISSION_PLAN_PUBLISH = (
        "orchestration.organization_mission_plan_publish"
    )
    ORCHESTRATION_ORGANIZATION_MISSION_PLAN_START = "orchestration.organization_mission_plan_start"
    ORCHESTRATION_ORGANIZATION_MISSION_SUBMISSION_RECORD = (
        "orchestration.organization_mission_submission_record"
    )
    ORCHESTRATION_ORGANIZATION_MISSION_VERDICT_RECORD = (
        "orchestration.organization_mission_verdict_record"
    )
    ORCHESTRATION_ORGANIZATION_MISSION_CANDIDATE_RESPONSE_RECORD = (
        "orchestration.organization_mission_candidate_response_record"
    )
    ORCHESTRATION_ORGANIZATION_MISSION_CANDIDATE_EVIDENCE_RECORD = (
        "orchestration.organization_mission_candidate_evidence_record"
    )
    ORCHESTRATION_ORGANIZATION_MISSION_DISPOSITION_EVALUATE = (
        "orchestration.organization_mission_disposition_evaluate"
    )
    ORCHESTRATION_ORGANIZATION_MISSION_DISPOSITION_REPLAN = (
        "orchestration.organization_mission_disposition_replan"
    )
    ORCHESTRATION_ORGANIZATION_GOVERNANCE_READ = "orchestration.organization_governance_read"
    ORCHESTRATION_ORGANIZATION_GOVERNANCE_RECALL_OPEN = (
        "orchestration.organization_governance_recall_open"
    )
    ORCHESTRATION_ORGANIZATION_GOVERNANCE_MOTION_READ = (
        "orchestration.organization_governance_motion_read"
    )
    ORCHESTRATION_ORGANIZATION_GOVERNANCE_SUCCESSOR_SELECTION_READ = (
        "orchestration.organization_governance_successor_selection_read"
    )
    ORCHESTRATION_ORGANIZATION_GOVERNANCE_ADVANCE = "orchestration.organization_governance_advance"
    ORCHESTRATION_ORGANIZATION_GOVERNANCE_OWNER_DECISION_RESOLVE = (
        "orchestration.organization_governance_owner_decision_resolve"
    )
    ORCHESTRATION_OPEN_OWNER_DECISIONS_READ = "orchestration.open_owner_decisions_read"
    ORCHESTRATION_OWNER_DECISION_INBOX_READ = "orchestration.owner_decision_inbox_read"
    ORCHESTRATION_WORKSPACE_SITUATION_BOARD_READ = "orchestration.workspace_situation_board_read"
    ORCHESTRATION_PROJECT_SITUATION_BOARD_READ = "orchestration.project_situation_board_read"
    ORCHESTRATION_ORGANIZATION_COLLAB_LAUNCH = "orchestration.organization_collab_launch"
    ORCHESTRATION_ORGANIZATION_COLLAB_LIST = "orchestration.organization_collab_list"
    ORCHESTRATION_ORGANIZATION_COLLAB_READ = "orchestration.organization_collab_read"
    ORCHESTRATION_ORGANIZATION_ORCHESTRATOR_GOVERNANCE_READ = (
        "orchestration.organization_orchestrator_governance_read"
    )
    ORCHESTRATION_ORGANIZATION_ORCHESTRATOR_GOVERNANCE_MOTION_READ = (
        "orchestration.organization_orchestrator_governance_motion_read"
    )
    ORCHESTRATION_ORGANIZATION_ORCHESTRATOR_GOVERNANCE_SELECTION_READ = (
        "orchestration.organization_orchestrator_governance_selection_read"
    )
    ORCHESTRATION_ORGANIZATION_ORCHESTRATOR_GOVERNANCE_RECALL_OPEN = (
        "orchestration.organization_orchestrator_governance_recall_open"
    )
    ORCHESTRATION_ORGANIZATION_ORCHESTRATOR_GOVERNANCE_ADVANCE = (
        "orchestration.organization_orchestrator_governance_advance"
    )
    ORCHESTRATION_ORGANIZATION_ORCHESTRATOR_GOVERNANCE_DECISION_RESOLVE = (
        "orchestration.organization_orchestrator_governance_decision_resolve"
    )
    ORCHESTRATION_DAG_RUN_CREATE = "orchestration.dag_run_create"
    ORCHESTRATION_DAG_RUN_FORGE_CREATE = "orchestration.dag_run_forge_create"
    ORCHESTRATION_DAG_RUN_LAUNCH = "orchestration.dag_run_launch"
    ORCHESTRATION_DAG_RUN_PAUSE = "orchestration.dag_run_pause"
    ORCHESTRATION_DAG_RUN_RESUME = "orchestration.dag_run_resume"
    ORCHESTRATION_DAG_RUN_LIST = "orchestration.dag_run_list"
    ORCHESTRATION_DAG_RUN_GET = "orchestration.dag_run_get"
    ORCHESTRATION_DAG_RUN_MEMBER_ADD = "orchestration.dag_run_member_add"
    ORCHESTRATION_DAG_RUN_MEMBER_KILL = "orchestration.dag_run_member_kill"
    ORCHESTRATION_DAG_RUN_TURN_DISPATCH = "orchestration.dag_run_turn_dispatch"
    ORCHESTRATION_DAG_RUN_MEMBER_MODEL_SWITCH = "orchestration.dag_run_member_model_switch"
    ORCHESTRATION_DAG_RUN_EVENT_POST = "orchestration.dag_run_event_post"
    ORCHESTRATION_DAG_RUN_EVENT_LIST = "orchestration.dag_run_event_list"
    ORCHESTRATION_DAG_RUN_PANEL_CREATE = "orchestration.dag_run_panel_create"
    ORCHESTRATION_DAG_RUN_VERDICT_RECORD = "orchestration.dag_run_verdict_record"
    ORCHESTRATION_DAG_RUN_CONVERGE = "orchestration.dag_run_converge"
    ORCHESTRATION_DAG_RUN_SETTLE = "orchestration.dag_run_settle"
    ORCHESTRATION_DAG_RUN_ABORT = "orchestration.dag_run_abort"

    ORCHESTRATION_DAG_RUN_FORGE_CONVERGE = "orchestration.dag_run_forge_converge"
    ORCHESTRATION_DAG_RUN_FORGE_SETTLE = "orchestration.dag_run_forge_settle"
    ORCHESTRATION_AUTONOMY_OUTBOX_SYNC = "orchestration.autonomy_outbox_sync"
    ORCHESTRATION_EVENTS = "orchestration.events"


class UpstreamOutcome(StrEnum):
    SUCCESS = "success"
    FAILED = "failed"
    UNKNOWN = "unknown"
