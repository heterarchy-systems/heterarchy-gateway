"""Application logic storing Console notifications in Redis (3-day TTL) and broadcasting via Pub/Sub."""

import logging

from app.console.schema.notifications.console_notification_schema import (
    ConsoleNotificationItem,
    ConsoleNotificationListResponse,
    ConsoleNotificationMutationResponse,
    PublishConsoleNotificationRequest,
)
from app.console.utils.notification_cas_utils import read_notification_revision
from app.console.utils.notification_key_utils import (
    NotificationRecipientNamespace,
    build_recipient_namespace,
    decode_notification_item,
    item_redis_key,
    notification_store_unavailable_error,
)
from app.console.utils.notification_lifecycle_utils import (
    clear_all_notifications_with_tombstones,
    delete_notification_with_tombstone,
    mark_all_unread_atomically,
    mark_single_item_read_atomically,
)
from app.console.utils.notification_mutation_utils import (
    publish_notification_with_dedupe,
)
from app.console.utils.notification_reconcile_utils import (
    reconcile_missed_discussion_completions,
)
from app.console.utils.redis_resp_client import (
    RedisEndpoint,
    RedisRespError,
    RespValue,
    execute_redis_pipeline,
    parse_redis_endpoint,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool

_LOGGER = logging.getLogger(__name__)


def notification_command_timeout_seconds() -> float:
    """Return the bounded Redis command socket timeout in seconds.

    Args:
        None.
    Return:
        Timeout in seconds.
    """
    return float(ConsoleNotificationBudgetEnum.COMMAND_TIMEOUT_MS) / 1000.0


def _extract_string_list(*, frame: RespValue) -> list[str]:
    """Extract string elements from a RESP list reply.

    Args:
        frame: Decoded RESP reply.
    Return:
        Filtered list of UTF-8 strings.
    """
    if not isinstance(frame, list):
        return []
    return [entry for entry in frame if isinstance(entry, str) and entry]


async def load_active_notification_items(
    *,
    endpoint: RedisEndpoint,
    namespace: NotificationRecipientNamespace,
    now_ms: int,
    redis_pool: RedisConnectionPool,
) -> list[ConsoleNotificationItem]:
    """Prune expired index entries and load active notifications within 3-day retention.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        namespace: Isolated recipient Redis namespace.
        now_ms: Current Unix timestamp in milliseconds.
        redis_pool: Shared RedisConnectionPool for socket reuse.
    Return:
        Newest-first list of active ConsoleNotificationItem records.
    """
    cutoff_ms = now_ms - int(ConsoleNotificationBudgetEnum.RETENTION_MS)
    max_index = int(ConsoleNotificationBudgetEnum.MAX_HISTORY_ITEMS) - 1
    index_key = namespace.index_key
    timeout = notification_command_timeout_seconds()

    replies = await execute_redis_pipeline(
        endpoint=endpoint,
        commands=(
            ("ZREMRANGEBYSCORE", index_key, "-inf", str(cutoff_ms)),
            ("ZREVRANGE", index_key, "0", str(max_index)),
        ),
        timeout_seconds=timeout,
        redis_pool=redis_pool,
    )
    ids: list[str] = _extract_string_list(frame=replies[1]) if len(replies) >= 2 else []
    if not ids:
        return []

    mget_reply = await execute_redis_pipeline(
        endpoint=endpoint,
        commands=(
            (
                "MGET",
                *[item_redis_key(notification_id=item_id, namespace=namespace) for item_id in ids],
            ),
        ),
        timeout_seconds=timeout,
        redis_pool=redis_pool,
    )
    raw_values = mget_reply[0] if mget_reply else None
    if not isinstance(raw_values, list):
        return []

    items: list[ConsoleNotificationItem] = []
    stale_ids: list[str] = []
    for item_id, raw_entry in zip(ids, raw_values, strict=False):
        decoded = (
            decode_notification_item(raw_json=raw_entry) if isinstance(raw_entry, str) else None
        )
        if decoded is not None and now_ms - decoded.created_at_ms <= int(
            ConsoleNotificationBudgetEnum.RETENTION_MS
        ):
            items.append(decoded)
        else:
            stale_ids.append(item_id)

    if stale_ids:
        await execute_redis_pipeline(
            endpoint=endpoint,
            commands=(("ZREM", index_key, *stale_ids),),
            timeout_seconds=timeout,
            redis_pool=redis_pool,
        )
    return items


async def load_active_notification_items_and_revision(
    *,
    endpoint: RedisEndpoint,
    namespace: NotificationRecipientNamespace,
    now_ms: int,
    redis_pool: RedisConnectionPool,
) -> tuple[list[ConsoleNotificationItem], int]:
    """Load active notifications alongside the current durable mutation revision.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        namespace: Isolated recipient Redis namespace.
        now_ms: Current Unix epoch milliseconds.
        redis_pool: Shared RedisConnectionPool for socket reuse.
    Return:
        Tuple ``(active_items, durable_revision)``.
    """
    for _attempt in range(int(ConsoleNotificationBudgetEnum.CAS_MAX_RETRIES)):
        revision_before = await read_notification_revision(
            endpoint=endpoint,
            namespace=namespace,
            timeout_seconds=notification_command_timeout_seconds(),
            redis_pool=redis_pool,
        )
        items = await load_active_notification_items(
            endpoint=endpoint,
            namespace=namespace,
            now_ms=now_ms,
            redis_pool=redis_pool,
        )
        revision_after = await read_notification_revision(
            endpoint=endpoint,
            namespace=namespace,
            timeout_seconds=notification_command_timeout_seconds(),
            redis_pool=redis_pool,
        )
        if revision_before == revision_after:
            return items, revision_after
    raise notification_store_unavailable_error(
        detail="Notification Redis snapshot changed past retry budget"
    )


async def count_unread_after_mutation(
    *,
    endpoint: RedisEndpoint,
    namespace: NotificationRecipientNamespace,
    now_ms: int,
    redis_pool: RedisConnectionPool,
) -> int:
    """Count remaining unread notifications cleanly after an atomic mutation commits.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        namespace: Isolated recipient Redis namespace.
        now_ms: Current Unix epoch milliseconds.
        redis_pool: Shared RedisConnectionPool for socket reuse.
    Return:
        Non-negative unread count (0 when readback hits a transient error after commit).
    """
    try:
        items = await load_active_notification_items(
            endpoint=endpoint,
            namespace=namespace,
            now_ms=now_ms,
            redis_pool=redis_pool,
        )
    except RedisRespError, OSError, TimeoutError:
        _LOGGER.debug("Skipping post-commit unread count readback after transient Redis error")
        return 0
    unread = sum(0 if (entry.read or entry.archived) else 1 for entry in items)
    return unread


async def load_reconciled_notification_snapshot(
    *,
    endpoint: RedisEndpoint,
    namespace: NotificationRecipientNamespace,
    orchestration_calling: OrchestrationCalling,
    redis_pool: RedisConnectionPool,
) -> tuple[list[ConsoleNotificationItem], int, bool]:
    """Reconcile missed completions when possible and load active notifications plus revision.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        namespace: Isolated recipient Redis namespace.
        orchestration_calling: Orchestration caller for missed-completion backfill.
        redis_pool: Shared RedisConnectionPool for socket reuse.
    Return:
        Tuple ``(active_items_including_archived, durable_revision, redis_connected)``.
    """
    now_ms = now_epoch_ms()
    try:
        await reconcile_missed_discussion_completions(
            endpoint=endpoint,
            orchestration_calling=orchestration_calling,
            now_ms=now_ms,
            timeout_seconds=notification_command_timeout_seconds(),
            redis_pool=redis_pool,
            namespace=namespace,
        )
        loaded_items, revision = await load_active_notification_items_and_revision(
            endpoint=endpoint,
            namespace=namespace,
            now_ms=now_ms,
            redis_pool=redis_pool,
        )
        return (loaded_items, revision, True)
    except (RedisRespError, OSError, TimeoutError) as error:
        _LOGGER.warning("Notification Redis snapshot unavailable: %s", error)
        return ([], 0, False)


class ConsoleNotificationReadApplication:
    """Read active notifications and backfill missed Orchestration completions via Redis."""

    def __init__(
        self,
        *,
        redis_url: str,
        orchestration_calling: OrchestrationCalling,
        redis_pool: RedisConnectionPool,
        recipient_id: str | None = None,
    ) -> None:
        """Bind Redis endpoint, Orchestration backfill caller, pool, and recipient scope.

        Args:
            redis_url: Validated redis:// endpoint string.
            orchestration_calling: Orchestration client for missed-completion backfill.
            redis_pool: Shared RedisConnectionPool for socket reuse.
            recipient_id: Optional opaque recipient identifier isolating Redis keys and Pub/Sub.
        Return:
            None.
        """
        self._endpoint = parse_redis_endpoint(redis_url=redis_url)
        self._orchestration_calling = orchestration_calling
        self._namespace = build_recipient_namespace(recipient_id=recipient_id)
        self._redis_pool = redis_pool

    async def list_notifications_with_revision(
        self,
    ) -> tuple[ConsoleNotificationListResponse, int]:
        """Read active notifications, backfill missed completions, and return durable revision.

        Args:
            None.
        Return:
            Tuple ``(ConsoleNotificationListResponse, durable_revision)``.
        """
        loaded_items, revision, redis_connected = await load_reconciled_notification_snapshot(
            endpoint=self._endpoint,
            namespace=self._namespace,
            orchestration_calling=self._orchestration_calling,
            redis_pool=self._redis_pool,
        )
        items = [entry for entry in loaded_items if not entry.archived]
        response = ConsoleNotificationListResponse(
            redisConnected=redis_connected,
            channel=self._namespace.pubsub_channel,
            retentionDays=int(ConsoleNotificationBudgetEnum.RETENTION_DAYS),
            items=items,
        )
        result = (response, revision)
        return result


class ConsoleNotificationMutationApplication:
    """Coordinate 3-day Redis notification publish, read, delete, and clear mutations."""

    def __init__(
        self,
        *,
        redis_url: str,
        redis_pool: RedisConnectionPool,
        recipient_id: str | None = None,
    ) -> None:
        """Bind the configured Redis endpoint, pool, and recipient scope.

        Args:
            redis_url: Validated redis:// endpoint string.
            redis_pool: Shared RedisConnectionPool for socket reuse.
            recipient_id: Optional opaque recipient identifier isolating Redis keys and Pub/Sub.
        Return:
            None.
        """
        self._endpoint = parse_redis_endpoint(redis_url=redis_url)
        self._namespace = build_recipient_namespace(recipient_id=recipient_id)
        self._redis_pool = redis_pool

    async def publish_notification(
        self,
        *,
        request: PublishConsoleNotificationRequest,
    ) -> ConsoleNotificationItem:
        """Atomically store a notification with 3-day TTL (`EX 259200`) and broadcast Pub/Sub.

        Args:
            request: Validated notification creation payload.
        Return:
            Created or idempotently merged ConsoleNotificationItem.
        """
        result = await publish_notification_with_dedupe(
            endpoint=self._endpoint,
            request=request,
            now_ms=now_epoch_ms(),
            timeout_seconds=notification_command_timeout_seconds(),
            redis_pool=self._redis_pool,
            namespace=self._namespace,
        )
        return result

    async def mark_read(self, *, notification_id: str) -> ConsoleNotificationMutationResponse:
        """Atomically mark one notification read in Redis and broadcast UPDATED over Pub/Sub.

        Args:
            notification_id: Target notification ID.
        Return:
            ConsoleNotificationMutationResponse with remaining unread count.
        """
        now_ms = now_epoch_ms()
        cleaned_id = notification_id.strip()
        await mark_single_item_read_atomically(
            endpoint=self._endpoint,
            notification_id=cleaned_id,
            now_ms=now_ms,
            timeout_seconds=notification_command_timeout_seconds(),
            redis_pool=self._redis_pool,
            namespace=self._namespace,
        )
        unread = await count_unread_after_mutation(
            endpoint=self._endpoint,
            namespace=self._namespace,
            now_ms=now_ms,
            redis_pool=self._redis_pool,
        )
        result = ConsoleNotificationMutationResponse(
            ok=True,
            redisConnected=True,
            unreadCount=unread,
        )
        return result

    async def mark_all_read(self) -> ConsoleNotificationMutationResponse:
        """Atomically mark all active notifications read in Redis and broadcast READ_ALL.

        Args:
            None.
        Return:
            ConsoleNotificationMutationResponse with unreadCount=0.
        """
        now_ms = now_epoch_ms()
        try:
            active_items = await load_active_notification_items(
                endpoint=self._endpoint,
                namespace=self._namespace,
                now_ms=now_ms,
                redis_pool=self._redis_pool,
            )
        except (OSError, TimeoutError, RedisRespError, ValueError) as error:
            raise notification_store_unavailable_error(
                detail="Notification Redis store is unavailable for mark-all-read"
            ) from error
        unread = await mark_all_unread_atomically(
            endpoint=self._endpoint,
            active_ids=[item.id for item in active_items],
            now_ms=now_ms,
            timeout_seconds=notification_command_timeout_seconds(),
            redis_pool=self._redis_pool,
            namespace=self._namespace,
        )
        result = ConsoleNotificationMutationResponse(
            ok=True,
            redisConnected=True,
            unreadCount=unread,
        )
        return result

    async def delete_notification(
        self,
        *,
        notification_id: str,
    ) -> ConsoleNotificationMutationResponse:
        """Atomically delete one notification, write 3-day tombstones, and broadcast DELETED.

        Args:
            notification_id: Target notification ID.
        Return:
            ConsoleNotificationMutationResponse with updated unread count.
        """
        now_ms = now_epoch_ms()
        cleaned_id = notification_id.strip()
        await delete_notification_with_tombstone(
            endpoint=self._endpoint,
            cleaned_id=cleaned_id,
            now_ms=now_ms,
            timeout_seconds=notification_command_timeout_seconds(),
            redis_pool=self._redis_pool,
            namespace=self._namespace,
        )
        unread = await count_unread_after_mutation(
            endpoint=self._endpoint,
            namespace=self._namespace,
            now_ms=now_ms,
            redis_pool=self._redis_pool,
        )
        result = ConsoleNotificationMutationResponse(
            ok=True,
            redisConnected=True,
            unreadCount=unread,
        )
        return result

    async def clear_all(self) -> ConsoleNotificationMutationResponse:
        """Atomically purge all stored notifications, write tombstones + clear watermark, broadcast.

        Args:
            None.
        Return:
            ConsoleNotificationMutationResponse with unreadCount=0.
        """
        await clear_all_notifications_with_tombstones(
            endpoint=self._endpoint,
            now_ms=now_epoch_ms(),
            timeout_seconds=notification_command_timeout_seconds(),
            redis_pool=self._redis_pool,
            namespace=self._namespace,
        )
        result = ConsoleNotificationMutationResponse(
            ok=True,
            redisConnected=True,
            unreadCount=0,
        )
        return result
