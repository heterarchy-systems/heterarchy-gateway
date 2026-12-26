"""Read-only native Organization Team governance MCP tools backed by Orchestration."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.oauth_mcp.console_mcp_organization_tools_app import (
    canonical_uuid_argument,
    render_mcp_json,
)
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    McpToolInputSchema,
    McpToolPropertySchema,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.orchestration.application.organization.organization_governance_app import (
    OrganizationGovernanceApplication,
)
from app.orchestration.schema.organization.orchestration_organization_governance_schema import (
    OrganizationMotionReadResponse,
    OrganizationTeamGovernanceReadResponse,
)
from app.orchestration.schema.organization.orchestration_organization_governance_succession_schema import (
    OrganizationSuccessorSelectionReadResponse,
)
from app.orchestration.utils.orchestration_route_utils import raise_on_orchestration_rejection
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

GET_TEAM_GOVERNANCE_DESCRIPTION = (
    "Read the governance state of one native Organization Team: its current leadership "
    "(state, leader, revision and basis such as RECALLED or SUCCESSOR), the single OPEN recall "
    "motion if any, an active recall lockout end time, the OPEN system-run successor selection "
    "if any, the OPEN owner decision of any kind (SUCCESSOR_SELECTION_STALLED, "
    "VERIFIER_UNAVAILABLE or RECALL_REVIEW) with its server-supplied allowedResolutions and, "
    "for a RECALL_REVIEW, its cause (RETAINED_BEFORE "
    "or TEAM_TOO_SMALL) with the poor-mission-result signal facts and the earlier retention (the "
    "owner answers a RECALL_REVIEW with KEEP or REPLACE), the "
    "PENDING recall signals with their facts, the successor standing (NOT_APPLICABLE, "
    "NO_QUALIFIED_MEMBER, SELECTION_DUE, SELECTION_OPEN, WAITING_REOPEN, OWNER_DECISION_DUE, "
    "OWNER_DECISION_OPEN or TEAM_TOO_SMALL), what a WAITING_REOPEN Team waits for (REOPEN_TIMER "
    "with its reopen time, or ORCHESTRATOR_KEPT), the successor qualification thresholds and "
    "the minimum Team size for a leader, the newest motions (up to 32; legacy "
    "SUCCESSOR_ELECTION motions stay readable) and the newest successor selections (up to 32) "
    "with round, phase, outcome and deadlines. Read-only."
)
GET_TEAM_MOTION_DESCRIPTION = (
    "Read one native Organization Team recall motion (or a legacy closed successor election) in "
    "full. A recall is decided by the Team's agents: each elector is asked for one opinion, then for "
    "a ballot; "
    "no operator records ballots. The read carries the incumbent or nominee, the roster frozen "
    "at open with each member's position and voter eligibility (TENURE, FINALIZED_PERFORMANCE "
    "with the exact accepted/obligation weights, INELIGIBLE or EXCLUDED_INCUMBENT), members "
    "left out as UNRESPONSIVE, the electorate size, required quorum and minimum YES votes, the "
    "proceedings (origin SIGNAL with the signal facts or OWNER_REQUEST with the owner's grounds, "
    "phase OPINIONS or BALLOTS and the real opinions and ballots deadlines), every opinion and "
    "ballot act with the elector's name and reason (INVALID acts with their code), every agent "
    "turn, and after close the outcome, void reason or NOT_RUN void cause, recall lockout, the "
    "YES/NO/ABSTAIN/absent tally and the INVALID count. Legacy operator motions have no "
    "proceedings. Read-only."
)
GET_TEAM_SUCCESSOR_SELECTION_DESCRIPTION = (
    "Read one system-run successor selection of a native Organization Team in full: round, "
    "phase (STATEMENTS or VERIFICATION) and deadlines, the frozen verifier and excluded "
    "incumbent, each member's qualification numbers (accepted count, high-difficulty count, "
    "accepted and assigned stars) with a disqualified reason and final standing, every candidate "
    "statement (VALID with goal, plan, risks, handover and citations; DECLINED with its reason; "
    "INVALID with its reason) with the verifier's MET, UNMET or UNOBSERVED judgment and evidence "
    "per criterion, every agent turn with actor, engine, model, attempt, state and failure code, "
    "and the outcome (SELECTED, NOT_SELECTED or VOIDED). Read-only."
)

_ORGANIZATION_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Native Organization UUID (canonical lowercase hyphenated).",
)
_TEAM_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Organization Team UUID (canonical lowercase hyphenated).",
)
_MOTION_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Governance motion UUID (canonical lowercase hyphenated).",
)
_SELECTION_ID_PROPERTY = McpToolPropertySchema(
    type="string",
    description="Successor selection UUID (canonical lowercase hyphenated).",
)


def team_governance_input_schema() -> McpToolInputSchema:
    """Input schema of heterarchy_get_team_governance.

    Args:
        None.
    Return:
        McpToolInputSchema requiring organization_id and team_id.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "organization_id": _ORGANIZATION_ID_PROPERTY,
            "team_id": _TEAM_ID_PROPERTY,
        },
        required=["organization_id", "team_id"],
        additional_properties=False,
    )
    return result


def team_motion_input_schema() -> McpToolInputSchema:
    """Input schema of heterarchy_get_team_motion.

    Args:
        None.
    Return:
        McpToolInputSchema requiring organization_id, team_id and motion_id.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "organization_id": _ORGANIZATION_ID_PROPERTY,
            "team_id": _TEAM_ID_PROPERTY,
            "motion_id": _MOTION_ID_PROPERTY,
        },
        required=["organization_id", "team_id", "motion_id"],
        additional_properties=False,
    )
    return result


def team_successor_selection_input_schema() -> McpToolInputSchema:
    """Input schema of heterarchy_get_team_successor_selection.

    Args:
        None.
    Return:
        McpToolInputSchema requiring organization_id, team_id and selection_id.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "organization_id": _ORGANIZATION_ID_PROPERTY,
            "team_id": _TEAM_ID_PROPERTY,
            "selection_id": _SELECTION_ID_PROPERTY,
        },
        required=["organization_id", "team_id", "selection_id"],
        additional_properties=False,
    )
    return result


async def team_governance_mcp_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Read one Team's governance state exactly as Orchestration returns it.

    Args:
        arguments: Tool arguments carrying organization_id and team_id.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of the Team governance read response.
    """
    organization_id = canonical_uuid_argument(arguments=arguments, name="organization_id")
    team_id = canonical_uuid_argument(arguments=arguments, name="team_id")
    outcome = await OrganizationGovernanceApplication(
        calling=orchestration_calling
    ).fetch_governance(
        organization_id=organization_id,
        team_id=team_id,
    )
    raise_on_orchestration_rejection(outcome=outcome)
    result = render_mcp_json(
        model=OrganizationTeamGovernanceReadResponse.model_validate(outcome.response)
    )
    return result


async def team_motion_mcp_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Read one governance motion exactly as Orchestration returns it.

    Args:
        arguments: Tool arguments carrying organization_id, team_id and motion_id.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of the motion read response.
    """
    organization_id = canonical_uuid_argument(arguments=arguments, name="organization_id")
    team_id = canonical_uuid_argument(arguments=arguments, name="team_id")
    motion_id = canonical_uuid_argument(arguments=arguments, name="motion_id")
    outcome = await OrganizationGovernanceApplication(calling=orchestration_calling).fetch_motion(
        organization_id=organization_id,
        team_id=team_id,
        motion_id=motion_id,
    )
    raise_on_orchestration_rejection(outcome=outcome)
    result = render_mcp_json(model=OrganizationMotionReadResponse.model_validate(outcome.response))
    return result


async def team_successor_selection_mcp_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
) -> str:
    """Read one successor selection exactly as Orchestration returns it.

    Args:
        arguments: Tool arguments carrying organization_id, team_id and selection_id.
        _session: Unused console database session.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        JSON text of the successor selection read response.
    """
    organization_id = canonical_uuid_argument(arguments=arguments, name="organization_id")
    team_id = canonical_uuid_argument(arguments=arguments, name="team_id")
    selection_id = canonical_uuid_argument(arguments=arguments, name="selection_id")
    outcome = await OrganizationGovernanceApplication(
        calling=orchestration_calling
    ).fetch_successor_selection(
        organization_id=organization_id,
        team_id=team_id,
        selection_id=selection_id,
    )
    raise_on_orchestration_rejection(outcome=outcome)
    result = render_mcp_json(
        model=OrganizationSuccessorSelectionReadResponse.model_validate(outcome.response)
    )
    return result
