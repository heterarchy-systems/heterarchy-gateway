"""Unified in-memory loopback RESP2 test server for Redis pool, cache, OAuth, and notifications."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from app.shared.redis.resp_wire import RedisRespError, read_resp_frame


def encode_bulk_string(value: str | None) -> bytes:
    """Encode a RESP2 bulk string or null bulk string."""
    if value is None:
        return b"$-1\r\n"
    raw = value.encode("utf-8")
    return f"${len(raw)}\r\n".encode("ascii") + raw + b"\r\n"


def encode_array(items: list[bytes]) -> bytes:
    """Encode a RESP2 array of pre-encoded wire frames."""
    return f"*{len(items)}\r\n".encode("ascii") + b"".join(items)


@dataclass(slots=True)
class MgetBarrier:
    """Deterministic barrier pausing a specified number of clients right after MGET."""

    target_count: int
    reached: asyncio.Event
    release: asyncio.Event
    arrived: int = 0


@dataclass(slots=True)
class InMemoryRespServer:
    """Loopback RESP2 test server supporting KV, ZSET, Pub/Sub, CAS, barriers, and fault hooks."""

    kv: dict[str, str] = field(default_factory=dict)
    ttls_ms: dict[str, int] = field(default_factory=dict)
    ttls_sec: dict[str, int] = field(default_factory=dict)
    zsets: dict[str, dict[str, float]] = field(default_factory=dict)
    expire_calls: list[tuple[str, int, str | None]] = field(default_factory=list)
    key_versions: dict[str, int] = field(default_factory=dict)
    deleted_keys: list[str] = field(default_factory=list)
    command_log: list[tuple[str, ...]] = field(default_factory=list)
    active_writers: set[asyncio.StreamWriter] = field(default_factory=set)
    subscribers: dict[str, set[asyncio.StreamWriter]] = field(default_factory=dict)
    published_events: list[tuple[str, str]] = field(default_factory=list)
    accepted_connections: int = 0
    active_connections: int = 0
    max_concurrent_connections: int = 0
    support_getdel: bool = True
    drop_next_reused_before_reply: bool = False
    drop_next_partial_reply: bool = False
    command_delay_seconds: float = 0.0
    stall_command_event: asyncio.Event | None = None
    stall_reached_event: asyncio.Event | None = None
    fail_before_exec_count: int = 0
    drop_after_exec_count: int = 0
    fail_publish_count: int = 0
    force_exec_conflict: bool = False
    mget_barrier: MgetBarrier | None = None

    def _bump(self, key: str) -> None:
        self.key_versions[key] = self.key_versions.get(key, 0) + 1

    def close_all_clients(self) -> None:
        """Close every active client socket cleanly to simulate shutdown or idle FIN/EOF."""
        for writer in list(self.active_writers):
            if not writer.is_closing():
                writer.close()

    def _execute_set(self, args: list[str]) -> bytes:
        key, val = args[1], args[2]
        upper_opts = [opt.upper() for opt in args[3:]]
        if "NX" in upper_opts and key in self.kv:
            return b"$-1\r\n"
        self.kv[key] = val
        self._bump(key)
        for idx in range(3, len(args) - 1):
            opt = args[idx].upper()
            if opt == "EX":
                sec = int(args[idx + 1])
                self.ttls_sec[key] = sec
                self.ttls_ms[key] = sec * 1000
            elif opt == "PX":
                ms = int(args[idx + 1])
                self.ttls_ms[key] = ms
                self.ttls_sec[key] = max(1, (ms + 999) // 1000)
        return b"+OK\r\n"

    def _execute_zset(self, verb: str, args: list[str]) -> bytes | None:
        if verb == "ZADD" and len(args) >= 4:
            zkey, score, member = args[1], float(args[2]), args[3]
            bucket = self.zsets.setdefault(zkey, {})
            added = 0 if member in bucket else 1
            bucket[member] = score
            self._bump(zkey)
            return f":{added}\r\n".encode("ascii")
        if verb == "ZSCORE" and len(args) >= 3:
            raw_score = self.zsets.get(args[1], {}).get(args[2])
            return encode_bulk_string(None if raw_score is None else str(int(raw_score)))
        if verb == "ZREMRANGEBYSCORE" and len(args) >= 4:
            zkey, max_score = args[1], float(args[3])
            bucket = self.zsets.get(zkey, {})
            to_remove = [m for m, sc in bucket.items() if sc <= max_score]
            for m in to_remove:
                del bucket[m]
            if to_remove:
                self._bump(zkey)
            return f":{len(to_remove)}\r\n".encode("ascii")
        if verb == "ZREMRANGEBYRANK" and len(args) >= 4:
            zkey, start_idx, stop_idx = args[1], int(args[2]), int(args[3])
            bucket = self.zsets.get(zkey, {})
            ordered = [m for m, _ in sorted(bucket.items(), key=lambda pair: (pair[1], pair[0]))]
            length = len(ordered)
            norm_start = max(0, length + start_idx) if start_idx < 0 else start_idx
            norm_stop = (length + stop_idx) if stop_idx < 0 else stop_idx
            if norm_stop < norm_start or norm_start >= length:
                return b":0\r\n"
            to_remove = ordered[norm_start : min(length, norm_stop + 1)]
            for m in to_remove:
                del bucket[m]
            if to_remove:
                self._bump(zkey)
            return f":{len(to_remove)}\r\n".encode("ascii")
        if verb == "ZREVRANGE" and len(args) >= 4:
            zkey, stop_idx = args[1], int(args[3])
            bucket = self.zsets.get(zkey, {})
            ordered = [
                m
                for m, _ in sorted(
                    bucket.items(), key=lambda pair: (pair[1], pair[0]), reverse=True
                )
            ]
            sliced = ordered if stop_idx < 0 else ordered[: stop_idx + 1]
            return encode_array([encode_bulk_string(m) for m in sliced])
        if verb == "ZREM" and len(args) >= 3:
            bucket = self.zsets.get(args[1], {})
            removed = 0
            for m in args[2:]:
                if m in bucket:
                    del bucket[m]
                    removed += 1
            if removed:
                self._bump(args[1])
            return f":{removed}\r\n".encode("ascii")
        return None

    async def _execute_one(
        self,
        args: list[str],
        writer: asyncio.StreamWriter,
        subscribed_channels: set[str],
    ) -> bytes:
        verb = args[0].upper()
        self.command_log.append(tuple(args))
        if self.command_delay_seconds > 0.0:
            await asyncio.sleep(self.command_delay_seconds)
        if verb == "PING":
            return b"+PONG\r\n"
        if verb == "SELECT":
            return b"+OK\r\n"
        if verb == "GET" and len(args) >= 2:
            return encode_bulk_string(self.kv.get(args[1]))
        if verb == "MGET" and len(args) >= 2:
            return encode_array([encode_bulk_string(self.kv.get(k)) for k in args[1:]])
        if verb == "SET" and len(args) >= 3:
            return self._execute_set(args)
        if verb == "DEL" and len(args) >= 2:
            removed = 0
            for key in args[1:]:
                self.deleted_keys.append(key)
                if key in self.kv:
                    del self.kv[key]
                    self.ttls_sec.pop(key, None)
                    self.ttls_ms.pop(key, None)
                    removed += 1
                if key in self.zsets:
                    del self.zsets[key]
                    removed += 1
                self._bump(key)
            return f":{removed}\r\n".encode("ascii")
        if verb == "GETDEL" and len(args) >= 2:
            if not self.support_getdel:
                return b"-ERR unknown command 'GETDEL'\r\n"
            key = args[1]
            existing = self.kv.pop(key, None)
            self.ttls_sec.pop(key, None)
            self.ttls_ms.pop(key, None)
            if existing is not None:
                self._bump(key)
            return encode_bulk_string(existing)
        if verb == "INCR" and len(args) >= 2:
            key = args[1]
            nxt = int(self.kv.get(key, "0")) + 1
            self.kv[key] = str(nxt)
            self._bump(key)
            return f":{nxt}\r\n".encode("ascii")
        if verb == "EXPIRE" and len(args) >= 3:
            key, seconds = args[1], int(args[2])
            flag = args[3].upper() if len(args) >= 4 else None
            self.expire_calls.append((key, seconds, flag))
            if key not in self.kv or (flag == "NX" and key in self.ttls_sec):
                return b":0\r\n"
            self.ttls_sec[key] = seconds
            self.ttls_ms[key] = seconds * 1000
            return b":1\r\n"
        if verb == "PERSIST" and len(args) >= 2:
            removed_ms = self.ttls_ms.pop(args[1], None)
            removed_sec = self.ttls_sec.pop(args[1], None)
            return b":1\r\n" if (removed_ms is not None or removed_sec is not None) else b":0\r\n"
        if verb == "TTL" and len(args) >= 2:
            key = args[1]
            if key not in self.kv:
                return b":-2\r\n"
            return (
                b":-1\r\n"
                if key not in self.ttls_sec
                else f":{self.ttls_sec[key]}\r\n".encode("ascii")
            )
        zset_reply = self._execute_zset(verb, args)
        if zset_reply is not None:
            return zset_reply
        if verb == "SUBSCRIBE" and len(args) >= 2:
            chan = args[1]
            subscribed_channels.add(chan)
            self.subscribers.setdefault(chan, set()).add(writer)
            return encode_array(
                [
                    encode_bulk_string("subscribe"),
                    encode_bulk_string(chan),
                    f":{len(subscribed_channels)}\r\n".encode("ascii"),
                ]
            )
        if verb == "PUBLISH" and len(args) >= 3:
            if self.fail_publish_count > 0:
                self.fail_publish_count -= 1
                return b"-ERR injected publish failure\r\n"
            chan, payload = args[1], args[2]
            self.published_events.append((chan, payload))
            subs = list(self.subscribers.get(chan, set()))
            frame_bytes = encode_array(
                [
                    encode_bulk_string("message"),
                    encode_bulk_string(chan),
                    encode_bulk_string(payload),
                ]
            )
            for sub_writer in subs:
                sub_writer.write(frame_bytes)
                await sub_writer.drain()
            return f":{len(subs)}\r\n".encode("ascii")
        return f"-ERR unknown command '{verb}'\r\n".encode()

    async def handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Serve one persistent RESP2 TCP client with WATCH/MULTI/EXEC, barriers, and Pub/Sub."""
        self.accepted_connections += 1
        self.active_connections += 1
        self.max_concurrent_connections = max(
            self.max_concurrent_connections, self.active_connections
        )
        self.active_writers.add(writer)
        subscribed_channels: set[str] = set()
        commands_on_conn = 0
        watched_versions: dict[str, int] = {}
        in_multi = False
        queued: list[list[str]] = []
        try:
            while True:
                try:
                    frame = await read_resp_frame(reader=reader)
                except asyncio.IncompleteReadError, RedisRespError, ConnectionError:
                    break
                if not isinstance(frame, list) or not frame:
                    break
                args = [str(part) for part in frame if part is not None]
                commands_on_conn += 1
                if self.drop_next_reused_before_reply and commands_on_conn > 1:
                    self.drop_next_reused_before_reply = False
                    break
                if self.drop_next_partial_reply:
                    self.drop_next_partial_reply = False
                    writer.write(b"$10\r\nabc")
                    await writer.drain()
                    break
                if self.stall_command_event is not None:
                    if self.stall_reached_event is not None:
                        self.stall_reached_event.set()
                    await self.stall_command_event.wait()
                verb = args[0].upper()
                if verb == "WATCH" and not in_multi:
                    for key in args[1:]:
                        watched_versions[key] = self.key_versions.get(key, 0)
                    writer.write(b"+OK\r\n")
                elif verb == "UNWATCH" and not in_multi:
                    watched_versions.clear()
                    writer.write(b"+OK\r\n")
                elif verb == "MULTI":
                    in_multi = True
                    queued = []
                    writer.write(b"+OK\r\n")
                elif verb == "DISCARD":
                    in_multi = False
                    queued = []
                    watched_versions.clear()
                    writer.write(b"+OK\r\n")
                elif verb == "EXEC" and in_multi:
                    in_multi = False
                    pending = queued
                    queued = []
                    if self.fail_before_exec_count > 0:
                        self.fail_before_exec_count -= 1
                        watched_versions.clear()
                        writer.write(b"-ERR injected pre-exec failure\r\n")
                        await writer.drain()
                        continue
                    dirty = self.force_exec_conflict or any(
                        self.key_versions.get(k, 0) != v for k, v in watched_versions.items()
                    )
                    watched_versions.clear()
                    if dirty:
                        writer.write(b"*-1\r\n")
                    else:
                        exec_replies = [
                            await self._execute_one(cmd, writer, subscribed_channels)
                            for cmd in pending
                        ]
                        if self.drop_after_exec_count > 0:
                            self.drop_after_exec_count -= 1
                            break
                        writer.write(encode_array(exec_replies))
                elif in_multi:
                    queued.append(args)
                    writer.write(b"+QUEUED\r\n")
                else:
                    writer.write(await self._execute_one(args, writer, subscribed_channels))
                    if verb == "MGET" and self.mget_barrier is not None:
                        barrier = self.mget_barrier
                        if barrier.arrived < barrier.target_count:
                            barrier.arrived += 1
                            if barrier.arrived >= barrier.target_count:
                                barrier.reached.set()
                            await writer.drain()
                            await barrier.release.wait()
                            continue
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            for chan in subscribed_channels:
                self.subscribers.get(chan, set()).discard(writer)
            self.active_writers.discard(writer)
            self.active_connections -= 1
            if not writer.is_closing():
                writer.close()


@asynccontextmanager
async def running_resp_server(
    *,
    support_getdel: bool = True,
) -> AsyncIterator[tuple[str, InMemoryRespServer]]:
    """Start an isolated loopback RESP2 test server on an ephemeral port and close on exit."""
    state = InMemoryRespServer(support_getdel=support_getdel)
    server = await asyncio.start_server(state.handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"redis://127.0.0.1:{port}/0", state
    finally:
        state.close_all_clients()
        server.close()
        await server.wait_closed()
