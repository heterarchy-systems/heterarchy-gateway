"""SSE catch-up prefix and live tail response for verified execution snapshots."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from uuid import UUID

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
_SOURCE_POLL_INTERVAL_SECONDS = 0.2
_SOURCE_HEARTBEAT_POLLS = 20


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


class EmptySnapshotOutputStream:
    """Emit an empty prefix (and terminal completion when settled) if source output returns 404."""

    def __init__(self, *, verified: VerifiedExecutionSnapshotDto, from_offset: int) -> None:
        """Bind verified snapshot metadata and starting byte offset.

        Args:
            verified: Authoritative Orchestration snapshot record projection.
            from_offset: Starting byte offset requested by the stream caller.
        Return:
            None.
        """
        self._verified = verified
        self._from_offset = from_offset

    async def stream(self) -> AsyncGenerator[bytes]:
        """Yield an empty snapshot prefix and optional terminal completion frame.

        Args:
            None.
        Return:
            UTF-8 SSE frame byte chunks.
        """
        prefix_payload = SnapshotOutputPrefixEventDto(
            snapshot_id=self._verified.snapshot_id,
            workspace_id=self._verified.workspace_id,
            offset=self._from_offset,
            text="",
            status=self._verified.status,
        ).to_dict()
        yield _encode_output_sse_frame(
            event_name=SnapshotOutputStreamEventEnum.SNAPSHOT_PREFIX,
            payload=prefix_payload,
        )
        if self._verified.status in _TERMINAL_LEDGER_STATUSES:
            completed_payload = SnapshotOutputCompletedEventDto(
                snapshot_id=self._verified.snapshot_id,
                total_bytes=self._from_offset,
                status=self._verified.status,
                exit_code=self._verified.exit_code,
            ).to_dict()
            yield _encode_output_sse_frame(
                event_name=SnapshotOutputStreamEventEnum.COMPLETED,
                payload=completed_payload,
            )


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
    """Apply bounded send timeouts for snapshot output SSE responses."""

    def __init__(
        self, stream_relay: EmptySnapshotOutputStream | SourceSnapshotOutputStream
    ) -> None:
        """Bind the response body to its snapshot stream owner.

        Args:
            stream_relay: Source or empty-fallback snapshot stream owner.
        Return:
            None.
        """
        self._stream_relay = stream_relay
        super().__init__(
            body=stream_relay.stream(),
            send_timeout_seconds=SnapshotOutputStreamLimitEnum.SEND_TIMEOUT_MS / 1000,
        )


async def open_snapshot_output_stream(
    *,
    orchestration_calling: OrchestrationCalling,
    workspace_id: UUID,
    snapshot_id: UUID,
    filters: ExecutionSnapshotOutputStreamFilter,
) -> SnapshotOutputStreamingResponse:
    """Verify snapshot ownership upstream, then open a source-backed SSE stream.

    Args:
        orchestration_calling: Request-scoped Orchestration caller.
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
    return SnapshotOutputStreamingResponse(
        stream_relay=EmptySnapshotOutputStream(
            verified=verified,
            from_offset=filters.from_offset,
        )
    )
