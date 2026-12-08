"""Typed request and response DTOs for Orchestration DAG-run event operations."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from pydantic import TypeAdapter

from app.orchestration.application.inner_dto.dag_run.dag_run_state_inner_dto import (
    DagRunConvergenceGateDto,
    DagRunDto,
    DagRunEventDto,
)
from app.orchestration.application.inner_dto.types.dag_run.dag_run_event_types import (
    AbortDagRunRequestDict,
    ConvergeDagRunRequestDict,
    ConvergeDagRunResponseDict,
    CreateDagRunPanelRequestDict,
    DagRunEventsPageResponseDict,
    PostDagRunEventRequestDict,
    PostDagRunEventResponseDict,
    RecordDagRunVerdictRequestDict,
    SettleDagRunRequestDict,
)
from app.orchestration.schema.types.dag_run_types import DagRunVerdictOutcomeInput
from app.orchestration.schema.types.orchestration_types import UInt32, UInt64
from app.shared.filter_module.orchestration_filter import (
    ConvergeDagRunOptionalFilter,
    PostDagRunEventOptionalFilter,
    RecordDagRunVerdictOptionalFilter,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import DagRunConvergenceTargetEnum

_POST_DAG_RUN_EVENT_REQUEST_ADAPTER = TypeAdapter(PostDagRunEventRequestDict)
_RECORD_DAG_RUN_VERDICT_REQUEST_ADAPTER = TypeAdapter(RecordDagRunVerdictRequestDict)
_CONVERGE_DAG_RUN_REQUEST_ADAPTER = TypeAdapter(ConvergeDagRunRequestDict)


@dataclass(frozen=True, slots=True, kw_only=True)
class PostDagRunEventCommandDto:
    """Immutable command to post a structured DAG-run event."""

    event_id: UUID
    author_member_id: UUID | None
    body: str

    def to_dict(self) -> PostDagRunEventRequestDict:
        """Serialize event command with source omission semantics.

        Args:
            None.
        Return:
            Source-shaped typed event post request.
        """
        base = PostDagRunEventRequestDict(
            eventId=str(self.event_id),
            body=self.body,
        )
        optional_fields = PostDagRunEventOptionalFilter(
            author_member_id=self.author_member_id,
        ).to_body()
        result = _POST_DAG_RUN_EVENT_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateDagRunPanelCommandDto:
    """Immutable command to create a verification panel."""

    request_id: UUID
    author_member_ids: tuple[UUID, ...]
    verifier_member_ids: tuple[UUID, ...]
    required_quorum: UInt32

    def to_dict(self) -> CreateDagRunPanelRequestDict:
        """Serialize the complete typed panel request.

        Args:
            None.
        Return:
            Source-shaped typed verification panel request.
        """
        result = CreateDagRunPanelRequestDict(
            requestId=str(self.request_id),
            authorMemberIds=[str(member_id) for member_id in self.author_member_ids],
            verifierMemberIds=[str(member_id) for member_id in self.verifier_member_ids],
            requiredQuorum=self.required_quorum,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class RecordDagRunVerdictCommandDto:
    """Immutable command to record a DAG-run verifier verdict."""

    request_id: UUID
    panel_id: UUID | None
    verifier_member_id: UUID
    outcome: DagRunVerdictOutcomeInput
    reviewed_diff_digest_hex: str
    rationale: str

    def to_dict(self) -> RecordDagRunVerdictRequestDict:
        """Serialize the verdict request with its optional panel identity.

        Args:
            None.
        Return:
            Source-shaped typed verdict request.
        """
        base = RecordDagRunVerdictRequestDict(
            requestId=str(self.request_id),
            verifierMemberId=str(self.verifier_member_id),
            outcome=self.outcome,
            reviewedDiffDigestHex=self.reviewed_diff_digest_hex,
            rationale=self.rationale,
        )
        optional_fields = RecordDagRunVerdictOptionalFilter(panel_id=self.panel_id).to_body()
        result = _RECORD_DAG_RUN_VERDICT_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ConvergeDagRunCommandDto:
    """Immutable command to converge a DAG run."""

    request_id: UUID
    converged_commit_oid: str
    converged_tree_blake3_hex: str
    converged_diff_digest_hex: str
    target_state: DagRunConvergenceTargetEnum | None
    stage_candidate_only: bool

    def to_dict(self) -> ConvergeDagRunRequestDict:
        """Serialize convergence request and omit absent target state.

        Args:
            None.
        Return:
            Source-shaped typed convergence request.
        """
        base = ConvergeDagRunRequestDict(
            requestId=str(self.request_id),
            convergedCommitOid=self.converged_commit_oid,
            convergedTreeBlake3Hex=self.converged_tree_blake3_hex,
            convergedDiffDigestHex=self.converged_diff_digest_hex,
            stageCandidateOnly=self.stage_candidate_only,
        )
        optional_fields = ConvergeDagRunOptionalFilter(target_state=self.target_state).to_body()
        result = _CONVERGE_DAG_RUN_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class SettleDagRunCommandDto:
    """Immutable command to settle a staged DAG run."""

    request_id: UUID

    def to_dict(self) -> SettleDagRunRequestDict:
        """Serialize the complete typed settlement request.

        Args:
            None.
        Return:
            Source-shaped typed settlement request.
        """
        result = SettleDagRunRequestDict(requestId=str(self.request_id))
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class AbortDagRunCommandDto:
    """Immutable command for an explicit empty-body abort operation."""

    def to_dict(self) -> AbortDagRunRequestDict:
        """Serialize the empty typed abort request body.

        Args:
            None.
        Return:
            Source-shaped empty abort request.
        """
        result = AbortDagRunRequestDict()
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class PostDagRunEventResponseDto:
    """Immutable result of posting a structured DAG-run event."""

    event: DagRunEventDto
    woken_member_ids: tuple[UUID, ...]
    coalesced_wake_member_ids: tuple[UUID, ...]
    replayed: bool

    def to_dict(self) -> PostDagRunEventResponseDict:
        """Serialize typed event post outcome.

        Args:
            None.
        Return:
            Complete typed event post response.
        """
        result = PostDagRunEventResponseDict(
            event=self.event.to_dict(),
            wokenMemberIds=list(self.woken_member_ids),
            coalescedWakeMemberIds=list(self.coalesced_wake_member_ids),
            replayed=self.replayed,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagRunEventsPageResponseDto:
    """Immutable bounded page of structured DAG-run events."""

    events: tuple[DagRunEventDto, ...]
    next_after_seq: UInt64 | None
    has_more: bool

    def to_dict(self) -> DagRunEventsPageResponseDict:
        """Serialize the complete typed events page.

        Args:
            None.
        Return:
            Complete typed DAG-run events page.
        """
        result = DagRunEventsPageResponseDict(
            events=[event.to_dict() for event in self.events],
            nextAfterSeq=self.next_after_seq,
            hasMore=self.has_more,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ConvergeDagRunResponseDto:
    """Immutable convergence or settlement response."""

    run: DagRunDto
    settled: bool
    gate: DagRunConvergenceGateDto | None

    def to_dict(self) -> ConvergeDagRunResponseDict:
        """Serialize convergence run and optional quorum gate.

        Args:
            None.
        Return:
            Complete typed convergence response.
        """
        gate = self.gate.to_dict() if self.gate is not None else None
        result = ConvergeDagRunResponseDict(
            run=self.run.to_dict(),
            settled=self.settled,
            gate=gate,
        )
        return result
