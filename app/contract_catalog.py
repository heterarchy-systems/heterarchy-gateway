"""Concrete public response contracts bound by the Gateway composition root."""

from pydantic import BaseModel

from app.forge.schema.activity.forge_activity_schema import ForgeActivityListResponse
from app.forge.schema.dag.forge_dag_schema import (
    ForgeDagReadCurrentResponse,
    ForgeDagSettleResponse,
)
from app.forge.schema.dag_run.capture.forge_dag_run_capture_schema import (
    ForgeDagRunMemberCaptureResponse,
)
from app.forge.schema.dag_run.convergence.forge_dag_run_convergence_schema import (
    ForgeDagRunConvergeResponse,
)
from app.forge.schema.dag_run.settlement.forge_dag_run_settlement_schema import (
    ForgeDagRunSettlementGetResponse,
    ForgeDagRunSettleResponse,
)
from app.forge.schema.dag_run.workspace.forge_dag_run_workspace_schema import (
    ForgeDagRunPurgeResponse,
    ForgeDagRunWorkspaceGetResponse,
    ForgeDagRunWorkspaceProvisionResponse,
)
from app.forge.schema.location.forge_location_schema import ForgeLocationListResponse
from app.forge.schema.workspace.forge_workspace_inventory_schema import (
    ForgeWorkspaceInventoryResponse,
)
from app.forge.schema.workspace.forge_workspace_schema import ForgeWorkspaceListResponse
from app.forge.schema.writer_lease.forge_writer_lease_schema import ForgeWriterLeaseGetResponse
from app.mixed_module.schema.mixed_dag_governance_schema import MixedDagGovernanceResponse
from app.mixed_module.schema.mixed_dag_run_overview_schema import MixedDagRunOverviewResponse
from app.mixed_module.schema.mixed_workspace_skills_schema import MixedWorkspaceSkillsResponse
from app.orchestration.schema.autonomy.orchestration_autonomy_reviewer_schema import (
    ReviewerOperationResponse,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    RegisteredWorkspaceScopeResponse,
    WorkspaceScopeListResponse,
    WorkspaceScopeQueryResponse,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_settlement_schema import (
    DagSettlementAuthorityResponse,
    DagSettlementGovernanceResponse,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_snapshot_output_schema import (
    ExecutionSnapshotOutputStreamEvent,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_snapshot_schema import (
    ExecutionSnapshotOutcomeResponse,
    ExecutionSnapshotQueryResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_control_schema import (
    DagRunDriverControlResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    LaunchAutonomousDagRunResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_event_schema import (
    ConvergeDagRunResponse,
    DagRunEventsPageResponse,
    PostDagRunEventResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_run_schema import (
    CreateDagRunResponse,
    DagRunInspectionResponse,
    DagRunListResponse,
    ForgeCreateDagRunResponse,
    KillDagRunMemberResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_state_schema import (
    DagRunMemberSchema,
    DagRunSchema,
    DagRunVerdictSchema,
    DagRunVerificationPanelSchema,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_turn_schema import (
    DagRunModelSwitchResponse,
    DispatchDagRunTurnResponse,
)
from app.orchestration.schema.execution.orchestration_execution_schema import (
    PurgeExecutionSnapshotsResponse,
)
from app.orchestration.schema.forge_bridge.orchestration_forge_bridge_schema import (
    ForgeConvergeDagRunResponse,
    ForgeSettleDagRunResponse,
    SyncAutonomyOutboxResponse,
)
from app.orchestration.schema.forge_dashboard.orchestration_forge_dashboard_schema import (
    ForgeDagProgressResponse,
    ForgeGoalListResponse,
)
from app.orchestration.schema.organization.orchestration_leadership_schema import (
    LeadershipViewResponse,
    OperatorLeadershipMutationResponse,
)
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationArchiveResponse,
    OrganizationCreateResponse,
    OrganizationLedgerResponse,
    OrganizationListResponse,
    OrganizationTeamMutationResponse,
    ProjectOrganizationResponse,
    WorkspaceOrganizationResponse,
)
from app.orchestration.schema.organization.orchestration_organization_governance_schema import (
    OrganizationGovernanceAdvanceResponse,
    OrganizationGovernanceMutationResponse,
    OrganizationMotionReadResponse,
    OrganizationTeamGovernanceReadResponse,
)
from app.orchestration.schema.organization.orchestration_organization_governance_succession_schema import (
    OrganizationOwnerDecisionResolveResponse,
    OrganizationSuccessorSelectionReadResponse,
)
from app.orchestration.schema.organization.orchestration_organization_mission_schema import (
    OrganizationMissionListResponse,
    OrganizationMissionMutationResponse,
    OrganizationMissionReadResponse,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_governance_schema import (
    OrchestratorAdvanceResponse,
    OrchestratorGovernanceReadResponse,
    OrchestratorRecallOpenResponse,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_motion_schema import (
    OrchestratorMotionReadResponse,
)
from app.orchestration.schema.organization.orchestration_organization_orchestrator_selection_schema import (
    OrchestratorDecisionResolveResponse,
    OrchestratorSelectionReadResponse,
)
from app.orchestration.schema.organization.orchestration_owner_decision_inbox_schema import (
    OpenOwnerDecisionsResponse,
    OwnerDecisionInboxResponse,
)
from app.orchestration.schema.organization.orchestration_situation_board_schema import (
    ProjectSituationBoardResponse,
    WorkspaceSituationBoardResponse,
)
from app.orchestration.schema.organization.orchestration_team_schema import (
    TeamMemberPageResponse,
    TeamMutationResponse,
    TeamPageResponse,
)
from app.orchestration.schema.organization.orchestration_work_credit_schema import (
    WorkCreditScoreSnapshotResponse,
)
from app.orchestration.schema.organization_collab.orchestration_organization_collab_schema import (
    OrganizationCollabInspectionResponse,
    OrganizationCollabListResponse,
)
from app.orchestration.schema.profile.orchestration_profile_schema import (
    ProfileCreateResponse,
    ProfileListResponse,
    ProfileMutationResponse,
    ProfileResponse,
)
from app.orchestration.schema.realtime.orchestration_realtime_event_schema import (
    OrchestrationRealtimeData,
)
from app.shared.ingredient_element.gateway.request_trace_enums import ContractName


def create_contract_catalog() -> dict[ContractName, type[BaseModel]]:
    """Bind operation identities to their concrete public response schemas.

    Args:
        None.
    Return:
        The current response-contract catalog for diagnostics.
    """
    result: dict[ContractName, type[BaseModel]] = {
        ContractName.FORGE_LOCATION_LIST: ForgeLocationListResponse,
        ContractName.FORGE_WORKSPACE_LIST: ForgeWorkspaceListResponse,
        ContractName.FORGE_WORKSPACE_SCOPE_SNAPSHOT: ForgeWorkspaceListResponse,
        ContractName.FORGE_WORKSPACE_INVENTORY: ForgeWorkspaceInventoryResponse,
        ContractName.FORGE_ACTIVITY_LIST: ForgeActivityListResponse,
        ContractName.FORGE_WRITER_LEASE_GET: ForgeWriterLeaseGetResponse,
        ContractName.FORGE_DAG_READ_CURRENT: ForgeDagReadCurrentResponse,
        ContractName.FORGE_DAG_SETTLE: ForgeDagSettleResponse,
        ContractName.FORGE_DAG_RUN_WORKSPACE_PROVISION: ForgeDagRunWorkspaceProvisionResponse,
        ContractName.FORGE_DAG_RUN_WORKSPACE_GET: ForgeDagRunWorkspaceGetResponse,
        ContractName.FORGE_DAG_RUN_MEMBER_CAPTURE: ForgeDagRunMemberCaptureResponse,
        ContractName.FORGE_DAG_RUN_CONVERGE: ForgeDagRunConvergeResponse,
        ContractName.FORGE_DAG_RUN_SETTLE: ForgeDagRunSettleResponse,
        ContractName.FORGE_DAG_RUN_SETTLEMENT_GET: ForgeDagRunSettlementGetResponse,
        ContractName.FORGE_DAG_RUN_PURGE: ForgeDagRunPurgeResponse,
        ContractName.ORCHESTRATION_PROFILE_CREATE: ProfileCreateResponse,
        ContractName.ORCHESTRATION_PROFILE_LIST: ProfileListResponse,
        ContractName.ORCHESTRATION_PROFILE_GET: ProfileResponse,
        ContractName.ORCHESTRATION_PROFILE_UPDATE: ProfileMutationResponse,
        ContractName.ORCHESTRATION_PROFILE_DISABLE: ProfileMutationResponse,
        ContractName.ORCHESTRATION_PROFILE_RETIRE: ProfileMutationResponse,
        ContractName.ORCHESTRATION_WORKSPACE_SCOPE_LIST: WorkspaceScopeListResponse,
        ContractName.ORCHESTRATION_WORKSPACE_SCOPE_REGISTER: RegisteredWorkspaceScopeResponse,
        ContractName.ORCHESTRATION_WORKSPACE_SCOPE_GET: WorkspaceScopeQueryResponse,
        ContractName.ORCHESTRATION_FORGE_GOAL_LIST: ForgeGoalListResponse,
        ContractName.ORCHESTRATION_FORGE_DAG_PROGRESS: ForgeDagProgressResponse,
        ContractName.ORCHESTRATION_REVIEWER_ASSIGN: ReviewerOperationResponse,
        ContractName.ORCHESTRATION_REVIEWER_VERDICT: ReviewerOperationResponse,
        ContractName.ORCHESTRATION_NODE_COMPLETION_GATE: ReviewerOperationResponse,
        ContractName.ORCHESTRATION_EXECUTION_SNAPSHOT_PREPARE: ExecutionSnapshotOutcomeResponse,
        ContractName.ORCHESTRATION_EXECUTION_SNAPSHOT_GET: ExecutionSnapshotQueryResponse,
        ContractName.ORCHESTRATION_EXECUTION_SNAPSHOT_OUTPUT_STREAM: (
            ExecutionSnapshotOutputStreamEvent
        ),
        ContractName.ORCHESTRATION_EXECUTION_SNAPSHOT_PURGE: PurgeExecutionSnapshotsResponse,
        ContractName.ORCHESTRATION_DAG_SETTLEMENT_AUTHORITY: DagSettlementAuthorityResponse,
        ContractName.ORCHESTRATION_DAG_SETTLEMENT_GOVERNANCE: DagSettlementGovernanceResponse,
        ContractName.ORCHESTRATION_TEAM_LIST: TeamPageResponse,
        ContractName.ORCHESTRATION_TEAM_MEMBER_LIST: TeamMemberPageResponse,
        ContractName.ORCHESTRATION_TEAM_RETIRE: TeamMutationResponse,
        ContractName.ORCHESTRATION_LEADERSHIP_GET: LeadershipViewResponse,
        ContractName.ORCHESTRATION_LEADERSHIP_FAILOVER: OperatorLeadershipMutationResponse,
        ContractName.ORCHESTRATION_LEADERSHIP_VACATE: OperatorLeadershipMutationResponse,
        ContractName.ORCHESTRATION_WORK_CREDIT_SCORES: WorkCreditScoreSnapshotResponse,
        ContractName.ORCHESTRATION_WORK_CREDIT_TEAM_SCORES: WorkCreditScoreSnapshotResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_LIST: OrganizationListResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_CREATE: OrganizationCreateResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_ARCHIVE: OrganizationArchiveResponse,
        ContractName.ORCHESTRATION_WORKSPACE_ORGANIZATION_READ: WorkspaceOrganizationResponse,
        ContractName.ORCHESTRATION_PROJECT_ORGANIZATION_READ: ProjectOrganizationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_LEDGER: OrganizationLedgerResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_TEAM_CREATE: OrganizationTeamMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_TEAM_MEMBER_ADD: OrganizationTeamMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_TEAM_MEMBER_REMOVE: (
            OrganizationTeamMutationResponse
        ),
        ContractName.ORCHESTRATION_ORGANIZATION_TEAM_RETIRE: OrganizationTeamMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_MISSION_LIST: OrganizationMissionListResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_MISSION_READ: OrganizationMissionReadResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_MISSION_CREATE: OrganizationMissionMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_MISSION_CLOSE: OrganizationMissionMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_MISSION_PLAN_PUBLISH: OrganizationMissionMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_MISSION_PLAN_START: OrganizationMissionMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_MISSION_SUBMISSION_RECORD: OrganizationMissionMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_MISSION_VERDICT_RECORD: OrganizationMissionMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_MISSION_CANDIDATE_RESPONSE_RECORD: OrganizationMissionMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_MISSION_CANDIDATE_EVIDENCE_RECORD: OrganizationMissionMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_MISSION_DISPOSITION_EVALUATE: OrganizationMissionMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_MISSION_DISPOSITION_REPLAN: OrganizationMissionMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_GOVERNANCE_READ: OrganizationTeamGovernanceReadResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_GOVERNANCE_RECALL_OPEN: OrganizationGovernanceMutationResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_GOVERNANCE_MOTION_READ: OrganizationMotionReadResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_GOVERNANCE_SUCCESSOR_SELECTION_READ: OrganizationSuccessorSelectionReadResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_GOVERNANCE_ADVANCE: OrganizationGovernanceAdvanceResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_GOVERNANCE_OWNER_DECISION_RESOLVE: OrganizationOwnerDecisionResolveResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_ORCHESTRATOR_GOVERNANCE_READ: OrchestratorGovernanceReadResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_ORCHESTRATOR_GOVERNANCE_MOTION_READ: OrchestratorMotionReadResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_ORCHESTRATOR_GOVERNANCE_SELECTION_READ: OrchestratorSelectionReadResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_ORCHESTRATOR_GOVERNANCE_RECALL_OPEN: OrchestratorRecallOpenResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_ORCHESTRATOR_GOVERNANCE_ADVANCE: OrchestratorAdvanceResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_ORCHESTRATOR_GOVERNANCE_DECISION_RESOLVE: OrchestratorDecisionResolveResponse,
        ContractName.ORCHESTRATION_OPEN_OWNER_DECISIONS_READ: OpenOwnerDecisionsResponse,
        ContractName.ORCHESTRATION_OWNER_DECISION_INBOX_READ: OwnerDecisionInboxResponse,
        ContractName.ORCHESTRATION_WORKSPACE_SITUATION_BOARD_READ: WorkspaceSituationBoardResponse,
        ContractName.ORCHESTRATION_PROJECT_SITUATION_BOARD_READ: ProjectSituationBoardResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_COLLAB_LAUNCH: OrganizationCollabInspectionResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_COLLAB_LIST: OrganizationCollabListResponse,
        ContractName.ORCHESTRATION_ORGANIZATION_COLLAB_READ: OrganizationCollabInspectionResponse,
        ContractName.ORCHESTRATION_DAG_RUN_CREATE: CreateDagRunResponse,
        ContractName.ORCHESTRATION_DAG_RUN_FORGE_CREATE: ForgeCreateDagRunResponse,
        ContractName.ORCHESTRATION_DAG_RUN_LAUNCH: LaunchAutonomousDagRunResponse,
        ContractName.ORCHESTRATION_DAG_RUN_PAUSE: DagRunDriverControlResponse,
        ContractName.ORCHESTRATION_DAG_RUN_RESUME: DagRunDriverControlResponse,
        ContractName.ORCHESTRATION_DAG_RUN_LIST: DagRunListResponse,
        ContractName.ORCHESTRATION_DAG_RUN_GET: DagRunInspectionResponse,
        ContractName.ORCHESTRATION_DAG_RUN_MEMBER_ADD: DagRunMemberSchema,
        ContractName.ORCHESTRATION_DAG_RUN_MEMBER_KILL: KillDagRunMemberResponse,
        ContractName.ORCHESTRATION_DAG_RUN_TURN_DISPATCH: DispatchDagRunTurnResponse,
        ContractName.ORCHESTRATION_DAG_RUN_MEMBER_MODEL_SWITCH: DagRunModelSwitchResponse,
        ContractName.ORCHESTRATION_DAG_RUN_EVENT_POST: PostDagRunEventResponse,
        ContractName.ORCHESTRATION_DAG_RUN_EVENT_LIST: DagRunEventsPageResponse,
        ContractName.ORCHESTRATION_DAG_RUN_PANEL_CREATE: DagRunVerificationPanelSchema,
        ContractName.ORCHESTRATION_DAG_RUN_VERDICT_RECORD: DagRunVerdictSchema,
        ContractName.ORCHESTRATION_DAG_RUN_CONVERGE: ConvergeDagRunResponse,
        ContractName.ORCHESTRATION_DAG_RUN_SETTLE: ConvergeDagRunResponse,
        ContractName.ORCHESTRATION_DAG_RUN_ABORT: DagRunSchema,
        ContractName.MIXED_DAG_RUN_OVERVIEW: MixedDagRunOverviewResponse,
        ContractName.MIXED_DAG_RUN_FORGE_DISPATCH: DispatchDagRunTurnResponse,
        ContractName.MIXED_DAG_GOVERNANCE: MixedDagGovernanceResponse,
        ContractName.MIXED_WORKSPACE_SKILLS: MixedWorkspaceSkillsResponse,
        ContractName.ORCHESTRATION_DAG_RUN_FORGE_CONVERGE: ForgeConvergeDagRunResponse,
        ContractName.ORCHESTRATION_DAG_RUN_FORGE_SETTLE: ForgeSettleDagRunResponse,
        ContractName.ORCHESTRATION_AUTONOMY_OUTBOX_SYNC: SyncAutonomyOutboxResponse,
        ContractName.ORCHESTRATION_EVENTS: OrchestrationRealtimeData,
    }
    return result
