"""Structured deep-link target normalization shared across Console notification layers."""

from __future__ import annotations

from dataclasses import dataclass

from typing_extensions import TypedDict

from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationCategoryEnum,
    ConsoleNotificationTargetModeEnum,
)
from app.shared.types.base_types import JsonObject

_CATEGORY_DEFAULT_TARGET_MODE: dict[
    ConsoleNotificationCategoryEnum, ConsoleNotificationTargetModeEnum
] = {
    ConsoleNotificationCategoryEnum.DISCUSSION: ConsoleNotificationTargetModeEnum.DISCUSSION,
    ConsoleNotificationCategoryEnum.DAG: ConsoleNotificationTargetModeEnum.DAG,
    ConsoleNotificationCategoryEnum.SCHEDULE: ConsoleNotificationTargetModeEnum.SCHEDULE,
    ConsoleNotificationCategoryEnum.ADR: ConsoleNotificationTargetModeEnum.DECISION,
    ConsoleNotificationCategoryEnum.PLAN: ConsoleNotificationTargetModeEnum.DECISION,
    ConsoleNotificationCategoryEnum.TEST: ConsoleNotificationTargetModeEnum.DAG,
    ConsoleNotificationCategoryEnum.SYSTEM: ConsoleNotificationTargetModeEnum.SYSTEM,
}


class NormalizedNotificationTargetDict(TypedDict, total=True, closed=True):
    """Closed camelCase dictionary for normalized notification deep-link metadata."""

    targetMode: str | None
    projectId: str | None
    entityId: str | None
    nodeId: str | None
    eventSeq: int | None
    targetSessionId: str | None
    targetTurnSeq: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class DiscussionNotificationTargetDto:
    """Discriminated deep-link target for Discussion Arena notifications."""

    project_id: str | None
    entity_id: str | None
    event_seq: int | None
    target_session_id: str | None
    target_turn_seq: int | None

    def to_dict(self) -> NormalizedNotificationTargetDict:
        """Serialize Discussion target metadata into an explicit closed TypedDict.

        Args:
            None.
        Return:
            Closed camelCase NormalizedNotificationTargetDict instance.
        """
        result = NormalizedNotificationTargetDict(
            targetMode=ConsoleNotificationTargetModeEnum.DISCUSSION.value,
            projectId=self.project_id,
            entityId=self.entity_id,
            nodeId=None,
            eventSeq=self.event_seq,
            targetSessionId=self.target_session_id,
            targetTurnSeq=self.target_turn_seq,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class DagNotificationTargetDto:
    """Discriminated deep-link target for DAG-run notifications supporting nodeId."""

    project_id: str | None
    entity_id: str | None
    node_id: str | None
    event_seq: int | None

    def to_dict(self) -> NormalizedNotificationTargetDict:
        """Serialize DAG target metadata into an explicit closed TypedDict.

        Args:
            None.
        Return:
            Closed camelCase NormalizedNotificationTargetDict instance.
        """
        result = NormalizedNotificationTargetDict(
            targetMode=ConsoleNotificationTargetModeEnum.DAG.value,
            projectId=self.project_id,
            entityId=self.entity_id,
            nodeId=self.node_id,
            eventSeq=self.event_seq,
            targetSessionId=None,
            targetTurnSeq=None,
        )
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class GeneralModeNotificationTargetDto:
    """Discriminated deep-link target for Chat, Schedule, Decision, Organization, or System."""

    target_mode: ConsoleNotificationTargetModeEnum
    project_id: str | None
    entity_id: str | None
    event_seq: int | None

    def to_dict(self) -> NormalizedNotificationTargetDict:
        """Serialize non-DAG/non-Discussion target metadata into an explicit closed TypedDict.

        Args:
            None.
        Return:
            Closed camelCase NormalizedNotificationTargetDict instance.
        """
        result = NormalizedNotificationTargetDict(
            targetMode=self.target_mode.value,
            projectId=self.project_id,
            entityId=self.entity_id,
            nodeId=None,
            eventSeq=self.event_seq,
            targetSessionId=None,
            targetTurnSeq=None,
        )
        return result


type NotificationDeepLinkTargetDto = (
    DiscussionNotificationTargetDto | DagNotificationTargetDto | GeneralModeNotificationTargetDto
)


def notification_target_to_dict(
    *,
    target: NotificationDeepLinkTargetDto | None,
) -> NormalizedNotificationTargetDict:
    """Serialize an optional closed NotificationDeepLinkTargetDto into wire camelCase fields.

    Args:
        target: Resolved discriminated deep-link target, or None when untargeted.
    Return:
        Closed NormalizedNotificationTargetDict preserving exact wire fields.
    """
    if target is None:
        empty = NormalizedNotificationTargetDict(
            targetMode=None,
            projectId=None,
            entityId=None,
            nodeId=None,
            eventSeq=None,
            targetSessionId=None,
            targetTurnSeq=None,
        )
        return empty
    result = target.to_dict()
    return result


def _clean_optional_id(*, value: str | None) -> str | None:
    """Trim an optional identifier string, converting blanks to None.

    Args:
        value: Optional raw identifier string.
    Return:
        Non-empty trimmed identifier string or None.
    """
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


def _clean_optional_seq(*, value: int | None) -> int | None:
    """Validate an optional 1-based sequence ordinal.

    Args:
        value: Optional integer sequence number.
    Return:
        Positive integer ordinal or None when absent or invalid.
    """
    if value is None or value < 1:
        return None
    return value


def _resolve_target_mode(
    *,
    category: ConsoleNotificationCategoryEnum,
    explicit_mode: ConsoleNotificationTargetModeEnum | None,
    target_session_id: str | None,
    entity_id: str | None,
    node_id: str | None,
    project_id: str | None,
) -> ConsoleNotificationTargetModeEnum | None:
    """Infer canonical Console navigation mode when any deep-link anchor is present.

    Args:
        category: Notification category vocabulary value.
        explicit_mode: Caller-supplied navigation mode if explicitly set.
        target_session_id: Normalized legacy Discussion session ID if present.
        entity_id: Normalized primary target entity ID if present.
        node_id: Normalized DAG node ID if present.
        project_id: Normalized Console project/workspace ID if present.
    Return:
        Resolved ConsoleNotificationTargetModeEnum or None when no target exists.
    """
    if explicit_mode is not None:
        return explicit_mode
    if target_session_id is not None:
        return ConsoleNotificationTargetModeEnum.DISCUSSION
    if node_id is not None:
        return ConsoleNotificationTargetModeEnum.DAG
    if entity_id is not None or project_id is not None:
        return _CATEGORY_DEFAULT_TARGET_MODE[category]
    return None


def normalize_notification_target(
    *,
    category: ConsoleNotificationCategoryEnum,
    target_mode: ConsoleNotificationTargetModeEnum | None,
    project_id: str | None,
    entity_id: str | None,
    node_id: str | None,
    event_seq: int | None,
    target_session_id: str | None,
    target_turn_seq: int | None,
) -> NotificationDeepLinkTargetDto | None:
    """Normalize structured U2 deep-link metadata into a closed mode-specific target DTO.

    Args:
        category: Notification category used for deterministic mode inference.
        target_mode: Optional explicit U2 navigation mode.
        project_id: Optional Console project or workspace identifier.
        entity_id: Optional primary target entity identifier (run, session, schedule).
        node_id: Optional DAG node identifier inside entity_id.
        event_seq: Optional 1-based authoritative event or turn sequence.
        target_session_id: Optional legacy Discussion session ID alias.
        target_turn_seq: Optional legacy Discussion turn sequence alias.
    Return:
        Closed NotificationDeepLinkTargetDto variant, or None when untargeted.
    """
    clean_project = _clean_optional_id(value=project_id)
    clean_entity = _clean_optional_id(value=entity_id)
    clean_node = _clean_optional_id(value=node_id)
    clean_session = _clean_optional_id(value=target_session_id)
    clean_event_seq = _clean_optional_seq(value=event_seq)
    clean_turn_seq = _clean_optional_seq(value=target_turn_seq)

    resolved_category = ConsoleNotificationCategoryEnum(category)
    resolved_explicit_mode = (
        ConsoleNotificationTargetModeEnum(target_mode) if target_mode is not None else None
    )
    resolved_entity = clean_entity if clean_entity is not None else clean_session
    resolved_seq = clean_event_seq if clean_event_seq is not None else clean_turn_seq
    resolved_mode = _resolve_target_mode(
        category=resolved_category,
        explicit_mode=resolved_explicit_mode,
        target_session_id=clean_session,
        entity_id=resolved_entity,
        node_id=clean_node,
        project_id=clean_project,
    )
    if resolved_mode is None:
        return None
    if resolved_mode == ConsoleNotificationTargetModeEnum.DISCUSSION:
        discussion_target: NotificationDeepLinkTargetDto = DiscussionNotificationTargetDto(
            project_id=clean_project,
            entity_id=resolved_entity,
            event_seq=resolved_seq,
            target_session_id=clean_session or resolved_entity,
            target_turn_seq=clean_turn_seq if clean_turn_seq is not None else resolved_seq,
        )
        return discussion_target
    if resolved_mode == ConsoleNotificationTargetModeEnum.DAG:
        dag_target: NotificationDeepLinkTargetDto = DagNotificationTargetDto(
            project_id=clean_project,
            entity_id=resolved_entity,
            node_id=clean_node,
            event_seq=resolved_seq,
        )
        return dag_target
    general_target: NotificationDeepLinkTargetDto = GeneralModeNotificationTargetDto(
        target_mode=resolved_mode,
        project_id=clean_project,
        entity_id=resolved_entity,
        event_seq=resolved_seq,
    )
    return general_target


def normalize_legacy_notification_json_object(*, raw_object: JsonObject) -> JsonObject | None:
    """Backfill U2 archive and deep-link fields onto legacy pre-U2 Redis notification JSON maps.

    Args:
        raw_object: Decoded JSON object loaded from Redis.
    Return:
        Normalized JsonObject ready for ConsoleNotificationItem validation, or None if invalid.
    """
    normalized: JsonObject = dict(raw_object)
    normalized.setdefault("archived", False)
    normalized.setdefault("targetTurnSeq", None)
    normalized.setdefault("epochNumber", None)
    normalized.setdefault("dedupeKey", None)
    try:
        parsed_category = ConsoleNotificationCategoryEnum(str(normalized.get("category")))
    except ValueError:
        return None
    raw_mode = normalized.get("targetMode")
    try:
        parsed_mode = (
            ConsoleNotificationTargetModeEnum(raw_mode)
            if isinstance(raw_mode, str) and raw_mode.strip()
            else None
        )
    except ValueError:
        return None
    raw_seq = normalized.get("eventSeq")
    raw_turn_seq = normalized.get("targetTurnSeq")
    target = normalize_notification_target(
        category=parsed_category,
        target_mode=parsed_mode,
        project_id=normalized["projectId"]
        if isinstance(normalized.get("projectId"), str)
        else None,
        entity_id=normalized["entityId"] if isinstance(normalized.get("entityId"), str) else None,
        node_id=normalized["nodeId"] if isinstance(normalized.get("nodeId"), str) else None,
        event_seq=(raw_seq if isinstance(raw_seq, int) and not isinstance(raw_seq, bool) else None),
        target_session_id=(
            normalized["targetSessionId"]
            if isinstance(normalized.get("targetSessionId"), str)
            else None
        ),
        target_turn_seq=(
            raw_turn_seq
            if isinstance(raw_turn_seq, int) and not isinstance(raw_turn_seq, bool)
            else None
        ),
    )
    target_dict = notification_target_to_dict(target=target)
    normalized["targetMode"] = target_dict["targetMode"]
    normalized["projectId"] = target_dict["projectId"]
    normalized["entityId"] = target_dict["entityId"]
    normalized["nodeId"] = target_dict["nodeId"]
    normalized["eventSeq"] = target_dict["eventSeq"]
    normalized["targetSessionId"] = target_dict["targetSessionId"]
    normalized["targetTurnSeq"] = target_dict["targetTurnSeq"]
    return normalized


def merge_notification_target(
    *,
    category: ConsoleNotificationCategoryEnum,
    request_target_mode: ConsoleNotificationTargetModeEnum | None,
    existing_target_mode: ConsoleNotificationTargetModeEnum | None,
    request_project_id: str | None,
    existing_project_id: str | None,
    request_entity_id: str | None,
    existing_entity_id: str | None,
    request_node_id: str | None,
    existing_node_id: str | None,
    request_event_seq: int | None,
    existing_event_seq: int | None,
    request_session_id: str | None,
    existing_session_id: str | None,
    resolved_turn_seq: int | None,
) -> NotificationDeepLinkTargetDto | None:
    """Coalesce incoming publish target fields with an existing deduped notification item.

    Args:
        category: Target notification category.
        request_target_mode: Incoming optional targetMode.
        existing_target_mode: Existing persisted targetMode when present.
        request_project_id: Incoming optional projectId.
        existing_project_id: Existing persisted projectId when present.
        request_entity_id: Incoming optional entityId.
        existing_entity_id: Existing persisted entityId when present.
        request_node_id: Incoming optional nodeId.
        existing_node_id: Existing persisted nodeId when present.
        request_event_seq: Incoming optional eventSeq.
        existing_event_seq: Existing persisted eventSeq when present.
        request_session_id: Incoming normalized targetSessionId.
        existing_session_id: Existing persisted targetSessionId when present.
        resolved_turn_seq: Coalesced legacy Discussion turn sequence.
    Return:
        Closed NotificationDeepLinkTargetDto variant for the merged notification item, or None.
    """
    return normalize_notification_target(
        category=category,
        target_mode=(
            request_target_mode if request_target_mode is not None else existing_target_mode
        ),
        project_id=request_project_id if request_project_id is not None else existing_project_id,
        entity_id=request_entity_id if request_entity_id is not None else existing_entity_id,
        node_id=request_node_id if request_node_id is not None else existing_node_id,
        event_seq=request_event_seq if request_event_seq is not None else existing_event_seq,
        target_session_id=(
            request_session_id if request_session_id is not None else existing_session_id
        ),
        target_turn_seq=resolved_turn_seq,
    )
