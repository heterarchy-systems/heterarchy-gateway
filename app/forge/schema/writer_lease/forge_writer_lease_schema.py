"""Strict Forge Writer Lease readback schema contracts."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from app.forge.schema.envelope.forge_envelope_schema import (
    ForgeCommandRequest,
    ForgeSuccessEnvelope,
    ForgeWorkspaceScope,
)
from app.forge.schema.types.forge_types import (
    ForgeUUID,
    Int64,
    UInt64,
    WriterLeaseRecoveryAction,
    WriterLeaseRevision,
    WriterLeaseScopeKind,
    WriterLeaseState,
    WriterLeaseStatus,
    validate_found_boolean,
)
from app.shared.base_schema import StrictRootSchemaModel, StrictSchemaModel
from app.shared.ingredient_element.forge.forge_enums import ForgeCommandOpEnum
from app.shared.types.base_types import JsonValue


class ForgeWriterLeaseGetPayload(StrictSchemaModel):
    """Strict identity and revision fence for one Writer Lease lookup."""

    scope: Annotated[
        ForgeWorkspaceScope,
        Field(description="Revision-pinned Forge Workspace scope."),
    ]
    writer_lease_id: Annotated[ForgeUUID, Field(description="Exact Writer Lease identity.")]
    expected_revision: Annotated[
        WriterLeaseRevision,
        Field(description="Expected Writer Lease revision required for readback."),
    ]


class ForgeWriterLeaseScopeEntry(StrictSchemaModel):
    """One path entry in the bounded Source Writer Lease scope page."""

    kind: Annotated[WriterLeaseScopeKind, Field(description="Writer Lease path-scope kind.")]
    path_base64: Annotated[
        str,
        Field(description="URL-safe base64 path bytes from the Forge projection."),
    ]


class _ForgeWriterLeaseGetResultBase(StrictSchemaModel):
    """Require a real JSON boolean before the found discriminator is matched."""

    @model_validator(mode="before")
    @classmethod
    def check_found_boolean(cls, value: JsonValue) -> JsonValue:
        """Reject integer aliases for the Source found discriminator.

        Args:
            value: Unvalidated Source result JSON value.
        Return:
            Unmodified input with a verified boolean discriminator.
        """
        result = validate_found_boolean(value=value, resource="Writer Lease")
        return result


class ForgeWriterLeaseGetFoundResult(_ForgeWriterLeaseGetResultBase):
    """Exact Source Writer Lease projection when the requested lease exists."""

    found: Annotated[Literal[True], Field(description="Forge found the requested lease.")]
    scope: Annotated[ForgeWorkspaceScope, Field(description="Resolved Forge Workspace scope.")]
    writer_lease_id: Annotated[ForgeUUID, Field(description="Writer Lease identity.")]
    workspace_id: Annotated[ForgeUUID, Field(description="Owning Workspace identity.")]
    activity_id: Annotated[ForgeUUID, Field(description="Owning Activity identity.")]
    owner_activity_id: Annotated[
        ForgeUUID,
        Field(description="Source lease-owner Activity identity, equal to activity_id."),
    ]
    agent_id: Annotated[ForgeUUID, Field(description="Native Agent identity owning the lease.")]
    session_id: Annotated[
        ForgeUUID | None,
        Field(description="Current Source Agent session identity, explicitly null if absent."),
    ]
    owner_session_id: Annotated[
        ForgeUUID | None,
        Field(description="Source lease-owner session identity, explicitly null if absent."),
    ]
    revision: Annotated[WriterLeaseRevision, Field(description="Current Writer Lease revision.")]
    state: Annotated[WriterLeaseState, Field(description="Durable Writer Lease lifecycle state.")]
    observed_at_ms: Annotated[
        Int64,
        Field(description="Source observation time in Unix milliseconds."),
    ]
    status: Annotated[
        WriterLeaseStatus,
        Field(description="Source derived lease status at observed_at_ms."),
    ]
    blocking_reason: Annotated[
        Literal["expired_writer_lease"] | None,
        Field(description="Recovery blocker, explicitly null when absent."),
    ]
    recovery_action: Annotated[
        WriterLeaseRecoveryAction,
        Field(description="Source recovery action for this lease status."),
    ]
    acquired_at_ms: Annotated[
        Int64,
        Field(description="Writer Lease acquisition time in Unix milliseconds."),
    ]
    updated_at_ms: Annotated[
        Int64,
        Field(description="Writer Lease update time in Unix milliseconds."),
    ]
    lease_until_ms: Annotated[
        Int64,
        Field(description="Observed Writer Lease expiry in Unix milliseconds."),
    ]
    scopes: Annotated[
        list[ForgeWriterLeaseScopeEntry],
        Field(description="Bounded page of Writer Lease path scopes."),
    ]
    total_scope_count: Annotated[
        UInt64,
        Field(description="Total number of stored Writer Lease scopes."),
    ]
    scope_offset: Annotated[UInt64, Field(description="Offset of the returned scope page.")]
    next_scope_offset: Annotated[
        UInt64 | None,
        Field(description="Next scope page offset, explicitly null when complete."),
    ]
    scope_page_limit: Annotated[
        UInt64,
        Field(description="Maximum entries returned in this scope page.", gt=0),
    ]


class ForgeWriterLeaseGetMissingResult(_ForgeWriterLeaseGetResultBase):
    """Explicit Source miss for the exact Writer Lease identity."""

    found: Annotated[Literal[False], Field(description="Forge did not find the requested lease.")]


type ForgeWriterLeaseGetResultUnion = Annotated[
    ForgeWriterLeaseGetFoundResult | ForgeWriterLeaseGetMissingResult,
    Field(discriminator="found", description="Writer Lease presence result."),
]


class ForgeWriterLeaseGetResult(StrictRootSchemaModel[ForgeWriterLeaseGetResultUnion]):
    """Tagged found-or-missing result returned by writer_lease.get."""


class ForgeWriterLeaseGetRequest(ForgeCommandRequest[ForgeWriterLeaseGetPayload]):
    """Versioned writer_lease.get command request."""

    op: Annotated[
        Literal[ForgeCommandOpEnum.WRITER_LEASE_GET],
        Field(description="This route executes writer_lease.get."),
    ]


class ForgeWriterLeaseGetResponse(ForgeSuccessEnvelope[ForgeWriterLeaseGetResult]):
    """Successful writer_lease.get response envelope."""
