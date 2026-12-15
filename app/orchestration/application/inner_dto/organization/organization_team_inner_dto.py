"""Immutable DTOs for Orchestration Team and Membership operations."""

from dataclasses import dataclass
from uuid import UUID

from app.orchestration.application.inner_dto.autonomy.autonomy_scope_inner_dto import (
    WorkspaceQueryScopeDto,
)
from app.orchestration.application.inner_dto.types.organization.organization_team_types import (
    TeamCreatorDict,
    TeamMemberPageResponseDict,
    TeamMemberRecordDict,
    TeamMemberSummaryDict,
    TeamMutationReceiptDict,
    TeamMutationResponseDict,
    TeamPageResponseDict,
    TeamRecordDict,
    TeamRetireRequestDict,
    TeamSummaryDict,
)
from app.orchestration.schema.types.orchestration_types import TimestampMs
from app.orchestration.schema.types.organization_types import (
    PositiveTeamRevision,
    UnsignedTeamRevision,
)
from app.shared.ingredient_element.orchestration.organization_enums import (
    TeamMembershipStateEnum,
    TeamStateEnum,
)


def _optional_uuid(value: UUID | None) -> str | None:
    result = str(value) if value is not None else None
    return result


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamSummaryDto:
    """Immutable bounded Workspace Team summary."""

    team_id: UUID
    workspace_id: UUID
    name: str
    purpose: str
    state: TeamStateEnum
    revision: UnsignedTeamRevision
    created_at_ms: TimestampMs
    updated_at_ms: TimestampMs
    formed_at_ms: TimestampMs | None

    def to_dict(self) -> TeamSummaryDict:
        """Serialize the Team summary using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team summary dictionary.
        """
        result = TeamSummaryDict(
            teamId=str(self.team_id),
            workspaceId=str(self.workspace_id),
            name=self.name,
            purpose=self.purpose,
            state=self.state.value,
            revision=self.revision,
            createdAtMs=self.created_at_ms,
            updatedAtMs=self.updated_at_ms,
            formedAtMs=self.formed_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamPageResponseDto:
    """Immutable bounded Workspace Team page."""

    items: tuple[TeamSummaryDto, ...]
    truncated: bool

    def to_dict(self) -> TeamPageResponseDict:
        """Serialize the Team page using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team page dictionary.
        """
        result = TeamPageResponseDict(
            items=[item.to_dict() for item in self.items],
            truncated=self.truncated,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamMemberSummaryDto:
    """Immutable bounded Team membership summary."""

    participation_id: UUID
    profile_id: UUID | None
    role: str | None
    state: TeamMembershipStateEnum
    revision: UnsignedTeamRevision
    joined_at_ms: TimestampMs
    left_at_ms: TimestampMs | None

    def to_dict(self) -> TeamMemberSummaryDict:
        """Serialize the Team membership summary using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team membership summary dictionary.
        """
        result = TeamMemberSummaryDict(
            participationId=str(self.participation_id),
            profileId=_optional_uuid(value=self.profile_id),
            role=self.role,
            state=self.state.value,
            revision=self.revision,
            joinedAtMs=self.joined_at_ms,
            leftAtMs=self.left_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamMemberPageResponseDto:
    """Immutable bounded Team membership page."""

    items: tuple[TeamMemberSummaryDto, ...]
    truncated: bool

    def to_dict(self) -> TeamMemberPageResponseDict:
        """Serialize the Team membership page using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team membership page dictionary.
        """
        result = TeamMemberPageResponseDict(
            items=[item.to_dict() for item in self.items],
            truncated=self.truncated,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamCreatorDto:
    """Immutable durable Team creator provenance."""

    key: str
    display_name: str
    participation_id: UUID | None
    profile_id: UUID | None
    participant_id: UUID | None
    session_id: UUID | None

    def to_dict(self) -> TeamCreatorDict:
        """Serialize the Team creator provenance using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team creator dictionary.
        """
        result = TeamCreatorDict(
            key=self.key,
            displayName=self.display_name,
            participationId=_optional_uuid(value=self.participation_id),
            profileId=_optional_uuid(value=self.profile_id),
            participantId=_optional_uuid(value=self.participant_id),
            sessionId=_optional_uuid(value=self.session_id),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamRecordDto:
    """Immutable authoritative Team record inside a mutation receipt."""

    team_id: UUID
    workspace_id: UUID
    name: str
    purpose: str
    state: TeamStateEnum
    revision: UnsignedTeamRevision
    created_by: TeamCreatorDto
    created_at_ms: TimestampMs
    updated_at_ms: TimestampMs
    formed_at_ms: TimestampMs | None

    def to_dict(self) -> TeamRecordDict:
        """Serialize the authoritative Team record using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team record dictionary.
        """
        result = TeamRecordDict(
            teamId=str(self.team_id),
            workspaceId=str(self.workspace_id),
            name=self.name,
            purpose=self.purpose,
            state=self.state.value,
            revision=self.revision,
            createdBy=self.created_by.to_dict(),
            createdAtMs=self.created_at_ms,
            updatedAtMs=self.updated_at_ms,
            formedAtMs=self.formed_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamMemberRecordDto:
    """Immutable durable Team membership record inside a mutation receipt."""

    workspace_id: UUID
    team_id: UUID
    participation_id: UUID
    profile_id: UUID | None
    display_name: str | None
    role: str | None
    persona_skill_id: str | None
    state: TeamMembershipStateEnum
    revision: UnsignedTeamRevision
    joined_at_ms: TimestampMs
    left_at_ms: TimestampMs | None

    def to_dict(self) -> TeamMemberRecordDict:
        """Serialize the durable Team membership record using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team membership record dictionary.
        """
        result = TeamMemberRecordDict(
            workspaceId=str(self.workspace_id),
            teamId=str(self.team_id),
            participationId=str(self.participation_id),
            profileId=_optional_uuid(value=self.profile_id),
            displayName=self.display_name,
            role=self.role,
            personaSkillId=self.persona_skill_id,
            state=self.state.value,
            revision=self.revision,
            joinedAtMs=self.joined_at_ms,
            leftAtMs=self.left_at_ms,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamMutationReceiptDto:
    """Immutable Operations Team mutation receipt."""

    team: TeamRecordDto
    membership: TeamMemberRecordDto | None
    initial_members: tuple[TeamMemberRecordDto, ...]
    created: bool
    replayed: bool

    def to_dict(self) -> TeamMutationReceiptDict:
        """Serialize the Team mutation receipt using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team mutation receipt dictionary.
        """
        membership = self.membership.to_dict() if self.membership is not None else None
        result = TeamMutationReceiptDict(
            team=self.team.to_dict(),
            membership=membership,
            initialMembers=[member.to_dict() for member in self.initial_members],
            created=self.created,
            replayed=self.replayed,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamRetireCommandDto:
    """Immutable source command for operator Team retirement."""

    scope: WorkspaceQueryScopeDto
    request_id: UUID
    team_id: UUID
    expected_team_revision: PositiveTeamRevision

    def to_dict(self) -> TeamRetireRequestDict:
        """Serialize the Team retirement command using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team retirement request dictionary.
        """
        result = TeamRetireRequestDict(
            scope=self.scope.to_dict(),
            requestId=str(self.request_id),
            teamId=str(self.team_id),
            expectedTeamRevision=self.expected_team_revision,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamMutationResponseDto:
    """Immutable source-fenced Team mutation response envelope."""

    scope: WorkspaceQueryScopeDto
    request_id: UUID
    team_id: UUID
    mutation: TeamMutationReceiptDto

    def to_dict(self) -> TeamMutationResponseDict:
        """Serialize the Team mutation response using source camelCase keys.

        Args:
            None.
        Return:
            Complete camelCase Team mutation response dictionary.
        """
        result = TeamMutationResponseDict(
            scope=self.scope.to_dict(),
            requestId=str(self.request_id),
            teamId=str(self.team_id),
            mutation=self.mutation.to_dict(),
        )
        return result
