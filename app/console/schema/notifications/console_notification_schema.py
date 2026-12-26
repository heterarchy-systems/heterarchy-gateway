"""Pydantic schemas for Console Redis Pub/Sub notifications and 3-day TTL history."""

from typing import Annotated

from pydantic import Field

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationCategoryEnum,
    ConsoleNotificationEventKindEnum,
    ConsoleNotificationTargetModeEnum,
    ConsoleNotificationToneEnum,
)

_I64_MAX = 9_223_372_036_854_775_807


class ConsoleNotificationItem(StrictSchemaModel):
    """Single persisted and broadcast notification item."""

    id: Annotated[
        str,
        Field(description="Unique notification identifier.", min_length=1, max_length=128),
    ]
    title: Annotated[
        str,
        Field(
            description="Short notification headline.",
            min_length=1,
            max_length=int(ConsoleNotificationBudgetEnum.TITLE_MAX_CHARS),
        ),
    ]
    body: Annotated[
        str,
        Field(
            description="Notification body summary.",
            min_length=1,
            max_length=int(ConsoleNotificationBudgetEnum.BODY_MAX_CHARS),
        ),
    ]
    category: Annotated[
        ConsoleNotificationCategoryEnum,
        Field(description="Logical notification category."),
    ]
    tone: Annotated[
        ConsoleNotificationToneEnum,
        Field(description="Visual severity tone."),
    ]
    created_at_ms: Annotated[
        int,
        Field(
            alias="createdAtMs",
            description="Creation epoch timestamp in milliseconds.",
            ge=0,
            le=_I64_MAX,
        ),
    ]
    read: Annotated[
        bool,
        Field(description="Whether the user has read this notification."),
    ]
    archived: Annotated[
        bool,
        Field(description="Whether the user has archived this notification during triage."),
    ]
    native_delivered: Annotated[
        bool,
        Field(
            alias="nativeDelivered",
            description="Whether native OS desktop notification delivery succeeded.",
        ),
    ]
    target_mode: Annotated[
        ConsoleNotificationTargetModeEnum | None,
        Field(
            alias="targetMode",
            description="Normalized Console navigation mode for deep-link jumps.",
        ),
    ]
    project_id: Annotated[
        str | None,
        Field(
            alias="projectId",
            description="Optional target Console project or workspace identifier.",
            max_length=128,
        ),
    ]
    entity_id: Annotated[
        str | None,
        Field(
            alias="entityId",
            description="Optional primary entity identifier (DAG run, discussion, schedule).",
            max_length=128,
        ),
    ]
    node_id: Annotated[
        str | None,
        Field(
            alias="nodeId",
            description="Optional DAG node identifier inside entityId for deep-linking.",
            max_length=128,
        ),
    ]
    event_seq: Annotated[
        int | None,
        Field(
            alias="eventSeq",
            description="Optional 1-based authoritative event or turn sequence for #seq jump.",
            ge=1,
        ),
    ]
    target_session_id: Annotated[
        str | None,
        Field(
            alias="targetSessionId",
            description="Optional Discussion Arena session ID for click deep-linking.",
            max_length=128,
        ),
    ]
    target_turn_seq: Annotated[
        int | None,
        Field(
            alias="targetTurnSeq",
            description="Optional authoritative turn sequence for deep-linking.",
            ge=1,
        ),
    ]
    epoch_number: Annotated[
        int | None,
        Field(
            alias="epochNumber",
            description="Optional 1-based Discussion epoch ordinal associated with notification.",
            ge=1,
        ),
    ]
    dedupe_key: Annotated[
        str | None,
        Field(
            alias="dedupeKey",
            description="Optional idempotency deduplication key.",
            min_length=1,
            max_length=256,
        ),
    ]


class PublishConsoleNotificationRequest(ConsoleInputModel):
    """Request payload publishing a notification into Redis Pub/Sub and 3-day store."""

    title: Annotated[
        str,
        Field(
            description="Short notification headline.",
            min_length=1,
            max_length=int(ConsoleNotificationBudgetEnum.TITLE_MAX_CHARS),
        ),
    ]
    body: Annotated[
        str,
        Field(
            description="Notification body summary.",
            min_length=1,
            max_length=int(ConsoleNotificationBudgetEnum.BODY_MAX_CHARS),
        ),
    ]
    category: Annotated[
        ConsoleNotificationCategoryEnum,
        Field(description="Logical notification category."),
    ] = ConsoleNotificationCategoryEnum.SYSTEM
    tone: Annotated[
        ConsoleNotificationToneEnum,
        Field(description="Visual severity tone."),
    ] = ConsoleNotificationToneEnum.INFO
    native_delivered: Annotated[
        bool,
        Field(
            alias="nativeDelivered",
            description="Whether native OS desktop notification delivery succeeded.",
        ),
    ] = False
    target_mode: Annotated[
        ConsoleNotificationTargetModeEnum | None,
        Field(
            alias="targetMode",
            description="Optional explicit Console navigation mode for deep-link jumps.",
        ),
    ] = None
    project_id: Annotated[
        str | None,
        Field(
            alias="projectId",
            description="Optional target Console project or workspace identifier.",
            max_length=128,
        ),
    ] = None
    entity_id: Annotated[
        str | None,
        Field(
            alias="entityId",
            description="Optional primary target entity identifier (run, discussion, schedule).",
            max_length=128,
        ),
    ] = None
    node_id: Annotated[
        str | None,
        Field(
            alias="nodeId",
            description="Optional DAG node identifier inside entityId for deep-linking.",
            max_length=128,
        ),
    ] = None
    event_seq: Annotated[
        int | None,
        Field(
            alias="eventSeq",
            description="Optional 1-based authoritative event or turn sequence for #seq jump.",
            ge=1,
        ),
    ] = None
    target_session_id: Annotated[
        str | None,
        Field(
            alias="targetSessionId",
            description=(
                "Discussion Arena session ID for click deep-linking; required, null for no link."
            ),
            max_length=128,
        ),
    ]
    target_turn_seq: Annotated[
        int | None,
        Field(
            alias="targetTurnSeq",
            description="Optional authoritative turn sequence for deep-linking.",
            ge=1,
        ),
    ] = None
    epoch_number: Annotated[
        int | None,
        Field(
            alias="epochNumber",
            description="Optional 1-based Discussion epoch ordinal.",
            ge=1,
        ),
    ] = None
    dedupe_key: Annotated[
        str | None,
        Field(
            alias="dedupeKey",
            description="Optional idempotency deduplication key.",
            min_length=1,
            max_length=256,
        ),
    ] = None
    created_at_ms: Annotated[
        int | None,
        Field(
            alias="createdAtMs",
            description="Optional authoritative original completion timestamp in Unix milliseconds.",
            ge=0,
            le=_I64_MAX,
        ),
    ] = None


class ConsoleNotificationListResponse(StrictSchemaModel):
    """Response payload returning Redis Pub/Sub status and active 3-day notifications."""

    redis_connected: Annotated[
        bool,
        Field(
            alias="redisConnected",
            description="True when Gateway reached Redis successfully.",
        ),
    ]
    channel: Annotated[
        str,
        Field(description="Active Redis Pub/Sub channel name."),
    ]
    retention_days: Annotated[
        int,
        Field(
            alias="retentionDays",
            description="Configured Redis TTL retention window in days.",
            ge=1,
            le=30,
        ),
    ]
    items: Annotated[
        list[ConsoleNotificationItem],
        Field(description="Newest-first notifications within the 3-day retention window."),
    ]


class ConsoleNotificationMutationResponse(StrictSchemaModel):
    """Response payload for notification read, delete, and clear operations."""

    ok: Annotated[
        bool,
        Field(description="True when the mutation completed."),
    ]
    redis_connected: Annotated[
        bool,
        Field(
            alias="redisConnected",
            description="True when Redis processed and broadcast the mutation.",
        ),
    ]
    unread_count: Annotated[
        int,
        Field(
            alias="unreadCount",
            description="Remaining unread notifications after the mutation.",
            ge=0,
        ),
    ]


class ConsoleNotificationPubSubEvent(StrictSchemaModel):
    """Event envelope published on Redis Pub/Sub and relayed over SSE."""

    kind: Annotated[
        ConsoleNotificationEventKindEnum,
        Field(description="Notification lifecycle event kind."),
    ]
    revision: Annotated[
        int,
        Field(
            description="Exact durable recipient revision committed by this event or snapshot.",
            ge=0,
        ),
    ]
    timestamp_ms: Annotated[
        int,
        Field(
            alias="timestampMs",
            description="Event emission timestamp in Unix milliseconds.",
            ge=0,
            le=_I64_MAX,
        ),
    ]
    redis_connected: Annotated[
        bool,
        Field(
            alias="redisConnected",
            description="Whether Redis Pub/Sub is actively connected.",
        ),
    ]
    item: Annotated[
        ConsoleNotificationItem | None,
        Field(description="Created or updated notification item when applicable."),
    ]
    items: Annotated[
        list[ConsoleNotificationItem] | None,
        Field(description="Initial snapshot items on SSE connection."),
    ]
    deleted_id: Annotated[
        str | None,
        Field(
            alias="deletedId",
            description="Deleted notification ID when kind is deleted.",
        ),
    ]
