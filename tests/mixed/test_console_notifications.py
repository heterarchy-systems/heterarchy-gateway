"""Contract tests for Console Redis Pub/Sub notifications, CAS races, faults, and isolation."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Never, override

import httpx
import pytest
from fastapi import status

from app.console.application.notifications import console_notification_relay
from app.console.application.notifications.console_notification_app import (
    ConsoleNotificationMutationApplication,
    ConsoleNotificationReadApplication,
)
from app.console.application.notifications.console_notification_reconciler import (
    ConsoleNotificationReconciler,
)
from app.console.application.notifications.console_notification_relay import (
    _iter_notification_pubsub_sse,
)
from app.console.schema.notifications.console_notification_schema import (
    ConsoleNotificationItem,
    ConsoleNotificationListResponse,
    ConsoleNotificationMutationResponse,
    PublishConsoleNotificationRequest,
)
from app.console.utils.notification_key_utils import (
    build_recipient_namespace,
    deterministic_notification_id,
    local_notification_recipient_id,
)
from app.console.utils.notification_mutation_utils import persist_notification_atomically
from app.console.utils.redis_resp_client import iter_pubsub_messages, open_pubsub_subscription
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_notification_enums import (
    ConsoleNotificationBudgetEnum,
    ConsoleNotificationCategoryEnum,
    ConsoleNotificationToneEnum,
)
from app.shared.redis.redis_pool import RedisConnectionPool
from app.shared.redis.resp_wire import (
    WRITER_CLOSE_TIMEOUT_SECONDS,
    RedisRespError,
    close_stream_writer,
    encode_resp_command,
    open_authenticated_socket,
    parse_redis_endpoint,
    read_resp_frame,
)
from app.shared.types.base_types import JsonObject
from tests.shared.gateway_test_builder import GatewayTestClientBuilder
from tests.shared.resp_test_server import (
    MgetBarrier as _MgetBarrier,
)
from tests.shared.resp_test_server import (
    running_resp_server as _running_resp_server,
)
from tests.support.asgi_stream_driver import drive_asgi_stream_request


@pytest.fixture(autouse=True)
def _short_sse_keepalive(monkeypatch: pytest.MonkeyPatch) -> None:
    """Poll the durable revision often enough to observe gap recovery within a test."""
    monkeypatch.setattr(console_notification_relay, "_KEEPALIVE_SECONDS", 0.1)


def _noop_orchestration_calling() -> OrchestrationCalling:
    """Create a lightweight unauthenticated OrchestrationCalling whose backfill is a no-op."""
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _req: httpx.Response(status.HTTP_404_NOT_FOUND)),
        base_url="http://127.0.0.1:7700",
    )
    return OrchestrationCalling(
        client=client,
        base_url="http://127.0.0.1:7700",
        authorization=None,
        trace=None,
        session_id=None,
    )


def _test_pool(redis_url: str) -> RedisConnectionPool:
    """Create a bounded test RedisConnectionPool targeting ``redis_url``."""
    return RedisConnectionPool(
        redis_url=redis_url,
        max_size=4,
        connect_timeout_seconds=1.5,
        command_timeout_seconds=1.5,
        key_prefix="test:",
    )


class ConsoleNotificationApplication:
    """Test-only facade bridging split Read and Mutation notification apps with explicit pool."""

    def __init__(
        self,
        *,
        redis_url: str,
        orchestration_calling: OrchestrationCalling | None,
        recipient_id: str,
        redis_pool: RedisConnectionPool | None,
    ) -> None:
        self.pool = redis_pool if redis_pool is not None else _test_pool(redis_url)
        self._calling = (
            orchestration_calling
            if orchestration_calling is not None
            else _noop_orchestration_calling()
        )
        self._read = ConsoleNotificationReadApplication(
            orchestration_calling=self._calling,
            redis_pool=self.pool,
            recipient_id=recipient_id,
        )
        self._mutate = ConsoleNotificationMutationApplication(
            redis_pool=self.pool,
            recipient_id=recipient_id,
        )

    async def list_notifications_with_revision(
        self,
    ) -> tuple[ConsoleNotificationListResponse, int]:
        return await self._read.list_notifications_with_revision()

    async def publish_notification(
        self,
        *,
        request: PublishConsoleNotificationRequest,
    ) -> ConsoleNotificationItem:
        return await self._mutate.publish_notification(request=request)

    async def mark_read(self, *, notification_id: str) -> ConsoleNotificationMutationResponse:
        return await self._mutate.mark_read(notification_id=notification_id)

    async def mark_all_read(self) -> ConsoleNotificationMutationResponse:
        return await self._mutate.mark_all_read()

    async def delete_notification(
        self, *, notification_id: str
    ) -> ConsoleNotificationMutationResponse:
        return await self._mutate.delete_notification(notification_id=notification_id)

    async def clear_all(self) -> ConsoleNotificationMutationResponse:
        return await self._mutate.clear_all()


def _completion_payload(
    *,
    epoch: int,
    turn_seq: int,
    ended_at_ms: int,
    reason: str = "converged",
    outcome: str = "explicit_consensus",
    disagreement: bool = False,
    headline: str = "토론 종료 — 최종 정리가 확정되었습니다.",
) -> JsonObject:
    return {
        "epochNumber": epoch,
        "conclusionTurnSeq": turn_seq,
        "endedAtMs": ended_at_ms,
        "terminationReason": reason,
        "consensusOutcome": outcome,
        "hasConcreteDisagreement": disagreement,
        "summaryHeadline": headline,
    }


def _parse_sse_notification_data(frame_bytes: bytes) -> JsonObject:
    text = frame_bytes.decode("utf-8")
    raw_json = text.split("data: ", 1)[1].strip()
    decoded = json.loads(raw_json)
    assert isinstance(decoded, dict)
    return decoded


@pytest.mark.asyncio
async def test_redis_notification_lifecycle_ttl_and_live_pubsub() -> None:
    """Verify 3-day TTL (`EX 259200`), Pub/Sub broadcast, read/delete/clear, and offline fallback."""
    async with _running_resp_server() as (redis_url, server_state):
        app = ConsoleNotificationApplication(
            redis_url=redis_url,
            orchestration_calling=None,
            redis_pool=None,
            recipient_id=local_notification_recipient_id(),
        )
        local_namespace = build_recipient_namespace(
            recipient_id=local_notification_recipient_id(),
        )
        endpoint = parse_redis_endpoint(redis_url=redis_url)

        received_pubsub: list[str] = []

        async def _consume_one() -> None:
            reader, writer = await open_pubsub_subscription(
                endpoint=endpoint,
                channel=local_namespace.pubsub_channel,
                connect_timeout_seconds=2.0,
            )
            try:
                async for payload in iter_pubsub_messages(
                    reader=reader,
                    channel=local_namespace.pubsub_channel,
                    poll_timeout_seconds=2.0,
                ):
                    if payload is not None:
                        received_pubsub.append(payload)
                        return
            finally:
                await close_stream_writer(
                    writer=writer, timeout_seconds=WRITER_CLOSE_TIMEOUT_SECONDS
                )

        subscriber_task = asyncio.create_task(_consume_one())
        await asyncio.sleep(0.05)

        published = await app.publish_notification(
            request=PublishConsoleNotificationRequest(
                title="토론 완료 알림",
                body="Redis Pub/Sub 실시간 브로드캐스트 검증",
                category=ConsoleNotificationCategoryEnum.DISCUSSION,
                tone=ConsoleNotificationToneEnum.SUCCESS,
                nativeDelivered=True,
                targetSessionId="disc-redis-1",
            )
        )
        await asyncio.wait_for(subscriber_task, timeout=2.0)

        assert len(received_pubsub) == 1
        assert published.id in received_pubsub[0]
        assert '"kind":"created"' in received_pubsub[0]
        assert json.loads(received_pubsub[0])["revision"] == 1

        stored_ttl = server_state.ttls_ms[f"{local_namespace.item_key_prefix}{published.id}"]
        assert stored_ttl == int(ConsoleNotificationBudgetEnum.RETENTION_MS)
        assert local_namespace.revision_key not in server_state.ttls_ms

        listed, _ = await app.list_notifications_with_revision()
        assert listed.redis_connected is True
        assert listed.retention_days == 3
        assert len(listed.items) == 1
        assert listed.items[0].read is False

        restarted_app = ConsoleNotificationApplication(
            redis_url=redis_url,
            orchestration_calling=None,
            redis_pool=None,
            recipient_id=local_notification_recipient_id(),
        )
        assert [
            entry.id for entry in (await restarted_app.list_notifications_with_revision())[0].items
        ] == [published.id]

        marked = await app.mark_read(notification_id=published.id)
        assert marked.unread_count == 0
        assert (await app.list_notifications_with_revision())[0].items[0].read is True

        cleared = await app.clear_all()
        assert cleared.ok is True
        assert (await app.list_notifications_with_revision())[0].items == []

    offline_app = ConsoleNotificationApplication(
        redis_url="redis://127.0.0.1:1/0",
        orchestration_calling=None,
        redis_pool=None,
        recipient_id=local_notification_recipient_id(),
    )
    offline_list, _ = await offline_app.list_notifications_with_revision()
    assert offline_list.redis_connected is False
    assert offline_list.items == []
    _ = encode_resp_command(parts=("PING",))


@pytest.mark.asyncio
async def test_notification_dedupe_tombstones_missed_completions_and_sse_order() -> None:
    """Verify dedupeKey idempotency, 3-day tombstones, missed-completion recovery, and SSE order."""
    async with _running_resp_server() as (redis_url, server_state):
        base_now = now_epoch_ms()
        dedupe_a = "disc-epoch:s-tomb:1"
        base_namespace = build_recipient_namespace(
            recipient_id=local_notification_recipient_id(),
        )
        expected_id_a = deterministic_notification_id(
            dedupe_key=dedupe_a,
            recipient_id=base_namespace.recipient_id,
        )

        base_app = ConsoleNotificationApplication(
            redis_url=redis_url,
            orchestration_calling=None,
            redis_pool=None,
            recipient_id=local_notification_recipient_id(),
        )
        first = await base_app.publish_notification(
            request=PublishConsoleNotificationRequest(
                title="토론 완료: Auth",
                body="1회차 최종 정리가 확정되었습니다.",
                category=ConsoleNotificationCategoryEnum.DISCUSSION,
                tone=ConsoleNotificationToneEnum.SUCCESS,
                nativeDelivered=False,
                targetSessionId="s-tomb",
                targetTurnSeq=4,
                epochNumber=1,
                dedupeKey=dedupe_a,
            )
        )
        assert first.id == expected_id_a
        assert first.read is False
        assert first.native_delivered is False

        await base_app.mark_read(notification_id=first.id)
        merged = await base_app.publish_notification(
            request=PublishConsoleNotificationRequest(
                title="토론 완료: Auth",
                body="1회차 최종 정리가 확정되었습니다.",
                category=ConsoleNotificationCategoryEnum.DISCUSSION,
                tone=ConsoleNotificationToneEnum.SUCCESS,
                nativeDelivered=True,
                targetSessionId="s-tomb",
                targetTurnSeq=4,
                epochNumber=1,
                dedupeKey=dedupe_a,
            )
        )
        assert merged.id == first.id
        assert merged.read is True
        assert merged.native_delivered is True
        assert merged.created_at_ms == first.created_at_ms

        await base_app.delete_notification(notification_id=first.id)
        assert server_state.ttls_ms[f"{base_namespace.tombstone_key_prefix}{first.id}"] == int(
            ConsoleNotificationBudgetEnum.RETENTION_MS
        )
        assert server_state.ttls_ms[f"{base_namespace.tombstone_key_prefix}{dedupe_a}"] == int(
            ConsoleNotificationBudgetEnum.RETENTION_MS
        )
        suppressed = await base_app.publish_notification(
            request=PublishConsoleNotificationRequest(
                title="토론 완료: Auth",
                body="재발행 시도",
                category=ConsoleNotificationCategoryEnum.DISCUSSION,
                tone=ConsoleNotificationToneEnum.SUCCESS,
                nativeDelivered=False,
                targetSessionId="s-tomb",
                targetTurnSeq=4,
                epochNumber=1,
                dedupeKey=dedupe_a,
            )
        )
        assert suppressed.id == first.id
        assert (await base_app.list_notifications_with_revision())[0].items == []

        dedupe_b = "disc-epoch:s-clear:1"
        item_b = await base_app.publish_notification(
            request=PublishConsoleNotificationRequest(
                title="토론 완료: Clear",
                body="Clear 테스트",
                category=ConsoleNotificationCategoryEnum.DISCUSSION,
                tone=ConsoleNotificationToneEnum.INFO,
                nativeDelivered=False,
                targetSessionId="s-clear",
                dedupeKey=dedupe_b,
            )
        )
        await base_app.mark_all_read()
        await base_app.clear_all()
        assert f"{base_namespace.tombstone_key_prefix}{item_b.id}" in server_state.kv
        assert f"{base_namespace.tombstone_key_prefix}{dedupe_b}" in server_state.kv
        committed_revisions = [
            json.loads(payload)["revision"] for _channel, payload in server_state.published_events
        ]
        assert committed_revisions == list(range(1, len(committed_revisions) + 1))
        assert base_namespace.revision_key not in server_state.ttls_ms

        # Completions AFTER clear_all are still eligible; completions BEFORE clear_all are suppressed.
        after_clear_base = now_epoch_ms() + 10_000

        def handle_orchestration(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/v1/discussion-completions"
            return httpx.Response(
                status.HTTP_200_OK,
                json={
                    "items": [
                        {
                            "sessionId": "s-tomb",
                            "title": "Tombstoned Session",
                            "completion": _completion_payload(
                                epoch=1,
                                turn_seq=4,
                                ended_at_ms=after_clear_base - 2_000,
                                headline="토론 종료 — Tombstoned",
                            ),
                        },
                        {
                            "sessionId": "s-miss-max",
                            "title": "Cache Invalidation",
                            "completion": _completion_payload(
                                epoch=2,
                                turn_seq=12,
                                ended_at_ms=after_clear_base - 3_000,
                                reason="max_rounds_reached",
                                outcome="remaining_disagreement",
                                disagreement=True,
                                headline=(
                                    "최대 라운드 종료 — \u2018Cache Invalidation\u2019이 "
                                    "최대 라운드에 도달했습니다."
                                ),
                            ),
                        },
                        {
                            "sessionId": "s-miss-conv",
                            "title": "Auth Lock",
                            "completion": _completion_payload(
                                epoch=1,
                                turn_seq=9,
                                ended_at_ms=after_clear_base - 5_000,
                                headline="토론 종료 — Auth Lock",
                            ),
                        },
                        {
                            "sessionId": "s-expired",
                            "title": "Old Session",
                            "completion": _completion_payload(
                                epoch=1,
                                turn_seq=3,
                                ended_at_ms=base_now - 4 * 86_400_000,
                                headline="토론 종료 — Old",
                            ),
                        },
                    ],
                    "nextCursor": None,
                },
            )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle_orchestration),
            base_url="http://127.0.0.1:7700",
        ) as mock_http:
            orch_calling = OrchestrationCalling(
                client=mock_http,
                base_url="http://127.0.0.1:7700",
                authorization=None,
                trace=None,
                session_id=None,
            )
            recovered_app = ConsoleNotificationApplication(
                redis_url=redis_url,
                orchestration_calling=orch_calling,
                redis_pool=None,
                recipient_id=local_notification_recipient_id(),
            )
            listed, _ = await recovered_app.list_notifications_with_revision()
            by_session = {item.target_session_id: item for item in listed.items}
            assert set(by_session.keys()) == {"s-miss-max", "s-miss-conv"}

            conv_item = by_session["s-miss-conv"]
            assert conv_item.tone == ConsoleNotificationToneEnum.SUCCESS
            assert conv_item.native_delivered is True
            assert conv_item.target_turn_seq == 9
            assert conv_item.epoch_number == 1
            assert "부재중 토론 종료" in conv_item.body

            max_item = by_session["s-miss-max"]
            assert max_item.tone == ConsoleNotificationToneEnum.WARNING
            assert max_item.native_delivered is True
            assert max_item.epoch_number == 2
            assert max_item.body.startswith("최대 라운드 종료")

            await recovered_app.delete_notification(notification_id=conv_item.id)
            listed_after_delete, _ = await recovered_app.list_notifications_with_revision()
            assert [item.target_session_id for item in listed_after_delete.items] == ["s-miss-max"]

            sse_stream = _iter_notification_pubsub_sse(
                orchestration_calling=orch_calling,
                redis_pool=recovered_app.pool,
                recipient_id=local_notification_recipient_id(),
            )
            first_frame_bytes = await asyncio.wait_for(anext(sse_stream), timeout=2.0)
            first_frame_text = first_frame_bytes.decode("utf-8")
            assert '"kind":"snapshot"' in first_frame_text
            assert "s-miss-max" in first_frame_text

            live_item = await recovered_app.publish_notification(
                request=PublishConsoleNotificationRequest(
                    title="실시간 알림",
                    body="구독 선행 확인",
                    category=ConsoleNotificationCategoryEnum.SYSTEM,
                    tone=ConsoleNotificationToneEnum.INFO,
                    nativeDelivered=False,
                    targetSessionId="s-live",
                )
            )
            second_frame_bytes = await asyncio.wait_for(anext(sse_stream), timeout=2.0)
            second_frame_text = second_frame_bytes.decode("utf-8")
            assert '"kind":"created"' in second_frame_text
            assert live_item.id in second_frame_text
            assert _parse_sse_notification_data(second_frame_bytes)["item"]["id"] == live_item.id
            await sse_stream.aclose()


@pytest.mark.asyncio
async def test_screenless_reconciliation_after_summary_update_epoch_resume_and_unopenable_guard() -> (
    None
):
    """Recover missed epochs screenlessly after summary edits & resume while blocking unopenable rows."""
    async with _running_resp_server() as (redis_url, _server_state):
        now_ms = now_epoch_ms()
        epoch1_ended = now_ms - 120_000
        epoch2_ended = now_ms - 30_000
        unauthorized_called = False
        called_authorizations: list[str | None] = []

        def handle_orchestration(request: httpx.Request) -> httpx.Response:
            nonlocal unauthorized_called
            called_authorizations.append(request.headers.get("authorization"))
            if request.headers.get("authorization") == "Bearer revoked-token":
                unauthorized_called = True
                return httpx.Response(status.HTTP_403_FORBIDDEN, json={"code": "FORBIDDEN"})
            if request.url.path == "/v1/discussion-completions":
                second_page = request.url.params.get("cursor") == "page-2"
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "items": (
                            [
                                {
                                    "sessionId": "s-two-epochs",
                                    "title": "Multi Epoch",
                                    "completion": _completion_payload(
                                        epoch=2,
                                        turn_seq=11,
                                        ended_at_ms=epoch2_ended,
                                    ),
                                },
                                {
                                    "sessionId": "s-no-turn",
                                    "title": "Broken Completion",
                                    "completion": _completion_payload(
                                        epoch=1,
                                        turn_seq=0,
                                        ended_at_ms=epoch2_ended,
                                    ),
                                },
                                {
                                    "sessionId": "s-stopped",
                                    "title": "Stopped Session",
                                    "completion": _completion_payload(
                                        epoch=1,
                                        turn_seq=4,
                                        ended_at_ms=epoch2_ended,
                                        reason="user_stopped",
                                    ),
                                },
                            ]
                            if not second_page
                            else [
                                {
                                    "sessionId": "s-resumed",
                                    "title": "Resumed Discussion",
                                    "completion": _completion_payload(
                                        epoch=1,
                                        turn_seq=6,
                                        ended_at_ms=epoch1_ended,
                                    ),
                                },
                                {
                                    "sessionId": "s-two-epochs",
                                    "title": "Multi Epoch",
                                    "completion": _completion_payload(
                                        epoch=1,
                                        turn_seq=10,
                                        ended_at_ms=epoch1_ended + 1,
                                    ),
                                },
                            ]
                        ),
                        "nextCursor": None if second_page else "page-2",
                    },
                )
            return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

        alice_id = "recipient-alice-test"
        revoked_id = "recipient-revoked-test"
        reconcile_pool = _test_pool(redis_url)
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle_orchestration),
            base_url="http://127.0.0.1:7700",
        ) as mock_http:
            reconciler = ConsoleNotificationReconciler(
                orchestration_base_url="http://127.0.0.1:7700",
                client=mock_http,
                redis_pool=reconcile_pool,
                fallback_authorization_loader=lambda: "Bearer alice-ok",
            )
            reconciler.register_recipient(recipient_id=alice_id, authorization=None)
            reconciler.register_recipient(
                recipient_id=revoked_id, authorization="Bearer revoked-token"
            )
            synced = await reconciler.run_once()
            assert called_authorizations == [
                "Bearer alice-ok",
                "Bearer alice-ok",
                "Bearer revoked-token",
            ]
            assert synced == 1
            assert unauthorized_called is True

            # A retry queued by a local caller without a header keeps the operator token.
            reconciler.enqueue_session_retry(
                session_id="s-resumed",
                recipient_id=alice_id,
                authorization=None,
                is_missed_recovery=True,
            )
            called_authorizations.clear()
            await reconciler.run_once()
            assert None not in called_authorizations
            assert called_authorizations[0] == "Bearer alice-ok"
        await reconcile_pool.aclose()

        alice_app = ConsoleNotificationApplication(
            redis_url=redis_url, recipient_id=alice_id, orchestration_calling=None, redis_pool=None
        )
        alice_items = (await alice_app.list_notifications_with_revision())[0].items
        by_key = {(item.target_session_id, item.epoch_number): item for item in alice_items}
        assert set(by_key.keys()) == {
            ("s-resumed", 1),
            ("s-two-epochs", 1),
            ("s-two-epochs", 2),
        }
        # Original endedAtMs preserved even though summary updatedAtMs was later and session resumed!
        assert by_key[("s-resumed", 1)].created_at_ms == epoch1_ended
        assert by_key[("s-resumed", 1)].target_turn_seq == 6
        assert by_key[("s-two-epochs", 1)].created_at_ms == epoch1_ended + 1
        assert by_key[("s-two-epochs", 2)].created_at_ms == epoch2_ended

        revoked_app = ConsoleNotificationApplication(
            redis_url=redis_url,
            recipient_id=revoked_id,
            orchestration_calling=None,
            redis_pool=None,
        )
        assert (await revoked_app.list_notifications_with_revision())[0].items == []


@pytest.mark.asyncio
async def test_discussion_stream_done_trigger_verifies_completion_and_retries_on_redis_failure() -> (
    None
):
    """Use SSE done strictly as a trigger to verify Orchestration completion and retry failed writes."""
    async with _running_resp_server() as (redis_url, server_state):
        now_ms = now_epoch_ms()
        ended_at = now_ms - 15_000
        alice_auth = "Bearer alice-stream-token"
        alice_id = local_notification_recipient_id()

        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v1/discussions/disc-ok/stream":
                done_frame = json.dumps(
                    {"sessionId": "disc-ok", "revision": 5, "status": "completed"}
                )
                return httpx.Response(
                    status.HTTP_200_OK,
                    headers={"content-type": "text/event-stream; charset=utf-8"},
                    content=f"event: done\ndata: {done_frame}\n\n".encode(),
                )
            if request.url.path == "/v1/discussions/disc-ok":
                assert request.headers.get("authorization") == alice_auth
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "sessionId": "disc-ok",
                        "title": "Done Triggered",
                        "status": "completed",
                        "turns": [
                            {"turnSeq": 8, "role": "moderator", "text": "확정된 최종 정리"},
                        ],
                        "epochCompletions": [
                            _completion_payload(
                                epoch=1,
                                turn_seq=8,
                                ended_at_ms=ended_at,
                                headline="토론 종료 — \u2018Done Triggered\u2019 1회차 확정",
                            )
                        ],
                    },
                )
            if request.url.path == "/v1/discussions/disc-unverified/stream":
                done_frame = json.dumps(
                    {"sessionId": "disc-unverified", "revision": 5, "status": "completed"}
                )
                return httpx.Response(
                    status.HTTP_200_OK,
                    headers={"content-type": "text/event-stream; charset=utf-8"},
                    content=f"event: done\ndata: {done_frame}\n\n".encode(),
                )
            if request.url.path == "/v1/discussions/disc-unverified":
                # Completion points at turn 99 which does not exist in turns!
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "sessionId": "disc-unverified",
                        "title": "Missing Turn",
                        "status": "completed",
                        "turns": [{"turnSeq": 1, "role": "a", "text": "발제"}],
                        "epochCompletions": [
                            _completion_payload(epoch=1, turn_seq=99, ended_at_ms=ended_at)
                        ],
                    },
                )
            return httpx.Response(status.HTTP_404_NOT_FOUND, json={"code": "NOT_FOUND"})

        gateway_app = (
            GatewayTestClientBuilder().with_redis_url(redis_url).with_handler(handle).build_app()
        )
        async with (
            gateway_app.router.lifespan_context(gateway_app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=gateway_app),
                base_url="http://testserver",
            ) as client,
        ):
            # 1. Valid done trigger verifies GET /v1/discussions/disc-ok and persists exact endedAtMs
            res_ok = await client.get(
                "/diagnostics/console/discussions/disc-ok/stream",
                headers={"Authorization": alice_auth},
            )
            assert res_ok.status_code == status.HTTP_200_OK
            assert "event: done" in res_ok.text

            # 2. Unverified done trigger (missing reopenable turnSeq 99) creates NO notification
            res_bad = await client.get(
                "/diagnostics/console/discussions/disc-unverified/stream",
                headers={"Authorization": alice_auth},
            )
            assert res_bad.status_code == status.HTTP_200_OK
            assert "event: done" in res_bad.text

        alice_app = ConsoleNotificationApplication(
            redis_url=redis_url, recipient_id=alice_id, orchestration_calling=None, redis_pool=None
        )
        items = (await alice_app.list_notifications_with_revision())[0].items
        assert len(items) == 1
        assert items[0].target_session_id == "disc-ok"
        assert items[0].target_turn_seq == 8
        assert items[0].created_at_ms == ended_at

        # 3. Redis failure during done trigger queues retry, then screenless reconciler recovers it
        server_state.fail_before_exec_count = 1
        retry_ended_at = now_ms - 10_000

        rotated_auth = "Bearer alice-rotated-token"
        revoked_auths: set[str] = set()

        def handle_retry(request: httpx.Request) -> httpx.Response:
            if request.headers.get("authorization") in revoked_auths:
                return httpx.Response(status.HTTP_401_UNAUTHORIZED, json={"code": "UNAUTHORIZED"})
            if request.url.path == "/v1/discussions/disc-retry":
                return httpx.Response(
                    status.HTTP_200_OK,
                    json={
                        "sessionId": "disc-retry",
                        "title": "Retry Session",
                        "status": "completed",
                        "turns": [{"turnSeq": 5, "role": "moderator", "text": "재시도 결론"}],
                        "epochCompletions": [
                            _completion_payload(epoch=1, turn_seq=5, ended_at_ms=retry_ended_at)
                        ],
                    },
                )
            return httpx.Response(status.HTTP_200_OK, json={"sessions": []})

        retry_pool = _test_pool(redis_url)
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle_retry),
            base_url="http://127.0.0.1:7700",
        ) as mock_http:
            reconciler = ConsoleNotificationReconciler(
                orchestration_base_url="http://127.0.0.1:7700",
                client=mock_http,
                redis_pool=retry_pool,
                fallback_authorization_loader=lambda: None,
            )
            orch_calling = OrchestrationCalling(
                client=mock_http,
                base_url="http://127.0.0.1:7700",
                authorization=alice_auth,
                trace=None,
                session_id=None,
            )
            wrote = await reconciler.reconcile_session_now(
                session_id="disc-retry",
                orchestration_calling=orch_calling,
                recipient_id=alice_id,
                authorization=alice_auth,
                is_missed_recovery=False,
            )
            assert wrote is False
            assert reconciler.pending_retry_count() == 1

            # A refused credential keeps the retry until the recipient presents a new one
            revoked_auths.add(alice_auth)
            await reconciler.run_once()
            assert reconciler.pending_retry_count() == 1
            reconciler.register_recipient(recipient_id=alice_id, authorization=rotated_auth)

            # Screenless retry succeeds once Redis and the credential recover
            resolved = await reconciler.run_once()
            assert resolved >= 1
            assert reconciler.pending_retry_count() == 0
        await retry_pool.aclose()

        after_retry = (await alice_app.list_notifications_with_revision())[0].items
        by_sid = {item.target_session_id: item for item in after_retry}
        assert "disc-retry" in by_sid
        assert by_sid["disc-retry"].created_at_ms == retry_ended_at
        assert by_sid["disc-retry"].target_turn_seq == 5


def _retry_reconciler(*, client: httpx.AsyncClient) -> ConsoleNotificationReconciler:
    """Build a reconciler whose reads never get as far as Redis."""
    return ConsoleNotificationReconciler(
        orchestration_base_url="http://127.0.0.1:7700",
        client=client,
        redis_pool=_test_pool("redis://127.0.0.1:1/0"),
        fallback_authorization_loader=lambda: None,
    )


@pytest.mark.asyncio
async def test_completion_read_that_can_never_succeed_is_not_queued() -> None:
    """An undecodable completion is final, unlike an unavailable Orchestration."""
    replies = {
        "/v1/discussions/disc-broken": httpx.Response(status.HTTP_200_OK, content=b"not json"),
        "/v1/discussions/disc-down": httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={}),
    }
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: replies[request.url.path])
    ) as client:
        reconciler = _retry_reconciler(client=client)
        queued: list[int] = []
        for session_id in ("disc-broken", "disc-down"):
            await reconciler.reconcile_session_now(
                session_id=session_id,
                orchestration_calling=OrchestrationCalling(
                    client=client,
                    base_url="http://127.0.0.1:7700",
                    authorization="Bearer alice",
                    trace=None,
                    session_id=None,
                ),
                recipient_id="recipient-alice-test",
                authorization="Bearer alice",
                is_missed_recovery=False,
            )
            queued.append(reconciler.pending_retry_count())
        assert queued == [0, 1]


@pytest.mark.asyncio
async def test_queued_retry_expires_and_never_loses_its_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A caller without a credential does not strip the stored one; old entries are dropped."""
    seen: list[str | None] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        return httpx.Response(status.HTTP_401_UNAUTHORIZED, json={"code": "UNAUTHORIZED"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as client:
        reconciler = _retry_reconciler(client=client)
        for authorization in ("Bearer alice", None):
            reconciler.enqueue_session_retry(
                session_id="disc-refused",
                recipient_id="recipient-alice-test",
                authorization=authorization,
                is_missed_recovery=False,
            )
        reconciler.register_recipient(recipient_id="recipient-alice-test", authorization=None)
        await reconciler.run_once()
        assert set(seen) == {"Bearer alice"}
        assert reconciler.pending_retry_count() == 1

        expired_ms = now_epoch_ms() + int(ConsoleNotificationBudgetEnum.RETENTION_MS) + 60_000
        monkeypatch.setattr(
            "app.console.application.notifications.console_notification_reconciler.now_epoch_ms",
            lambda: expired_ms,
        )
        await reconciler.run_once()
        assert reconciler.pending_retry_count() == 0


@pytest.mark.asyncio
async def test_redis_fault_injection_before_store_response_loss_and_publish_failure() -> None:
    """Verify before-store 503, response-loss idempotent retry, and post-commit PUBLISH recovery."""
    async with _running_resp_server() as (redis_url, server_state):
        app = ConsoleNotificationApplication(
            redis_url=redis_url,
            orchestration_calling=None,
            redis_pool=None,
            recipient_id=local_notification_recipient_id(),
        )
        now_ms = now_epoch_ms()
        ended_at = now_ms - 8_000

        # 1. Before-store failure raises retryable 503 with zero persisted item & zero Pub/Sub event
        server_state.fail_before_exec_count = 1
        with pytest.raises(BaseExcept) as pre_err:
            await app.publish_notification(
                request=PublishConsoleNotificationRequest(
                    title="토론 완료: PreFail",
                    body="저장 전 실패 테스트",
                    category=ConsoleNotificationCategoryEnum.DISCUSSION,
                    tone=ConsoleNotificationToneEnum.SUCCESS,
                    targetSessionId="s-prefail",
                    targetTurnSeq=4,
                    epochNumber=1,
                    dedupeKey="disc-epoch:s-prefail:1",
                    createdAtMs=ended_at,
                )
            )
        assert pre_err.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert pre_err.value.retryable is True
        assert (await app.list_notifications_with_revision())[0].items == []
        assert server_state.published_events == []

        # 2. Response lost AFTER Redis EXEC commits -> caller retries -> idempotent single row, exact endedAtMs
        server_state.drop_after_exec_count = 1
        req_lost = PublishConsoleNotificationRequest(
            title="토론 완료: LostReply",
            body="응답 유실 재시도 테스트",
            category=ConsoleNotificationCategoryEnum.DISCUSSION,
            tone=ConsoleNotificationToneEnum.SUCCESS,
            targetSessionId="s-lost",
            targetTurnSeq=7,
            epochNumber=1,
            dedupeKey="disc-epoch:s-lost:1",
            createdAtMs=ended_at,
        )
        with pytest.raises(BaseExcept) as lost_err:
            await app.publish_notification(request=req_lost)
        assert lost_err.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert len((await app.list_notifications_with_revision())[0].items) == 1

        replayed = await app.publish_notification(request=req_lost)
        listed_after_replay = (await app.list_notifications_with_revision())[0].items
        assert len(listed_after_replay) == 1
        assert replayed.id == listed_after_replay[0].id
        assert replayed.created_at_ms == ended_at
        # Already committed identical item: replay emits zero duplicate CREATED events
        assert server_state.published_events == []

        # 3. A missing event followed by B's later revision must recover both records on the open stream.
        sse_stream = _iter_notification_pubsub_sse(
            orchestration_calling=_noop_orchestration_calling(),
            redis_pool=app.pool,
            recipient_id=local_notification_recipient_id(),
        )
        initial_bytes = await asyncio.wait_for(anext(sse_stream), timeout=2.0)
        assert _parse_sse_notification_data(initial_bytes)["kind"] == "snapshot"

        # Fail both PUBLISH attempts (initial + 1 retry)
        server_state.fail_publish_count = 2
        outcome = await persist_notification_atomically(
            request=PublishConsoleNotificationRequest(
                title="토론 완료: PubFail",
                body="발행 실패 후 스냅샷 수렴 테스트",
                category=ConsoleNotificationCategoryEnum.DISCUSSION,
                tone=ConsoleNotificationToneEnum.SUCCESS,
                targetSessionId="s-pubfail",
                targetTurnSeq=9,
                epochNumber=1,
                dedupeKey="disc-epoch:s-pubfail:1",
                createdAtMs=ended_at + 1_000,
            ),
            now_ms=now_ms,
            timeout_seconds=2.0,
            redis_pool=app.pool,
            namespace=build_recipient_namespace(recipient_id=local_notification_recipient_id()),
            publish_pubsub=True,
        )
        assert outcome.persisted is True
        assert outcome.pubsub_published is False

        later_item = await app.publish_notification(
            request=PublishConsoleNotificationRequest(
                title="토론 완료: Later",
                body="뒤 이벤트가 앞 이벤트를 확인 완료 처리하지 않아야 함",
                category=ConsoleNotificationCategoryEnum.DISCUSSION,
                tone=ConsoleNotificationToneEnum.SUCCESS,
                targetSessionId="s-later",
                targetTurnSeq=10,
                epochNumber=1,
                dedupeKey="disc-epoch:s-later:1",
                createdAtMs=ended_at + 2_000,
            )
        )
        later_event = json.loads(server_state.published_events[-1][1])
        assert outcome.committed_revision is not None
        assert later_event["revision"] == outcome.committed_revision + 1

        # B's event revision exposes A's gap; the list and watermark converge at one snapshot.
        resync_bytes = await asyncio.wait_for(anext(sse_stream), timeout=2.0)
        resync_data = _parse_sse_notification_data(resync_bytes)
        assert resync_data["kind"] == "snapshot"
        assert resync_data["revision"] == later_event["revision"]
        resync_ids = [entry["id"] for entry in resync_data["items"]]
        assert outcome.item.id in resync_ids
        assert later_item.id in resync_ids

        # A final missing event has no later Pub/Sub signal; the open stream's revision poll recovers it.
        server_state.fail_publish_count = 2
        final_missing = await persist_notification_atomically(
            request=PublishConsoleNotificationRequest(
                title="토론 완료: Final Missing",
                body="후속 이벤트 없이 keepalive가 복구",
                category=ConsoleNotificationCategoryEnum.DISCUSSION,
                tone=ConsoleNotificationToneEnum.SUCCESS,
                targetSessionId="s-final-missing",
                targetTurnSeq=11,
                epochNumber=1,
                dedupeKey="disc-epoch:s-final-missing:1",
                createdAtMs=ended_at + 3_000,
            ),
            now_ms=now_ms,
            timeout_seconds=2.0,
            redis_pool=app.pool,
            namespace=build_recipient_namespace(recipient_id=local_notification_recipient_id()),
            publish_pubsub=True,
        )
        assert final_missing.persisted is True
        assert final_missing.pubsub_published is False
        final_snapshot_bytes = await asyncio.wait_for(anext(sse_stream), timeout=2.0)
        final_snapshot = _parse_sse_notification_data(final_snapshot_bytes)
        assert final_snapshot["kind"] == "snapshot"
        assert final_missing.item.id in [item["id"] for item in final_snapshot["items"]]
        await sse_stream.aclose()


@pytest.mark.asyncio
async def test_concurrent_barrier_races_read_delete_clear_and_retention_cap() -> None:
    """Use deterministic barriers to verify CAS races, clear-all watermark, and 100-item bound."""
    async with _running_resp_server() as (redis_url, server_state):
        app = ConsoleNotificationApplication(
            redis_url=redis_url,
            orchestration_calling=None,
            redis_pool=None,
            recipient_id=local_notification_recipient_id(),
        )
        now_ms = now_epoch_ms()

        # Race A: Window 1 pauses after WATCH+MGET during publish; Window 2 deletes -> NEVER resurrects!
        dedupe_del = "disc-epoch:s-race-del:1"
        seeded = await app.publish_notification(
            request=PublishConsoleNotificationRequest(
                title="Race Delete",
                body="초기 항목",
                category=ConsoleNotificationCategoryEnum.DISCUSSION,
                tone=ConsoleNotificationToneEnum.SUCCESS,
                targetSessionId="s-race-del",
                targetTurnSeq=4,
                epochNumber=1,
                dedupeKey=dedupe_del,
                createdAtMs=now_ms - 5_000,
            )
        )
        del_barrier = _MgetBarrier(
            target_count=1,
            reached=asyncio.Event(),
            release=asyncio.Event(),
        )
        server_state.mget_barrier = del_barrier
        win1_task = asyncio.create_task(
            app.publish_notification(
                request=PublishConsoleNotificationRequest(
                    title="Race Delete",
                    body="동시 재시도",
                    category=ConsoleNotificationCategoryEnum.DISCUSSION,
                    tone=ConsoleNotificationToneEnum.SUCCESS,
                    nativeDelivered=True,
                    targetSessionId="s-race-del",
                    targetTurnSeq=4,
                    epochNumber=1,
                    dedupeKey=dedupe_del,
                    createdAtMs=now_ms - 5_000,
                )
            )
        )
        await asyncio.wait_for(del_barrier.reached.wait(), timeout=2.0)
        server_state.mget_barrier = None
        await app.delete_notification(notification_id=seeded.id)
        del_barrier.release.set()
        await asyncio.wait_for(win1_task, timeout=2.0)
        assert (await app.list_notifications_with_revision())[0].items == []

        # Race B: Window 1 pauses after WATCH+MGET (sees read=False); Window 2 marks read -> read=True preserved!
        dedupe_read = "disc-epoch:s-race-read:1"
        unread_item = await app.publish_notification(
            request=PublishConsoleNotificationRequest(
                title="Race Read",
                body="읽음 보존 검증",
                category=ConsoleNotificationCategoryEnum.DISCUSSION,
                tone=ConsoleNotificationToneEnum.SUCCESS,
                nativeDelivered=False,
                targetSessionId="s-race-read",
                targetTurnSeq=5,
                epochNumber=1,
                dedupeKey=dedupe_read,
                createdAtMs=now_ms - 4_000,
            )
        )
        read_barrier = _MgetBarrier(
            target_count=1,
            reached=asyncio.Event(),
            release=asyncio.Event(),
        )
        server_state.mget_barrier = read_barrier
        win1_retry = asyncio.create_task(
            app.publish_notification(
                request=PublishConsoleNotificationRequest(
                    title="Race Read",
                    body="읽음 보존 검증",
                    category=ConsoleNotificationCategoryEnum.DISCUSSION,
                    tone=ConsoleNotificationToneEnum.SUCCESS,
                    nativeDelivered=True,
                    targetSessionId="s-race-read",
                    targetTurnSeq=5,
                    epochNumber=1,
                    dedupeKey=dedupe_read,
                    createdAtMs=now_ms - 4_000,
                )
            )
        )
        await asyncio.wait_for(read_barrier.reached.wait(), timeout=2.0)
        server_state.mget_barrier = None
        await app.mark_read(notification_id=unread_item.id)
        read_barrier.release.set()
        merged_read = await asyncio.wait_for(win1_retry, timeout=2.0)
        assert merged_read.read is True
        assert merged_read.native_delivered is True
        assert (await app.list_notifications_with_revision())[0].items[0].read is True

        # Race C: Two windows publish the SAME brand-new dedupeKey concurrently -> 1 row & 1 CREATED event!
        server_state.published_events.clear()
        dedupe_twin = "disc-epoch:s-race-twin:1"
        twin_barrier = _MgetBarrier(
            target_count=2,
            reached=asyncio.Event(),
            release=asyncio.Event(),
        )
        server_state.mget_barrier = twin_barrier
        twin_req = PublishConsoleNotificationRequest(
            title="Twin Publish",
            body="두 창 동시 복구",
            category=ConsoleNotificationCategoryEnum.DISCUSSION,
            tone=ConsoleNotificationToneEnum.SUCCESS,
            targetSessionId="s-race-twin",
            targetTurnSeq=6,
            epochNumber=1,
            dedupeKey=dedupe_twin,
            createdAtMs=now_ms - 3_000,
        )
        t1 = asyncio.create_task(app.publish_notification(request=twin_req))
        t2 = asyncio.create_task(app.publish_notification(request=twin_req))
        await asyncio.wait_for(twin_barrier.reached.wait(), timeout=2.0)
        server_state.mget_barrier = None
        twin_barrier.release.set()
        res1, res2 = await asyncio.wait_for(asyncio.gather(t1, t2), timeout=2.0)
        assert res1.id == res2.id
        twin_created_events = [
            ev
            for _chan, ev in server_state.published_events
            if res1.id in ev and '"kind":"created"' in ev
        ]
        assert len(twin_created_events) == 1

        # Race D: clear_all watermark blocks late retry of an earlier unseen completion, allows newer!
        await app.clear_all()
        cleared_at = now_epoch_ms()
        late_before_clear = await persist_notification_atomically(
            request=PublishConsoleNotificationRequest(
                title="Late Before Clear",
                body="전체 삭제 이전 완료 재시도",
                category=ConsoleNotificationCategoryEnum.DISCUSSION,
                tone=ConsoleNotificationToneEnum.SUCCESS,
                targetSessionId="s-before-clear",
                targetTurnSeq=3,
                epochNumber=1,
                dedupeKey="disc-epoch:s-before-clear:1",
                createdAtMs=cleared_at - 10_000,
            ),
            now_ms=cleared_at,
            timeout_seconds=2.0,
            redis_pool=app.pool,
            namespace=build_recipient_namespace(recipient_id=local_notification_recipient_id()),
            publish_pubsub=True,
        )
        assert late_before_clear.suppressed is True
        assert (await app.list_notifications_with_revision())[0].items == []

        newer_after_clear = await persist_notification_atomically(
            request=PublishConsoleNotificationRequest(
                title="Newer After Clear",
                body="전체 삭제 이후 완료",
                category=ConsoleNotificationCategoryEnum.DISCUSSION,
                tone=ConsoleNotificationToneEnum.SUCCESS,
                targetSessionId="s-after-clear",
                targetTurnSeq=4,
                epochNumber=1,
                dedupeKey="disc-epoch:s-after-clear:1",
                createdAtMs=cleared_at + 2_000,
            ),
            now_ms=cleared_at + 2_000,
            timeout_seconds=2.0,
            redis_pool=app.pool,
            namespace=build_recipient_namespace(recipient_id=local_notification_recipient_id()),
            publish_pubsub=True,
        )
        assert newer_after_clear.persisted is True
        assert [
            i.target_session_id for i in (await app.list_notifications_with_revision())[0].items
        ] == ["s-after-clear"]

        # Retention cap: 105 items stored -> strictly retains 100 newest!
        await app.clear_all()
        cap_base = now_epoch_ms() + 1_000
        for idx in range(105):
            await app.publish_notification(
                request=PublishConsoleNotificationRequest(
                    title=f"Item {idx}",
                    body=f"보관 한도 {idx}",
                    category=ConsoleNotificationCategoryEnum.SYSTEM,
                    tone=ConsoleNotificationToneEnum.INFO,
                    dedupeKey=f"cap-item:{idx}",
                    createdAtMs=cap_base + idx,
                    targetSessionId=None,
                )
            )
        capped_items = (await app.list_notifications_with_revision())[0].items
        assert len(capped_items) == int(ConsoleNotificationBudgetEnum.MAX_HISTORY_ITEMS)
        assert capped_items[0].dedupe_key == "cap-item:104"
        assert capped_items[-1].dedupe_key == "cap-item:5"


@pytest.mark.asyncio
async def test_sse_overlap_create_delete_convergence_and_local_user_scope() -> None:
    """Verify same-account credentials share a stable scope and overlap snapshots do not ghost."""
    async with _running_resp_server() as (redis_url, server_state):
        now_ms = now_epoch_ms()
        alice_auth = "Bearer alice-secret-credential"
        bob_auth = "Bearer bob-secret-credential"
        alice_id = local_notification_recipient_id()
        bob_id = local_notification_recipient_id()
        assert alice_id == bob_id

        # 1. Two bearer credentials on this local OS account resolve to one stable inbox.
        gateway_app = GatewayTestClientBuilder().with_redis_url(redis_url).build_app()
        async with (
            gateway_app.router.lifespan_context(gateway_app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=gateway_app),
                base_url="http://testserver",
            ) as client,
        ):
            shared_dedupe = "disc-epoch:shared-session:1"
            alice_pub = await client.post(
                "/diagnostics/console/notifications",
                headers={"Authorization": alice_auth},
                json={
                    "title": "Alice Discussion Done",
                    "body": "Local account summary",
                    "category": "discussion",
                    "tone": "success",
                    "targetSessionId": "shared-session",
                    "targetTurnSeq": 6,
                    "epochNumber": 1,
                    "dedupeKey": shared_dedupe,
                    "createdAtMs": now_ms - 5_000,
                },
            )
            assert alice_pub.status_code == status.HTTP_201_CREATED
            alice_notif_id = alice_pub.json()["id"]
            assert alice_notif_id == deterministic_notification_id(
                dedupe_key=shared_dedupe,
                recipient_id=alice_id,
            )

            # Different credentials from the same local OS user share a persistent inbox.
            bob_list = await client.get(
                "/diagnostics/console/notifications",
                headers={"Authorization": bob_auth},
            )
            assert bob_list.status_code == status.HTTP_200_OK
            assert [item["id"] for item in bob_list.json()["items"]] == [alice_notif_id]

            # A credential change does not strand read/delete state in another Redis scope.
            assert (
                await client.post(
                    f"/diagnostics/console/notifications/{alice_notif_id}/read",
                    headers={"Authorization": bob_auth},
                )
            ).status_code == status.HTTP_200_OK
            alice_read = await client.get(
                "/diagnostics/console/notifications",
                headers={"Authorization": alice_auth},
            )
            assert alice_read.json()["items"][0]["read"] is True
            assert (
                await client.delete(
                    f"/diagnostics/console/notifications/{alice_notif_id}",
                    headers={"Authorization": bob_auth},
                )
            ).status_code == status.HTTP_200_OK
            assert (
                await client.delete(
                    "/diagnostics/console/notifications",
                    headers={"Authorization": bob_auth},
                )
            ).status_code == status.HTTP_200_OK

            alice_list = await client.get(
                "/diagnostics/console/notifications",
                headers={"Authorization": alice_auth},
            )
            assert alice_list.status_code == status.HTTP_200_OK
            assert alice_list.json()["items"] == []

            # Raw bearer secrets must NEVER appear in any Redis key
            for key in (*server_state.kv.keys(), *server_state.zsets.keys()):
                assert "alice-secret-credential" not in key
                assert "bob-secret-credential" not in key

        # 2. A second window in the same OS account receives the shared live SSE frame.
        alice_app = ConsoleNotificationApplication(
            redis_url=redis_url, recipient_id=alice_id, orchestration_calling=None, redis_pool=None
        )
        bob_stream = _iter_notification_pubsub_sse(
            orchestration_calling=_noop_orchestration_calling(),
            redis_pool=alice_app.pool,
            recipient_id=bob_id,
        )
        bob_snap = _parse_sse_notification_data(
            await asyncio.wait_for(anext(bob_stream), timeout=2.0)
        )
        assert bob_snap["kind"] == "snapshot"
        assert bob_snap["items"] == []

        live_item = await alice_app.publish_notification(
            request=PublishConsoleNotificationRequest(
                title="Local Live Only",
                body="The second local window receives this frame",
                category=ConsoleNotificationCategoryEnum.SYSTEM,
                tone=ConsoleNotificationToneEnum.INFO,
                dedupeKey="local-live-only",
                targetSessionId=None,
            )
        )
        # The second window sees the new notification on the same stable account scope.
        next_bob_frame = await asyncio.wait_for(anext(bob_stream), timeout=2.0)
        next_bob_data = _parse_sse_notification_data(next_bob_frame)
        assert next_bob_data["kind"] == "created"
        assert next_bob_data["item"]["id"] == live_item.id
        await bob_stream.aclose()

        # 3. Overlap convergence: CREATE + DELETE occurring between SUBSCRIBE and SNAPSHOT never emits ghost CREATED!
        alice_ns = build_recipient_namespace(recipient_id=alice_id)
        overlap_barrier = _MgetBarrier(
            target_count=1,
            reached=asyncio.Event(),
            release=asyncio.Event(),
        )
        server_state.mget_barrier = overlap_barrier

        alice_stream = _iter_notification_pubsub_sse(
            orchestration_calling=_noop_orchestration_calling(),
            redis_pool=alice_app.pool,
            recipient_id=alice_id,
        )
        first_snap_task = asyncio.create_task(anext(alice_stream))
        # alice_stream has already completed SUBSCRIBE and is now paused inside SNAPSHOT's MGET!
        await asyncio.wait_for(overlap_barrier.reached.wait(), timeout=2.0)
        server_state.mget_barrier = None

        # During the overlap window: create item Y AND delete item Y (both buffered on alice_stream's Pub/Sub socket!)
        overlap_item = await alice_app.publish_notification(
            request=PublishConsoleNotificationRequest(
                title="Overlap Ghost",
                body="스냅샷 중 생성 후 즉시 삭제",
                category=ConsoleNotificationCategoryEnum.DISCUSSION,
                tone=ConsoleNotificationToneEnum.SUCCESS,
                dedupeKey="disc-epoch:overlap-ghost:1",
                targetSessionId=None,
            )
        )
        await alice_app.delete_notification(notification_id=overlap_item.id)
        overlap_barrier.release.set()

        snap_bytes = await asyncio.wait_for(first_snap_task, timeout=2.0)
        snap_data = _parse_sse_notification_data(snap_bytes)
        assert snap_data["kind"] == "snapshot"
        assert all(item["id"] != overlap_item.id for item in snap_data["items"])

        # The overlap may be covered by the snapshot or by later frames; it must never reappear as CREATED.
        next_frame_bytes = await asyncio.wait_for(anext(alice_stream), timeout=2.0)
        if next_frame_bytes != b": keepalive\n\n":
            next_data = _parse_sse_notification_data(next_frame_bytes)
            assert not (
                next_data["kind"] == "created" and next_data["item"]["id"] == overlap_item.id
            )
        assert alice_ns.pubsub_channel in server_state.subscribers
        await alice_stream.aclose()


class _TrackedStreamWriter(asyncio.StreamWriter):
    """Real TCP StreamWriter subclass recording close/wait_closed counts and injecting delays."""

    def __init__(
        self,
        *,
        transport: asyncio.Transport,
        protocol: asyncio.StreamReaderProtocol,
        reader: asyncio.StreamReader,
        loop: asyncio.AbstractEventLoop,
        wait_closed_delay_seconds: float = 0.0,
        allow_wait_closed: asyncio.Event | None,
        hang_wait_closed: bool = False,
    ) -> None:
        super().__init__(transport, protocol, reader, loop)
        self._wait_closed_delay_seconds = wait_closed_delay_seconds
        self._allow_wait_closed = allow_wait_closed
        self._hang_wait_closed = hang_wait_closed
        self.close_calls = 0
        self.wait_closed_entered = asyncio.Event()
        self.wait_closed_completed = False
        self.wait_closed_cancelled = False
        self.sent_commands: list[bytes] = []

    @override
    def write(self, data: bytes | bytearray | memoryview) -> None:
        self.sent_commands.append(bytes(data))
        super().write(data)

    @override
    def close(self) -> None:
        self.close_calls += 1
        super().close()

    @override
    async def wait_closed(self) -> None:
        self.wait_closed_entered.set()
        try:
            if self._hang_wait_closed:
                await asyncio.sleep(10.0)
            if self._allow_wait_closed is not None:
                await self._allow_wait_closed.wait()
            if self._wait_closed_delay_seconds > 0.0:
                await asyncio.sleep(self._wait_closed_delay_seconds)
            await super().wait_closed()
            self.wait_closed_completed = True
        except asyncio.CancelledError:
            self.wait_closed_cancelled = True
            raise


async def _open_tracked_tcp_connection(
    *,
    host: str,
    port: int,
    recorded_writers: list[_TrackedStreamWriter],
    wait_closed_delay_seconds: float = 0.0,
    allow_wait_closed: asyncio.Event | None,
    hang_wait_closed: bool = False,
    only_delay_pubsub: bool = False,
) -> tuple[asyncio.StreamReader, _TrackedStreamWriter]:
    """Open a real loopback TCP connection wrapped in _TrackedStreamWriter."""
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(loop=loop)
    protocol = asyncio.StreamReaderProtocol(reader, loop=loop)
    transport, _ = await loop.create_connection(lambda: protocol, host, port)
    apply_controls = (not only_delay_pubsub) or len(recorded_writers) == 0
    writer = _TrackedStreamWriter(
        transport=transport,
        protocol=protocol,
        reader=reader,
        loop=loop,
        wait_closed_delay_seconds=wait_closed_delay_seconds if apply_controls else 0.0,
        allow_wait_closed=allow_wait_closed if apply_controls else None,
        hang_wait_closed=hang_wait_closed if apply_controls else False,
    )
    recorded_writers.append(writer)
    return reader, writer


@asynccontextmanager
async def _stalling_resp_handshake_server(
    *,
    stall_verb: str,
) -> AsyncIterator[tuple[int, asyncio.Event, asyncio.Event]]:
    """Start a loopback RESP2 server that stalls forever upon receiving ``stall_verb``."""
    stage_reached = asyncio.Event()
    client_eof = asyncio.Event()
    stop_server = asyncio.Event()
    active_writers: list[asyncio.StreamWriter] = []

    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        active_writers.append(writer)
        try:
            while True:
                try:
                    frame = await read_resp_frame(reader=reader)
                except asyncio.IncompleteReadError, ConnectionError:
                    client_eof.set()
                    break
                if not isinstance(frame, list) or not frame:
                    break
                verb = str(frame[0]).upper()
                if verb == stall_verb:
                    stage_reached.set()
                    read_task = asyncio.create_task(reader.read(1))
                    stop_task = asyncio.create_task(stop_server.wait())
                    done, pending = await asyncio.wait(
                        {read_task, stop_task},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for p in pending:
                        p.cancel()
                    if pending:
                        await asyncio.gather(*pending, return_exceptions=True)
                    if read_task in done:
                        try:
                            read_task.result()
                        except ConnectionError:
                            pass
                        client_eof.set()
                    break
                writer.write(b"+OK\r\n")
                await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(_handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield port, stage_reached, client_eof
    finally:
        stop_server.set()
        for active_writer in active_writers:
            active_writer.close()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_redis_auth_select_subscribe_cancel_closes_writer_and_repropagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancelling during AUTH, SELECT, or SUBSCRIBE closes the writer and re-propagates cancel."""
    stages: tuple[tuple[str, str, bool], ...] = (
        ("AUTH", "redis://:secret@127.0.0.1:{port}/0", False),
        ("SELECT", "redis://127.0.0.1:{port}/2", False),
        ("SUBSCRIBE", "redis://127.0.0.1:{port}/0", True),
    )
    for verb, url_template, use_pubsub_open in stages:
        writers: list[_TrackedStreamWriter] = []

        async def _fake_open_connection(
            host: str,
            port: int,
            *,
            bucket: list[_TrackedStreamWriter] = writers,
        ) -> tuple[asyncio.StreamReader, _TrackedStreamWriter]:
            return await _open_tracked_tcp_connection(
                host=host,
                port=port,
                recorded_writers=bucket,
                allow_wait_closed=None,
            )

        monkeypatch.setattr(asyncio, "open_connection", _fake_open_connection)

        async with _stalling_resp_handshake_server(stall_verb=verb) as (
            port,
            stage_reached,
            client_eof,
        ):
            endpoint = parse_redis_endpoint(redis_url=url_template.format(port=port))
            baseline = set(asyncio.all_tasks())
            if use_pubsub_open:
                task = asyncio.create_task(
                    open_pubsub_subscription(
                        endpoint=endpoint,
                        channel="heterarchy:notifications:pubsub",
                        connect_timeout_seconds=2.0,
                    ),
                    name=f"cancel-{verb.lower()}",
                )
            else:
                task = asyncio.create_task(
                    open_authenticated_socket(
                        endpoint=endpoint,
                        timeout_seconds=2.0,
                    ),
                    name=f"cancel-{verb.lower()}",
                )

            await asyncio.wait_for(stage_reached.wait(), timeout=2.0)
            cancel_marker = f"cancel-during-{verb.lower()}"
            task.cancel(cancel_marker)
            with pytest.raises(asyncio.CancelledError) as exc_info:
                await asyncio.wait_for(task, timeout=2.0)

            assert exc_info.value.args == (cancel_marker,)
            assert len(writers) == 1
            assert writers[0].is_closing() is True
            assert writers[0].close_calls == 1
            assert writers[0].wait_closed_completed is True
            await asyncio.wait_for(client_eof.wait(), timeout=2.0)
            leaked = [
                t.get_name()
                for t in asyncio.all_tasks()
                if t not in baseline and t is not task and not t.done()
            ]
            assert leaked == []


@pytest.mark.asyncio
async def test_redis_wait_closed_recancel_and_timeout_closes_writer_and_repropagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Re-cancellation or stall during wait_closed still closes writer, bounds wait, and propagates cancel."""
    # Subcase A: Re-cancellation while wait_closed() is suspended still finishes wait_closed and propagates.
    writers_recancel: list[_TrackedStreamWriter] = []
    allow_wait_closed = asyncio.Event()

    async def _open_recancel(
        host: str,
        port: int,
    ) -> tuple[asyncio.StreamReader, _TrackedStreamWriter]:
        return await _open_tracked_tcp_connection(
            host=host,
            port=port,
            recorded_writers=writers_recancel,
            allow_wait_closed=allow_wait_closed,
        )

    monkeypatch.setattr(asyncio, "open_connection", _open_recancel)
    async with _stalling_resp_handshake_server(stall_verb="SUBSCRIBE") as (
        port,
        stage_reached,
        _client_eof,
    ):
        endpoint = parse_redis_endpoint(redis_url=f"redis://127.0.0.1:{port}/0")
        baseline = set(asyncio.all_tasks())
        task = asyncio.create_task(
            open_pubsub_subscription(
                endpoint=endpoint,
                channel="heterarchy:notifications:pubsub",
                connect_timeout_seconds=2.0,
            ),
            name="subscribe-recancel-wait-closed",
        )
        await asyncio.wait_for(stage_reached.wait(), timeout=2.0)
        task.cancel("initial-subscribe-cancel")
        await asyncio.wait_for(writers_recancel[0].wait_closed_entered.wait(), timeout=2.0)
        task.cancel("recancel-during-wait-closed")
        await asyncio.sleep(0.03)
        allow_wait_closed.set()

        with pytest.raises(asyncio.CancelledError) as exc_info:
            await asyncio.wait_for(task, timeout=2.0)

        assert exc_info.value.args == ("initial-subscribe-cancel",)
        assert writers_recancel[0].is_closing() is True
        assert writers_recancel[0].wait_closed_completed is True
        leaked = [
            t.get_name()
            for t in asyncio.all_tasks()
            if t not in baseline and t is not task and not t.done()
        ]
        assert leaked == []

    # Subcase B: Hanging wait_closed() is bounded by timeout, cancelled+joined, and propagates cancel.
    writers_hang: list[_TrackedStreamWriter] = []

    async def _open_hang(
        host: str,
        port: int,
    ) -> tuple[asyncio.StreamReader, _TrackedStreamWriter]:
        return await _open_tracked_tcp_connection(
            host=host,
            port=port,
            recorded_writers=writers_hang,
            hang_wait_closed=True,
            allow_wait_closed=None,
        )

    monkeypatch.setattr(asyncio, "open_connection", _open_hang)
    async with _stalling_resp_handshake_server(stall_verb="SUBSCRIBE") as (
        port,
        stage_reached,
        _client_eof,
    ):
        endpoint = parse_redis_endpoint(redis_url=f"redis://127.0.0.1:{port}/0")
        baseline_hang = set(asyncio.all_tasks())
        hang_task = asyncio.create_task(
            open_pubsub_subscription(
                endpoint=endpoint,
                channel="heterarchy:notifications:pubsub",
                connect_timeout_seconds=0.15,
            ),
            name="subscribe-hang-wait-closed",
        )
        await asyncio.wait_for(stage_reached.wait(), timeout=2.0)
        hang_task.cancel("cancel-with-hanging-wait-closed")
        with pytest.raises(asyncio.CancelledError) as hang_exc:
            await asyncio.wait_for(hang_task, timeout=2.0)

        assert hang_exc.value.args == ("cancel-with-hanging-wait-closed",)
        assert writers_hang[0].is_closing() is True
        assert writers_hang[0].wait_closed_cancelled is True
        leaked_hang = [
            t.get_name()
            for t in asyncio.all_tasks()
            if t not in baseline_hang and t is not hang_task and not t.done()
        ]
        assert leaked_hang == []


@pytest.mark.asyncio
async def test_notification_pubsub_cancel_during_snapshot_and_disconnect_after_first_body_closes_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancel during snapshot wait or ASGI disconnect after first body closes Pub/Sub writer cleanly."""
    # Part A: Cancel during snapshot wait (after SUBSCRIBE returned writer to relay), plus re-cancel in wait_closed.
    async with _running_resp_server() as (redis_url, server_state):
        app = ConsoleNotificationApplication(
            redis_url=redis_url,
            orchestration_calling=None,
            redis_pool=None,
            recipient_id=local_notification_recipient_id(),
        )
        await app.publish_notification(
            request=PublishConsoleNotificationRequest(
                title="Snapshot Seed",
                body="Seed item so snapshot triggers MGET barrier",
                category=ConsoleNotificationCategoryEnum.SYSTEM,
                tone=ConsoleNotificationToneEnum.INFO,
                dedupeKey="snapshot-cancel-seed",
                targetSessionId=None,
            )
        )

        writers_snap: list[_TrackedStreamWriter] = []
        allow_wait_closed = asyncio.Event()

        async def _open_snap(
            host: str,
            port: int,
        ) -> tuple[asyncio.StreamReader, _TrackedStreamWriter]:
            return await _open_tracked_tcp_connection(
                host=host,
                port=port,
                recorded_writers=writers_snap,
                allow_wait_closed=allow_wait_closed,
                only_delay_pubsub=True,
            )

        monkeypatch.setattr(asyncio, "open_connection", _open_snap)

        barrier = _MgetBarrier(
            target_count=1,
            reached=asyncio.Event(),
            release=asyncio.Event(),
        )
        server_state.mget_barrier = barrier

        async def _consume_snapshot() -> None:
            stream = _iter_notification_pubsub_sse(
                orchestration_calling=_noop_orchestration_calling(),
                redis_pool=app.pool,
                recipient_id=local_notification_recipient_id(),
            )
            try:
                await anext(stream)
            finally:
                await stream.aclose()

        baseline_snap = set(asyncio.all_tasks())
        snap_task = asyncio.create_task(_consume_snapshot(), name="snapshot-cancel-task")
        try:
            await asyncio.wait_for(barrier.reached.wait(), timeout=2.0)
            server_state.mget_barrier = None

            pubsub_writer = writers_snap[0]
            snap_task.cancel("cancel-during-snapshot")
            await asyncio.wait_for(pubsub_writer.wait_closed_entered.wait(), timeout=2.0)
            snap_task.cancel("recancel-during-snapshot-close")
            await asyncio.sleep(0.03)
            allow_wait_closed.set()
            barrier.release.set()

            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(snap_task, timeout=2.0)

            assert pubsub_writer.is_closing() is True
            assert pubsub_writer.close_calls == 1
            assert pubsub_writer.wait_closed_completed is True
            leaked_snap = [
                t.get_name()
                for t in asyncio.all_tasks()
                if t not in baseline_snap and t is not snap_task and not t.done()
            ]
            assert leaked_snap == []
        finally:
            allow_wait_closed.set()
            barrier.release.set()
            if not snap_task.done():
                snap_task.cancel()
                try:
                    await snap_task
                except asyncio.CancelledError:
                    pass
            for w in writers_snap:
                if not w.is_closing():
                    w.close()

    # Part B: Real Gateway create_app + setup_dishka + lifespan ASGI disconnect right after 1st SNAPSHOT body!
    async with _running_resp_server() as (redis_url, _server_state):
        writers_asgi: list[_TrackedStreamWriter] = []

        async def _open_asgi(
            host: str,
            port: int,
        ) -> tuple[asyncio.StreamReader, _TrackedStreamWriter]:
            return await _open_tracked_tcp_connection(
                host=host,
                port=port,
                recorded_writers=writers_asgi,
                wait_closed_delay_seconds=0.02,
                only_delay_pubsub=True,
                allow_wait_closed=None,
            )

        monkeypatch.setattr(asyncio, "open_connection", _open_asgi)

        gateway_app = GatewayTestClientBuilder().with_redis_url(redis_url).build_app()
        try:
            async with gateway_app.router.lifespan_context(gateway_app):
                # Warm the lifespan-owned RedisConnectionPool so its persistent pooled socket
                # (and fake server handler task) exists before the request task baseline.
                app_pool = await gateway_app.state.dishka_container.get(RedisConnectionPool)
                await app_pool.execute_command(parts=("PING",), timeout_seconds=None)
                result = await drive_asgi_stream_request(
                    app=gateway_app,
                    method="GET",
                    path="/diagnostics/console/notifications/stream",
                    disconnect_after_body_chunks=1,
                    json_body=None,
                    disconnect_event=None,
                )

            assert result.status_code == status.HTTP_200_OK
            assert result.disconnect_injected is True
            assert len(result.body_chunks) == 1
            assert b'"kind":"snapshot"' in result.body_chunks[0]
            assert result.remaining_request_tasks == ()

            pubsub_writers = [
                w for w in writers_asgi if any(b"SUBSCRIBE" in cmd for cmd in w.sent_commands)
            ]
            assert len(pubsub_writers) == 1
            assert pubsub_writers[0].is_closing() is True
            assert pubsub_writers[0].close_calls == 1
            assert pubsub_writers[0].wait_closed_completed is True
        finally:
            for w in writers_asgi:
                if not w.is_closing():
                    w.close()


@pytest.mark.asyncio
async def test_redis_handshake_failure_recancel_rethrows_original_after_writer_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A recancel during failed-handshake cleanup must not replace the handshake error."""
    writers: list[_TrackedStreamWriter] = []
    readers: list[asyncio.StreamReader] = []
    connection_opened = asyncio.Event()
    connection_closed = asyncio.Event()
    allow_wait_closed = asyncio.Event()

    async def _drain_client(
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            await reader.read()
        except ConnectionError:
            pass
        finally:
            writer.close()
            await writer.wait_closed()
            connection_closed.set()

    server = await asyncio.start_server(_drain_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:

        async def _open_tracked(
            host: str,
            port: int,
        ) -> tuple[asyncio.StreamReader, _TrackedStreamWriter]:
            result = await _open_tracked_tcp_connection(
                host=host,
                port=port,
                recorded_writers=writers,
                allow_wait_closed=allow_wait_closed,
            )
            readers.append(result[0])
            connection_opened.set()
            return result

        async def _reject_subscribe(*, reader: asyncio.StreamReader) -> Never:
            if reader is readers[0]:
                raise RedisRespError("SUBSCRIBE rejected")
            return await read_resp_frame(reader=reader)

        monkeypatch.setattr(asyncio, "open_connection", _open_tracked)
        monkeypatch.setattr(
            "app.console.utils.redis_resp_client.read_resp_frame",
            _reject_subscribe,
        )
        endpoint = parse_redis_endpoint(redis_url=f"redis://127.0.0.1:{port}/0")
        task = asyncio.create_task(
            open_pubsub_subscription(
                endpoint=endpoint,
                channel="heterarchy:notifications:pubsub",
                connect_timeout_seconds=2.0,
            ),
            name="subscribe-failure-recancel-close",
        )

        await asyncio.wait_for(connection_opened.wait(), timeout=2.0)
        await asyncio.wait_for(writers[0].wait_closed_entered.wait(), timeout=2.0)
        task.cancel("recancel-during-failed-handshake-close")
        await asyncio.sleep(0)
        allow_wait_closed.set()

        with pytest.raises(RedisRespError, match="SUBSCRIBE rejected"):
            await asyncio.wait_for(task, timeout=2.0)

        assert writers[0].is_closing() is True
        assert writers[0].wait_closed_completed is True
        await asyncio.wait_for(connection_closed.wait(), timeout=2.0)
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_u2_deep_link_normalization_legacy_decode_and_query_filtering() -> None:
    """Verify U2 structured deep-link normalization, legacy Redis blob compat, and category filters."""
    async with _running_resp_server() as (redis_url, server_state):
        app = GatewayTestClientBuilder().with_redis_url(redis_url).build_app()
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 51001)),
                base_url="http://127.0.0.1:7979",
            ) as client,
        ):
            legacy_pub = await client.post(
                "/diagnostics/console/notifications",
                json={
                    "title": "Legacy Discussion",
                    "body": "Discussion round complete",
                    "category": "discussion",
                    "tone": "success",
                    "targetSessionId": "sess-legacy-1",
                    "targetTurnSeq": 7,
                    "dedupeKey": "u2-legacy-disc",
                },
            )
            assert legacy_pub.status_code == status.HTTP_201_CREATED, legacy_pub.text
            legacy_body = legacy_pub.json()
            assert legacy_body["targetMode"] == "discussion"
            assert legacy_body["entityId"] == "sess-legacy-1"
            assert legacy_body["eventSeq"] == 7
            assert legacy_body["targetSessionId"] == "sess-legacy-1"
            assert legacy_body["targetTurnSeq"] == 7
            assert legacy_body["archived"] is False

            dag_pub = await client.post(
                "/diagnostics/console/notifications",
                json={
                    "title": "DAG Settled",
                    "body": "Worker node verified",
                    "category": "dag",
                    "tone": "success",
                    "targetMode": "dag",
                    "projectId": "proj-alpha",
                    "entityId": "run-42",
                    "nodeId": "node-7",
                    "eventSeq": 19,
                    "dedupeKey": "u2-dag-settled",
                    "targetSessionId": None,
                },
            )
            assert dag_pub.status_code == status.HTTP_201_CREATED, dag_pub.text
            dag_body = dag_pub.json()
            assert dag_body["targetMode"] == "dag"
            assert dag_body["projectId"] == "proj-alpha"
            assert dag_body["entityId"] == "run-42"
            assert dag_body["nodeId"] == "node-7"
            assert dag_body["eventSeq"] == 19

            # Inject a pre-U2 raw JSON blob missing U2 fields directly into Redis to prove compat.
            namespace = build_recipient_namespace(recipient_id=local_notification_recipient_id())
            now_ms = now_epoch_ms()
            legacy_id = "notif-pre-u2-raw"
            server_state.kv[f"{namespace.item_key_prefix}{legacy_id}"] = json.dumps(
                {
                    "id": legacy_id,
                    "title": "Pre-U2 Stored Item",
                    "body": "Persisted before U2 upgrade",
                    "category": "discussion",
                    "tone": "info",
                    "createdAtMs": now_ms - 500,
                    "read": False,
                    "nativeDelivered": False,
                    "targetSessionId": "sess-old-raw",
                    "targetTurnSeq": 3,
                    "epochNumber": 1,
                    "dedupeKey": None,
                }
            )
            server_state.zsets.setdefault(namespace.index_key, {})[legacy_id] = float(now_ms - 500)

            dag_only = await client.get(
                "/diagnostics/console/notifications?category=dag&projectId=proj-alpha"
            )
            assert dag_only.status_code == status.HTTP_200_OK, dag_only.text
            assert [item["id"] for item in dag_only.json()["items"]] == [dag_body["id"]]

            all_active = await client.get("/diagnostics/console/notifications")
            assert all_active.status_code == status.HTTP_200_OK
            by_id = {item["id"]: item for item in all_active.json()["items"]}
            assert legacy_id in by_id
            assert by_id[legacy_id]["targetMode"] == "discussion"
            assert by_id[legacy_id]["entityId"] == "sess-old-raw"
            assert by_id[legacy_id]["eventSeq"] == 3
            assert by_id[legacy_id]["archived"] is False

            unknown_query = await client.get("/diagnostics/console/notifications?unknownFilter=1")
            assert unknown_query.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


@pytest.mark.asyncio
async def test_u2_batch_triage_mark_read_archive_idempotency_and_validation() -> None:
    """Verify atomic U2 batch mark_read, archive visibility, idempotent replay, and invalid selectors."""
    async with _running_resp_server() as (redis_url, _server_state):
        app = GatewayTestClientBuilder().with_redis_url(redis_url).build_app()
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 51002)),
                base_url="http://127.0.0.1:7979",
            ) as client,
        ):
            first_dag = (
                await client.post(
                    "/diagnostics/console/notifications",
                    json={
                        "title": "DAG 1",
                        "body": "First DAG update",
                        "category": "dag",
                        "projectId": "proj-1",
                        "entityId": "run-1",
                        "dedupeKey": "triage-dag-1",
                        "targetSessionId": None,
                    },
                )
            ).json()
            second_sched = (
                await client.post(
                    "/diagnostics/console/notifications",
                    json={
                        "title": "Schedule 1",
                        "body": "Scheduled run finished",
                        "category": "schedule",
                        "projectId": "proj-1",
                        "entityId": "sched-1",
                        "dedupeKey": "triage-sched-1",
                        "targetSessionId": None,
                    },
                )
            ).json()

            invalid_cases: dict[str, JsonObject] = {
                "missing_selectors": {"action": "archive"},
                "empty_ids": {"action": "mark_read", "notificationIds": []},
                "blank_id": {"action": "mark_read", "notificationIds": ["   "]},
                "invalid_action": {"action": "delete_everything", "category": "dag"},
            }
            for case_id, bad_payload in invalid_cases.items():
                bad_resp = await client.post(
                    "/diagnostics/console/notifications/triage", json=bad_payload
                )
                assert bad_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, (
                    case_id,
                    bad_resp.text,
                )

            mark_dag = await client.post(
                "/diagnostics/console/notifications/triage",
                json={"action": "mark_read", "category": "dag"},
            )
            assert mark_dag.status_code == status.HTTP_200_OK, mark_dag.text
            mark_body = mark_dag.json()
            assert mark_body["ok"] is True
            assert mark_body["affectedCount"] == 1
            assert mark_body["affectedIds"] == [first_dag["id"]]
            assert mark_body["unreadCount"] == 1

            unread_only = await client.get("/diagnostics/console/notifications?unreadOnly=true")
            assert [item["id"] for item in unread_only.json()["items"]] == [second_sched["id"]]

            archive_resp = await client.post(
                "/diagnostics/console/notifications/triage",
                json={"action": "archive", "notificationIds": [second_sched["id"]]},
            )
            assert archive_resp.status_code == status.HTTP_200_OK, archive_resp.text
            archive_body = archive_resp.json()
            assert archive_body["affectedCount"] == 1
            assert archive_body["unreadCount"] == 0
            rev_after_archive = archive_body["revision"]

            # Archived items are excluded by default and visible only when includeArchived=true.
            default_list = (await client.get("/diagnostics/console/notifications")).json()["items"]
            assert [item["id"] for item in default_list] == [first_dag["id"]]
            with_archived = (
                await client.get("/diagnostics/console/notifications?includeArchived=true")
            ).json()["items"]
            assert {item["id"] for item in with_archived} == {
                first_dag["id"],
                second_sched["id"],
            }

            # Re-running the exact same archive action is idempotent (zero changes, stable revision).
            replay_archive = await client.post(
                "/diagnostics/console/notifications/triage",
                json={"action": "archive", "notificationIds": [second_sched["id"]]},
            )
            assert replay_archive.status_code == status.HTTP_200_OK
            assert replay_archive.json()["affectedCount"] == 0
            assert replay_archive.json()["revision"] == rev_after_archive

            # Sustained WATCH/EXEC CAS conflicts beyond CAS_MAX_RETRIES must fail closed (503).
            _server_state.force_exec_conflict = True
            try:
                conflict_resp = await client.post(
                    "/diagnostics/console/notifications/triage",
                    json={"action": "archive", "notificationIds": [first_dag["id"]]},
                )
            finally:
                _server_state.force_exec_conflict = False
            assert conflict_resp.status_code == status.HTTP_503_SERVICE_UNAVAILABLE, (
                conflict_resp.text
            )
            assert conflict_resp.json()["code"] == "NOTIFICATION_STORE_UNAVAILABLE"
