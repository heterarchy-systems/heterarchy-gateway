"""SSE catch-up prefix and live tail response for verified execution snapshots."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from uuid import UUID

import anyio

from app.orchestration.application.autonomy.autonomy_snapshot_output_app import (
    AutonomySnapshotOutputApplication,
)
from app.orchestration.application.inner_dto.autonomy.autonomy_snapshot_output_inner_dto import (
    SnapshotOutputCompletedEventDto,
    SnapshotOutputDeltaEventDto,
    SnapshotOutputPrefixEventDto,
    VerifiedExecutionSnapshotDto,
)
from app.orchestration.application.inner_dto.types.autonomy.autonomy_snapshot_output_types import (
    SnapshotOutputEventDict,
)
from app.orchestration.realtime.snapshot_output_relay import (
    SnapshotOutputCatchupDto,
    SnapshotOutputRelay,
    SnapshotOutputRelayItemDto,
    SnapshotOutputSubscription,
)
from app.orchestration.schema.autonomy.orchestration_autonomy_snapshot_schema import (
    SnapshotOutputChunkSchema,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.autonomy_filter import (
    ExecutionSnapshotFilter,
    ExecutionSnapshotOutputStreamFilter,
)
from app.shared.ingredient_element.orchestration.autonomy_enums import (
    LaunchLedgerStatusEnum,
    SnapshotOutputRelayItemKindEnum,
    SnapshotOutputStreamEventEnum,
    SnapshotOutputStreamLimitEnum,
)
from app.shared.sse.sse_streaming import (
    SSE_KEEPALIVE_BYTES,
    DeadlineStreamingResponse,
    encode_sse_frame,
)
from app.shared.types.json_contract import encode_json, validate_json_object

_TERMINAL_LEDGER_STATUSES = (
    LaunchLedgerStatusEnum.NOT_STARTED,
    LaunchLedgerStatusEnum.EXITED,
    LaunchLedgerStatusEnum.UNKNOWN,
)
_SOURCE_POLL_INTERVAL_SECONDS = 0.5
_SOURCE_HEARTBEAT_POLLS = 20
_RELAY_HEARTBEAT_SECONDS = 15.0


def _encode_output_sse_frame(
    *,
    event_name: SnapshotOutputStreamEventEnum,
    payload: SnapshotOutputEventDict,
) -> bytes:
    """Serialize one typed snapshot output SSE frame.

    Args:
        event_name: Closed SSE event name.
        payload: Closed TypedDict event data payload.
    Return:
        Encoded UTF-8 SSE frame terminated by a blank line.
    """
    data = encode_json(value=validate_json_object(value=payload)).decode("utf-8")
    result = encode_sse_frame(event=event_name.value, data=data)
    return result


def _terminal_status_and_exit(
    *,
    verified: VerifiedExecutionSnapshotDto,
    catchup: SnapshotOutputCatchupDto,
) -> tuple[LaunchLedgerStatusEnum, int | None]:
    """Select source-owned terminal status/exitCode, preferring ledger terminal states."""
    if verified.status in _TERMINAL_LEDGER_STATUSES or catchup.status is None:
        result = verified.status, verified.exit_code
        return result
    result = LaunchLedgerStatusEnum(catchup.status), catchup.exit_code
    return result


async def _cancel_and_join_wait_tasks(
    *,
    tasks: tuple[asyncio.Task[SnapshotOutputRelayItemDto] | asyncio.Task[bool], ...],
) -> asyncio.CancelledError | None:
    """Cancel and join internal wait tasks cleanly even inside a cancelled CancelScope.

    Args:
        tasks: Child tasks created by ``_await_next_item``.
    Return:
        First external ``asyncio.CancelledError`` observed while joining, or None.
    """
    for task in tasks:
        if not task.done():
            task.cancel()
    pending_cancel: asyncio.CancelledError | None = None
    with anyio.CancelScope(shield=True):
        while any(not task.done() for task in tasks):
            try:
                await asyncio.wait(set(tasks))
            except asyncio.CancelledError as cancel_error:
                if pending_cancel is None:
                    pending_cancel = cancel_error
    for task in tasks:
        if not task.cancelled():
            task_error = task.exception()
            if isinstance(task_error, BaseException) and not isinstance(task_error, Exception):
                raise task_error
    return pending_cancel


async def _await_next_item(
    *,
    subscription: SnapshotOutputSubscription,
    timeout_seconds: float | None = None,
) -> SnapshotOutputRelayItemDto | None:
    """Wait for the next buffered delta/completion item, keepalive timeout, or overflow.

    Args:
        subscription: Active bounded queue and overflow signal.
        timeout_seconds: Optional idle wait timeout returning None for keepalive emission.
    Return:
        Next queued relay item before overflow, or None when idle timeout expires.
    """
    if subscription.dropped and subscription.queue.empty():
        raise RuntimeError("Snapshot output subscriber exceeded bounded queue capacity")
    queue_task: asyncio.Task[SnapshotOutputRelayItemDto] = asyncio.create_task(
        subscription.queue.get()
    )
    overflow_task: asyncio.Task[bool] = asyncio.create_task(subscription.overflow_event.wait())
    try:
        done, pending = await asyncio.wait(
            (queue_task, overflow_task),
            timeout=timeout_seconds,
            return_when=asyncio.FIRST_COMPLETED,
        )
        pending_cancel = await _cancel_and_join_wait_tasks(tasks=tuple(pending))
        if pending_cancel is not None:
            raise pending_cancel
        if not done:
            return None
        if queue_task in done:
            result = queue_task.result()
            return result
    except BaseException:
        await _cancel_and_join_wait_tasks(tasks=(queue_task, overflow_task))
        raise
    raise RuntimeError("Snapshot output subscriber exceeded bounded queue capacity")


class SnapshotOutputStreamRelay:
    """Own catch-up emission, bounded tail streaming, and disconnect cleanup."""

    def __init__(
        self,
        *,
        relay: SnapshotOutputRelay,
        verified: VerifiedExecutionSnapshotDto,
        catchup: SnapshotOutputCatchupDto,
    ) -> None:
        """Bind verified snapshot metadata and atomic catch-up state.

        Args:
            relay: Shared bounded snapshot output relay.
            verified: Authoritative Orchestration snapshot record projection.
            catchup: Initial prefix slice and optional live queue subscription.
        Return:
            None.
        """
        self._relay = relay
        self._verified = verified
        self._catchup = catchup
        self._closed = False

    def close_sync_subscription(self) -> None:
        """Detach any active subscription idempotently.

        Args:
            None.
        Return:
            None.
        """
        if self._closed:
            return
        self._closed = True
        if self._catchup.subscription is not None:
            self._relay.close_subscription(subscription=self._catchup.subscription)

    async def stream(self) -> AsyncGenerator[bytes]:
        """Yield catch-up prefix, incremental delta frames, and terminal completion.

        Args:
            None.
        Return:
            UTF-8 SSE frame byte chunks.
        """
        try:
            prefix_payload = SnapshotOutputPrefixEventDto(
                snapshot_id=self._verified.snapshot_id,
                workspace_id=self._verified.workspace_id,
                offset=self._catchup.offset,
                text=self._catchup.text,
                status=self._verified.status,
            ).to_dict()
            yield _encode_output_sse_frame(
                event_name=SnapshotOutputStreamEventEnum.SNAPSHOT_PREFIX,
                payload=prefix_payload,
            )
            subscription = self._catchup.subscription
            if subscription is None:
                final_status, final_exit_code = _terminal_status_and_exit(
                    verified=self._verified,
                    catchup=self._catchup,
                )
                match final_status:
                    case terminal if terminal in _TERMINAL_LEDGER_STATUSES:
                        completed_payload = SnapshotOutputCompletedEventDto(
                            snapshot_id=self._verified.snapshot_id,
                            total_bytes=self._catchup.offset,
                            status=terminal,
                            exit_code=final_exit_code,
                        ).to_dict()
                        yield _encode_output_sse_frame(
                            event_name=SnapshotOutputStreamEventEnum.COMPLETED,
                            payload=completed_payload,
                        )
                return

            last_offset = self._catchup.offset
            while True:
                item = await _await_next_item(
                    subscription=subscription,
                    timeout_seconds=_RELAY_HEARTBEAT_SECONDS,
                )
                match item:
                    case None:
                        yield SSE_KEEPALIVE_BYTES
                    case SnapshotOutputRelayItemDto(kind=SnapshotOutputRelayItemKindEnum.DELTA):
                        last_offset = item.offset
                        delta_payload = SnapshotOutputDeltaEventDto(
                            snapshot_id=self._verified.snapshot_id,
                            offset=item.offset,
                            chunk=item.chunk,
                        ).to_dict()
                        yield _encode_output_sse_frame(
                            event_name=SnapshotOutputStreamEventEnum.DELTA,
                            payload=delta_payload,
                        )
                    case SnapshotOutputRelayItemDto():
                        completed_payload = SnapshotOutputCompletedEventDto(
                            snapshot_id=self._verified.snapshot_id,
                            total_bytes=max(last_offset, item.offset),
                            status=LaunchLedgerStatusEnum(item.status),
                            exit_code=item.exit_code,
                        ).to_dict()
                        yield _encode_output_sse_frame(
                            event_name=SnapshotOutputStreamEventEnum.COMPLETED,
                            payload=completed_payload,
                        )
                        break
        finally:
            self.close_sync_subscription()


class SourceSnapshotOutputStream:
    """Read the authoritative output at each cursor without duplicating its storage."""

    def __init__(
        self,
        *,
        application: AutonomySnapshotOutputApplication,
        verified: VerifiedExecutionSnapshotDto,
        filters: ExecutionSnapshotFilter,
        first: SnapshotOutputChunkSchema,
    ) -> None:
        """Bind source reads to the verified attempt and first output range.

        Args:
            application: Source client preserving the caller authorization.
            verified: Exact workspace, snapshot, and initial ledger state.
            filters: Checked launch attempt key.
            first: Output range validated before sending the HTTP response.
        Return:
            None.
        """
        self._application = application
        self._verified = verified
        self._filters = filters
        self._first = first

    async def stream(self) -> AsyncGenerator[bytes]:
        """Project the source byte ranges and final ledger state into SSE frames.

        Args:
            None.
        Return:
            UTF-8 SSE bytes ordered by source offset.
        """
        snapshot_id = self._verified.snapshot_id
        workspace_id = self._verified.workspace_id
        chunk = self._first
        verified = self._verified
        payload = SnapshotOutputPrefixEventDto(
            snapshot_id=snapshot_id,
            workspace_id=workspace_id,
            offset=chunk.offset,
            text=chunk.text,
            status=verified.status,
        ).to_dict()
        yield _encode_output_sse_frame(
            event_name=SnapshotOutputStreamEventEnum.SNAPSHOT_PREFIX,
            payload=payload,
        )
        idle_polls = 0
        while not chunk.closed:
            await asyncio.sleep(0 if chunk.text else _SOURCE_POLL_INTERVAL_SECONDS)
            chunk = await self._read_next(offset=chunk.offset)
            if chunk.text:
                idle_polls = 0
                delta = SnapshotOutputDeltaEventDto(
                    snapshot_id=snapshot_id, offset=chunk.offset, chunk=chunk.text
                ).to_dict()
                yield _encode_output_sse_frame(
                    event_name=SnapshotOutputStreamEventEnum.DELTA,
                    payload=delta,
                )
                continue
            idle_polls += 1
            if idle_polls == _SOURCE_HEARTBEAT_POLLS:
                idle_polls = 0
                yield SSE_KEEPALIVE_BYTES

        async for terminal_frame in self._stream_terminal_completion(
            verified=verified,
            total_bytes=chunk.offset,
        ):
            yield terminal_frame

    async def _stream_terminal_completion(
        self,
        *,
        verified: VerifiedExecutionSnapshotDto,
        total_bytes: int,
    ) -> AsyncGenerator[bytes]:
        """Poll until the source ledger reaches a terminal status, emitting keepalives.

        Args:
            verified: Latest observed snapshot ledger projection.
            total_bytes: Total UTF-8 bytes streamed from the closed source output.
        Return:
            Keepalive comments followed by the terminal ``completed`` SSE frame.
        """
        snapshot_id = self._verified.snapshot_id
        workspace_id = self._verified.workspace_id
        current = verified
        terminal_idle_polls = 0
        while current.status not in _TERMINAL_LEDGER_STATUSES:
            await asyncio.sleep(_SOURCE_POLL_INTERVAL_SECONDS)
            current = await self._application.verify_snapshot(
                workspace_id=workspace_id, snapshot_id=snapshot_id, filters=self._filters
            )
            terminal_idle_polls += 1
            if (
                current.status not in _TERMINAL_LEDGER_STATUSES
                and terminal_idle_polls == _SOURCE_HEARTBEAT_POLLS
            ):
                terminal_idle_polls = 0
                yield SSE_KEEPALIVE_BYTES
        completed = SnapshotOutputCompletedEventDto(
            snapshot_id=snapshot_id,
            total_bytes=total_bytes,
            status=current.status,
            exit_code=current.exit_code,
        ).to_dict()
        yield _encode_output_sse_frame(
            event_name=SnapshotOutputStreamEventEnum.COMPLETED,
            payload=completed,
        )

    async def _read_next(self, *, offset: int) -> SnapshotOutputChunkSchema:
        """Read the next range from the same source.

        Args:
            offset: Exclusive end offset of the previous range.
        Return:
            Next captured output range.
        """
        chunk = await self._application.read_output(
            workspace_id=self._verified.workspace_id,
            snapshot_id=self._verified.snapshot_id,
            filters=self._filters,
            from_offset=offset,
        )
        if chunk is None:
            raise RuntimeError("Orchestration snapshot output became unavailable")
        return chunk


class SnapshotOutputStreamingResponse(DeadlineStreamingResponse):
    """Apply bounded send timeouts and deterministic disconnect cleanup."""

    def __init__(
        self, stream_relay: SnapshotOutputStreamRelay | SourceSnapshotOutputStream
    ) -> None:
        """Bind the response body to its snapshot stream relay owner.

        Args:
            stream_relay: Catch-up and live delta stream owner.
        Return:
            None.
        """
        self._stream_relay = stream_relay
        super().__init__(
            body=stream_relay.stream(),
            send_timeout_seconds=SnapshotOutputStreamLimitEnum.SEND_TIMEOUT_MS / 1000,
            on_close=self._close_stream_relay,
        )

    async def _close_stream_relay(self) -> None:
        """Close any active relay subscription when the SSE response ends.

        Args:
            None.
        Return:
            None.
        """
        if isinstance(self._stream_relay, SnapshotOutputStreamRelay):
            self._stream_relay.close_sync_subscription()


async def open_snapshot_output_stream(
    *,
    orchestration_calling: OrchestrationCalling,
    output_relay: SnapshotOutputRelay,
    workspace_id: UUID,
    snapshot_id: UUID,
    filters: ExecutionSnapshotOutputStreamFilter,
) -> SnapshotOutputStreamingResponse:
    """Verify snapshot ownership upstream, then open a catch-up + tail SSE stream.

    Args:
        orchestration_calling: Request-scoped Orchestration caller.
        output_relay: Shared bounded snapshot output relay.
        workspace_id: Workspace identity selected by the route path.
        snapshot_id: Snapshot identity selected by the route path.
        filters: Canonical attempt key plus non-negative catch-up byte offset.
    Return:
        Streaming SSE response with clean disconnect teardown.
    """
    application = AutonomySnapshotOutputApplication(orchestration_calling=orchestration_calling)
    attempt = filters.attempt_filter()
    verified = await application.verify_snapshot(
        workspace_id=workspace_id,
        snapshot_id=snapshot_id,
        filters=attempt,
    )
    first = await application.read_output(
        workspace_id=workspace_id,
        snapshot_id=snapshot_id,
        filters=attempt,
        from_offset=filters.from_offset,
    )
    if first is not None:
        return SnapshotOutputStreamingResponse(
            stream_relay=SourceSnapshotOutputStream(
                application=application, verified=verified, filters=attempt, first=first
            )
        )
    allow_tail = verified.status not in _TERMINAL_LEDGER_STATUSES
    catchup = output_relay.open_subscription(
        workspace_id=workspace_id,
        snapshot_id=snapshot_id,
        from_offset=filters.from_offset,
        loop=asyncio.get_running_loop(),
        allow_tail=allow_tail,
    )
    stream_relay = SnapshotOutputStreamRelay(
        relay=output_relay,
        verified=verified,
        catchup=catchup,
    )
    result = SnapshotOutputStreamingResponse(stream_relay=stream_relay)
    return result
