"""Immutable payload and result DTO mappings for writer_lease.get."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from app.forge.application.inner_dto.forge_envelope_dto import ForgeWorkspaceScopeDto
from app.forge.application.inner_dto.types.forge_writer_lease_types import (
    ForgeWriterLeaseGetFoundResultDict,
    ForgeWriterLeaseGetMissingResultDict,
    ForgeWriterLeaseGetPayloadDict,
    ForgeWriterLeaseGetResultDict,
    ForgeWriterLeaseScopeEntryDict,
)
from app.forge.schema.types.forge_types import (
    Int64,
    UInt64,
    WriterLeaseRevision,
)
from app.forge.schema.writer_lease.forge_writer_lease_schema import (
    ForgeWriterLeaseGetFoundResult,
    ForgeWriterLeaseGetPayload,
    ForgeWriterLeaseScopeEntry,
)
from app.shared.ingredient_element.forge.forge_enums import (
    WriterLeaseRecoveryActionEnum,
    WriterLeaseScopeKindEnum,
    WriterLeaseStateEnum,
    WriterLeaseStatusEnum,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeWriterLeaseGetCommandDto:
    """Immutable writer_lease.get payload with Source's scope page fixed at zero."""

    scope: ForgeWorkspaceScopeDto
    writer_lease_id: UUID
    expected_revision: WriterLeaseRevision

    @classmethod
    def from_payload(
        cls,
        payload: ForgeWriterLeaseGetPayload,
        scope: ForgeWorkspaceScopeDto,
    ) -> ForgeWriterLeaseGetCommandDto:
        """Build the typed command payload from the validated public request.

        Args:
            payload: Strict writer_lease.get public payload.
            scope: Serialized Source Workspace scope.
        Return:
            Immutable command DTO with the bounded first-page offset.
        """
        result = cls(
            scope=scope,
            writer_lease_id=payload.writer_lease_id,
            expected_revision=payload.expected_revision,
        )
        return result

    def to_dict(self) -> ForgeWriterLeaseGetPayloadDict:
        """Serialize the exact Source payload and request only the first scope page.

        Args:
            None.
        Return:
            Closed writer_lease.get Source payload dictionary.
        """
        result: ForgeWriterLeaseGetPayloadDict = ForgeWriterLeaseGetPayloadDict(
            scope=self.scope.to_dict(),
            writer_lease_id=str(self.writer_lease_id),
            expected_revision=self.expected_revision,
            scope_offset=0,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeWriterLeaseScopeEntryDto:
    """Immutable one-entry Writer Lease scope projection."""

    kind: WriterLeaseScopeKindEnum
    path_base64: str

    @classmethod
    def from_schema(
        cls,
        entry: ForgeWriterLeaseScopeEntry,
    ) -> ForgeWriterLeaseScopeEntryDto:
        """Capture one validated Source scope entry.

        Args:
            entry: Validated Source Writer Lease scope entry.
        Return:
            Immutable scope entry DTO.
        """
        result = cls(kind=WriterLeaseScopeKindEnum(entry.kind), path_base64=entry.path_base64)
        return result

    def to_dict(self) -> ForgeWriterLeaseScopeEntryDict:
        """Serialize the exact Source scope entry fields.

        Args:
            None.
        Return:
            Closed Writer Lease scope entry dictionary.
        """
        result: ForgeWriterLeaseScopeEntryDict = ForgeWriterLeaseScopeEntryDict(
            kind=self.kind,
            path_base64=self.path_base64,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeWriterLeaseGetFoundResultDto:
    """Immutable mapping of the found Source Writer Lease projection."""

    scope: ForgeWorkspaceScopeDto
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
    scopes: tuple[ForgeWriterLeaseScopeEntryDto, ...]
    total_scope_count: UInt64
    scope_offset: UInt64
    next_scope_offset: UInt64 | None
    scope_page_limit: UInt64

    @classmethod
    def from_schema(
        cls,
        response: ForgeWriterLeaseGetFoundResult,
        scope: ForgeWorkspaceScopeDto,
    ) -> ForgeWriterLeaseGetFoundResultDto:
        """Capture a validated found projection and its exact Source scope.

        Args:
            response: Validated Source found result.
            scope: Serialized Workspace scope from the Source projection.
        Return:
            Immutable Writer Lease result DTO.
        """
        scopes = tuple(
            ForgeWriterLeaseScopeEntryDto.from_schema(entry=entry) for entry in response.scopes
        )
        result = cls(
            scope=scope,
            writer_lease_id=response.writer_lease_id,
            workspace_id=response.workspace_id,
            activity_id=response.activity_id,
            owner_activity_id=response.owner_activity_id,
            agent_id=response.agent_id,
            session_id=response.session_id,
            owner_session_id=response.owner_session_id,
            revision=response.revision,
            state=WriterLeaseStateEnum(response.state),
            observed_at_ms=response.observed_at_ms,
            status=WriterLeaseStatusEnum(response.status),
            blocking_reason=response.blocking_reason,
            recovery_action=WriterLeaseRecoveryActionEnum(response.recovery_action),
            acquired_at_ms=response.acquired_at_ms,
            updated_at_ms=response.updated_at_ms,
            lease_until_ms=response.lease_until_ms,
            scopes=scopes,
            total_scope_count=response.total_scope_count,
            scope_offset=response.scope_offset,
            next_scope_offset=response.next_scope_offset,
            scope_page_limit=response.scope_page_limit,
        )
        return result

    def to_dict(self) -> ForgeWriterLeaseGetFoundResultDict:
        """Serialize the complete found Source projection without synthetic fields.

        Args:
            None.
        Return:
            Closed found Writer Lease result dictionary.
        """
        result: ForgeWriterLeaseGetFoundResultDict = ForgeWriterLeaseGetFoundResultDict(
            found=True,
            scope=self.scope.to_dict(),
            writer_lease_id=self.writer_lease_id,
            workspace_id=self.workspace_id,
            activity_id=self.activity_id,
            owner_activity_id=self.owner_activity_id,
            agent_id=self.agent_id,
            session_id=self.session_id,
            owner_session_id=self.owner_session_id,
            revision=self.revision,
            state=self.state,
            observed_at_ms=self.observed_at_ms,
            status=self.status,
            blocking_reason=self.blocking_reason,
            recovery_action=self.recovery_action,
            acquired_at_ms=self.acquired_at_ms,
            updated_at_ms=self.updated_at_ms,
            lease_until_ms=self.lease_until_ms,
            scopes=[entry.to_dict() for entry in self.scopes],
            total_scope_count=self.total_scope_count,
            scope_offset=self.scope_offset,
            next_scope_offset=self.next_scope_offset,
            scope_page_limit=self.scope_page_limit,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeWriterLeaseGetMissingResultDto:
    """Explicit missing Writer Lease result from Forge."""

    def to_dict(self) -> ForgeWriterLeaseGetMissingResultDict:
        """Serialize Source's explicit found=false result.

        Args:
            None.
        Return:
            Closed missing Writer Lease result dictionary.
        """
        result: ForgeWriterLeaseGetMissingResultDict = ForgeWriterLeaseGetMissingResultDict(
            found=False
        )
        return result


def writer_lease_get_result_dict(
    response: ForgeWriterLeaseGetFoundResult,
    scope: ForgeWorkspaceScopeDto,
) -> ForgeWriterLeaseGetResultDict:
    """Convert one validated found Source result to its closed DTO dictionary.

    Args:
        response: Validated Source found projection.
        scope: Serialized Workspace scope from the Source projection.
    Return:
        Closed found Writer Lease result dictionary.
    """
    result = ForgeWriterLeaseGetFoundResultDto.from_schema(
        response=response,
        scope=scope,
    ).to_dict()
    return result
