"""Shared query and optional-body filter schemas for Orchestration."""

from typing import Annotated
from uuid import UUID

from pydantic import BeforeValidator, ConfigDict, Field, JsonValue

from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.orchestration.swarm_enums import SwarmExecutionStyleEnum
from app.shared.types.base_types import JsonObject
from app.shared.types.wire_scalar_types import (
    Int64,
    UInt32,
    UInt64,
    WireUUID,
    parse_wire_uuid,
    require_non_nil_uuid,
)

_MAX_PROFILE_LIST_LIMIT = 64
MAX_SWARM_RUN_LIST_SIZE = 128
MAX_SWARM_BOARD_PAGE_SIZE = 128


def _parse_non_nil_canonical_uuid(value: UUID | JsonValue) -> UUID:
    parsed = parse_wire_uuid(value=value)
    if isinstance(value, str) and str(parsed) != value:
        raise ValueError("Swarm identity must use canonical lowercase UUID text")
    result = require_non_nil_uuid(value=parsed)
    return result


type _NonNilCanonicalUUID = Annotated[UUID, BeforeValidator(_parse_non_nil_canonical_uuid)]


class ProfileListFilter(BaseFilter):
    """Optional bounded query for the Agent Profile catalogue."""

    limit: Annotated[
        int | None,
        Field(
            description="Optional result limit from 1 through 64.",
            ge=1,
            le=_MAX_PROFILE_LIST_LIMIT,
        ),
    ] = None


class SwarmRunListFilter(BaseFilter):
    """Optional bounded Swarm run list query."""

    limit: Annotated[
        int | None,
        Field(
            description="Optional result count from 1 through 128.",
            ge=1,
            le=MAX_SWARM_RUN_LIST_SIZE,
        ),
    ] = None


class SwarmBoardMessagesFilter(BaseFilter):
    """Optional query filter for bounded incremental board reads."""

    since_sequence: Annotated[
        UInt64 | None,
        Field(description="Return messages after this sequence.", alias="sinceSequence"),
    ] = None
    channel_id: Annotated[
        _NonNilCanonicalUUID | None,
        Field(description="Optional channel UUID.", alias="channelId"),
    ] = None
    limit: Annotated[
        int | None,
        Field(
            description="Maximum page size from one through 128.",
            ge=1,
            le=MAX_SWARM_BOARD_PAGE_SIZE,
        ),
    ] = None


class SwarmStallCheckBodyFilter(BaseFilter):
    """Optional wire thresholds serialized without absent keys for stall checks."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    stall_grace_ms: Annotated[
        Int64 | None,
        Field(alias="stallGraceMs", description="Optional stall grace period in milliseconds."),
    ] = None
    max_stall_nudges: Annotated[
        UInt32 | None,
        Field(alias="maxStallNudges", description="Optional maximum stall nudges per member."),
    ] = None
    max_ping_pong_streak: Annotated[
        UInt32 | None,
        Field(
            alias="maxPingPongStreak",
            description="Optional maximum ping-pong streak threshold.",
        ),
    ] = None
    max_member_turns: Annotated[
        UInt64 | None,
        Field(alias="maxMemberTurns", description="Optional maximum turns per member."),
    ] = None
    observed_at_ms: Annotated[
        Int64 | None,
        Field(
            alias="observedAtMs",
            description="Optional observer timestamp in Unix milliseconds.",
        ),
    ] = None


class PostSwarmMessageOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for board message posts."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    channel_id: Annotated[
        WireUUID | None,
        Field(alias="channelId", description="Optional target channel UUID."),
    ] = None
    author_member_id: Annotated[
        WireUUID | None,
        Field(alias="authorMemberId", description="Optional author member UUID."),
    ] = None


class CreateSwarmChannelOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for channel creation."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    purpose: Annotated[
        str | None,
        Field(description="Optional channel purpose summary."),
    ] = None
    created_by_member_id: Annotated[
        WireUUID | None,
        Field(alias="createdByMemberId", description="Optional creator member UUID."),
    ] = None


class AddSwarmMemberOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for adding a Swarm member."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    parent_member_id: Annotated[
        WireUUID | None,
        Field(alias="parentMemberId", description="Optional parent member UUID."),
    ] = None
    worktree_path: Annotated[
        str | None,
        Field(alias="worktreePath", description="Optional explicit member worktree path."),
    ] = None


class ForgeSettleSwarmOutboxOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for Forge swarm outbox settlement."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    migration_id: Annotated[
        WireUUID | None,
        Field(alias="outboxMigrationId", description="Optional outbox migration UUID."),
    ] = None
    after_sequence: Annotated[
        UInt64 | None,
        Field(alias="outboxAfterSequence", description="Optional exclusive outbox sequence."),
    ] = None


class LaunchSwarmAgentSlotOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for Swarm launch agent slots."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    objective: Annotated[
        str | None,
        Field(description="Optional role-specific objective override."),
    ] = None
    write_files: Annotated[
        list[str] | None,
        Field(alias="writeFiles", description="Optional declared worker write paths."),
    ] = None


class LaunchSwarmOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for autonomous Swarm launch."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    title: Annotated[
        str | None,
        Field(description="Optional display title for the launched Swarm run."),
    ] = None
    execution_style: Annotated[
        SwarmExecutionStyleEnum | None,
        Field(alias="executionStyle", description="Optional autonomous execution style."),
    ] = None
    agent_slots: Annotated[
        list[JsonObject] | None,
        Field(alias="agentSlots", description="Optional explicit roster slot specifications."),
    ] = None
    excluded_models: Annotated[
        list[str] | None,
        Field(alias="excludedModels", description="Optional excluded model identifiers."),
    ] = None
    approval_mode: Annotated[
        ConsoleChatApprovalModeEnum | None,
        Field(alias="approvalMode", description="Optional CLI approval mode."),
    ] = None
    permissions: Annotated[
        JsonObject | None,
        Field(description="Optional explicit execution permission flags."),
    ] = None
    scope: Annotated[
        JsonObject | None,
        Field(description="Optional Workspace scope proof."),
    ] = None
    forge_session_id: Annotated[
        WireUUID | None,
        Field(alias="forgeSessionId", description="Optional Forge session UUID."),
    ] = None
    participant_id: Annotated[
        WireUUID | None,
        Field(alias="participantId", description="Optional Workspace participant UUID."),
    ] = None
    start_from_wave_index: Annotated[
        UInt32 | None,
        Field(alias="startFromWaveIndex", description="Optional staged wave resume index."),
    ] = None
    prior_wave_context: Annotated[
        str | None,
        Field(alias="priorWaveContext", description="Optional prior wave synthesis context."),
    ] = None
    reused_roster_names: Annotated[
        list[str] | None,
        Field(alias="reusedRosterNames", description="Optional reused prior wave roster names."),
    ] = None


class PauseSwarmOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for autonomous Swarm pause."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    request_id: Annotated[
        WireUUID | None,
        Field(alias="requestId", description="Optional non-nil pause request UUID."),
    ] = None


class ResumeSwarmOptionalFilter(BaseFilter):
    """Optional wire fields serialized without absent keys for autonomous Swarm resume."""

    model_config = ConfigDict(strict=False, validate_by_name=True, validate_by_alias=True)

    approval_mode: Annotated[
        ConsoleChatApprovalModeEnum | None,
        Field(alias="approvalMode", description="Optional CLI approval mode."),
    ] = None
    permissions: Annotated[
        JsonObject | None,
        Field(description="Optional explicit execution permission flags."),
    ] = None
    excluded_models: Annotated[
        list[str] | None,
        Field(alias="excludedModels", description="Optional excluded model identifiers."),
    ] = None
    forge_session_id: Annotated[
        WireUUID | None,
        Field(alias="forgeSessionId", description="Optional Forge session UUID."),
    ] = None
