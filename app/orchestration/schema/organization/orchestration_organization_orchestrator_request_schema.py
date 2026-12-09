"""Strict request contracts for Organization-level governance commands."""

from typing import Annotated, Self

from pydantic import Field, model_validator

from app.orchestration.application.inner_dto.organization.organization_orchestrator_governance_inner_dto import (
    OrchestratorDecisionResolveCommandDto,
    OrchestratorRecallOpenCommandDto,
)
from app.orchestration.schema.types.organization_governance_types import RecallOwnerGrounds
from app.orchestration.schema.types.organization_orchestrator_types import OrchestratorResolution
from app.orchestration.schema.types.organization_types import (
    NonNilCanonicalOrganizationUUID,
    PositiveOrganizationRevision,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.organization_orchestrator_enums import (
    OrganizationOrchestratorResolutionEnum,
)


class OrchestratorRecallOpenRequest(StrictSchemaModel):
    """Ask the Team Leaders to vote on replacing the Orchestrator."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    expected_seat_revision: Annotated[
        PositiveOrganizationRevision,
        Field(alias="expectedSeatRevision", description="Expected Orchestrator seat revision."),
    ]
    grounds: Annotated[
        RecallOwnerGrounds | None,
        Field(
            description="Owner grounds (key required, may be null), 1..1000 chars after trimming."
        ),
    ]

    def to_inner_dto(self) -> OrchestratorRecallOpenCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable Orchestrator recall open command.
        """
        result = OrchestratorRecallOpenCommandDto(
            request_id=self.request_id,
            expected_seat_revision=self.expected_seat_revision,
            grounds=self.grounds,
        )
        return result


class OrchestratorDecisionResolveRequest(StrictSchemaModel):
    """Answer one OPEN Organization-level owner decision."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Stable idempotency request UUID."),
    ]
    resolution: Annotated[
        OrchestratorResolution,
        Field(
            description=(
                "KEEP or REPLACE for ORCHESTRATOR_REVIEW; APPOINT or KEEP_CURRENT for "
                "ORCHESTRATOR_APPOINTMENT; RETRY or KEEP_CURRENT for ORCHESTRATOR_SELECTION_STALLED."
            ),
        ),
    ]
    participation_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(
            alias="participationId",
            description="Candidate to appoint: required for APPOINT, null otherwise (key required).",
        ),
    ]

    @model_validator(mode="after")
    def validate_appointee(self) -> Self:
        """Name a candidate exactly for APPOINT.

        Args:
            None.
        Return:
            Validated resolve request.
        """
        appoint = self.resolution == OrganizationOrchestratorResolutionEnum.APPOINT
        if appoint != (self.participation_id is not None):
            raise ValueError("participationId is required for APPOINT and null otherwise")
        result = self
        return result

    def to_inner_dto(self) -> OrchestratorDecisionResolveCommandDto:
        """Convert the validated request into an immutable command DTO.

        Args:
            None.
        Return:
            Immutable Organization-level owner decision resolve command.
        """
        result = OrchestratorDecisionResolveCommandDto(
            request_id=self.request_id,
            resolution=OrganizationOrchestratorResolutionEnum(self.resolution),
            participation_id=self.participation_id,
        )
        return result
