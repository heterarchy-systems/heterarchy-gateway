"""String and budget enumerations for Console Redis Pub/Sub notifications."""

from enum import IntEnum, StrEnum


class ConsoleNotificationCategoryEnum(StrEnum):
    """Supported notification categories surfaced in the Desktop Notification Center."""

    DISCUSSION = "discussion"
    DAG = "dag"
    SCHEDULE = "schedule"
    ADR = "adr"
    PLAN = "plan"
    TEST = "test"
    SYSTEM = "system"


class ConsoleNotificationTargetModeEnum(StrEnum):
    """Canonical navigation modes targeted by notification deep-links."""

    HOME = "home"
    DECISION = "decision"
    NOTIFICATIONS = "notifications"
    CHAT = "chat"
    DISCUSSION = "discussion"
    DAG = "dag"
    SCHEDULE = "schedule"
    ORGANIZATION = "organization"
    SYSTEM = "system"


class ConsoleNotificationTriageActionEnum(StrEnum):
    """Closed batch triage actions supported by the Console notifications BFF."""

    MARK_READ = "mark_read"
    MARK_UNREAD = "mark_unread"
    ARCHIVE = "archive"


class ConsoleNotificationToneEnum(StrEnum):
    """Visual severity tones for notifications."""

    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"


class ConsoleNotificationEventKindEnum(StrEnum):
    """Event kinds broadcast over the Redis Pub/Sub channel and SSE relay."""

    SNAPSHOT = "snapshot"
    CREATED = "created"
    UPDATED = "updated"
    READ_ALL = "read_all"
    DELETED = "deleted"
    CLEARED = "cleared"


class ConsoleNotificationRedisEnum(StrEnum):
    """Canonical Redis keys and Pub/Sub channel names for Console notifications."""

    PUBSUB_CHANNEL = "heterarchy:notifications:pubsub"
    INDEX_KEY = "heterarchy:notif:index"
    ITEM_KEY_PREFIX = "heterarchy:notif:item:"
    TOMBSTONE_KEY_PREFIX = "heterarchy:notif:tombstone:"
    CLEARED_AT_KEY = "heterarchy:notif:cleared_at"
    REVISION_KEY = "heterarchy:notif:rev"
    RECIPIENT_PREFIX = "heterarchy:notif:rcpt:"


class ConsoleNotificationBudgetEnum(IntEnum):
    """Bounded retention, capacity, and SSE framing limits for Console notifications."""

    RETENTION_DAYS = 3
    RETENTION_SECONDS = 259_200
    RETENTION_MS = 259_200_000
    MAX_HISTORY_ITEMS = 100
    TITLE_MAX_CHARS = 160
    BODY_MAX_CHARS = 600
    COMMAND_TIMEOUT_MS = 2_500
    RECONCILE_TIMEOUT_SECONDS = 2
    SSE_KEEPALIVE_SECONDS = 15
    SSE_MAX_FRAME_BYTES = 65_536
    SSE_DEADLINE_SECONDS = 86_400
    CAS_MAX_RETRIES = 6
    RECONCILE_POLL_INTERVAL_SECONDS = 15
    MAX_TRACKED_RECIPIENTS = 64
    MAX_PENDING_RETRY_TARGETS = 128
    MAX_DETAIL_FETCHES_PER_RECONCILE = 16
    MAX_TRIAGE_BATCH_IDS = 100
