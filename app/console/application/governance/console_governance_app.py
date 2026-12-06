"""Read-only Console organization governance snapshot without mock persistence or seeding."""

from app.console.schema.governance.console_governance_schema import OrganizationGovernanceResponse
from app.shared.ingredient_element.gateway.console_governance_enums import (
    ConsoleGovernanceBudgetEnum,
)


def load_governance(*, workspace_id: str) -> OrganizationGovernanceResponse:
    """Return an honest empty governance snapshot carrying policy thresholds.

    Args:
        workspace_id: Workspace identifier.
    Return:
        OrganizationGovernanceResponse with empty teams, elections, and proposals.
    """
    result = OrganizationGovernanceResponse(
        workspace_id=workspace_id,
        auto_form_threshold_n=int(ConsoleGovernanceBudgetEnum.DEFAULT_AUTO_FORM_THRESHOLD_N),
        election_sla_ms=int(ConsoleGovernanceBudgetEnum.ELECTION_SLA_MS),
        voter_tenure_threshold_ms=int(ConsoleGovernanceBudgetEnum.VOTER_TENURE_THRESHOLD_MS),
        voter_performance_threshold_pct=int(
            ConsoleGovernanceBudgetEnum.VOTER_PERFORMANCE_THRESHOLD_PCT
        ),
        teams=[],
        elections=[],
        proposals=[],
    )
    return result


class ConsoleGovernanceApplication:
    """Coordinate read-only Console organization governance snapshots."""

    def read_governance(self, *, workspace_id: str) -> OrganizationGovernanceResponse:
        """Load the read-only governance snapshot for one workspace.

        Args:
            workspace_id: Workspace identifier.
        Return:
            OrganizationGovernanceResponse with empty collections.
        """
        result = load_governance(workspace_id=workspace_id)
        return result
