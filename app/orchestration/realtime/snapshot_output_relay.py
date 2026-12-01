"""Bounded in-memory execution-snapshot output buffer and live subscriber relay."""

import asyncio
from collections import OrderedDict, deque
from dataclasses import dataclass
from threading import Lock
from uuid import UUID

from app.shared.ingredient_element.orchestration.autonomy_enums import (
    LaunchLedgerStatusEnum,
    SnapshotOutputRelayItemKindEnum,
    SnapshotOutputStreamLimitEnum,
)

_DELTA_CHUNK_MAX_BYTES = 12_288


@dataclass(frozen=True, slots=True, kw_only=True)
class SnapshotOutputRelayItemDto:
    """One incremental delta or terminal completion item queued for an SSE subscriber."""

    kind: SnapshotOutputRelayItemKindEnum
    offset: int
    chunk: str
    status: str
    exit_code: int | None


class SnapshotOutputSubscription:
    """Bounded subscriber queue bound to one active event loop."""

    def __init__(
        self,
        *,
        key: tuple[UUID, UUID],
        loop: asyncio.AbstractEventLoop,
    ) -> None:
        """Initialize a bounded subscriber queue.

        Args:
            key: Scoped ``(workspace_id, snapshot_id)`` key owning this subscription.
            loop: Event loop owning the SSE response generator.
        Return:
            None.
        """
        self.key = key
        self.loop = loop
        self.queue: asyncio.Queue[SnapshotOutputRelayItemDto] = asyncio.Queue(maxsize=64)
        if self.queue.maxsize != SnapshotOutputStreamLimitEnum.QUEUE_MAX_EVENTS:
            raise RuntimeError("Snapshot output queue capacity no longer matches its contract")
        self.overflow_event = asyncio.Event()
        self.dropped = False


@dataclass(frozen=True, slots=True, kw_only=True)
class SnapshotOutputCatchupDto:
    """Atomic prefix snapshot plus optional live subscriber queue."""

    offset: int
    text: str
    producer_active: bool
    terminal: bool
    status: str | None
    exit_code: int | None
    subscription: SnapshotOutputSubscription | None


class _SnapshotOutputEntry:
    """Mutable bounded buffer and active subscribers for one snapshot stream."""

    def __init__(self) -> None:
        """Initialize an empty bounded snapshot buffer.

        Args:
            None.
        Return:
            None.
        """
        self.chunks: deque[tuple[int, int, str]] = deque()
        self.base_offset = 0
        self.total_bytes = 0
        self.retained_bytes = 0
        self.producer_active = False
        self.terminal = False
        self.terminal_status: str | None = None
        self.exit_code: int | None = None
        self.subscribers: list[SnapshotOutputSubscription] = []


def _utf8_safe_split_chunks(*, text: str, max_bytes: int) -> tuple[str, ...]:
    """Split text into valid UTF-8 slices each bounded by ``max_bytes``.

    Args:
        text: Input string chunk from a live producer.
        max_bytes: Maximum UTF-8 byte length per emitted slice.
    Return:
        Non-empty UTF-8 slices preserving original text when concatenated.
    """
    if not text:
        result: tuple[str, ...] = ()
        return result
    slices: list[str] = []
    start = 0
    while start < len(text):
        end = _next_utf8_end(text=text, start=start, max_bytes=max_bytes)
        slices.append(text[start:end])
        start = end
    result = tuple(slices)
    return result


def _next_utf8_end(*, text: str, start: int, max_bytes: int) -> int:
    """Advance from ``start`` without exceeding ``max_bytes`` UTF-8 bytes.

    Args:
        text: Source text being partitioned.
        start: Inclusive starting character index.
        max_bytes: Byte cap per chunk.
    Return:
        Exclusive ending character index strictly greater than ``start``.
    """
    byte_count = 0
    index = start
    while index < len(text):
        char_bytes = len(text[index].encode("utf-8"))
        if byte_count + char_bytes > max_bytes and index > start:
            break
        byte_count += char_bytes
        index += 1
    result = index
    return result


def _slice_chunk_from_byte(*, chunk_start: int, chunk_text: str, from_offset: int) -> str:
    """Return the portion of one chunk starting at or after ``from_offset``.

    Args:
        chunk_start: Byte offset of the first byte of ``chunk_text``.
        chunk_text: Complete UTF-8 text of the stored chunk.
        from_offset: Requested catch-up byte offset.
    Return:
        UTF-8 string suffix starting at a valid character boundary.
    """
    if from_offset <= chunk_start:
        result = chunk_text
        return result
    encoded = chunk_text.encode("utf-8")
    local_start = from_offset - chunk_start
    while local_start < len(encoded) and (encoded[local_start] & 0xC0) == 0x80:
        local_start += 1
    result = encoded[local_start:].decode("utf-8")
    return result


def _slice_entry_prefix(*, entry: _SnapshotOutputEntry, from_offset: int) -> tuple[int, str]:
    """Slice retained UTF-8 output from ``from_offset`` up to ``entry.total_bytes``.

    Args:
        entry: Retained snapshot output entry.
        from_offset: Non-negative caller byte offset.
    Return:
        Tuple of ``(current_total_bytes, sliced_text)``.
    """
    if from_offset >= entry.total_bytes:
        result = entry.total_bytes, ""
        return result
    parts = [
        _slice_chunk_from_byte(
            chunk_start=chunk_start,
            chunk_text=chunk_text,
            from_offset=from_offset,
        )
        for chunk_start, chunk_end, chunk_text in entry.chunks
        if chunk_end > from_offset
    ]
    result = entry.total_bytes, "".join(parts)
    return result


def _trim_entry_to_budget(*, entry: _SnapshotOutputEntry, max_buffer_bytes: int) -> None:
    """Evict the oldest prefix bytes whenever retained text exceeds ``max_buffer_bytes``.

    Args:
        entry: Snapshot output buffer to bound.
        max_buffer_bytes: Maximum retained UTF-8 byte budget per stream.
    Return:
        None.
    """
    while entry.retained_bytes > max_buffer_bytes and entry.chunks:
        chunk_start, chunk_end, chunk_text = entry.chunks.popleft()
        chunk_len = chunk_end - chunk_start
        excess = entry.retained_bytes - max_buffer_bytes
        if chunk_len <= excess:
            entry.retained_bytes -= chunk_len
            entry.base_offset = chunk_end
            continue
        encoded = chunk_text.encode("utf-8")
        cut = excess
        while cut < len(encoded) and (encoded[cut] & 0xC0) == 0x80:
            cut += 1
        trimmed_text = encoded[cut:].decode("utf-8")
        entry.chunks.appendleft((chunk_start + cut, chunk_end, trimmed_text))
        entry.retained_bytes -= cut
        entry.base_offset = chunk_start + cut
        break


def _enqueue_or_drop(
    subscription: SnapshotOutputSubscription,
    item: SnapshotOutputRelayItemDto,
) -> None:
    """Push one item into a subscriber queue or mark the slow consumer dropped.

    Args:
        subscription: Target SSE subscriber queue owner.
        item: Delta or completion item to enqueue.
    Return:
        None.
    """
    if subscription.dropped:
        return
    try:
        subscription.queue.put_nowait(item)
    except asyncio.QueueFull:
        subscription.dropped = True
        subscription.overflow_event.set()


def _dispatch_to_subscription(
    *,
    subscription: SnapshotOutputSubscription,
    item: SnapshotOutputRelayItemDto,
) -> None:
    """Deliver an item onto the subscriber's owning event loop safely.

    Args:
        subscription: Subscriber bound to an ASGI event loop.
        item: Delta or completion item to enqueue.
    Return:
        None.
    """
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None
    if running_loop is subscription.loop:
        _enqueue_or_drop(subscription=subscription, item=item)
        return
    try:
        subscription.loop.call_soon_threadsafe(_enqueue_or_drop, subscription, item)
    except RuntimeError:
        subscription.dropped = True


def _evict_oldest_stream(
    *,
    buffers: OrderedDict[tuple[UUID, UUID], _SnapshotOutputEntry],
    max_streams: int,
) -> None:
    """Bound the total number of retained snapshot buffers via LRU eviction.

    Args:
        buffers: Ordered LRU map of snapshot stream buffers.
        max_streams: Maximum retained snapshot entries.
    Return:
        None.
    """
    while len(buffers) > max_streams:
        buffers.popitem(last=False)


class SnapshotOutputRelay:
    """Bounded thread-safe and asyncio-safe catch-up and tail relay per snapshot."""

    def __init__(
        self,
        *,
        max_streams: int,
        max_buffer_bytes: int,
    ) -> None:
        """Initialize bounded in-memory output storage.

        Args:
            max_streams: Maximum retained snapshot streams.
            max_buffer_bytes: Maximum retained UTF-8 bytes per stream.
        Return:
            None.
        """
        self._lock = Lock()
        self._max_streams = max_streams
        self._max_buffer_bytes = max_buffer_bytes
        self._buffers: OrderedDict[tuple[UUID, UUID], _SnapshotOutputEntry] = OrderedDict()

    def _entry_for(self, *, key: tuple[UUID, UUID]) -> _SnapshotOutputEntry:
        """Fetch or create a bounded buffer entry under lock.

        Args:
            key: Scoped ``(workspace_id, snapshot_id)`` key.
        Return:
            Existing or newly allocated buffer entry.
        """
        entry = self._buffers.get(key)
        if entry is None:
            entry = _SnapshotOutputEntry()
            self._buffers[key] = entry
            _evict_oldest_stream(buffers=self._buffers, max_streams=self._max_streams)
        else:
            self._buffers.move_to_end(key)
        return entry

    def begin_stream(self, *, workspace_id: UUID, snapshot_id: UUID) -> None:
        """Attach a live output producer for a workspace-confined snapshot.

        Args:
            workspace_id: Owning Workspace UUID.
            snapshot_id: Execution snapshot UUID.
        Return:
            None.
        """
        key = (workspace_id, snapshot_id)
        with self._lock:
            entry = self._entry_for(key=key)
            if not entry.terminal:
                entry.producer_active = True

    def append_chunk(self, *, workspace_id: UUID, snapshot_id: UUID, chunk: str) -> int:
        """Append one UTF-8 output chunk and notify live subscribers.

        Args:
            workspace_id: Owning Workspace UUID.
            snapshot_id: Execution snapshot UUID.
            chunk: UTF-8 text chunk emitted by the snapshot execution.
        Return:
            Updated total byte offset for this snapshot.
        """
        key = (workspace_id, snapshot_id)
        with self._lock:
            entry = self._entry_for(key=key)
            if entry.terminal:
                raise ValueError("Cannot append output after snapshot stream completion")
            entry.producer_active = True
            slices = _utf8_safe_split_chunks(text=chunk, max_bytes=_DELTA_CHUNK_MAX_BYTES)
            items: list[SnapshotOutputRelayItemDto] = []
            for piece in slices:
                piece_bytes = len(piece.encode("utf-8"))
                start_offset = entry.total_bytes
                end_offset = start_offset + piece_bytes
                entry.chunks.append((start_offset, end_offset, piece))
                entry.total_bytes = end_offset
                entry.retained_bytes += piece_bytes
                items.append(
                    SnapshotOutputRelayItemDto(
                        kind=SnapshotOutputRelayItemKindEnum.DELTA,
                        offset=end_offset,
                        chunk=piece,
                        status="",
                        exit_code=None,
                    )
                )
            _trim_entry_to_budget(entry=entry, max_buffer_bytes=self._max_buffer_bytes)
            entry.subscribers = [sub for sub in entry.subscribers if not sub.dropped]
            subscribers = list(entry.subscribers)
            total_bytes = entry.total_bytes
        for sub in subscribers:
            for item in items:
                _dispatch_to_subscription(subscription=sub, item=item)
        result = total_bytes
        return result

    def complete_stream(
        self,
        *,
        workspace_id: UUID,
        snapshot_id: UUID,
        status: LaunchLedgerStatusEnum,
        exit_code: int | None,
    ) -> int:
        """Mark a snapshot stream terminal and flush completion to subscribers.

        Args:
            workspace_id: Owning Workspace UUID.
            snapshot_id: Execution snapshot UUID.
            status: Terminal LaunchLedgerStatus recorded for the snapshot.
            exit_code: Observed process exit code, or null.
        Return:
            Final total output byte count.
        """
        key = (workspace_id, snapshot_id)
        with self._lock:
            entry = self._entry_for(key=key)
            entry.producer_active = False
            entry.terminal = True
            entry.terminal_status = status.value
            entry.exit_code = exit_code
            subscribers = [sub for sub in entry.subscribers if not sub.dropped]
            entry.subscribers.clear()
            total_bytes = entry.total_bytes
        completion = SnapshotOutputRelayItemDto(
            kind=SnapshotOutputRelayItemKindEnum.COMPLETED,
            offset=total_bytes,
            chunk="",
            status=status.value,
            exit_code=exit_code,
        )
        for sub in subscribers:
            _dispatch_to_subscription(subscription=sub, item=completion)
        result = total_bytes
        return result

    def open_subscription(
        self,
        *,
        workspace_id: UUID,
        snapshot_id: UUID,
        from_offset: int,
        loop: asyncio.AbstractEventLoop,
        allow_tail: bool,
    ) -> SnapshotOutputCatchupDto:
        """Atomically read catch-up output and attach a live queue if active.

        Args:
            workspace_id: Owning Workspace UUID.
            snapshot_id: Execution snapshot UUID.
            from_offset: Caller byte offset for resuming without replaying from 0.
            loop: Event loop owning the streaming HTTP response.
            allow_tail: Whether the upstream snapshot ledger permits live tailing.
        Return:
            Immutable catch-up slice plus optional live subscription handle.
        """
        key = (workspace_id, snapshot_id)
        with self._lock:
            entry = self._buffers.get(key)
            if entry is None:
                empty_result = SnapshotOutputCatchupDto(
                    offset=0,
                    text="",
                    producer_active=False,
                    terminal=False,
                    status=None,
                    exit_code=None,
                    subscription=None,
                )
                return empty_result
            self._buffers.move_to_end(key)
            offset, text = _slice_entry_prefix(entry=entry, from_offset=from_offset)
            subscription: SnapshotOutputSubscription | None = None
            if allow_tail and entry.producer_active and not entry.terminal:
                subscription = SnapshotOutputSubscription(key=key, loop=loop)
                entry.subscribers.append(subscription)
            result = SnapshotOutputCatchupDto(
                offset=offset,
                text=text,
                producer_active=entry.producer_active,
                terminal=entry.terminal,
                status=entry.terminal_status,
                exit_code=entry.exit_code,
                subscription=subscription,
            )
            return result

    def close_subscription(self, *, subscription: SnapshotOutputSubscription) -> None:
        """Detach a closed or cancelled subscriber from its snapshot buffer.

        Args:
            subscription: Subscription handle previously returned by ``open_subscription``.
        Return:
            None.
        """
        with self._lock:
            entry = self._buffers.get(subscription.key)
            if entry is None:
                return
            subscription.dropped = True
            entry.subscribers = [item for item in entry.subscribers if item is not subscription]
