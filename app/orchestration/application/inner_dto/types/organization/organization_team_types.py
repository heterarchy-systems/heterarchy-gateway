"""Closed wire dictionaries owned by Team and Membership internal DTOs."""

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.autonomy.autonomy_scope_types import (
    WorkspaceQueryScopeDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_types import (
    PositiveTeamRevision,
    UnsignedTeamRevision,
)


class TeamSummaryDict(TypedDict, total=True, closed=True):
    """Complete camelCase Team summary dictionary."""

    teamId: str
    workspaceId: str
    name: str
    purpose: str
    state: str
    revision: UnsignedTeamRevision
    createdAtMs: TimestampMs
    updatedAtMs: TimestampMs
    formedAtMs: TimestampMs | None


class TeamPageResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Team page dictionary."""

    items: list[TeamSummaryDict]
    truncated: bool


class TeamMemberSummaryDict(TypedDict, total=True, closed=True):
    """Complete camelCase Team membership summary dictionary."""

    participationId: str
    profileId: str | None
    role: str | None
    state: str
    revision: UnsignedTeamRevision
    joinedAtMs: TimestampMs
    leftAtMs: TimestampMs | None


class TeamMemberPageResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Team membership page dictionary."""

    items: list[TeamMemberSummaryDict]
    truncated: bool


class TeamCreatorDict(TypedDict, total=True, closed=True):
    """Complete camelCase Team creator provenance dictionary."""

    key: str
    displayName: str
    participationId: str | None
    profileId: str | None
    participantId: str | None
    sessionId: str | None


class TeamRecordDict(TypedDict, total=True, closed=True):
    """Complete camelCase authoritative Team record dictionary."""

    teamId: str
    workspaceId: str
    name: str
    purpose: str
    state: str
    revision: UnsignedTeamRevision
    createdBy: TeamCreatorDict
    createdAtMs: TimestampMs
    updatedAtMs: TimestampMs
    formedAtMs: TimestampMs | None


class TeamMemberRecordDict(TypedDict, total=True, closed=True):
    """Complete camelCase durable Team membership record dictionary."""

    workspaceId: str
    teamId: str
    participationId: str
    profileId: str | None
    displayName: str | None
    role: str | None
    personaSkillId: str | None
    state: str
    revision: UnsignedTeamRevision
    joinedAtMs: TimestampMs
    leftAtMs: TimestampMs | None


class TeamMutationReceiptDict(TypedDict, total=True, closed=True):
    """Complete camelCase Team mutation receipt dictionary."""

    team: TeamRecordDict
    membership: TeamMemberRecordDict | None
    initialMembers: list[TeamMemberRecordDict]
    created: bool
    replayed: bool


class TeamRetireRequestDict(TypedDict, total=True, closed=True):
    """Complete camelCase Team retirement command dictionary."""

    scope: WorkspaceQueryScopeDict
    requestId: str
    teamId: str
    expectedTeamRevision: PositiveTeamRevision


class TeamMutationResponseDict(TypedDict, total=True, closed=True):
    """Complete camelCase Team mutation response dictionary."""

    scope: WorkspaceQueryScopeDict
    requestId: str
    teamId: str
    mutation: TeamMutationReceiptDict
