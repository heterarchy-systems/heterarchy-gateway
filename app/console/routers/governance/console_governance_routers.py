"""HTTP route entry points for Console organization governance, elections, and proposals."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.governance.console_governance_app import (
    ConsoleGovernanceApplication,
)
from app.console.application.governance.console_governance_election_app import (
    ConsoleGovernanceElectionApplication,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.governance.console_governance_schema import (
    CastElectionBallotRequest,
    CastProposalVoteRequest,
    CreateGovernanceProposalRequest,
    CreateOrgTeamRequest,
    OrganizationGovernanceResponse,
    SimulateElectionRequest,
    StartLeaderElectionRequest,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.shared.filter_module.console_filter import ConsoleGovernanceWorkspaceFilter

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-governance"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.get(
    "/governance",
    response_model=OrganizationGovernanceResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_governance_route(
    filters: Annotated[ConsoleGovernanceWorkspaceFilter, Query()],
    session: FromDishka[AsyncSession],
) -> OrganizationGovernanceResponse:
    """Load organization governance state for one workspace."""
    result = await ConsoleGovernanceApplication(session=session).read_governance(
        workspace_id=filters.workspace_id
    )
    return result


@router.post(
    "/governance/teams",
    response_model=OrganizationGovernanceResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def create_team_route(
    payload: CreateOrgTeamRequest,
    session: FromDishka[AsyncSession],
) -> OrganizationGovernanceResponse:
    """Create an organization team and optionally open an automatic leader election."""
    result = await ConsoleGovernanceApplication(session=session).create_team(request=payload)
    return result


@router.delete(
    "/governance/teams/{team_id}",
    response_model=OrganizationGovernanceResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_team_route(
    team_id: str,
    filters: Annotated[ConsoleGovernanceWorkspaceFilter, Query()],
    session: FromDishka[AsyncSession],
) -> OrganizationGovernanceResponse:
    """Delete an organization team and its associated elections."""
    result = await ConsoleGovernanceApplication(session=session).delete_team(
        workspace_id=filters.workspace_id,
        team_id=team_id,
    )
    return result


@router.post(
    "/governance/elections",
    response_model=OrganizationGovernanceResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def start_election_route(
    payload: StartLeaderElectionRequest,
    session: FromDishka[AsyncSession],
) -> OrganizationGovernanceResponse:
    """Open a fresh 5-minute SLA leader election on a team."""
    result = await ConsoleGovernanceElectionApplication(session=session).start(request=payload)
    return result


@router.post(
    "/governance/elections/{election_id}/vote",
    response_model=OrganizationGovernanceResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def cast_election_ballot_route(
    election_id: str,
    payload: CastElectionBallotRequest,
    session: FromDishka[AsyncSession],
) -> OrganizationGovernanceResponse:
    """Validate voter eligibility, record a ballot, and elect on quorum."""
    result = await ConsoleGovernanceElectionApplication(session=session).cast_ballot(
        election_id=election_id,
        request=payload,
    )
    return result


@router.post(
    "/governance/elections/{election_id}/auto-simulate",
    response_model=OrganizationGovernanceResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def auto_simulate_election_route(
    election_id: str,
    payload: SimulateElectionRequest,
    session: FromDishka[AsyncSession],
) -> OrganizationGovernanceResponse:
    """Auto-cast ballots for all remaining eligible voters and resolve inside the SLA."""
    result = await ConsoleGovernanceElectionApplication(session=session).auto_simulate(
        election_id=election_id,
        request=payload,
    )
    return result


@router.post(
    "/governance/proposals",
    response_model=OrganizationGovernanceResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def create_proposal_route(
    payload: CreateGovernanceProposalRequest,
    session: FromDishka[AsyncSession],
) -> OrganizationGovernanceResponse:
    """Create an OPEN governance proposal."""
    result = await ConsoleGovernanceApplication(session=session).create_proposal(request=payload)
    return result


@router.post(
    "/governance/proposals/{proposal_id}/vote",
    response_model=OrganizationGovernanceResponse,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def cast_proposal_vote_route(
    proposal_id: str,
    payload: CastProposalVoteRequest,
    session: FromDishka[AsyncSession],
) -> OrganizationGovernanceResponse:
    """Record a PASS/WARN/BLOCK vote and settle the proposal."""
    result = await ConsoleGovernanceApplication(session=session).cast_proposal_vote(
        proposal_id=proposal_id,
        request=payload,
    )
    return result
