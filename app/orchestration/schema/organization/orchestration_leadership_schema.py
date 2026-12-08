"""Strict request and response contracts for Orchestration Leadership routes."""

from typing import Annotated

from pydantic import Field, JsonValue, model_validator

from app.orchestration.schema.autonomy.orchestration_autonomy_scope_schema import (
    WorkspaceQueryScopeSchema,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_types import (
    ElectionState,
    LeadershipReviewPhase,
    LeadershipState,
    NonNegativeInt64,
    NonNegativeLeadershipRevision,
    NonNilCanonicalOrganizationUUID,
    PositiveLeadershipRevision,
)
from app.shared.base_schema import StrictSchemaModel

_OPERATOR_LEADERSHIP_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("scope", None),
    ("activityId", None),
    ("teamId", None),
)


def _fill_optional_wire_keys(
    *,
    value: JsonValue,
    defaults: tuple[tuple[str, JsonValue], ...],
) -> JsonValue:
    """Populate explicit None for omitted optional wire keys before strict validation."""
    if not isinstance(value, dict):
        result = value
        return result
    normalized = dict(value)
    for key, fallback in defaults:
        if key not in normalized:
            normalized[key] = fallback
    result_obj: JsonValue = normalized
    return result_obj


class ElectionSummarySchema(StrictSchemaModel):
    """Active or closed election projection attached to a Leadership view."""

    election_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="electionId", description="Election UUID."),
    ]
    state: Annotated[ElectionState, Field(description="Closed election lifecycle state.")]
    ballot_deadline_ms: Annotated[
        TimestampMs,
        Field(alias="ballotDeadlineMs", description="Ballot deadline in Unix milliseconds."),
    ]
    deadline_passed: Annotated[
        bool,
        Field(alias="deadlinePassed", description="Whether the ballot deadline has elapsed."),
    ]
    electorate_size: Annotated[
        NonNegativeInt64,
        Field(alias="electorateSize", description="Frozen electorate size."),
    ]
    cast_yes: Annotated[NonNegativeInt64, Field(alias="castYes", description="Cast YES ballots.")]
    cast_no: Annotated[NonNegativeInt64, Field(alias="castNo", description="Cast NO ballots.")]
    cast_abstain: Annotated[
        NonNegativeInt64,
        Field(alias="castAbstain", description="Cast ABSTAIN ballots."),
    ]


class LeadershipSummarySchema(StrictSchemaModel):
    """Scoped durable Leadership projection returned by Orchestration."""

    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="workspaceId", description="Owning Workspace UUID."),
    ]
    activity_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="activityId", description="Optional Activity scope UUID."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="teamId", description="Optional Team scope UUID."),
    ]
    state: Annotated[LeadershipState, Field(description="Closed durable Leadership state.")]
    leadership_revision: Annotated[
        NonNegativeLeadershipRevision,
        Field(alias="leadershipRevision", description="Authoritative Leadership revision."),
    ]
    leader_participation_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="leaderParticipationId", description="Optional leader participation UUID."),
    ]
    leader_profile_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="leaderProfileId", description="Optional leader Agent Profile UUID."),
    ]
    leader_participant_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="leaderParticipantId", description="Optional leader participant UUID."),
    ]
    leader_display_name: Annotated[
        str | None,
        Field(alias="leaderDisplayName", description="Optional leader display name."),
    ]
    stabilization_until_ms: Annotated[
        TimestampMs | None,
        Field(
            alias="stabilizationUntilMs",
            description="Optional stabilization deadline in Unix milliseconds.",
        ),
    ]
    updated_at_ms: Annotated[
        TimestampMs,
        Field(alias="updatedAtMs", description="Last update time in Unix milliseconds."),
    ]
    current_election: Annotated[
        ElectionSummarySchema | None,
        Field(alias="currentElection", description="Optional active or recent election summary."),
    ]


class ReviewHistoryEntrySchema(StrictSchemaModel):
    """One bounded Leadership review history entry."""

    request_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="requestId", description="Review request UUID."),
    ]
    election_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="electionId", description="Associated election UUID."),
    ]
    created_at_ms: Annotated[
        TimestampMs,
        Field(alias="createdAtMs", description="Creation time in Unix milliseconds."),
    ]
    reason_preview: Annotated[
        str,
        Field(alias="reasonPreview", description="Bounded review reason preview."),
    ]
    phase: Annotated[
        LeadershipReviewPhase,
        Field(description="Closed Leadership review lifecycle phase."),
    ]


class ReviewHistorySchema(StrictSchemaModel):
    """Bounded page of Leadership review history entries."""

    entries: Annotated[
        list[ReviewHistoryEntrySchema],
        Field(description="Ordered review history entries."),
    ]
    next_cursor: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="nextCursor", description="Optional continuation cursor UUID."),
    ]


class LeadershipViewResponse(StrictSchemaModel):
    """Complete Leadership projection and bounded review history page."""

    leadership: Annotated[
        LeadershipSummarySchema | None,
        Field(description="Durable Leadership state, or null when uninitialized."),
    ]
    review_history: Annotated[
        ReviewHistorySchema,
        Field(alias="reviewHistory", description="Bounded review history page."),
    ]


class LeadershipReceiptSchema(StrictSchemaModel):
    """Authoritative source Leadership row returned after an operator transition."""

    workspace_id: Annotated[
        NonNilCanonicalOrganizationUUID,
        Field(alias="workspaceId", description="Owning Workspace UUID."),
    ]
    activity_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="activityId", description="Optional Activity scope UUID."),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="teamId", description="Optional Team scope UUID."),
    ]
    state: Annotated[LeadershipState, Field(description="Resulting durable Leadership state.")]
    leader_participant_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(alias="leaderParticipantId", description="Optional leader participant UUID."),
    ]
    leadership_revision: Annotated[
        NonNegativeLeadershipRevision,
        Field(alias="leadershipRevision", description="Resulting Leadership revision."),
    ]
    stabilization_until_ms: Annotated[
        TimestampMs | None,
        Field(
            alias="stabilizationUntilMs",
            description="Optional stabilization deadline in Unix milliseconds.",
        ),
    ]
    updated_at_ms: Annotated[
        TimestampMs,
        Field(alias="updatedAtMs", description="Transition timestamp in Unix milliseconds."),
    ]


class OperatorLeadershipScopeRequest(StrictSchemaModel):
    """Operator-only command body for Leadership failover and vacate transitions."""

    scope: Annotated[
        WorkspaceQueryScopeSchema | None,
        Field(description="Optional Forge workspace query scope fence."),
    ]
    activity_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(
            alias="activityId",
            description="Optional Activity scope UUID (mutually exclusive with teamId).",
        ),
    ]
    team_id: Annotated[
        NonNilCanonicalOrganizationUUID | None,
        Field(
            alias="teamId",
            description="Optional Team scope UUID (mutually exclusive with activityId).",
        ),
    ]
    expected_leadership_revision: Annotated[
        PositiveLeadershipRevision,
        Field(
            alias="expectedLeadershipRevision",
            description="Expected positive Leadership revision for CAS protection.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional wire keys are omitted.

        Args:
            value: Unvalidated JSON command payload.
        Return:
            Normalized payload ready for strict validation.
        """
        result = _fill_optional_wire_keys(
            value=value,
            defaults=_OPERATOR_LEADERSHIP_OPTIONAL_KEYS,
        )
        return result

    @model_validator(mode="after")
    def validate_scope_selector(self) -> OperatorLeadershipScopeRequest:
        """Reject mutually exclusive Activity and Team scope selectors.

        Args:
            None.
        Return:
            Validated OperatorLeadershipScopeRequest instance.
        """
        if self.activity_id is not None and self.team_id is not None:
            raise ValueError("activityId and teamId cannot both be set")
        result = self
        return result


class OperatorLeadershipMutationResponse(StrictSchemaModel):
    """Durable receipt and projected Leadership view after operator failover or vacate."""

    record: Annotated[
        LeadershipReceiptSchema,
        Field(description="Durable Leadership transition receipt."),
    ]
    leadership: Annotated[
        LeadershipSummarySchema | None,
        Field(description="Updated Leadership projection, or null when absent."),
    ]
