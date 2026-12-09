"""Strict request contracts for native Organization Team governance commands."""

from typing import Annotated

from pydantic import Field

from app.orchestration.application.inner_dto.organization.organization_governance_inner_dto import (
    OrganizationMotionBallotRecordCommandDto,
    OrganizationMotionCloseCommandDto,
    OrganizationOwnerDecisionResolveCommandDto,
    OrganizationRecallOpenCommandDto,
    OrganizationSuccessorAdvanceCommandDto,
)
from app.orchestration.schema.types.organization_governance_types import (
    BallotChoice,
    OwnerResolution,
)
from app.orchestration.schema.types.organization_types import (
    NonNilCanonicalOrganizationUUID,
    PositiveOrganizationRevision,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.organization_enums import (
    OrganizationBallotChoiceEnum,
    OrganizationOwnerResolutionEnum,
)


class OrganizationRecallOpenRequest(StrictSchemaModel):
    """Open a recall motion against the current Team Leader."""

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
        )
        return result


class OrganizationMotionBallotRecordRequest(StrictSchemaModel):
    """Record one immutable ballot of a frozen electorate member."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    voter_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="voterParticipationId", description="Voter participation UUID."),
    ]
    choice: Annotated[BallotChoice, Field(description="YES, NO or ABSTAIN.")]

    def to_inner_dto(self) -> OrganizationMotionBallotRecordCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable ballot record command.
        """
        result = OrganizationMotionBallotRecordCommandDto(
            request_id=self.request_id,
            voter_participation_id=self.voter_participation_id,
            choice=OrganizationBallotChoiceEnum(self.choice),
        )
        return result


class OrganizationMotionCloseRequest(StrictSchemaModel):
    """Close one motion from its deadline, or void a moot motion earlier."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    expected_leadership_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="expectedLeadershipRevision", description="Expected leadership revision."),
    ]

    def to_inner_dto(self) -> OrganizationMotionCloseCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable motion close command.
        """
        result = OrganizationMotionCloseCommandDto(
            request_id=self.request_id,
            expected_leadership_revision=self.expected_leadership_revision,
        )
        return result


class OrganizationSuccessorAdvanceRequest(StrictSchemaModel):
    """Run the successor selection steps that are due for the Team now."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Request UUID echoed in the advance result."),
    ]

    def to_inner_dto(self) -> OrganizationSuccessorAdvanceCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable successor advance command.
        """
        result = OrganizationSuccessorAdvanceCommandDto(request_id=self.request_id)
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
                "REINSTATE_VERIFIER or KEEP_ORCHESTRATOR for VERIFIER_UNAVAILABLE."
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
