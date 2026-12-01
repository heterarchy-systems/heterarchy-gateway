"""Async SQLAlchemy ORM persistence and snapshot builders for console governance."""

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.database.console_governance_orm import (
    GovernanceProposalORM,
    LeaderElectionORM,
    OrgTeamORM,
)
from app.console.exceptions.console_exceptions import (
    console_invalid_error,
    console_not_found_error,
)
from app.console.schema.governance.console_governance_schema import (
    CreateOrgTeamRequest,
    GovernanceProposalItem,
    LeaderElectionItem,
    OrganizationGovernanceResponse,
    OrgTeamItem,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_governance_enums import (
    ConsoleGovernanceBudgetEnum,
)
from app.shared.utils.model_policy import is_retired_model, normalize_model_identity

_DEFAULT_ORCHESTRATOR_MODELS = (
    "claude-opus-5-5",
    "gemini-4-hydrogen",
    "gemini-4-argon",
    "gpt-6.2-astra",
    "gpt-6-astra",
)
_DEFAULT_WORKER_MODELS = (
    "claude-sonnet-5-5",
    "gemini-4-carbon",
    "gemini-4-argon",
    "gpt-6.2-luna",
)


def _is_model_excluded(*, model: str, excluded: set[str]) -> bool:
    """Return True when a candidate model matches an exact or family prefix exclusion.

    Args:
        model: Candidate model identifier.
        excluded: Normalized lowercase excluded model identifiers.
    Return:
        True when the model is excluded.
    """
    candidate = normalize_model_identity(model=model)
    result = any(
        candidate == normalize_model_identity(model=blocked)
        or candidate.startswith(f"{normalize_model_identity(model=blocked)}-")
        for blocked in excluded
    )
    return result


def _validate_explicit_model(*, model: str, excluded: set[str], role_prefix: str) -> str:
    """Reject retired or workspace-excluded explicit model tokens.

    Args:
        model: Trimmed non-empty explicit model identifier.
        excluded: Normalized lowercase excluded model identifiers.
        role_prefix: Human-readable role label (e.g. ``orchestrator model`` or ``model``).
    Return:
        Validated model identifier.
    """
    if is_retired_model(model=model):
        raise console_invalid_error(
            message=(
                f"{role_prefix} '{model}' is retired "
                "(GPT-5.x, GPT-6 Sol, and Gemini 3.8 Flash are retired)"
            )
        )
    if _is_model_excluded(model=model, excluded=excluded):
        raise console_invalid_error(
            message=f"{role_prefix} '{model}' is excluded by workspace governance policy"
        )
    return model


def resolve_team_member_models(*, request: CreateOrgTeamRequest) -> tuple[str, list[str]]:
    """Validate and resolve the orchestrator and worker models against excluded_models.

    Args:
        request: Team creation request.
    Return:
        Tuple of (resolved_orchestrator_model, resolved_worker_models).
    """
    excluded = {item.strip().lower() for item in request.excluded_models if item.strip()}
    requested_orchestrator = (request.orchestrator_model or "").strip()
    if requested_orchestrator:
        orchestrator_model = _validate_explicit_model(
            model=requested_orchestrator,
            excluded=excluded,
            role_prefix="orchestrator model",
        )
    else:
        allowed_orchestrator = next(
            (
                candidate
                for candidate in _DEFAULT_ORCHESTRATOR_MODELS
                if not _is_model_excluded(model=candidate, excluded=excluded)
            ),
            None,
        )
        if allowed_orchestrator is None:
            raise console_invalid_error(
                message="all default orchestrator models are excluded by workspace governance policy"
            )
        orchestrator_model = allowed_orchestrator
    worker_models: list[str] = []
    for spec in request.member_specs:
        explicit_model = spec.model.strip()
        if explicit_model:
            worker_models.append(
                _validate_explicit_model(
                    model=explicit_model,
                    excluded=excluded,
                    role_prefix="model",
                )
            )
            continue
        allowed_worker = next(
            (
                candidate
                for candidate in _DEFAULT_WORKER_MODELS
                if not _is_model_excluded(model=candidate, excluded=excluded)
            ),
            None,
        )
        if allowed_worker is None:
            raise console_invalid_error(
                message="all default worker models are excluded by workspace governance policy"
            )
        worker_models.append(allowed_worker)
    result = (orchestrator_model, worker_models)
    return result


async def _load_docs[ModelT: StrictSchemaModel](
    *,
    session: AsyncSession,
    query: Select[str],
    model: type[ModelT],
) -> list[ModelT]:
    """Load serialized JSON documents for a workspace and validate them strictly.

    Args:
        session: Open async console database session.
        query: Fixed SELECT returning one doc_json column ordered for determinism.
        model: Target Pydantic document model type.
    Return:
        Validated Pydantic document list.
    """
    raw_docs = await session.scalars(query)
    result = [model.model_validate_json(doc_json) for doc_json in raw_docs]
    return result


async def load_teams(*, session: AsyncSession, workspace_id: str) -> list[OrgTeamItem]:
    """Load workspace teams ordered by creation.

    Args:
        session: Open async console database session.
        workspace_id: Workspace identifier.
    Return:
        Ordered OrgTeamItem list.
    """
    query = (
        select(OrgTeamORM.doc_json)
        .where(OrgTeamORM.workspace_id == workspace_id)
        .order_by(OrgTeamORM.created_at_ms.asc(), OrgTeamORM.team_id.asc())
    )
    result = await _load_docs(session=session, query=query, model=OrgTeamItem)
    return result


async def load_elections(*, session: AsyncSession, workspace_id: str) -> list[LeaderElectionItem]:
    """Load workspace elections, newest first.

    Args:
        session: Open async console database session.
        workspace_id: Workspace identifier.
    Return:
        Ordered LeaderElectionItem list.
    """
    query = (
        select(LeaderElectionORM.doc_json)
        .where(LeaderElectionORM.workspace_id == workspace_id)
        .order_by(LeaderElectionORM.opened_at_ms.desc(), LeaderElectionORM.election_id.asc())
    )
    result = await _load_docs(session=session, query=query, model=LeaderElectionItem)
    return result


async def load_proposals(
    *, session: AsyncSession, workspace_id: str
) -> list[GovernanceProposalItem]:
    """Load workspace proposals, newest first.

    Args:
        session: Open async console database session.
        workspace_id: Workspace identifier.
    Return:
        Ordered GovernanceProposalItem list.
    """
    query = (
        select(GovernanceProposalORM.doc_json)
        .where(GovernanceProposalORM.workspace_id == workspace_id)
        .order_by(
            GovernanceProposalORM.created_at_ms.desc(),
            GovernanceProposalORM.proposal_id.asc(),
        )
    )
    result = await _load_docs(session=session, query=query, model=GovernanceProposalItem)
    return result


async def save_team(*, session: AsyncSession, team: OrgTeamItem) -> None:
    """Upsert a team document and flush to the session.

    Args:
        session: Open async console database session.
        team: Team to persist.
    Return:
        None.
    """
    doc_json = team.model_dump_json()
    existing = await session.get(OrgTeamORM, team.team_id)
    if existing is None:
        session.add(
            OrgTeamORM(
                team_id=team.team_id,
                workspace_id=team.workspace_id,
                doc_json=doc_json,
                created_at_ms=team.created_at_ms,
            )
        )
    else:
        existing.workspace_id = team.workspace_id
        existing.doc_json = doc_json
    await session.flush()


async def save_election(*, session: AsyncSession, election: LeaderElectionItem) -> None:
    """Upsert an election document and flush to the session.

    Args:
        session: Open async console database session.
        election: Election to persist.
    Return:
        None.
    """
    doc_json = election.model_dump_json()
    existing = await session.get(LeaderElectionORM, election.election_id)
    if existing is None:
        session.add(
            LeaderElectionORM(
                election_id=election.election_id,
                workspace_id=election.workspace_id,
                team_id=election.team_id,
                doc_json=doc_json,
                opened_at_ms=election.opened_at_ms,
            )
        )
    else:
        existing.workspace_id = election.workspace_id
        existing.team_id = election.team_id
        existing.doc_json = doc_json
    await session.flush()


async def save_proposal(*, session: AsyncSession, proposal: GovernanceProposalItem) -> None:
    """Upsert a proposal document and flush to the session.

    Args:
        session: Open async console database session.
        proposal: Proposal to persist.
    Return:
        None.
    """
    doc_json = proposal.model_dump_json()
    existing = await session.get(GovernanceProposalORM, proposal.proposal_id)
    if existing is None:
        session.add(
            GovernanceProposalORM(
                proposal_id=proposal.proposal_id,
                workspace_id=proposal.workspace_id,
                doc_json=doc_json,
                created_at_ms=proposal.created_at_ms,
            )
        )
    else:
        existing.workspace_id = proposal.workspace_id
        existing.doc_json = doc_json
    await session.flush()


async def find_team(*, session: AsyncSession, workspace_id: str, team_id: str) -> OrgTeamItem:
    """Find one team or raise 404.

    Args:
        session: Open async console database session.
        workspace_id: Workspace identifier.
        team_id: Team identifier.
    Return:
        Matching OrgTeamItem.
    """
    query = select(OrgTeamORM.doc_json).where(
        OrgTeamORM.workspace_id == workspace_id,
        OrgTeamORM.team_id == team_id,
    )
    doc_json = await session.scalar(query)
    if doc_json is None:
        raise console_not_found_error(
            message=f"team '{team_id}' not found in workspace '{workspace_id}'"
        )
    return OrgTeamItem.model_validate_json(doc_json)


async def find_election(
    *,
    session: AsyncSession,
    workspace_id: str,
    election_id: str,
) -> LeaderElectionItem:
    """Find one election or raise 404.

    Args:
        session: Open async console database session.
        workspace_id: Workspace identifier.
        election_id: Election identifier.
    Return:
        Matching LeaderElectionItem.
    """
    query = select(LeaderElectionORM.doc_json).where(
        LeaderElectionORM.workspace_id == workspace_id,
        LeaderElectionORM.election_id == election_id,
    )
    doc_json = await session.scalar(query)
    if doc_json is None:
        raise console_not_found_error(
            message=f"election '{election_id}' not found in workspace '{workspace_id}'"
        )
    return LeaderElectionItem.model_validate_json(doc_json)


async def build_governance_snapshot(
    *,
    session: AsyncSession,
    workspace_id: str,
) -> OrganizationGovernanceResponse:
    """Read the full governance state of a workspace.

    Args:
        session: Open async console database session.
        workspace_id: Workspace identifier.
    Return:
        OrganizationGovernanceResponse.
    """
    result = OrganizationGovernanceResponse(
        workspace_id=workspace_id,
        auto_form_threshold_n=int(ConsoleGovernanceBudgetEnum.DEFAULT_AUTO_FORM_THRESHOLD_N),
        election_sla_ms=int(ConsoleGovernanceBudgetEnum.ELECTION_SLA_MS),
        voter_tenure_threshold_ms=int(ConsoleGovernanceBudgetEnum.VOTER_TENURE_THRESHOLD_MS),
        voter_performance_threshold_pct=int(
            ConsoleGovernanceBudgetEnum.VOTER_PERFORMANCE_THRESHOLD_PCT
        ),
        teams=await load_teams(session=session, workspace_id=workspace_id),
        elections=await load_elections(session=session, workspace_id=workspace_id),
        proposals=await load_proposals(session=session, workspace_id=workspace_id),
    )
    return result
