"""Authoritative Discussion epoch-completion reconciliation into 3-day Redis notifications."""

import logging
from datetime import datetime, timedelta, timezone

from fastapi import status

from app.console.schema.notifications.console_notification_schema import (
    PublishConsoleNotificationRequest,
)
from app.console.utils.discussion_request_validation_utils import validate_discussion_path_segment
from app.console.utils.json_field_utils import (
    as_json_array,
    as_json_object,
    optional_non_empty_str,
)
from app.console.utils.notification_key_utils import (
    NotificationRecipientNamespace,
    build_recipient_namespace,
)
from app.console.utils.notification_mutation_utils import persist_notification_atomically
from app.console.utils.redis_resp_client import RedisEndpoint
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    DiscussionBudgetEnum,
    DiscussionTerminationReasonEnum,
)
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationCategoryEnum,
    ConsoleNotificationTargetModeEnum,
    ConsoleNotificationToneEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.types.base_types import JsonObject
from app.shared.types.upstream_exchange import UpstreamExchangePolicy

_LOGGER = logging.getLogger(__name__)
_KST_TZ = timezone(timedelta(hours=9))
_NOTIFIABLE_TERMINATION_REASONS = (
    DiscussionTerminationReasonEnum.CONVERGED.value,
    DiscussionTerminationReasonEnum.MAX_ROUNDS_REACHED.value,
)


def _truncate_text(*, text: str, max_chars: int) -> str:
    """Truncate whitespace-normalized text safely within a character budget.

    Args:
        text: Source UTF-8 text.
        max_chars: Maximum allowed character length.
    Return:
        Trimmed text guaranteed non-empty when source has content, bounded to max_chars.
    """
    cleaned = text.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars <= 1:
        return cleaned[:max_chars]
    bounded = f"{cleaned[: max_chars - 1].rstrip()}…"
    return bounded


def _format_kst_timestamp(*, epoch_ms: int) -> str:
    """Format epoch milliseconds into a concise KST timestamp label.

    Args:
        epoch_ms: Unix timestamp in milliseconds.
    Return:
        Formatted Korean time string in Asia/Seoul (UTC+9).
    """
    dt = datetime.fromtimestamp(epoch_ms / 1000.0, tz=_KST_TZ)
    formatted = dt.strftime("%Y-%m-%d %H:%M KST")
    return formatted


def _optional_int(*, obj: JsonObject, key: str) -> int | None:
    """Extract an integer field rejecting booleans from a JSON object.

    Args:
        obj: Source JSON mapping.
        key: Target field name.
    Return:
        Integer value or None if absent/invalid.
    """
    raw = obj.get(key)
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    return raw


def _extract_reopenable_turn_seqs(*, session_obj: JsonObject) -> set[int] | None:
    """Collect valid reopenable turn sequence numbers when full session ``turns`` are present.

    Args:
        session_obj: Raw Discussion session JSON object.
    Return:
        Set of valid 1-based turnSeq values with non-empty text, or None if summary lacks ``turns``.
    """
    raw_turns = as_json_array(value=session_obj.get("turns"))
    if raw_turns is None:
        return None
    reopenable: set[int] = set()
    for entry in raw_turns:
        turn_obj = as_json_object(value=entry)
        if turn_obj is None:
            continue
        turn_seq = _optional_int(obj=turn_obj, key="turnSeq")
        turn_text = optional_non_empty_str(value=turn_obj.get("text"))
        if turn_seq is not None and turn_seq >= 1 and turn_text is not None:
            reopenable.add(turn_seq)
    return reopenable


def _collect_completion_objects(*, session_obj: JsonObject) -> list[JsonObject]:
    """Extract ordered durable epoch completion records from a summary or full session payload.

    Args:
        session_obj: Raw Discussion session summary or detail JSON object.
    Return:
        Deduplicated list of completion record mappings ordered by epochNumber ascending.
    """
    by_epoch: dict[int, JsonObject] = {}
    raw_completions = as_json_array(value=session_obj.get("epochCompletions"))
    if raw_completions is not None:
        for entry in raw_completions:
            comp_obj = as_json_object(value=entry)
            if comp_obj is None:
                continue
            epoch_num = _optional_int(obj=comp_obj, key="epochNumber")
            if epoch_num is not None and epoch_num >= 1:
                by_epoch[epoch_num] = comp_obj
    latest_obj = as_json_object(value=session_obj.get("latestCompletion"))
    if latest_obj is not None:
        latest_epoch = _optional_int(obj=latest_obj, key="epochNumber")
        if latest_epoch is not None and latest_epoch >= 1:
            by_epoch.setdefault(latest_epoch, latest_obj)
    ordered = [by_epoch[key] for key in sorted(by_epoch)]
    return ordered


def _build_completion_publish_request(
    *,
    session_id: str,
    session_title: str,
    project_id: str | None,
    completion_obj: JsonObject,
    now_ms: int,
    reopenable_turn_seqs: set[int] | None,
    is_missed_recovery: bool,
) -> PublishConsoleNotificationRequest | None:
    """Build a validated notification publish request from one authoritative completion record.

    Args:
        session_id: Discussion session identifier.
        session_title: Display title of the Discussion session.
        completion_obj: Raw DiscussionEpochCompletion JSON object.
        now_ms: Current Unix timestamp in milliseconds.
        reopenable_turn_seqs: Verified reopenable turnSeq set when full turns were fetched.
        is_missed_recovery: True for offline backfill (suppresses native OS chime); False for live.
    Return:
        PublishConsoleNotificationRequest or None when ineligible, expired, or unopenable.
    """
    epoch_number = _optional_int(obj=completion_obj, key="epochNumber")
    ended_at_ms = _optional_int(obj=completion_obj, key="endedAtMs")
    conclusion_turn_seq = _optional_int(obj=completion_obj, key="conclusionTurnSeq")
    termination_reason = optional_non_empty_str(value=completion_obj.get("terminationReason"))
    summary_headline = optional_non_empty_str(value=completion_obj.get("summaryHeadline"))

    if (
        epoch_number is None
        or epoch_number < 1
        or ended_at_ms is None
        or ended_at_ms < 0
        or conclusion_turn_seq is None
        or conclusion_turn_seq < 1
    ):
        return None
    if termination_reason is not None and termination_reason not in _NOTIFIABLE_TERMINATION_REASONS:
        return None
    if reopenable_turn_seqs is not None and conclusion_turn_seq not in reopenable_turn_seqs:
        return None

    cutoff_ms = now_ms - int(ConsoleNotificationBudgetEnum.RETENTION_MS)
    if ended_at_ms < cutoff_ms or ended_at_ms > now_ms + 60_000:
        return None

    dedupe_key = f"disc-epoch:{session_id}:{epoch_number}"
    kst_str = _format_kst_timestamp(epoch_ms=ended_at_ms)
    missed_body = (
        f"부재중 토론 종료 — \u2018{session_title}\u2019의 {epoch_number}회차 토론이 {kst_str}에 "
        "끝났습니다. 이 알림을 누르면 해당 회차의 최종 정리가 열립니다."
    )
    is_max_rounds = termination_reason == DiscussionTerminationReasonEnum.MAX_ROUNDS_REACHED.value
    if is_max_rounds and summary_headline is not None:
        raw_body = summary_headline
    elif is_missed_recovery:
        raw_body = missed_body
    elif summary_headline is not None:
        raw_body = summary_headline
    else:
        raw_body = missed_body

    tone = (
        ConsoleNotificationToneEnum.WARNING
        if is_max_rounds
        else ConsoleNotificationToneEnum.SUCCESS
    )
    request = PublishConsoleNotificationRequest(
        title=_truncate_text(
            text=f"토론 완료: {session_title}",
            max_chars=int(ConsoleNotificationBudgetEnum.TITLE_MAX_CHARS),
        ),
        body=_truncate_text(
            text=raw_body,
            max_chars=int(ConsoleNotificationBudgetEnum.BODY_MAX_CHARS),
        ),
        category=ConsoleNotificationCategoryEnum.DISCUSSION,
        tone=tone,
        nativeDelivered=is_missed_recovery,
        targetMode=ConsoleNotificationTargetModeEnum.DISCUSSION,
        projectId=project_id,
        entityId=session_id,
        nodeId=None,
        eventSeq=conclusion_turn_seq,
        targetSessionId=session_id,
        targetTurnSeq=conclusion_turn_seq,
        epochNumber=epoch_number,
        dedupeKey=dedupe_key,
        createdAtMs=ended_at_ms,
    )
    return request


def _extract_requests_from_session_object(
    *,
    session_obj: JsonObject,
    now_ms: int,
    is_missed_recovery: bool,
) -> list[PublishConsoleNotificationRequest]:
    """Build all eligible epoch-completion notification requests from one session payload.

    Args:
        session_obj: Raw Discussion session summary or full detail JSON object.
        now_ms: Current Unix epoch milliseconds.
        is_missed_recovery: True for offline backfill; False for live ``done``-triggered write.
    Return:
        List of PublishConsoleNotificationRequest entries ordered oldest-to-newest epoch.
    """
    session_id = optional_non_empty_str(value=session_obj.get("sessionId"))
    if session_id is None:
        return []
    session_title = optional_non_empty_str(value=session_obj.get("title")) or "토론"
    project_id = optional_non_empty_str(value=session_obj.get("projectId")) or (
        optional_non_empty_str(value=session_obj.get("workspaceId"))
    )
    reopenable_turns = _extract_reopenable_turn_seqs(session_obj=session_obj)
    completions = _collect_completion_objects(session_obj=session_obj)
    requests: list[PublishConsoleNotificationRequest] = []
    for comp_obj in completions:
        candidate = _build_completion_publish_request(
            session_id=session_id,
            session_title=session_title,
            project_id=project_id,
            completion_obj=comp_obj,
            now_ms=now_ms,
            reopenable_turn_seqs=reopenable_turns,
            is_missed_recovery=is_missed_recovery,
        )
        if candidate is not None:
            requests.append(candidate)
    return requests


def _reconcile_policy() -> UpstreamExchangePolicy:
    """Build bounded Orchestration JSON read policy for completion reconciliation.

    Args:
        None.
    Return:
        UpstreamExchangePolicy bounded to Discussion response and reconcile timeout budgets.
    """
    policy = UpstreamExchangePolicy(
        max_response_bytes=int(DiscussionBudgetEnum.MAX_EXCHANGE_RESPONSE_BYTES),
        max_request_bytes=None,
        timeout_seconds=float(ConsoleNotificationBudgetEnum.RECONCILE_TIMEOUT_SECONDS),
        unbounded_read_timeout=False,
    )
    return policy


async def reconcile_session_completion(
    *,
    endpoint: RedisEndpoint,
    orchestration_calling: OrchestrationCalling,
    session_id: str,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace | None = None,
    is_missed_recovery: bool = False,
    publish_pubsub: bool = True,
    raise_on_redis_error: bool = False,
) -> bool:
    """Query authoritative ``GET /v1/discussions/{session_id}`` and persist verified completions.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        orchestration_calling: Authorized Orchestration HTTP caller for the target recipient.
        session_id: Target Discussion session identifier.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        namespace: Optional recipient namespace isolating keys and Pub/Sub channel.
        is_missed_recovery: True when recovering offline history; False for live ``done`` trigger.
        publish_pubsub: When True, emit Pub/Sub events for newly persisted completions.
        raise_on_redis_error: When True, re-raise BaseExcept on before-store Redis failure.
    Return:
        True when one or more verified completion notifications were persisted into Redis.
    """
    resolved_ns = namespace if namespace is not None else build_recipient_namespace()
    segment = validate_discussion_path_segment(raw_id=session_id, label="session")
    try:
        exchange = await orchestration_calling.execute_json_exchange(
            method="GET",
            path=f"/v1/discussions/{segment}",
            policy=_reconcile_policy(),
        )
    except Exception:
        _LOGGER.debug(
            "Skipping session completion sync for %s; Orchestration unavailable", session_id
        )
        return False
    if exchange.status_code != status.HTTP_200_OK:
        return False
    session_obj = as_json_object(value=exchange.payload)
    if session_obj is None:
        return False

    requests = _extract_requests_from_session_object(
        session_obj=session_obj,
        now_ms=now_ms,
        is_missed_recovery=is_missed_recovery,
    )
    if not requests:
        return False

    wrote_any = False
    for request in requests:
        try:
            outcome = await persist_notification_atomically(
                endpoint=endpoint,
                request=request,
                now_ms=now_ms,
                timeout_seconds=timeout_seconds,
                redis_pool=redis_pool,
                namespace=resolved_ns,
                publish_pubsub=publish_pubsub,
            )
            if outcome.persisted:
                wrote_any = True
        except BaseExcept:
            if raise_on_redis_error:
                raise
            _LOGGER.debug("Skipping notification persist for %s due to Redis failure", session_id)
            return wrote_any
    return wrote_any


async def reconcile_missed_discussion_completions(
    *,
    endpoint: RedisEndpoint,
    orchestration_calling: OrchestrationCalling,
    now_ms: int,
    timeout_seconds: float,
    redis_pool: RedisConnectionPool,
    namespace: NotificationRecipientNamespace | None = None,
    publish_pubsub: bool = False,
    fetch_multi_epoch_details: bool = False,
) -> bool:
    """Page through durable Orchestration completions and backfill missed notifications.

    Args:
        endpoint: Parsed Redis TCP endpoint.
        orchestration_calling: Authorized Orchestration HTTP client for the target recipient.
        now_ms: Current Unix epoch milliseconds.
        timeout_seconds: Redis socket command timeout.
        namespace: Optional recipient namespace isolating keys and Pub/Sub channel.
        publish_pubsub: When True, emit Pub/Sub events for newly persisted completions.
        fetch_multi_epoch_details: Retained compatibility option; history rows are self-contained.
    Return:
        True when one or more missed-completion notifications were written into Redis.
    """
    resolved_ns = namespace if namespace is not None else build_recipient_namespace()
    policy = _reconcile_policy()
    requests: list[PublishConsoleNotificationRequest] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    page_count = 0
    retention_floor_ms = now_ms - int(ConsoleNotificationBudgetEnum.RETENTION_MS)
    while True:
        page_count += 1
        path = "/v1/discussion-completions?limit=200"
        if cursor is not None:
            path = f"{path}&cursor={cursor}"
        try:
            exchange = await orchestration_calling.execute_json_exchange(
                method="GET",
                path=path,
                policy=policy,
            )
        except Exception as error:
            _LOGGER.debug(
                "Skipping missed-completion recovery; Orchestration request failed with %s",
                type(error).__name__,
            )
            return False
        if exchange.status_code != status.HTTP_200_OK:
            return False
        page_obj = as_json_object(value=exchange.payload)
        raw_items = as_json_array(value=page_obj.get("items")) if page_obj is not None else None
        if raw_items is None:
            return False

        retention_floor_reached = False
        for raw_item in raw_items:
            item_obj = as_json_object(value=raw_item)
            if item_obj is None:
                continue
            session_id = optional_non_empty_str(value=item_obj.get("sessionId"))
            completion_obj = as_json_object(value=item_obj.get("completion"))
            if session_id is None or completion_obj is None:
                continue
            ended_at_ms = _optional_int(obj=completion_obj, key="endedAtMs")
            if ended_at_ms is not None and ended_at_ms < retention_floor_ms:
                retention_floor_reached = True
                break
            session_title = optional_non_empty_str(value=item_obj.get("title")) or "토론"
            project_id = optional_non_empty_str(value=item_obj.get("projectId")) or (
                optional_non_empty_str(value=item_obj.get("workspaceId"))
            )
            candidate = _build_completion_publish_request(
                session_id=session_id,
                session_title=session_title,
                project_id=project_id,
                completion_obj=completion_obj,
                now_ms=now_ms,
                reopenable_turn_seqs=None,
                is_missed_recovery=True,
            )
            if candidate is not None:
                requests.append(candidate)
        if retention_floor_reached:
            break
        next_cursor = (
            optional_non_empty_str(value=page_obj.get("nextCursor"))
            if page_obj is not None
            else None
        )
        if next_cursor is None:
            break
        if next_cursor == cursor or next_cursor in seen_cursors:
            _LOGGER.warning("Stopping completion recovery after a repeated cursor")
            return False
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    if not requests:
        _LOGGER.debug(
            "No eligible Discussion completion notifications found across %s pages", page_count
        )
        return False

    # Persist oldest-to-newest so newest completions are always retained under the 100-item cap.
    ordered_requests = sorted(
        requests,
        key=lambda item: item.created_at_ms if item.created_at_ms is not None else 0,
    )
    wrote_any = False
    persisted_count = 0
    for request in ordered_requests:
        outcome = await persist_notification_atomically(
            endpoint=endpoint,
            request=request,
            now_ms=now_ms,
            timeout_seconds=timeout_seconds,
            redis_pool=redis_pool,
            namespace=resolved_ns,
            publish_pubsub=publish_pubsub,
        )
        if outcome.persisted:
            wrote_any = True
            persisted_count += 1
    _LOGGER.debug(
        "Reconciled %s eligible Discussion completion notifications across %s pages; %s persisted",
        len(ordered_requests),
        page_count,
        persisted_count,
    )
    return wrote_any
