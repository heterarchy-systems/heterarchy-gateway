"""Strict schemas for Orchestration DAG-run structured event and settlement contracts."""

from functools import partial
from typing import Annotated

from pydantic import AfterValidator, Field, JsonValue, model_validator

from app.orchestration.application.inner_dto.dag_run.dag_run_event_inner_dto import (
    AbortDagRunCommandDto,
    PostDagRunEventCommandDto,
    SettleDagRunCommandDto,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_state_schema import (
    DagRunConvergenceGateSchema,
    DagRunEventSchema,
    DagRunSchema,
)
from app.orchestration.schema.types.dag_run_types import (
    NonNilDagRunUUID,
)
from app.orchestration.schema.types.orchestration_types import UInt64
from app.shared.base_schema import StrictSchemaModel
from app.shared.types.wire_scalar_types import (
    WireUUID,
    fill_optional_wire_keys,
    require_non_blank_str,
)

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
        result = fill_optional_wire_keys(
            value=value,
            defaults=(("authorMemberId", None),),
        )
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
        result = fill_optional_wire_keys(
            value=value,
            defaults=(("nextAfterSeq", None),),
        )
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
        result = fill_optional_wire_keys(
            value=value,
            defaults=(("gate", None),),
        )
        return result
