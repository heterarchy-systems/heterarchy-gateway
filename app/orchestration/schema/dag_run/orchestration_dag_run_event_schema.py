"""Strict schemas for Orchestration DAG-run structured event and convergence contracts."""

from functools import partial
from typing import Annotated, Self

from pydantic import AfterValidator, Field, JsonValue, model_validator

from app.orchestration.application.inner_dto.dag_run.dag_run_event_inner_dto import (
    AbortDagRunCommandDto,
    ConvergeDagRunCommandDto,
    CreateDagRunPanelCommandDto,
    PostDagRunEventCommandDto,
    RecordDagRunVerdictCommandDto,
    SettleDagRunCommandDto,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_state_schema import (
    DagRunConvergenceGateSchema,
    DagRunEventSchema,
    DagRunSchema,
)
from app.orchestration.schema.types.dag_run_types import (
    DagRunCommitOid,
    DagRunConvergenceTargetInput,
    DagRunVerdictOutcomeInput,
    NonNilDagRunUUID,
    NonZeroDigestHex,
)
from app.orchestration.schema.types.orchestration_types import UInt32, UInt64
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.dag_run_enums import DagRunConvergenceTargetEnum
from app.shared.types.wire_scalar_types import WireUUID, require_non_blank_str

type _NonBlankDagRunText = Annotated[
    str,
    AfterValidator(partial(require_non_blank_str, label="DAG-run text fields")),
]


class PostDagRunEventRequest(StrictSchemaModel):
    """Append one structured event to a DAG-run event log."""

    event_id: Annotated[
        NonNilDagRunUUID,
        Field(description="Client-selected event UUID.", alias="eventId"),
    ]
    author_member_id: Annotated[
        NonNilDagRunUUID | None,
        Field(
            description="Optional author member UUID; null selects the SYSTEM author.",
            alias="authorMemberId",
        ),
    ]
    body: Annotated[
        _NonBlankDagRunText,
        Field(description="Nonblank structured event body."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional authorMemberId is omitted.

        Args:
            value: Unvalidated event post JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        normalized.setdefault("authorMemberId", None)
        result: JsonValue = normalized
        return result

    def to_inner_dto(self) -> PostDagRunEventCommandDto:
        """Build the immutable event post command.

        Args:
            None.
        Return:
            Typed event post command DTO.
        """
        result = PostDagRunEventCommandDto(
            event_id=self.event_id,
            author_member_id=self.author_member_id,
            body=self.body,
        )
        return result


class CreateDagRunVerificationPanelRequest(StrictSchemaModel):
    """Create a lineage-separated verification panel."""

    request_id: Annotated[
        NonNilDagRunUUID,
        Field(description="Idempotency request UUID.", alias="requestId"),
    ]
    author_member_ids: Annotated[
        list[NonNilDagRunUUID],
        Field(description="Panel author member UUIDs.", min_length=1, alias="authorMemberIds"),
    ]
    verifier_member_ids: Annotated[
        list[NonNilDagRunUUID],
        Field(
            description="Independent verifier member UUIDs.",
            min_length=1,
            alias="verifierMemberIds",
        ),
    ]
    required_quorum: Annotated[
        UInt32,
        Field(description="Required accepted verifier quorum.", ge=1, alias="requiredQuorum"),
    ]

    def to_inner_dto(self) -> CreateDagRunPanelCommandDto:
        """Build the immutable panel creation command.

        Args:
            None.
        Return:
            Typed panel creation command DTO.
        """
        result = CreateDagRunPanelCommandDto(
            request_id=self.request_id,
            author_member_ids=tuple(self.author_member_ids),
            verifier_member_ids=tuple(self.verifier_member_ids),
            required_quorum=self.required_quorum,
        )
        return result


class RecordDagRunVerdictRequest(StrictSchemaModel):
    """Record an immutable diff-digest-bound verifier verdict."""

    request_id: Annotated[
        NonNilDagRunUUID,
        Field(description="Idempotency request UUID.", alias="requestId"),
    ]
    panel_id: Annotated[
        NonNilDagRunUUID | None,
        Field(description="Optional verification panel UUID.", alias="panelId"),
    ]
    verifier_member_id: Annotated[
        NonNilDagRunUUID,
        Field(description="Submitting verifier member UUID.", alias="verifierMemberId"),
    ]
    outcome: Annotated[
        DagRunVerdictOutcomeInput,
        Field(description="Source-accepted verifier outcome."),
    ]
    reviewed_diff_digest_hex: Annotated[
        NonZeroDigestHex,
        Field(
            description="Nonzero lowercase SHA-256 digest reviewed.",
            alias="reviewedDiffDigestHex",
        ),
    ]
    rationale: Annotated[
        _NonBlankDagRunText,
        Field(description="Nonblank verifier rationale."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional panelId is omitted.

        Args:
            value: Unvalidated verdict JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        normalized.setdefault("panelId", None)
        result: JsonValue = normalized
        return result

    def to_inner_dto(self) -> RecordDagRunVerdictCommandDto:
        """Build the immutable verdict command.

        Args:
            None.
        Return:
            Typed verdict command DTO.
        """
        result = RecordDagRunVerdictCommandDto(
            request_id=self.request_id,
            panel_id=self.panel_id,
            verifier_member_id=self.verifier_member_id,
            outcome=self.outcome,
            reviewed_diff_digest_hex=self.reviewed_diff_digest_hex,
            rationale=self.rationale,
        )
        return result


class ConvergeDagRunRequest(StrictSchemaModel):
    """Stage a DAG-run candidate and optionally attempt quorum settlement."""

    request_id: Annotated[
        NonNilDagRunUUID,
        Field(description="Idempotency request UUID.", alias="requestId"),
    ]
    converged_commit_oid: Annotated[
        DagRunCommitOid,
        Field(
            description="Git commit OID with 40 to 64 ASCII hex characters.",
            alias="convergedCommitOid",
        ),
    ]
    converged_tree_blake3_hex: Annotated[
        NonZeroDigestHex,
        Field(description="Nonzero lowercase tree SHA-256 digest.", alias="convergedTreeBlake3Hex"),
    ]
    converged_diff_digest_hex: Annotated[
        NonZeroDigestHex,
        Field(description="Nonzero lowercase diff SHA-256 digest.", alias="convergedDiffDigestHex"),
    ]
    target_state: Annotated[
        DagRunConvergenceTargetInput | None,
        Field(description="Optional source-supported target state.", alias="targetState"),
    ]
    stage_candidate_only: Annotated[
        bool,
        Field(
            description="Stage the candidate without attempting settlement.",
            alias="stageCandidateOnly",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults when optional targetState or stageCandidateOnly is omitted.

        Args:
            value: Unvalidated convergence JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        normalized.setdefault("targetState", None)
        result: JsonValue = normalized
        return result

    @model_validator(mode="after")
    def validate_candidate_target(self) -> Self:
        """Reject the source-invalid candidate-only settled target combination.

        Args:
            None.
        Return:
            Validated convergence request.
        """
        if self.stage_candidate_only and self.target_state == DagRunConvergenceTargetEnum.SETTLED:
            raise ValueError("Candidate-only convergence cannot target SETTLED")
        result = self
        return result

    def to_inner_dto(self) -> ConvergeDagRunCommandDto:
        """Build the immutable convergence command.

        Args:
            None.
        Return:
            Typed convergence command DTO.
        """
        target_state = (
            DagRunConvergenceTargetEnum(self.target_state)
            if self.target_state is not None
            else None
        )
        result = ConvergeDagRunCommandDto(
            request_id=self.request_id,
            converged_commit_oid=self.converged_commit_oid,
            converged_tree_blake3_hex=self.converged_tree_blake3_hex,
            converged_diff_digest_hex=self.converged_diff_digest_hex,
            target_state=target_state,
            stage_candidate_only=self.stage_candidate_only,
        )
        return result


class SettleDagRunRequest(StrictSchemaModel):
    """Explicitly settle a candidate-ready DAG run."""

    request_id: Annotated[
        NonNilDagRunUUID,
        Field(description="Idempotency request UUID.", alias="requestId"),
    ]

    def to_inner_dto(self) -> SettleDagRunCommandDto:
        """Build the immutable settlement command.

        Args:
            None.
        Return:
            Typed settlement command DTO.
        """
        result = SettleDagRunCommandDto(request_id=self.request_id)
        return result


class AbortDagRunRequest(StrictSchemaModel):
    """Explicit empty body for aborting a DAG run."""

    def to_inner_dto(self) -> AbortDagRunCommandDto:
        """Build the immutable empty abort command.

        Args:
            None.
        Return:
            Typed abort command DTO.
        """
        result = AbortDagRunCommandDto()
        return result


class PostDagRunEventResponse(StrictSchemaModel):
    """Event post result and member wakeup effects."""

    event: Annotated[DagRunEventSchema, Field(description="Posted structured DAG-run event.")]
    woken_member_ids: Annotated[
        list[WireUUID],
        Field(description="Member UUIDs woken by the event.", alias="wokenMemberIds"),
    ]
    coalesced_wake_member_ids: Annotated[
        list[WireUUID],
        Field(
            description="Member UUIDs with coalesced wakeups.",
            alias="coalescedWakeMemberIds",
        ),
    ]
    replayed: Annotated[bool, Field(description="Whether the source replayed an earlier result.")]


class DagRunEventsPageResponse(StrictSchemaModel):
    """Incremental page of ordered structured DAG-run events."""

    events: Annotated[list[DagRunEventSchema], Field(description="Ordered DAG-run events.")]
    next_after_seq: Annotated[
        UInt64 | None,
        Field(description="Nullable next page cursor.", alias="nextAfterSeq"),
    ]
    has_more: Annotated[
        bool, Field(description="Whether another page is available.", alias="hasMore")
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional nextAfterSeq is omitted.

        Args:
            value: Unvalidated events page JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        normalized.setdefault("nextAfterSeq", None)
        result: JsonValue = normalized
        return result


class ConvergeDagRunResponse(StrictSchemaModel):
    """Convergence or settlement result with an optional quorum gate."""

    run: Annotated[DagRunSchema, Field(description="Updated canonical DAG run.")]
    settled: Annotated[bool, Field(description="Whether the source settled the run.")]
    gate: Annotated[
        DagRunConvergenceGateSchema | None,
        Field(description="Optional verified quorum gate."),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit None when optional gate is omitted.

        Args:
            value: Unvalidated convergence response JSON payload.
        Return:
            Normalized payload ready for strict validation.
        """
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        normalized.setdefault("gate", None)
        result: JsonValue = normalized
        return result
