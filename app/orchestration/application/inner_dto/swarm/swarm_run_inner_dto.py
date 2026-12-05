"""Immutable command and result DTOs for Native Swarm run operations."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import TypeAdapter

from app.orchestration.application.inner_dto.autonomy.autonomy_scope_inner_dto import (
    WorkspaceQueryScopeDto,
)
from app.orchestration.application.inner_dto.orchestration_execution_dto import (
    PrincipalIdentityDto,
)
from app.orchestration.application.inner_dto.swarm.swarm_state_inner_dto import (
    SwarmChannelDto,
    SwarmChannelSubscriptionDto,
    SwarmDoorbellDto,
    SwarmMemberDto,
    SwarmMemberIdentityDto,
    SwarmRunDto,
    SwarmRunModeDto,
    SwarmVerdictDto,
    SwarmVerificationPanelDto,
)
from app.orchestration.application.inner_dto.types.swarm.swarm_run_types import (
    AddSwarmMemberRequestDict,
    CreateSwarmChannelRequestDict,
    CreateSwarmRunRequestDict,
    CreateSwarmRunResponseDict,
    ForgeCreateSwarmRunRequestDict,
    ForgeCreateSwarmRunResponseDict,
    KillSwarmMemberRequestDict,
    KillSwarmMemberResponseDict,
    SubscribeSwarmChannelRequestDict,
    SubscribeSwarmChannelResponseDict,
    SwarmRunInspectionResponseDict,
    SwarmRunListResponseDict,
)
from app.orchestration.schema.types.orchestration_types import UInt32, UInt64
from app.orchestration.schema.types.swarm_types import SwarmUInt8
from app.shared.filter_module.orchestration_filter import (
    AddSwarmMemberOptionalFilter,
    CreateSwarmChannelOptionalFilter,
)
from app.shared.ingredient_element.orchestration.swarm_enums import (
    SwarmDriverStatusEnum,
    SwarmRoleKindEnum,
    SwarmTerminalDispositionEnum,
    SwarmWorkspaceModeEnum,
)

_CREATE_SWARM_CHANNEL_REQUEST_ADAPTER = TypeAdapter(CreateSwarmChannelRequestDict)
_ADD_SWARM_MEMBER_REQUEST_ADAPTER = TypeAdapter(AddSwarmMemberRequestDict)


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateSwarmRunCommandDto:
    """Immutable source request for creating or replaying one Swarm run."""

    request_id: UUID
    title: str
    mode: SwarmRunModeDto
    max_members: UInt32
    max_spawn_depth: SwarmUInt8
    max_total_turns: UInt64
    required_verifier_quorum: UInt32
    allow_worker_all_mention: bool
    baseline_commit_oid: str
    baseline_tree_blake3_hex: str
    scope: WorkspaceQueryScopeDto | None
    excluded_models: tuple[str, ...]

    def to_dict(self) -> CreateSwarmRunRequestDict:
        """Serialize the complete source Swarm run command.

        Args:
            None.
        Return:
            CamelCase run request with explicit nullable scope.
        """
        result = CreateSwarmRunRequestDict(
            requestId=str(self.request_id),
            title=self.title,
            mode=self.mode.to_request_dict(),
            maxMembers=self.max_members,
            maxSpawnDepth=self.max_spawn_depth,
            maxTotalTurns=self.max_total_turns,
            requiredVerifierQuorum=self.required_verifier_quorum,
            allowWorkerAllMention=self.allow_worker_all_mention,
            baselineCommitOid=self.baseline_commit_oid,
            baselineTreeBlake3Hex=self.baseline_tree_blake3_hex,
        )
        if self.scope is not None:
            result["scope"] = self.scope.to_dict()
        if self.excluded_models:
            result["excludedModels"] = list(self.excluded_models)
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeCreateSwarmRunCommandDto:
    """Immutable command for creating a Swarm run from Forge state."""

    request_id: UUID
    title: str
    mode: SwarmRunModeDto
    max_members: UInt32
    max_spawn_depth: SwarmUInt8
    max_total_turns: UInt64
    required_verifier_quorum: UInt32
    allow_worker_all_mention: bool
    scope: WorkspaceQueryScopeDto
    forge_session_id: UUID
    baseline_member_id: UUID
    excluded_models: tuple[str, ...]

    def to_dict(self) -> ForgeCreateSwarmRunRequestDict:
        """Serialize the complete Forge-backed command using source wire keys.

        Args:
            None.
        Return:
            Complete camelCase Forge-backed Swarm creation request.
        """
        result = ForgeCreateSwarmRunRequestDict(
            requestId=str(self.request_id),
            title=self.title,
            mode=self.mode.to_request_dict(),
            maxMembers=self.max_members,
            maxSpawnDepth=self.max_spawn_depth,
            maxTotalTurns=self.max_total_turns,
            requiredVerifierQuorum=self.required_verifier_quorum,
            allowWorkerAllMention=self.allow_worker_all_mention,
            scope=self.scope.to_dict(),
            forgeSessionId=str(self.forge_session_id),
            baselineMemberId=str(self.baseline_member_id),
        )
        if self.excluded_models:
            result["excludedModels"] = list(self.excluded_models)
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateSwarmChannelCommandDto:
    """Immutable source request for creating one Swarm channel."""

    channel_id: UUID
    name: str
    purpose: str | None
    created_by_member_id: UUID | None

    def to_dict(self) -> CreateSwarmChannelRequestDict:
        """Serialize the complete source channel command.

        Args:
            None.
        Return:
            CamelCase channel request with nullable fields preserved.
        """
        base = CreateSwarmChannelRequestDict(
            channelId=str(self.channel_id),
            name=self.name,
        )
        optional_fields = CreateSwarmChannelOptionalFilter(
            purpose=self.purpose,
            created_by_member_id=self.created_by_member_id,
        ).to_body()
        result = _CREATE_SWARM_CHANNEL_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class SubscribeSwarmChannelCommandDto:
    """Immutable source request for subscribing one Swarm member."""

    member_id: UUID

    def to_dict(self) -> SubscribeSwarmChannelRequestDict:
        """Serialize the complete source subscription command.

        Args:
            None.
        Return:
            CamelCase subscription request.
        """
        result = SubscribeSwarmChannelRequestDict(memberId=str(self.member_id))
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class AddSwarmMemberCommandDto:
    """Immutable source request for adding one Swarm roster member."""

    member_id: UUID
    roster_name: str
    role_kind: SwarmRoleKindEnum
    parent_member_id: UUID | None
    workspace_mode: SwarmWorkspaceModeEnum
    worktree_path: str | None
    identity: SwarmMemberIdentityDto
    initial_channels: tuple[str, ...]

    def to_dict(self) -> AddSwarmMemberRequestDict:
        """Serialize the complete source member command.

        Args:
            None.
        Return:
            CamelCase member request with explicit nullable values.
        """
        base = AddSwarmMemberRequestDict(
            memberId=str(self.member_id),
            rosterName=self.roster_name,
            roleKind=self.role_kind.value,
            workspaceMode=self.workspace_mode.value,
            identity=self.identity.to_request_dict(),
            initialChannels=list(self.initial_channels),
        )
        optional_fields = AddSwarmMemberOptionalFilter(
            parent_member_id=self.parent_member_id,
            worktree_path=self.worktree_path,
        ).to_body()
        result = _ADD_SWARM_MEMBER_REQUEST_ADAPTER.validate_python(
            {**base, **optional_fields},
            strict=True,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class KillSwarmMemberCommandDto:
    """Immutable empty source request for killing one Swarm member."""

    def to_dict(self) -> KillSwarmMemberRequestDict:
        """Serialize the required empty source request body.

        Args:
            None.
        Return:
            Closed empty JSON object.
        """
        result = KillSwarmMemberRequestDict()
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateSwarmRunInnerDto:
    """Immutable Swarm run create and exact replay result."""

    run: SwarmRunDto
    main_channel: SwarmChannelDto

    def to_dict(self) -> CreateSwarmRunResponseDict:
        """Serialize the typed run and default channel result.

        Args:
            None.
        Return:
            Complete create response dictionary.
        """
        result = CreateSwarmRunResponseDict(
            run=self.run.to_dict(),
            mainChannel=self.main_channel.to_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ForgeCreateSwarmRunInnerDto:
    """Immutable Forge-backed Swarm creation result and authenticated principal."""

    run: SwarmRunDto
    main_channel: SwarmChannelDto
    principal: PrincipalIdentityDto

    def to_dict(self) -> ForgeCreateSwarmRunResponseDict:
        """Serialize the Forge-backed run, main channel, and creator identity.

        Args:
            None.
        Return:
            Complete typed Forge-backed run creation result.
        """
        result = ForgeCreateSwarmRunResponseDict(
            run=self.run.to_dict(),
            mainChannel=self.main_channel.to_dict(),
            principal=self.principal.to_schema_dict(),
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class SwarmRunListInnerDto:
    """Immutable list result containing canonical Swarm run records."""

    runs: tuple[SwarmRunDto, ...]

    def to_dict(self) -> SwarmRunListResponseDict:
        """Serialize all typed run records in source order.

        Args:
            None.
        Return:
            Complete run list response dictionary.
        """
        result = SwarmRunListResponseDict(runs=[run.to_dict() for run in self.runs])
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class SwarmRunInspectionInnerDto:
    """Immutable full inspection snapshot for one Swarm run."""

    run: SwarmRunDto
    channels: tuple[SwarmChannelDto, ...]
    members: tuple[SwarmMemberDto, ...]
    subscriptions: tuple[SwarmChannelSubscriptionDto, ...]
    pending_doorbells: tuple[SwarmDoorbellDto, ...]
    verification_panel: SwarmVerificationPanelDto | None
    verdicts: tuple[SwarmVerdictDto, ...]
    driver_status: SwarmDriverStatusEnum | None
    terminal_disposition: SwarmTerminalDispositionEnum | None
    terminal_summary: str | None

    def to_dict(self) -> SwarmRunInspectionResponseDict:
        """Serialize each typed inspection record in source order.

        Args:
            None.
        Return:
            Complete inspection response dictionary.
        """
        panel = self.verification_panel.to_dict() if self.verification_panel is not None else None
        result = SwarmRunInspectionResponseDict(
            run=self.run.to_dict(),
            channels=[channel.to_dict() for channel in self.channels],
            members=[member.to_dict() for member in self.members],
            subscriptions=[subscription.to_dict() for subscription in self.subscriptions],
            pendingDoorbells=[doorbell.to_dict() for doorbell in self.pending_doorbells],
            verificationPanel=panel,
            verdicts=[verdict.to_dict() for verdict in self.verdicts],
            driverStatus=self.driver_status,
            terminalDisposition=self.terminal_disposition,
            terminalSummary=self.terminal_summary,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class SubscribeSwarmChannelInnerDto:
    """Immutable result returned after a Swarm channel subscription."""

    swarm_run_id: UUID
    channel_id: UUID
    member_id: UUID
    newly_subscribed: bool

    def to_dict(self) -> SubscribeSwarmChannelResponseDict:
        """Serialize the complete subscription result.

        Args:
            None.
        Return:
            Typed subscription response dictionary.
        """
        result = SubscribeSwarmChannelResponseDict(
            swarmRunId=self.swarm_run_id,
            channelId=self.channel_id,
            memberId=self.member_id,
            newlySubscribed=self.newly_subscribed,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class KillSwarmMemberInnerDto:
    """Immutable result listing the killed target and descendant members."""

    killed_members: tuple[SwarmMemberDto, ...]

    def to_dict(self) -> KillSwarmMemberResponseDict:
        """Serialize all killed members in source order.

        Args:
            None.
        Return:
            Typed kill response dictionary.
        """
        result = KillSwarmMemberResponseDict(
            killedMembers=[member.to_dict() for member in self.killed_members]
        )
        return result
