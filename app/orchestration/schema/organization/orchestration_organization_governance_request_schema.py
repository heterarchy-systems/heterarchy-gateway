"""Strict request contracts for native Organization Team governance commands."""

from typing import Annotated

from pydantic import Field

from app.orchestration.application.inner_dto.organization.organization_governance_inner_dto import (
    OrganizationGovernanceAdvanceCommandDto,
    OrganizationOwnerDecisionResolveCommandDto,
    OrganizationRecallOpenCommandDto,
)
from app.orchestration.schema.types.organization_governance_types import (
    OwnerResolution,
    RecallOwnerGrounds,
)
from app.orchestration.schema.types.organization_types import (
    NonNilCanonicalOrganizationUUID,
    PositiveOrganizationRevision,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationOwnerResolutionEnum,
)


class OrganizationRecallOpenRequest(StrictSchemaModel):
    """Ask the Team's agents to vote on recalling the current Team Leader."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    motion_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="motionId", description="Caller-chosen fresh motion UUID."),
    ]
    expected_leadership_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="expectedLeadershipRevision", description="Expected leadership revision."),
    ]
    grounds: Annotated[
        RecallOwnerGrounds | None,
        Field(description="Optional owner grounds (explicit null), 1..1000 chars after trimming."),
    ]

    def to_inner_dto(self) -> OrganizationRecallOpenCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable recall open command.
        """
        result = OrganizationRecallOpenCommandDto(
            request_id=self.request_id,
            motion_id=self.motion_id,
            expected_leadership_revision=self.expected_leadership_revision,
            grounds=self.grounds,
        )
        return result


class OrganizationGovernanceAdvanceRequest(StrictSchemaModel):
    """Run the governance steps that are due now, for a Team or for the Organization."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Request UUID echoed in the advance result."),
    ]

    def to_inner_dto(self) -> OrganizationGovernanceAdvanceCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable governance advance command.
        """
        result = OrganizationGovernanceAdvanceCommandDto(request_id=self.request_id)
        return result


class OrganizationOwnerDecisionResolveRequest(StrictSchemaModel):
    """Answer one OPEN owner decision of the Team."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    resolution: Annotated[
        OwnerResolution,
        Field(
            description=(
                "RETRY or KEEP_ORCHESTRATOR for SUCCESSOR_SELECTION_STALLED; "
                "REINSTATE_VERIFIER or KEEP_ORCHESTRATOR for VERIFIER_UNAVAILABLE; "
                "KEEP or REPLACE for RECALL_REVIEW."
            ),
        ),
    ]

    def to_inner_dto(self) -> OrganizationOwnerDecisionResolveCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable owner decision resolve command.
        """
        result = OrganizationOwnerDecisionResolveCommandDto(
            request_id=self.request_id,
            resolution=OrganizationOwnerResolutionEnum(self.resolution),
        )
        return result
