"""Closed wire dictionaries owned by the Forge Writer Lease DTOs."""

from typing import Literal
from uuid import UUID

from typing_extensions import TypedDict

from app.forge.application.inner_dto.types.forge_envelope_types import ForgeWorkspaceScopeDict
from app.forge.schema.types.forge_types import Int64, UInt64, WriterLeaseRevision
from app.shared.ingredient_element.forge.forge_enums import (
    WriterLeaseRecoveryActionEnum,
    WriterLeaseScopeKindEnum,
    WriterLeaseStateEnum,
    WriterLeaseStatusEnum,
)


class ForgeWriterLeaseGetPayloadDict(TypedDict, total=True, closed=True):
    """Exact writer_lease.get Source payload with a bounded first scope page."""

    scope: ForgeWorkspaceScopeDict
    writer_lease_id: str
    expected_revision: WriterLeaseRevision
    scope_offset: UInt64


class ForgeWriterLeaseScopeEntryDict(TypedDict, total=True, closed=True):
    """One exact Source Writer Lease scope entry."""

    kind: WriterLeaseScopeKindEnum
    path_base64: str


class ForgeWriterLeaseGetFoundResultDict(TypedDict, total=True, closed=True):
    """Complete found Source projection for one Writer Lease."""

    found: Literal[True]
    scope: ForgeWorkspaceScopeDict
    writer_lease_id: UUID
    workspace_id: UUID
    activity_id: UUID
    owner_activity_id: UUID
    agent_id: UUID
    session_id: UUID | None
    owner_session_id: UUID | None
    revision: WriterLeaseRevision
    state: WriterLeaseStateEnum
    observed_at_ms: Int64
    status: WriterLeaseStatusEnum
    blocking_reason: Literal["expired_writer_lease"] | None
    recovery_action: WriterLeaseRecoveryActionEnum
    acquired_at_ms: Int64
    updated_at_ms: Int64
    lease_until_ms: Int64
    scopes: list[ForgeWriterLeaseScopeEntryDict]
    total_scope_count: UInt64
    scope_offset: UInt64
    next_scope_offset: UInt64 | None
    scope_page_limit: UInt64


class ForgeWriterLeaseGetMissingResultDict(TypedDict, total=True, closed=True):
    """Explicit Writer Lease miss returned by Forge."""

    found: Literal[False]


type ForgeWriterLeaseGetResultDict = (
    ForgeWriterLeaseGetFoundResultDict | ForgeWriterLeaseGetMissingResultDict
)
