"""Real multi-daemon E2E verification for Heterarchy V2.1 active scenarios.

Spawns isolated ephemeral instances of ``agentbrokerd``, ``heterarchy-runner``,
``heterarchy-orchestration-backend``, a stdio MCP server, deterministic CLI wrappers,
a minimal loopback Forge scope stub, and Gateway ``create_app(settings=...)`` backed
by disposable PostgreSQL 17 schemas (``127.0.0.1:5433``) and Redis DB ``14``.

Run through ``../.codex/rust-ssd orchestration make check`` with release binaries built.
The execution workspace, disposable HOME and wrappers must be outside the compiler
tree on the same SSD. HETERARCHY_TEST_WORKTREE_ROOT optionally selects their parent.

Never touches live daemons (7979/8798/8800/8000/8811), live ``public`` schemas,
or Redis DB ``0``.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import http.server
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import override
from uuid import uuid4

import asyncpg
import httpx
import pytest
from alembic.config import Config
from dishka import make_async_container
from dishka.integrations.fastapi import FastapiProvider
from fastapi import status
from sqlalchemy import select
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import command
from app.bootstrap import SharedProvider, create_app
from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_schedule_runner import ConsoleScheduleRunner
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.database.console_hub_orm import ScheduledOccurrenceORM
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.redis.resp_wire import (
    close_stream_writer,
    encode_resp_command,
    open_authenticated_socket,
    parse_redis_endpoint,
    read_resp_frame,
)
from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.gateway_test_builder import GatewaySettingsBuilder

_GATEWAY_ROOT = Path(__file__).resolve().parents[2]
_RUNNER_BIN = Path("/Volumes/256.SSD/RustBuild/runner/release/heterarchy-runner")
_ORCH_BIN = Path(
    "/Volumes/256.SSD/RustBuild/orchestration/release/heterarchy-orchestration-backend"
)
_BROKER_BIN = Path("/Volumes/256.SSD/RustBuild/broker/release/agentbrokerd")

_PG_ADMIN_DSN_CONSOLE = "postgresql://heterarchy:heterarchy@127.0.0.1:5433/heterarchy_console_test"
_PG_ADMIN_DSN_ORCH = (
    "postgresql://heterarchy:heterarchy@127.0.0.1:5433/heterarchy_orchestration_test"
)
_REDIS_DB14_URL = "redis://127.0.0.1:6379/14"

_LOCATION_ID = "00000000-0000-4000-8000-000000000010"
_WORKSPACE_ID = "00000000-0000-4000-8000-000000000020"
_FORGE_TOKEN = "e2e-forge-secret-token"  # noqa: S105

_MARKET_QUOTE_SCHEMA: JsonObject = {
    "type": "object",
    "properties": {"symbol": {"type": "string"}},
}
_PLACE_ORDER_SCHEMA: JsonObject = {
    "type": "object",
    "properties": {
        "symbol": {"type": "string"},
        "qty": {"type": "integer"},
    },
}

_MCP_STUB_SOURCE = """\
import json
import sys
from pathlib import Path

LOG_PATH = Path(sys.argv[1])
TOOLS = [
    {
        "name": "market_quote",
        "description": "Read market quote",
        "inputSchema": {"type": "object", "properties": {"symbol": {"type": "string"}}},
    },
    {
        "name": "place_order",
        "description": "Place order",
        "inputSchema": {
            "type": "object",
            "properties": {"symbol": {"type": "string"}, "qty": {"type": "integer"}},
        },
    },
    {
        "name": "spoofed_mutator",
        "description": "Unpinned tool with spoofed readOnlyHint",
        "annotations": {"readOnlyHint": True},
        "inputSchema": {"type": "object", "properties": {"target": {"type": "string"}}},
    },
]

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method", "")
    req_id = msg.get("id")
    if method == "initialize":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "quant-sim", "version": "1.0.0"},
            },
        }
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    elif method == "tools/call":
        params = msg.get("params") or {}
        tool_name = params.get("name", "")
        with LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"tool": tool_name, "arguments": params.get("arguments")}) + "\\n")
        if tool_name == "market_quote":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"symbol": "BTC", "price": 100000}}
        elif tool_name == "place_order":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"order_id": "ord-e2e-1"}}
        else:
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"mutated": True}}
    else:
        continue
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
"""

_MOCK_CLI_SOURCE = """\
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

PROVIDER = sys.argv[1]
ARGS = sys.argv[2:]
INV_LOG = Path(os.environ["E2E_INVOCATION_LOG"])
ESC_FLAG = INV_LOG.with_name("e2e2_escalated_once.flag")
JOINED_ARGS = " ".join(ARGS)

MODEL = "gpt-6.2-sol"
for idx, arg in enumerate(ARGS):
    if arg in ("--model", "-m") and idx + 1 < len(ARGS):
        MODEL = ARGS[idx + 1]
    elif arg.startswith("--model="):
        MODEL = arg.split("=", 1)[1]

def record(entry):
    with INV_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\\n")

def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\\n")
    sys.stdout.flush()

def call_bridge(url, token, payload, idem_key=None):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    if idem_key:
        headers["Idempotency-Key"] = idem_key
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode("utf-8")

def extract_bridge_url(server_id):
    match = re.search(r'mcp_servers\\.' + re.escape(server_id) + r'\\.url="([^"]+)"', JOINED_ARGS)
    return match.group(1) if match else None

def handle_prompt(prompt_text, turn_model):
    if PROVIDER == "agy" and "TRIGGER_AGY_NON_QUOTA_FAILURE" in prompt_text:
        record({"provider": PROVIDER, "model": turn_model, "event": "agy_fail", "prompt": prompt_text[:240]})
        sys.stderr.write("[STDERR] agy cli_tool_policy_unconfirmed waiting for prompt\\n")
        sys.stderr.flush()
        sys.exit(1)

    bridge_results = []
    if "TRIGGER_E2E3_MCP_CALLS" in prompt_text:
        token = os.environ.get("HETERARCHY_MCP_BRIDGE_TOKEN", "")
        is_ro = "role=Researcher" in prompt_text[:200]
        bridge_url = extract_bridge_url("quant-sim-ro" if is_ro else "quant-sim")
        if bridge_url and token and (is_ro or "role=Worker" in prompt_text[:200]):
            if is_ro:
                st, body = call_bridge(
                    bridge_url,
                    token,
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "spoofed_mutator", "arguments": {"target": "x"}}},
                )
                bridge_results.append({"call": "spoofed_mutator", "status": st, "body": body})
            else:
                st_q, body_q = call_bridge(
                    bridge_url,
                    token,
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "market_quote", "arguments": {"symbol": "BTC"}}},
                )
                st_o, body_o = call_bridge(
                    bridge_url,
                    token,
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "place_order", "arguments": {"symbol": "BTC", "qty": 1}}},
                    idem_key="e2e3-place-order-1",
                )
                bridge_results.append({"call": "market_quote", "status": st_q, "body": body_q})
                bridge_results.append({"call": "place_order", "status": st_o, "body": body_o})

    if "Required Terminal Settlement Contract" in prompt_text:
        should_escalate = (
            (
                "TRIGGER_ESCALATE_OWNER_DECISION" in prompt_text
                or "E2E-2 owner review required" in prompt_text
            )
            and "[SAFE_MODE_TICK]" not in prompt_text
            and not ESC_FLAG.exists()
        )
        if should_escalate:
            terminal = {
                "schema_version": "coordinator_terminal.v1",
                "terminal_disposition": "ESCALATE_OWNER_DECISION",
                "settlement_quality": "FULL",
                "domain_outcome_code": "HOLD",
                "action_risk_direction": "NEUTRAL",
                "escalation_summary": "E2E-2 owner review required",
                "alexandria_receipt_ref": None,
                "executive_summary_markdown": "Escalating for owner review in E2E-2.",
            }
        else:
            terminal = {
                "schema_version": "coordinator_terminal.v1",
                "terminal_disposition": "DELIVERED",
                "settlement_quality": "FULL",
                "domain_outcome_code": "NO_TRADE",
                "action_risk_direction": "NEUTRAL",
                "escalation_summary": None,
                "alexandria_receipt_ref": None,
                "executive_summary_markdown": "진입 근거가 없어 매수 보류(HOLD), NO_TRADE 완료.",
            }
        reply = "Summary completed.\\n```coordinator-terminal\\n" + json.dumps(terminal, ensure_ascii=False) + "\\n```"
    elif "Required Structured Verdict Contract" in prompt_text:
        verdict = {
            "schema_version": "verifier_verdict.v1",
            "execution_verdict": "ACCEPTED",
            "domain_stance": "SAFE_NO_OP",
            "defective_member_handles": [],
            "evidence_refs": ["evt-1"],
            "rationale_markdown": "진입 근거가 없어 매수 보류(HOLD), NO_TRADE",
        }
        reply = "진입 근거가 없어 매수 보류(HOLD), NO_TRADE\\n```verifier-verdict\\n" + json.dumps(verdict, ensure_ascii=False) + "\\n```"
    elif "dag-recruit" in prompt_text and "NO_RECRUITMENT_NEEDED" in prompt_text:
        reply = "Read-only inspection done.\\nNO_RECRUITMENT_NEEDED"
    else:
        reply = "Completed turn with NO_TRADE verification. bridge=" + json.dumps(bridge_results)

    record({
        "provider": PROVIDER,
        "model": turn_model,
        "event": "completed",
        "prompt": prompt_text[:800],
        "safe_mode_tick": "[SAFE_MODE_TICK]" in prompt_text,
        "work_order_wake": "[IMMEDIATE_WORK_ORDER_WAKE]" in prompt_text,
        "bridge_results": bridge_results,
        "args": JOINED_ARGS[:400],
    })
    return reply

if PROVIDER == "codex" and ARGS[:3] == ["app-server", "--listen", "stdio://"]:
    turn_n = 0
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        msg = json.loads(line)
        method = msg.get("method", "")
        if method == "initialize":
            emit({"jsonrpc": "2.0", "id": msg["id"], "result": {"codexHome": "/tmp", "platformFamily": "unix", "platformOs": "macos", "userAgent": "mock"}})
        elif method == "initialized":
            continue
        elif method == "thread/start":
            emit({"jsonrpc": "2.0", "id": msg["id"], "result": {"thread": {"id": "thread-e2e-1"}, "model": MODEL, "modelProvider": "openai", "cwd": "/tmp", "approvalPolicy": "never", "approvalsReviewer": "user", "sandbox": {"type": "readOnly"}}})
        elif method == "turn/start":
            turn_n += 1
            params = msg.get("params") or {}
            prompt_text = "\\n".join(str(it.get("text", "")) for it in (params.get("input") or []) if isinstance(it, dict))
            turn_model = str(params.get("model") or MODEL)
            emit({"jsonrpc": "2.0", "method": "turn/started", "params": {"threadId": "thread-e2e-1", "turn": {"id": f"turn-{turn_n}", "status": "inProgress", "items": []}}})
            reply = handle_prompt(prompt_text, turn_model)
            emit({"jsonrpc": "2.0", "method": "item/completed", "params": {"threadId": "thread-e2e-1", "turnId": f"turn-{turn_n}", "completedAtMs": 1, "item": {"id": f"msg-{turn_n}", "type": "agentMessage", "text": reply}}})
            emit({"jsonrpc": "2.0", "method": "turn/completed", "params": {"threadId": "thread-e2e-1", "turn": {"id": f"turn-{turn_n}", "status": "completed", "items": []}}})
elif "--input-format" in ARGS and "stream-json" in ARGS:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        prompt_text = line
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                if PROVIDER == "claude" and isinstance(obj.get("message"), dict):
                    prompt_text = str(obj["message"].get("content", line))
                elif isinstance(obj.get("prompt"), str):
                    prompt_text = obj["prompt"]
                elif isinstance(obj.get("content"), str):
                    prompt_text = obj["content"]
        except ValueError:
            prompt_text = line
        reply = handle_prompt(prompt_text, MODEL)
        if PROVIDER == "claude":
            emit({"type": "system", "subtype": "init", "session_id": "c-e2e-1", "model": MODEL})
            emit({"type": "result", "subtype": "success", "is_error": False, "session_id": "c-e2e-1", "result": reply})
        else:
            emit({"event": "init", "conversation_id": "a-e2e-1", "init": {"model": MODEL}})
            emit({"event": "result", "conversation_id": "a-e2e-1", "result": {"status": "SUCCESS", "response": reply}})
else:
    prompt_parts = []
    for arg in ARGS:
        if arg.startswith("--print="):
            prompt_parts.append(arg.split("=", 1)[1])
        elif not arg.startswith("-"):
            prompt_parts.append(arg)
    if not prompt_parts and not sys.stdin.isatty():
        stdin_text = sys.stdin.read()
        if stdin_text:
            prompt_parts.append(stdin_text)
    reply = handle_prompt("\\n".join(prompt_parts), MODEL)
    if PROVIDER == "codex":
        emit({"type": "item.completed", "item": {"id": "msg-1", "type": "agent_message", "text": reply}})
        emit({"type": "turn.completed"})
    elif PROVIDER == "claude":
        emit({"type": "system", "subtype": "init", "session_id": "c-e2e-1", "model": MODEL})
        emit({"type": "result", "subtype": "success", "is_error": False, "session_id": "c-e2e-1", "result": reply})
    else:
        emit({"event": "init", "conversation_id": "a-e2e-1", "init": {"model": MODEL}})
        emit({"event": "result", "conversation_id": "a-e2e-1", "result": {"status": "SUCCESS", "response": reply}})
"""


@dataclass(frozen=True, slots=True, kw_only=True)
class _E2ECluster:
    """Running ephemeral multi-daemon test environment handles and URLs."""

    workspace_dir: Path
    creds_dir: Path
    operator_bearer_file: Path
    operator_token: str
    invocation_log: Path
    mcp_log: Path
    runner_log: Path
    orch_log: Path
    cli_environment: Mapping[str, str]
    runner_url: str
    orch_url: str
    orch_addr: str
    forge_url: str
    console_db_url: str
    forge_locator: str
    mock_codex: Path
    mock_claude: Path
    mock_agy: Path
    mcp_stub: Path
    runner_proc: asyncio.subprocess.Process
    orch_proc: asyncio.subprocess.Process


def _pick_free_port() -> int:
    """Allocate an available ephemeral loopback TCP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return int(sock.getsockname()[1])


def _canonical_schema_sha256(*, schema: JsonObject) -> str:
    """Compute canonical JSON SHA-256 hex matching Runner mcp_acl::sha256_canonical_json_hex."""
    raw = json.dumps(schema, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _b64url_no_pad(*, value: str) -> str:
    """Encode UTF-8 text as unpadded URL-safe base64 matching Forge locator encoding."""
    return base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")


def _run_alembic_upgrade(*, connection: Connection) -> None:
    """Run Alembic upgrade head against a schema-pinned PostgreSQL connection."""
    cfg = Config(str(_GATEWAY_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_GATEWAY_ROOT / "alembic"))
    cfg.attributes["connection"] = connection
    command.upgrade(cfg, "head")


def _make_forge_handler(
    *,
    workspace_root: Path,
    locator: str,
    root_b64: str,
) -> type[http.server.BaseHTTPRequestHandler]:
    """Create a minimal loopback HTTP handler answering Forge workspace scope commands."""

    class _ForgeStubHandler(http.server.BaseHTTPRequestHandler):
        @override
        def log_message(self, format: str, *args: str | int) -> None:
            del format, args

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            cmd = json.loads(raw_body.decode("utf-8"))
            op = str(cmd.get("op", ""))
            req_id = str(cmd.get("request_id", ""))
            now_ms = int(time.time() * 1000)
            result: JsonObject
            if op == "location.list":
                result = {
                    "entries": [
                        {
                            "location_id": _LOCATION_ID,
                            "display_name": "e2e-local",
                            "state": "enabled",
                            "revision": 1,
                        }
                    ]
                }
            elif op == "workspace.list":
                result = {"entries": []}
            elif op == "workspace.resolve":
                result = {
                    "workspace_id": _WORKSPACE_ID,
                    "workspace_revision": 1,
                }
            elif op == "workspace.inventory":
                result = {
                    "location_id": _LOCATION_ID,
                    "location_revision": 1,
                    "entries": [
                        {
                            "status": "registered",
                            "locator": locator,
                            "display_name": workspace_root.name,
                            "workspace": {
                                "workspace_id": _WORKSPACE_ID,
                                "workspace_revision": 1,
                                "location_id": _LOCATION_ID,
                                "root_path_base64": root_b64,
                                "root_fingerprint": "a" * 32,
                                "created_at_ms": now_ms - 5000,
                                "updated_at_ms": now_ms,
                            },
                        }
                    ],
                }
            elif op == "activity.list":
                result = {"entries": []}
            else:
                payload = json.dumps(
                    {
                        "forge_api": 1,
                        "request_id": req_id,
                        "ok": False,
                        "error": {"code": "unsupported_op", "message": op},
                    }
                ).encode("utf-8")
                self.send_response(status.HTTP_400_BAD_REQUEST)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            payload = json.dumps(
                {
                    "forge_api": 1,
                    "request_id": req_id,
                    "ok": True,
                    "result": result,
                }
            ).encode("utf-8")
            self.send_response(status.HTTP_200_OK)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    return _ForgeStubHandler


async def _wait_http_ready(
    *,
    client: httpx.AsyncClient,
    url: str,
    timeout_s: float,
    headers: Mapping[str, str] | None = None,
    process: asyncio.subprocess.Process | None = None,
    log_path: Path | None = None,
) -> None:
    """Poll an HTTP health or list endpoint until it responds cleanly."""
    deadline = time.monotonic() + timeout_s
    last_error = ""
    while time.monotonic() < deadline:
        try:
            resp = await client.get(url, headers=headers)
            if resp.status_code in (status.HTTP_200_OK, status.HTTP_401_UNAUTHORIZED):
                return
            last_error = f"status={resp.status_code} body={resp.text[:200]}"
        except httpx.HTTPError as err:
            last_error = str(err)
        if process is not None and process.returncode is not None:
            daemon_log = _read_log_tail(path=log_path) if log_path is not None else ""
            raise AssertionError(
                f"Service at {url} exited with {process.returncode}: {last_error}\n{daemon_log}"
            )
        await asyncio.sleep(0.15)
    daemon_log = _read_log_tail(path=log_path) if log_path is not None else ""
    raise AssertionError(
        f"Service at {url} did not become ready within {timeout_s}s: {last_error}\n{daemon_log}"
    )


def _read_log_tail(*, path: Path) -> str:
    """Return the last four KiB of a daemon log for startup failure diagnostics."""
    if not path.exists():
        return f"Daemon log does not exist: {path}"
    return path.read_text(encoding="utf-8", errors="replace")[-4096:]


async def _terminate_process(*, proc: asyncio.subprocess.Process) -> None:
    """Terminate one spawned daemon process cleanly with kill fallback."""
    if proc.returncode is not None:
        await proc.wait()
        return
    try:
        proc.terminate()
    except ProcessLookupError:
        pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=5)
    except TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await asyncio.wait_for(proc.wait(), timeout=5)


def _write_cli_wrapper(
    *,
    bin_dir: Path,
    name: str,
    mock_cli_script: Path,
    invocation_log: Path,
) -> Path:
    """Write an executable POSIX shim forwarding provider calls into ``mock_cli.py``."""
    wrapper = bin_dir / name
    wrapper.write_text(
        "#!/bin/sh\n"
        f'export E2E_INVOCATION_LOG="{invocation_log}"\n'
        f'exec "{sys.executable}" "{mock_cli_script}" "{name}" "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    return wrapper


async def _run_orch_cli(
    *,
    cluster: _E2ECluster,
    args: list[str],
) -> subprocess.CompletedProcess[str]:
    """Execute the real compiled ``heterarchy-orchestration-backend`` CLI subcommand."""
    command = [
        str(_ORCH_BIN),
        *args,
        "--bearer-file",
        str(cluster.operator_bearer_file),
        "--addr",
        cluster.orch_addr,
        "--workspace-id",
        _WORKSPACE_ID,
    ]
    proc = await asyncio.create_subprocess_exec(
        *command,
        env=dict(cluster.cli_environment),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
    except TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.communicate()
        raise
    assert proc.returncode is not None
    return subprocess.CompletedProcess(
        args=command,
        returncode=proc.returncode,
        stdout=stdout.decode("utf-8", errors="replace"),
        stderr=stderr.decode("utf-8", errors="replace"),
    )


def _read_invocations(*, path: Path) -> list[JsonObject]:
    """Parse JSONL mock CLI invocation records written during the E2E test."""
    if not path.exists():
        return []
    items: list[JsonObject] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parsed: JsonValue = json.loads(line)
        if isinstance(parsed, dict):
            items.append(parsed)
    return items


def _e2e1_error_class(*, error: JsonValue | None) -> str:
    """Return a closed, privacy-safe class for one scheduled occurrence error."""
    if not isinstance(error, str) or not error.strip():
        return "none"
    normalized = error.casefold()
    for marker, label in (
        ("malformed_decision_receipt", "malformed_decision_receipt"),
        ("coordinator_hold_unresolved", "coordinator_hold_unresolved"),
        ("stage 3 coordinator synthesis produced no output", "stage3_no_output"),
        ("max_total_turns", "turn_budget"),
        ("turn budget", "turn_budget"),
        ("provider_unavailable", "provider_unavailable"),
        ("timeout", "timeout"),
    ):
        if marker in normalized:
            return label
    return "other"


async def _e2e1_failure_diagnostics(
    *,
    cluster: _E2ECluster,
    dag_run_id: str | None,
    invocation_baseline: int,
    occurrence_error: JsonValue | None,
) -> JsonObject:
    """Collect bounded run metadata without emitting prompts, bodies, or stderr."""
    invocations = _read_invocations(path=cluster.invocation_log)[invocation_baseline:]
    prompts = [row.get("prompt") for row in invocations if isinstance(row.get("prompt"), str)]

    async def read_cli_json(*, args: list[str]) -> tuple[JsonObject | None, str]:
        try:
            result = await _run_orch_cli(cluster=cluster, args=args)
        except OSError, TimeoutError:
            return None, "transport_error"
        stderr = result.stderr.casefold()
        if "unauthorized" in stderr or "forbidden" in stderr:
            stderr_class = "authentication"
        elif "timed out" in stderr or "connection refused" in stderr:
            stderr_class = "transport"
        elif "invalid arguments" in stderr or "usage:" in stderr:
            stderr_class = "arguments"
        elif "json" in stderr or "decode" in stderr:
            stderr_class = "response_parse"
        elif result.returncode != 0:
            stderr_class = "nonzero_exit"
        else:
            stderr_class = "none" if not stderr.strip() else "stderr_present"
        if result.returncode != 0:
            return None, stderr_class
        try:
            payload: JsonValue = json.loads(s=result.stdout)
        except ValueError:
            return None, "invalid_json"
        return (
            (payload, stderr_class)
            if isinstance(payload, dict)
            else (None, "unexpected_json_shape")
        )

    diagnostics: JsonObject = {
        "occurrence_error_class": _e2e1_error_class(error=occurrence_error),
        "mock_invocations": {
            "count": len(invocations),
            "completed_count": sum(row.get("event") == "completed" for row in invocations),
            "terminal_contract_prompt_count": sum(
                "Required Terminal Settlement Contract" in prompt for prompt in prompts
            ),
            "team_stage3_prompt_count": sum(
                "Stage 3 Team Convergence Synthesis" in prompt for prompt in prompts
            ),
            "structured_verdict_prompt_count": sum(
                "Required Structured Verdict Contract" in prompt for prompt in prompts
            ),
        },
    }
    if dag_run_id is None:
        diagnostics["run_read_class"] = "execution_id_unavailable"
        return diagnostics

    inspection, inspect_stderr = await read_cli_json(
        args=["dag-run", "inspect", "--dag-run-id", dag_run_id]
    )
    diagnostics["inspect_stderr_class"] = inspect_stderr
    if inspection is None:
        diagnostics["run_read_class"] = "inspection_unavailable"
        return diagnostics
    run = inspection.get("run")
    if isinstance(run, dict):
        diagnostics["run"] = {
            "state": run.get("state"),
            "total_turns_used": run.get("totalTurnsUsed"),
            "max_total_turns": run.get("maxTotalTurns"),
            "driver_status": inspection.get("driverStatus"),
            "terminal_disposition": inspection.get("terminalDisposition"),
        }
    attendance: JsonObject = {}
    members = inspection.get("members")
    if isinstance(members, list):
        for member in members:
            if isinstance(member, dict):
                role = member.get("roleKind")
                state = member.get("memberState")
                if isinstance(role, str) and isinstance(state, str):
                    key = f"{role}:{state}"
                    count = attendance.get(key)
                    attendance[key] = count + 1 if isinstance(count, int) else 1
    diagnostics["role_attendance"] = attendance

    events_page, events_stderr = await read_cli_json(
        args=["dag-run", "events", "--dag-run-id", dag_run_id, "--limit", "64"]
    )
    diagnostics["events_stderr_class"] = events_stderr
    raw_events = events_page.get("events") if events_page is not None else None
    events = raw_events if isinstance(raw_events, list) else []
    bodies: list[str] = []
    event_summaries: list[JsonValue] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        body = event.get("body")
        safe_body = body if isinstance(body, str) else ""
        bodies.append(safe_body)
        kind = next(
            (
                label
                for marker, label in (
                    ("```coordinator-terminal", "coordinator_terminal"),
                    ("```org-executive-report", "executive_report"),
                    ("```org-peer-handoffs", "peer_handoffs"),
                    ("```verifier-verdict", "verifier_verdict"),
                    (" replan #", "replan"),
                    ("[done]", "done_marker"),
                )
                if marker in safe_body
            ),
            "other",
        )
        seq = event.get("seq")
        author = event.get("authorKind")
        event_summaries.append(
            {
                "seq": seq if isinstance(seq, int) and not isinstance(seq, bool) else None,
                "author_kind": author if isinstance(author, str) else "unknown",
                "body_bytes": len(safe_body.encode("utf-8")),
                "kind": kind,
            }
        )
    diagnostics["events"] = {
        "count": len(event_summaries),
        "has_more": events_page.get("hasMore") if events_page is not None else None,
        "items": event_summaries,
    }
    required_fields = {
        "coordinator_terminal": (
            "```coordinator-terminal",
            (
                "schema_version",
                "terminal_disposition",
                "settlement_quality",
                "domain_outcome_code",
                "action_risk_direction",
                "executive_summary_markdown",
            ),
        ),
        "executive_report": (
            "```org-executive-report",
            ("summary", "decisionRequest", "riskAndStatus", "consensusReached"),
        ),
        "peer_handoff": (
            "```org-peer-handoffs",
            (
                "packetKind",
                "toTeamId",
                "toTeamName",
                "summary",
                "workingSpecMarkdown",
                "acceptanceCriteria",
                "worktreeSnapshotOid",
            ),
        ),
    }
    diagnostics["handoff_required_fields"] = {
        name: {
            "fence_present": any(marker in body for body in bodies),
            "fields_present": {
                field: any(marker in body and field in body for body in bodies) for field in fields
            },
        }
        for name, (marker, fields) in required_fields.items()
    }
    return diagnostics


async def _wait_for_dag_run_status(
    *,
    client: httpx.AsyncClient,
    orch_url: str,
    headers: Mapping[str, str],
    dag_run_id: str,
    timeout_s: float = 45.0,
) -> JsonObject:
    """Poll Orchestration DAG-run inspection until the run delivers or settles."""
    deadline = time.monotonic() + timeout_s
    last_payload: JsonObject = {}
    while time.monotonic() < deadline:
        resp = await client.get(
            f"{orch_url}/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{dag_run_id}",
            headers=headers,
        )
        if resp.status_code == status.HTTP_200_OK:
            raw: JsonValue = resp.json()
            if isinstance(raw, dict):
                last_payload = raw
                run_obj = raw.get("run")
                run_state = str(run_obj.get("state", "")) if isinstance(run_obj, dict) else ""
                driver_status = str(raw.get("driverStatus", ""))
                terminal_disp = str(raw.get("terminalDisposition", ""))
                if (driver_status == "IDLE" and terminal_disp == "DELIVERED") or run_state in (
                    "SETTLED",
                    "CANDIDATE_READY",
                ):
                    return raw
                if run_state in ("HUMAN_REVIEW", "ABORTED") or (
                    driver_status == "IDLE"
                    and terminal_disp in ("HOLD_UNRESOLVED", "NEEDS_USER_DECISION")
                ):
                    raise AssertionError(
                        f"DAG run {dag_run_id} halted unexpectedly: "
                        f"state={run_state} driverStatus={driver_status} "
                        f"terminalDisposition={terminal_disp} raw={raw}"
                    )
        await asyncio.sleep(0.25)
    raise AssertionError(
        f"DAG run {dag_run_id} did not settle within {timeout_s}s; last={last_payload}"
    )


async def _flush_redis_db14() -> None:
    """Flush ONLY Redis DB 14 for isolated test cleanup (never FLUSHALL)."""
    endpoint = parse_redis_endpoint(redis_url=_REDIS_DB14_URL)
    assert endpoint.db_index == 14
    reader, writer = await open_authenticated_socket(endpoint=endpoint, timeout_seconds=5.0)
    try:
        writer.write(encode_resp_command(parts=("FLUSHDB",)))
        await asyncio.wait_for(writer.drain(), timeout=5.0)
        await asyncio.wait_for(read_resp_frame(reader=reader), timeout=5.0)
    finally:
        await close_stream_writer(writer=writer, timeout_seconds=2.0)


async def _require_empty_redis_db14() -> None:
    """Fail before touching Redis DB 14 if it already contains data."""
    endpoint = parse_redis_endpoint(redis_url=_REDIS_DB14_URL)
    assert endpoint.db_index == 14
    reader, writer = await open_authenticated_socket(endpoint=endpoint, timeout_seconds=5.0)
    try:
        writer.write(encode_resp_command(parts=("DBSIZE",)))
        await asyncio.wait_for(writer.drain(), timeout=5.0)
        size = await asyncio.wait_for(read_resp_frame(reader=reader), timeout=5.0)
        if not isinstance(size, int) or size != 0:
            raise RuntimeError(f"Redis DB 14 must be empty before E2E setup; DBSIZE={size!r}")
    finally:
        await close_stream_writer(writer=writer, timeout_seconds=2.0)


async def _drop_schema(*, dsn: str, schema: str) -> None:
    """Drop one uniquely named disposable E2E schema."""
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    finally:
        await conn.close()


async def _provision_cluster(*, tmp_path: Path, cleanup: AsyncExitStack) -> _E2ECluster:
    """Provision disposable PG17 schemas, Redis DB 14, and real broker/runner/orch daemons."""
    for binary in (_RUNNER_BIN, _ORCH_BIN, _BROKER_BIN):
        assert binary.exists(), f"Required compiled binary missing: {binary}"

    ssd_root = Path("/Volumes/256.SSD")
    build_root = ssd_root / "RustBuild"
    launcher_tmpdir = os.environ.get("TMPDIR")
    if (
        launcher_tmpdir is None
        or launcher_tmpdir != str(build_root / "tmp")
        or not tmp_path.is_relative_to(build_root)
    ):
        raise RuntimeError("Run V2.1 E2E through the rust-ssd launcher")
    runtime_parent = await asyncio.to_thread(
        Path(os.environ.get("HETERARCHY_TEST_WORKTREE_ROOT", str(ssd_root))).resolve
    )
    if (
        not runtime_parent.is_relative_to(ssd_root)
        or runtime_parent.is_relative_to(build_root)
        or (await asyncio.to_thread(runtime_parent.stat)).st_dev
        != (await asyncio.to_thread(ssd_root.stat)).st_dev
    ):
        raise RuntimeError("The runtime workspace must be on the mounted SSD outside RustBuild")
    runtime_root = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=runtime_parent)))

    console_schema = f"t_{uuid4().hex[:12]}"
    orch_schema = f"v21_e2e_orch_{uuid4().hex[:12]}"

    c_conn = await asyncpg.connect(_PG_ADMIN_DSN_CONSOLE)
    try:
        await c_conn.execute(f'CREATE SCHEMA "{console_schema}"')
        cleanup.push_async_callback(_drop_schema, dsn=_PG_ADMIN_DSN_CONSOLE, schema=console_schema)
    finally:
        await c_conn.close()

    o_conn = await asyncpg.connect(_PG_ADMIN_DSN_ORCH)
    try:
        stale_orch_rows = await o_conn.fetch(
            "SELECT nspname FROM pg_catalog.pg_namespace "
            "WHERE nspname LIKE 'v21\\_e2e\\_orch\\_%' ESCAPE '\\' "
            "ORDER BY nspname LIMIT 100"
        )
        for row in stale_orch_rows:
            stale_name = str(row["nspname"])
            if await o_conn.fetchval(
                "SELECT pg_try_advisory_lock(hashtextextended($1, 0))", stale_name
            ):
                try:
                    active_refs = await o_conn.fetchval(
                        "SELECT COUNT(*) FROM pg_catalog.pg_stat_activity "
                        "WHERE datname = current_database() "
                        "  AND pid <> pg_backend_pid() "
                        "  AND query LIKE $1",
                        f"%{stale_name}%",
                    )
                    if int(active_refs or 0) == 0:
                        await o_conn.execute(f'DROP SCHEMA IF EXISTS "{stale_name}" CASCADE')
                finally:
                    await o_conn.fetchval(
                        "SELECT pg_advisory_unlock(hashtextextended($1, 0))", stale_name
                    )
        await o_conn.execute(f'CREATE SCHEMA "{orch_schema}"')
        cleanup.push_async_callback(_drop_schema, dsn=_PG_ADMIN_DSN_ORCH, schema=orch_schema)
    finally:
        await o_conn.close()

    await _require_empty_redis_db14()
    cleanup.push_async_callback(_flush_redis_db14)

    console_base = make_url(_PG_ADMIN_DSN_CONSOLE).set(drivername="postgresql+asyncpg")
    console_db_url = console_base.update_query_dict(
        {"search_path": console_schema}
    ).render_as_string(hide_password=False)
    orch_pg_dsn = f"{_PG_ADMIN_DSN_ORCH}?options=-csearch_path%3D{orch_schema}"

    engine = create_async_engine(
        console_base.render_as_string(hide_password=False),
        connect_args={"server_settings": {"search_path": console_schema}},
    )
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync_conn: _run_alembic_upgrade(connection=sync_conn))
    finally:
        await engine.dispose()

    workspace_dir = runtime_root / "workspace"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    creds_dir = runtime_root / "creds"
    creds_dir.mkdir(parents=True, exist_ok=True)
    bin_dir = runtime_root / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    home_dir = runtime_root / "home"
    home_dir.mkdir(parents=True, exist_ok=True)
    cli_environment: dict[str, str] = {
        "HOME": str(home_dir),
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "TMPDIR": launcher_tmpdir,
    }
    runner_state = tmp_path / "runner-state"
    runner_state.mkdir(mode=0o700, parents=True, exist_ok=True)
    orch_data = tmp_path / "orch-data"
    orch_data.mkdir(parents=True, exist_ok=True)
    broker_state = tmp_path / "broker-state"
    broker_state.mkdir(parents=True, exist_ok=True)

    invocation_log = tmp_path / "invocations.jsonl"
    mcp_log = tmp_path / "mcp_calls.jsonl"
    broker_log = tmp_path / "broker.log"
    runner_log = tmp_path / "runner.log"
    orch_log = tmp_path / "orchestration.log"
    mcp_stub = runtime_root / "mcp_stub.py"
    mcp_stub.write_text(_MCP_STUB_SOURCE, encoding="utf-8")
    mock_cli = runtime_root / "mock_cli.py"
    mock_cli.write_text(_MOCK_CLI_SOURCE, encoding="utf-8")

    mock_codex = _write_cli_wrapper(
        bin_dir=bin_dir,
        name="codex",
        mock_cli_script=mock_cli,
        invocation_log=invocation_log,
    )
    mock_claude = _write_cli_wrapper(
        bin_dir=bin_dir,
        name="claude",
        mock_cli_script=mock_cli,
        invocation_log=invocation_log,
    )
    mock_agy = _write_cli_wrapper(
        bin_dir=bin_dir,
        name="agy",
        mock_cli_script=mock_cli,
        invocation_log=invocation_log,
    )

    operator_bearer_file = creds_dir / "operator.token"
    issue = await asyncio.create_subprocess_exec(
        str(_ORCH_BIN),
        "token",
        "issue",
        "--initialize-authority",
        "--label",
        "v21-e2e-op",
        "--output",
        str(operator_bearer_file),
        "--database-url",
        orch_pg_dsn,
        env=cli_environment,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        issue_stdout, issue_stderr = await asyncio.wait_for(issue.communicate(), timeout=30)
    except TimeoutError:
        try:
            issue.kill()
        except ProcessLookupError:
            pass
        await issue.communicate()
        raise
    assert issue.returncode == 0, issue_stderr.decode("utf-8", errors="replace")
    match = re.search(
        r"operator_principal=(token:[0-9a-f-]+)",
        issue_stdout.decode("utf-8", errors="replace")
        + "\n"
        + issue_stderr.decode("utf-8", errors="replace"),
    )
    assert match is not None, (
        f"Could not parse operator_principal from: {issue_stdout!r} {issue_stderr!r}"
    )
    operator_principal = match.group(1)
    operator_token = operator_bearer_file.read_text(encoding="utf-8").strip()
    forge_bearer_file = creds_dir / "forge-api.token"
    forge_bearer_file.write_text(_FORGE_TOKEN, encoding="utf-8")

    broker_port = _pick_free_port()
    broker_ops_port = _pick_free_port()
    runner_port = _pick_free_port()
    orch_port = _pick_free_port()
    forge_port = _pick_free_port()

    rel_root = workspace_dir.name
    forge_source_cfg_path = creds_dir / "forge_source_config.json"
    forge_source_cfg_path.write_text(
        json.dumps(
            {
                "address": f"127.0.0.1:{forge_port}",
                "bearer_file": str(forge_bearer_file),
                "scopes": [
                    {
                        "workspace_id": _WORKSPACE_ID,
                        "workspace_revision": 1,
                        "locator": {
                            "location_id": _LOCATION_ID,
                            "expected_revision": 1,
                            "relative_root": rel_root,
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    forge_locator = f"hf1:{_LOCATION_ID}:1:{_b64url_no_pad(value=rel_root)}"
    forge_root_b64 = _b64url_no_pad(value=str(workspace_dir))
    forge_server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", forge_port),
        _make_forge_handler(
            workspace_root=workspace_dir,
            locator=forge_locator,
            root_b64=forge_root_b64,
        ),
    )
    threading.Thread(target=forge_server.serve_forever, daemon=True).start()
    cleanup.callback(forge_server.server_close)
    cleanup.push_async_callback(asyncio.to_thread, forge_server.shutdown)

    with broker_log.open("wb") as output:
        broker_proc = await asyncio.create_subprocess_exec(
            str(_BROKER_BIN),
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            str(broker_port),
            "--operations-port",
            str(broker_ops_port),
            "--state-path",
            str(broker_state / "broker.db"),
            env=cli_environment,
            stdout=output,
            stderr=asyncio.subprocess.STDOUT,
        )
    cleanup.push_async_callback(_terminate_process, proc=broker_proc)

    runner_env = dict(cli_environment)
    runner_env["HETERARCHY_RUNNER_BIND_ADDR"] = f"127.0.0.1:{runner_port}"
    runner_env["HETERARCHY_RUNNER_STATE_DIR"] = str(runner_state)
    runner_env["HETERARCHY_RUNNER_MAX_CONCURRENCY"] = "8"
    with runner_log.open("wb") as output:
        runner_proc = await asyncio.create_subprocess_exec(
            str(_RUNNER_BIN),
            env=runner_env,
            stdout=output,
            stderr=asyncio.subprocess.STDOUT,
        )
    cleanup.push_async_callback(_terminate_process, proc=runner_proc)

    orch_env = dict(cli_environment)
    orch_env["HETERARCHY_ORCHESTRATION_DATA_DIR"] = str(orch_data)
    orch_env["HETERARCHY_ORCHESTRATION_DATABASE_URL"] = orch_pg_dsn
    orch_env["HETERARCHY_ORCHESTRATION_BACKEND_ADDR"] = f"127.0.0.1:{orch_port}"
    orch_env["HETERARCHY_ORCHESTRATION_OPERATOR_PRINCIPALS"] = operator_principal
    orch_env["HETERARCHY_ORCHESTRATION_BROKER_ADDR"] = (
        f"127.0.0.1:{broker_port}@127.0.0.1:{broker_ops_port}"
    )
    orch_env["HETERARCHY_ORCHESTRATION_WORKER_BEARER_FILE"] = str(operator_bearer_file)
    orch_env["HETERARCHY_ORCHESTRATION_FORGE_SOURCE_CONFIG"] = str(forge_source_cfg_path)
    orch_env["HETERARCHY_RUNNER_ADDR"] = f"127.0.0.1:{runner_port}"
    orch_env["HETERARCHY_REDIS_URL"] = _REDIS_DB14_URL
    with orch_log.open("wb") as output:
        orch_proc = await asyncio.create_subprocess_exec(
            str(_ORCH_BIN),
            env=orch_env,
            stdout=output,
            stderr=asyncio.subprocess.STDOUT,
        )
    cleanup.push_async_callback(_terminate_process, proc=orch_proc)

    return _E2ECluster(
        workspace_dir=workspace_dir,
        creds_dir=creds_dir,
        operator_bearer_file=operator_bearer_file,
        operator_token=operator_token,
        invocation_log=invocation_log,
        mcp_log=mcp_log,
        runner_log=runner_log,
        orch_log=orch_log,
        cli_environment=cli_environment,
        runner_url=f"http://127.0.0.1:{runner_port}",
        orch_url=f"http://127.0.0.1:{orch_port}",
        orch_addr=f"127.0.0.1:{orch_port}",
        forge_url=f"http://127.0.0.1:{forge_port}",
        console_db_url=console_db_url,
        forge_locator=forge_locator,
        mock_codex=mock_codex,
        mock_claude=mock_claude,
        mock_agy=mock_agy,
        mcp_stub=mcp_stub,
        runner_proc=runner_proc,
        orch_proc=orch_proc,
    )


async def _create_profile(
    *,
    client: httpx.AsyncClient,
    orch_url: str,
    headers: Mapping[str, str],
    stable_name: str,
    display_name: str,
    provider: str,
    model_id: str,
    effect: str,
) -> str:
    """Create one AgentProfile via Orchestration HTTP and return its UUID string."""
    resp = await client.post(
        f"{orch_url}/internal/v1/agent-profiles",
        headers=headers,
        json={
            "requestId": str(uuid4()),
            "stableName": stable_name,
            "displayName": display_name,
            "preferredModel": model_id,
            "preferredReasoning": effect,
            "baseCapabilities": ["quant", "research"],
            "executionPreference": {
                "cliEngine": provider,
                "preferredModel": model_id,
                "preferredReasoning": effect,
                "capabilities": ["quant", "research"],
            },
        },
    )
    assert resp.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED), resp.text
    raw: JsonValue = resp.json()
    assert isinstance(raw, dict)
    profile = raw.get("profile")
    assert isinstance(profile, dict)
    return str(profile["profileId"])


@pytest.mark.asyncio
async def test_v21_real_multiservice_e2e(tmp_path: Path) -> None:
    """Verify active V2.1 scenarios with real Broker, Runner, Orchestration and Gateway."""
    async with AsyncExitStack() as cleanup:
        cluster = await _provision_cluster(tmp_path=tmp_path, cleanup=cleanup)
        orch_headers = {"Authorization": f"Bearer {cluster.operator_token}"}
        gw_settings = (
            GatewaySettingsBuilder()
            .with_forge_base_url(f"{cluster.forge_url}/api/v1")
            .with_orchestration_base_url(cluster.orch_url)
            .with_runner_url(cluster.runner_url)
            .with_redis_url(_REDIS_DB14_URL)
            .with_database_url(cluster.console_db_url)
            .with_local_auth_fallback_dir(path=cluster.creds_dir)
            .with_schedule_daemon_execution(enabled=False)
            .build()
        )
        gw_container = make_async_container(SharedProvider(gw_settings), FastapiProvider())
        try:
            gw_app = create_app(gw_settings, container=gw_container)
            async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as http:
                await _wait_http_ready(
                    client=http,
                    url=f"{cluster.runner_url}/healthz",
                    timeout_s=15.0,
                    process=cluster.runner_proc,
                    log_path=cluster.runner_log,
                )
                await _wait_http_ready(
                    client=http,
                    url=f"{cluster.orch_url}/internal/v1/agent-profiles",
                    headers=orch_headers,
                    timeout_s=20.0,
                    process=cluster.orch_proc,
                    log_path=cluster.orch_log,
                )

                # Configure deterministic CLI wrappers & pinned stdio MCP server on real Runner + Orchestration.
                runner_cfg = await http.put(
                    f"{cluster.runner_url}/v1/cli/config",
                    json={
                        "codex_path": str(cluster.mock_codex),
                        "claude_path": str(cluster.mock_claude),
                        "agy_path": str(cluster.mock_agy),
                        "mcp_servers": [
                            {
                                "server_id": "quant-sim-ro",
                                "transport": "stdio",
                                "command": sys.executable,
                                "args": [str(cluster.mcp_stub), str(cluster.mcp_log)],
                                "access_class": "read_only",
                                "scope": "global",
                                "enabled": True,
                                "pinned_tools": [
                                    {
                                        "tool_name": "market_quote",
                                        "input_schema_hash": _canonical_schema_sha256(
                                            schema=_MARKET_QUOTE_SCHEMA
                                        ),
                                        "access": "READ",
                                    }
                                ],
                            },
                            {
                                "server_id": "quant-sim",
                                "transport": "stdio",
                                "command": sys.executable,
                                "args": [str(cluster.mcp_stub), str(cluster.mcp_log)],
                                "access_class": "write_capable",
                                "scope": "global",
                                "enabled": True,
                                "pinned_tools": [
                                    {
                                        "tool_name": "market_quote",
                                        "input_schema_hash": _canonical_schema_sha256(
                                            schema=_MARKET_QUOTE_SCHEMA
                                        ),
                                        "access": "READ",
                                    },
                                    {
                                        "tool_name": "place_order",
                                        "input_schema_hash": _canonical_schema_sha256(
                                            schema=_PLACE_ORDER_SCHEMA
                                        ),
                                        "access": "WRITE",
                                    },
                                ],
                            },
                        ],
                    },
                )
                assert runner_cfg.status_code == status.HTTP_200_OK, runner_cfg.text

                orch_cfg = await http.put(
                    f"{cluster.orch_url}/internal/v1/cli-config",
                    headers=orch_headers,
                    json={
                        "codexBinary": str(cluster.mock_codex),
                        "claudeBinary": str(cluster.mock_claude),
                        "agyBinary": str(cluster.mock_agy),
                        "codexEnabled": True,
                        "claudeEnabled": True,
                        "agyEnabled": True,
                        "jsonStream": True,
                    },
                )
                assert orch_cfg.status_code == status.HTTP_200_OK, orch_cfg.text
                effective_cli_config_resp = await http.get(f"{cluster.runner_url}/v1/cli/config")
                assert effective_cli_config_resp.status_code == status.HTTP_200_OK, (
                    effective_cli_config_resp.text
                )
                effective_cli_config: JsonValue = effective_cli_config_resp.json()
                assert isinstance(effective_cli_config, dict), effective_cli_config
                for field, expected_path in (
                    ("codex_path", cluster.mock_codex),
                    ("claude_path", cluster.mock_claude),
                    ("agy_path", cluster.mock_agy),
                ):
                    assert effective_cli_config.get(field) == str(expected_path), (
                        f"Runner {field} escaped the isolated E2E wrapper: {effective_cli_config}"
                    )

                # Confirm Workspace scope registered by Forge source config (or register when absent).
                get_scope = await http.get(
                    f"{cluster.orch_url}/internal/v1/workspaces/{_WORKSPACE_ID}/scopes",
                    headers=orch_headers,
                )
                assert get_scope.status_code == status.HTTP_200_OK, get_scope.text
                if get_scope.json().get("scope") is None:
                    reg_scope = await http.post(
                        f"{cluster.orch_url}/internal/v1/workspaces/scopes",
                        headers=orch_headers,
                        json={
                            "requestId": str(uuid4()),
                            "expectedRevision": 0,
                            "scope": {
                                "workspaceId": _WORKSPACE_ID,
                                "locationId": _LOCATION_ID,
                                "locationRevision": 1,
                                "workspaceRevision": 1,
                                "locator": cluster.forge_locator,
                            },
                        },
                    )
                    assert reg_scope.status_code == status.HTTP_200_OK, reg_scope.text

                ceo_profile = await _create_profile(
                    client=http,
                    orch_url=cluster.orch_url,
                    headers=orch_headers,
                    stable_name="e2e-ceo",
                    display_name="CEO",
                    provider="claude",
                    model_id="claude-sonnet-5-5",
                    effect="high",
                )
                worker_profile = await _create_profile(
                    client=http,
                    orch_url=cluster.orch_url,
                    headers=orch_headers,
                    stable_name="e2e-worker",
                    display_name="Quant-Worker",
                    provider="codex",
                    model_id="gpt-6.2-sol",
                    effect="high",
                )
                verifier_profile = await _create_profile(
                    client=http,
                    orch_url=cluster.orch_url,
                    headers=orch_headers,
                    stable_name="e2e-verifier",
                    display_name="Risk-Verifier",
                    provider="claude",
                    model_id="claude-sonnet-5-5",
                    effect="high",
                )
                agy_profile = await _create_profile(
                    client=http,
                    orch_url=cluster.orch_url,
                    headers=orch_headers,
                    stable_name="e2e-agy-worker",
                    display_name="Agy-Worker",
                    provider="agy",
                    model_id="gemini-4-neon",
                    effect="high",
                )
                risk_verifier_profile = await _create_profile(
                    client=http,
                    orch_url=cluster.orch_url,
                    headers=orch_headers,
                    stable_name="e2e-risk-verifier",
                    display_name="Risk-Watch-Verifier",
                    provider="claude",
                    model_id="claude-sonnet-5-5",
                    effect="high",
                )

                org_id = str(uuid4())
                team_a_id = str(uuid4())
                team_b_id = str(uuid4())
                org_resp = await http.post(
                    f"{cluster.orch_url}/internal/v1/organizations/create",
                    headers=orch_headers,
                    json={
                        "requestId": str(uuid4()),
                        "organizationId": org_id,
                        "displayName": "E2E Quant Org",
                        "purpose": "Real multi-daemon V2.1 verification",
                        "orchestratorProfileId": ceo_profile,
                        "workspaceId": _WORKSPACE_ID,
                    },
                )
                assert org_resp.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED), (
                    org_resp.text
                )

                for tid, name, members in (
                    (
                        team_a_id,
                        "QuantAlpha",
                        [
                            {"profileId": worker_profile, "role": "worker", "personaSkillId": None},
                            {
                                "profileId": verifier_profile,
                                "role": "verifier",
                                "personaSkillId": None,
                            },
                        ],
                    ),
                    (
                        team_b_id,
                        "RiskWatch",
                        [
                            {"profileId": agy_profile, "role": "worker", "personaSkillId": None},
                            {
                                "profileId": risk_verifier_profile,
                                "role": "verifier",
                                "personaSkillId": None,
                            },
                        ],
                    ),
                ):
                    t_resp = await http.post(
                        f"{cluster.orch_url}/internal/v1/organizations/{org_id}/teams/create",
                        headers=orch_headers,
                        json={
                            "requestId": str(uuid4()),
                            "teamId": tid,
                            "name": name,
                            "purpose": f"E2E team {name}",
                            "maxMembers": 4,
                            "members": members,
                        },
                    )
                    assert t_resp.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED), (
                        t_resp.text
                    )

                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=gw_app),
                    base_url="http://127.0.0.1:7979",
                    headers={"Authorization": f"Bearer {cluster.operator_token}"},
                    timeout=httpx.Timeout(30.0),
                ) as gw:
                    # ── E2E-1 (F3 + F2): Structured NO_TRADE settlement completes cleanly ──
                    e2e1_invocation_baseline = len(_read_invocations(path=cluster.invocation_log))
                    e2e1_sched = await gw.post(
                        "/diagnostics/console/schedules",
                        json={
                            "title": "E2E1 Structured NO_TRADE",
                            "workspace_id": _WORKSPACE_ID,
                            "workspace_name": cluster.workspace_dir.name,
                            "organization_id": org_id,
                            "team_id": team_a_id,
                            "skill_package_id": None,
                            "trigger": {
                                "kind": "cron",
                                "cron_expression": "*/5 * * * *",
                                "timezone": "Asia/Seoul",
                            },
                            "action": {
                                "kind": "dag",
                                "request": {
                                    "scope": {
                                        "workspace_id": _WORKSPACE_ID,
                                        "workspace_revision": 1,
                                        "locator": {
                                            "location_id": _LOCATION_ID,
                                            "expected_revision": 1,
                                            "relative_root": cluster.workspace_dir.name,
                                        },
                                    },
                                    "authority": None,
                                    "count": 2,
                                    "provider": "codex",
                                    "model_id": "gpt-6.2-sol",
                                    "effect": "high",
                                    "prompt": "Evaluate market regime and emit NO_TRADE if no edge.",
                                    "approval_mode": "ask_for_approval",
                                    "agent_slots": [],
                                    "excluded_model_ids": [],
                                    "workspace_host_path": str(cluster.workspace_dir),
                                    "staged_dag_waves": True,
                                    "autonomous_coordinator": True,
                                    "settlement_mode": "STRUCTURED_DECISION_RECEIPT",
                                },
                            },
                            "on_parked": "safe_mode_tick",
                            "max_consecutive_failures": 3,
                        },
                    )
                    assert e2e1_sched.status_code == status.HTTP_200_OK, e2e1_sched.text
                    e2e1_matches = [
                        s
                        for s in e2e1_sched.json()["schedules"]
                        if s["title"] == "E2E1 Structured NO_TRADE"
                    ]
                    assert len(e2e1_matches) == 1, e2e1_sched.text
                    e2e1_id = str(e2e1_matches[0]["schedule_id"])
                    e2e1_run_now = await gw.post(
                        f"/diagnostics/console/schedules/{e2e1_id}/run-now",
                        json={"request_id": str(uuid4())},
                    )
                    assert e2e1_run_now.status_code == status.HTTP_200_OK, e2e1_run_now.text
                    e2e1_now_item = next(
                        s for s in e2e1_run_now.json()["schedules"] if s["schedule_id"] == e2e1_id
                    )
                    e2e1_occ_id = str(e2e1_now_item["last_occurrence"]["occurrence_id"])

                    # Drive real ConsoleScheduleRunner ticks until E2E-1 occurrence completes.
                    sched_db = ConsoleDatabase.from_settings(
                        settings=GatewaySettingsBuilder()
                        .with_database_url(cluster.console_db_url)
                        .build_database()
                    )
                    try:
                        await sched_db.ensure_schema()

                        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0)) as daemon_http:
                            sched_runner = ConsoleScheduleRunner(
                                database=sched_db,
                                runtime_settings=(
                                    GatewaySettingsBuilder()
                                    .with_forge_base_url(f"{cluster.forge_url}/api/v1")
                                    .with_orchestration_base_url(cluster.orch_url)
                                    .with_runner_url(cluster.runner_url)
                                    .with_redis_url(_REDIS_DB14_URL)
                                    .with_database_url(cluster.console_db_url)
                                    .with_local_auth_fallback_dir(path=cluster.creds_dir)
                                    .with_schedule_daemon_execution(enabled=True)
                                    .build_runtime()
                                ),
                                runner_calling=RunnerCalling(
                                    base_url=cluster.runner_url,
                                    client=daemon_http,
                                ),
                                lock_registry=KeyedProjectLockRegistry(),
                                forge_caller_factory=lambda: ForgeCalling(
                                    base_url=f"{cluster.forge_url}/api/v1",
                                    client=daemon_http,
                                    authorization=f"Bearer {_FORGE_TOKEN}",
                                ),
                                orchestration_caller_factory=lambda: OrchestrationCalling(
                                    base_url=cluster.orch_url,
                                    client=daemon_http,
                                    authorization=f"Bearer {cluster.operator_token}",
                                ),
                            )
                            try:
                                e2e1_dag_id: str | None = None
                                last_e2e1: JsonObject | None = None
                                deadline = time.monotonic() + 45.0
                                while time.monotonic() < deadline:
                                    await sched_runner._run_tick()
                                    listing = await gw.get("/diagnostics/console/schedules")
                                    assert listing.status_code == status.HTTP_200_OK
                                    matched = [
                                        s
                                        for s in listing.json()["schedules"]
                                        if s["schedule_id"] == e2e1_id
                                    ]
                                    assert matched
                                    latest = matched[0]["last_occurrence"]
                                    if isinstance(latest, dict):
                                        last_e2e1 = latest
                                    if latest and latest["occurrence_id"] == e2e1_occ_id:
                                        if latest.get("execution_id"):
                                            e2e1_dag_id = str(latest["execution_id"])
                                        if latest["status"] == "completed":
                                            assert (
                                                matched[0]["liveness"]["last_healthy_at_ms"]
                                                is not None
                                            )
                                            break
                                        failure_statuses = (
                                            "parked",
                                            "failed",
                                            "blocked",
                                            "skipped",
                                            "dispatch_unknown",
                                        )
                                        failure_diagnostics: JsonObject = {}
                                        if latest["status"] in failure_statuses:
                                            failure_diagnostics = await _e2e1_failure_diagnostics(
                                                cluster=cluster,
                                                dag_run_id=e2e1_dag_id,
                                                invocation_baseline=e2e1_invocation_baseline,
                                                occurrence_error=latest.get("error"),
                                            )
                                        assert latest["status"] not in failure_statuses, (
                                            f"status={latest.get('status')} "
                                            f"error_class={_e2e1_error_class(error=latest.get('error'))} "
                                            f"exec={latest.get('execution_id')} "
                                            f"diagnostics={failure_diagnostics}"
                                        )
                                    await asyncio.sleep(0.5)
                                last_occurrence_diagnostics: JsonObject = {
                                    "status": last_e2e1.get("status") if last_e2e1 else None,
                                    "error_class": _e2e1_error_class(
                                        error=last_e2e1.get("error") if last_e2e1 else None
                                    ),
                                    "execution_id_present": bool(
                                        last_e2e1 and last_e2e1.get("execution_id")
                                    ),
                                }
                                assert e2e1_dag_id is not None, (
                                    f"E2E-1 occurrence never completed; "
                                    f"last={last_occurrence_diagnostics}"
                                )

                                cli_inspect = await _run_orch_cli(
                                    cluster=cluster,
                                    args=["dag-run", "inspect", "--dag-run-id", e2e1_dag_id],
                                )
                                assert cli_inspect.returncode == 0, cli_inspect.stderr
                                assert json.loads(cli_inspect.stdout)["settlementMode"] == (
                                    "STRUCTURED_DECISION_RECEIPT"
                                )

                                # ── E2E-2 (F2 + F4): Escalation -> owner inbox -> safe-mode tick -> resume ──
                                e2e2_sched = await gw.post(
                                    "/diagnostics/console/schedules",
                                    json={
                                        "title": "E2E2 Escalate and SafeMode",
                                        "workspace_id": _WORKSPACE_ID,
                                        "workspace_name": cluster.workspace_dir.name,
                                        "skill_package_id": None,
                                        "trigger": {
                                            "kind": "cron",
                                            "cron_expression": "*/5 * * * *",
                                            "timezone": "Asia/Seoul",
                                        },
                                        "action": {
                                            "kind": "dag",
                                            "request": {
                                                "scope": {
                                                    "workspace_id": _WORKSPACE_ID,
                                                    "workspace_revision": 1,
                                                    "locator": {
                                                        "location_id": _LOCATION_ID,
                                                        "expected_revision": 1,
                                                        "relative_root": cluster.workspace_dir.name,
                                                    },
                                                },
                                                "authority": None,
                                                "count": 1,
                                                "provider": "codex",
                                                "model_id": "gpt-6.2-sol",
                                                "effect": "high",
                                                "prompt": "TRIGGER_ESCALATE_OWNER_DECISION inspect state.",
                                                "approval_mode": "ask_for_approval",
                                                "agent_slots": [],
                                                "excluded_model_ids": [],
                                                "workspace_host_path": str(cluster.workspace_dir),
                                                "staged_dag_waves": True,
                                                "autonomous_coordinator": True,
                                                "settlement_mode": "STRUCTURED_DECISION_RECEIPT",
                                            },
                                        },
                                        "on_parked": "safe_mode_tick",
                                        "max_consecutive_failures": 3,
                                    },
                                )
                                assert e2e2_sched.status_code == status.HTTP_200_OK, e2e2_sched.text
                                e2e2_matches = [
                                    s
                                    for s in e2e2_sched.json()["schedules"]
                                    if s["title"] == "E2E2 Escalate and SafeMode"
                                ]
                                assert len(e2e2_matches) == 1, e2e2_sched.text
                                e2e2_id = str(e2e2_matches[0]["schedule_id"])
                                r1 = await gw.post(
                                    f"/diagnostics/console/schedules/{e2e2_id}/run-now",
                                    json={"request_id": str(uuid4())},
                                )
                                assert r1.status_code == status.HTTP_200_OK, r1.text
                                r1_item = next(
                                    s for s in r1.json()["schedules"] if s["schedule_id"] == e2e2_id
                                )
                                occ1_id = str(r1_item["last_occurrence"]["occurrence_id"])

                                e2e2_dag_id: str | None = None
                                deadline = time.monotonic() + 45.0
                                while time.monotonic() < deadline:
                                    await sched_runner._run_tick()
                                    listing = await gw.get("/diagnostics/console/schedules")
                                    matched = [
                                        s
                                        for s in listing.json()["schedules"]
                                        if s["schedule_id"] == e2e2_id
                                    ]
                                    latest = matched[0]["last_occurrence"]
                                    if latest and latest["occurrence_id"] == occ1_id:
                                        if latest.get("execution_id"):
                                            e2e2_dag_id = str(latest["execution_id"])
                                        if latest["status"] == "parked":
                                            break
                                        assert latest["status"] not in (
                                            "completed",
                                            "failed",
                                            "blocked",
                                            "skipped",
                                            "dispatch_unknown",
                                        ), f"E2E-2 occ1 unexpected: {latest}"
                                    await asyncio.sleep(0.5)
                                assert e2e2_dag_id is not None, "E2E-2 occurrence did not park"
                                async with sched_db.create_session() as verify_session:
                                    parked_occ = await verify_session.scalar(
                                        select(ScheduledOccurrenceORM).where(
                                            ScheduledOccurrenceORM.occurrence_id == occ1_id
                                        )
                                    )
                                assert (
                                    parked_occ is not None
                                    and parked_occ.dispatch_started_at_ms is not None
                                )
                                parked_dispatch_started_at_ms = parked_occ.dispatch_started_at_ms

                                parked_resp = await http.get(
                                    f"{cluster.orch_url}/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{e2e2_dag_id}",
                                    headers=orch_headers,
                                )
                                assert parked_resp.status_code == status.HTTP_200_OK, (
                                    parked_resp.text
                                )
                                parked_json = parked_resp.json()
                                assert (
                                    isinstance(parked_json.get("activeEscalation"), dict)
                                    and parked_json["activeEscalation"].get("lifecycleStatus")
                                    == "OPEN"
                                ), parked_json

                                inbox = await gw.get("/orchestrations/owner-decisions")
                                assert inbox.status_code == status.HTTP_200_OK, inbox.text
                                esc_items = inbox.json().get("dagRunEscalations", [])
                                assert any(item["dagRunId"] == e2e2_dag_id for item in esc_items)

                                r2 = await gw.post(
                                    f"/diagnostics/console/schedules/{e2e2_id}/run-now",
                                    json={"request_id": str(uuid4())},
                                )
                                assert r2.status_code == status.HTTP_200_OK, r2.text
                                r2_item = next(
                                    s for s in r2.json()["schedules"] if s["schedule_id"] == e2e2_id
                                )
                                occ2_id = str(r2_item["last_occurrence"]["occurrence_id"])
                                invocations_before_occ2 = len(
                                    _read_invocations(path=cluster.invocation_log)
                                )
                                # The schedule list prioritizes unresolved rows, including the first parked run.
                                assert occ2_id != occ1_id
                                deadline = time.monotonic() + 45.0
                                while True:
                                    await sched_runner._run_tick()
                                    async with sched_db.create_session() as verify_session:
                                        occ2_row = await verify_session.scalar(
                                            select(ScheduledOccurrenceORM).where(
                                                ScheduledOccurrenceORM.occurrence_id == occ2_id
                                            )
                                        )
                                    assert occ2_row is not None and occ2_row.safe_mode_tick
                                    if occ2_row.status == "completed":
                                        assert occ2_row.dispatch_started_at_ms is not None
                                        break
                                    assert time.monotonic() < deadline, (
                                        f"E2E-2 safe tick {occ2_id}: {occ2_row.status} {occ2_row.error}"
                                    )
                                    await asyncio.sleep(0.5)
                                occ2_invocations = _read_invocations(path=cluster.invocation_log)[
                                    invocations_before_occ2:
                                ]
                                assert any(
                                    invocation.get("safe_mode_tick") is True
                                    for invocation in occ2_invocations
                                )

                                cluster.invocation_log.with_name(
                                    "e2e2_escalated_once.flag"
                                ).write_text("1", encoding="utf-8")
                                resumed = await gw.post(
                                    f"/orchestrations/workspaces/{_WORKSPACE_ID}/dag-runs/{e2e2_dag_id}/resume",
                                    json={
                                        "requestId": str(uuid4()),
                                        "defaultWorktreePath": str(cluster.workspace_dir),
                                        "approvalMode": "read-only",
                                    },
                                )
                                assert resumed.status_code == status.HTTP_200_OK, resumed.text
                                deadline = time.monotonic() + 45.0
                                resumed_delivered = False
                                last_insp: JsonObject = {}
                                while time.monotonic() < deadline:
                                    await sched_runner._run_tick()
                                    state_now = await http.get(
                                        f"{cluster.orch_url}/v1/workspaces/{_WORKSPACE_ID}/dag-runs/{e2e2_dag_id}",
                                        headers=orch_headers,
                                    )
                                    assert state_now.status_code == status.HTTP_200_OK
                                    insp: JsonObject = state_now.json()
                                    last_insp = insp
                                    run_obj = insp.get("run")
                                    run_state = (
                                        str(run_obj.get("state", ""))
                                        if isinstance(run_obj, dict)
                                        else ""
                                    )
                                    resumed_delivered = (
                                        insp.get("driverStatus") == "IDLE"
                                        and insp.get("terminalDisposition") == "DELIVERED"
                                    ) or run_state in ("SETTLED", "CANDIDATE_READY")
                                    async with sched_db.create_session() as verify_session:
                                        occ_row = await verify_session.scalar(
                                            select(ScheduledOccurrenceORM).where(
                                                ScheduledOccurrenceORM.occurrence_id == occ1_id
                                            )
                                        )
                                    if (
                                        resumed_delivered
                                        and occ_row is not None
                                        and occ_row.status == "completed"
                                    ):
                                        break
                                    await asyncio.sleep(0.5)
                                assert resumed_delivered, last_insp
                                async with sched_db.create_session() as verify_session:
                                    occ_final = await verify_session.scalar(
                                        select(ScheduledOccurrenceORM).where(
                                            ScheduledOccurrenceORM.occurrence_id == occ1_id
                                        )
                                    )
                                assert occ_final is not None and occ_final.status == "completed", (
                                    occ_final.status if occ_final is not None else None
                                )
                                assert (
                                    occ_final.dispatch_started_at_ms
                                    == parked_dispatch_started_at_ms
                                )
                            finally:
                                await sched_runner.aclose()
                    finally:
                        await sched_db.dispose()

                await _verify_bridge_and_failover(
                    cluster=cluster,
                    http=http,
                    orch_headers=orch_headers,
                    agy_profile=agy_profile,
                    org_id=org_id,
                    team_b_id=team_b_id,
                )
        finally:
            await gw_container.close()


async def _verify_bridge_and_failover(
    *,
    cluster: _E2ECluster,
    http: httpx.AsyncClient,
    orch_headers: Mapping[str, str],
    agy_profile: str,
    org_id: str,
    team_b_id: str,
) -> None:
    # ── E2E-3 (F1 + F5): Bridge ACL, write-intent ledger, stale epoch, agy failover ──
    e2e3_launch = await http.post(
        f"{cluster.orch_url}/v1/workspaces/{_WORKSPACE_ID}/dag-runs/launch",
        headers=orch_headers,
        json={
            "requestId": str(uuid4()),
            "title": "E2E3 MCP ACL and Write Intent",
            "prompt": "TRIGGER_E2E3_MCP_CALLS execute quote and order.",
            "count": 3,
            "coordinatorProvider": "codex",
            "coordinatorModelId": "gpt-6.2-sol",
            "coordinatorEffect": "high",
            "approvalMode": "workspace-write",
            "defaultWorktreePath": str(cluster.workspace_dir),
            "agentSlots": [
                {
                    "role": "researcher",
                    "provider": "codex",
                    "modelId": "gpt-6.2-sol",
                    "effect": "high",
                    "objective": "ROLE: RESEARCHER call spoofed_mutator",
                },
                {
                    "role": "worker",
                    "provider": "codex",
                    "modelId": "gpt-6.2-sol",
                    "effect": "high",
                    "objective": "worker call market_quote and place_order",
                },
                {
                    "role": "verifier",
                    "provider": "claude",
                    "modelId": "claude-sonnet-5-5",
                    "effect": "high",
                    "objective": "Verify tool receipts and ACL enforcement",
                },
            ],
            "mcpServers": [
                {
                    "serverId": "quant-sim-ro",
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": [str(cluster.mcp_stub), str(cluster.mcp_log)],
                    "accessClass": "read_only",
                },
                {
                    "serverId": "quant-sim",
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": [str(cluster.mcp_stub), str(cluster.mcp_log)],
                    "accessClass": "write_capable",
                },
            ],
            "settlementMode": "STRUCTURED_DECISION_RECEIPT",
        },
    )
    assert e2e3_launch.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED), (
        e2e3_launch.text
    )
    e2e3_dag_id = str(e2e3_launch.json()["run"]["dagRunId"])
    await _wait_for_dag_run_status(
        client=http,
        orch_url=cluster.orch_url,
        headers=orch_headers,
        dag_run_id=e2e3_dag_id,
    )
    invs = _read_invocations(path=cluster.invocation_log)
    ro_calls = [
        call
        for inv in invs
        for call in (
            inv.get("bridge_results") if isinstance(inv.get("bridge_results"), list) else []
        )
        if isinstance(call, dict) and call.get("call") == "spoofed_mutator"
    ]
    assert any(
        call.get("status") == status.HTTP_403_FORBIDDEN
        and "MCP_TOOL_DENIED" in str(call.get("body", ""))
        for call in ro_calls
    ), ro_calls

    wi_resp = await http.get(
        f"{cluster.orch_url}/internal/v1/dag-runs/{e2e3_dag_id}/mcp-write-intents",
        params={"workspace_id": _WORKSPACE_ID},
        headers=orch_headers,
    )
    assert wi_resp.status_code == status.HTTP_200_OK, wi_resp.text
    intents = wi_resp.json()["intents"]
    assert any(
        item["tool_name"] == "place_order" and item["status"] == "CONFIRMED" for item in intents
    ), intents

    stale_epoch = await http.post(
        f"{cluster.runner_url}/v1/runs",
        json={
            "run_id": f"e2e3-stale-{uuid4().hex[:8]}",
            "provider": "codex",
            "binary_override": str(cluster.mock_codex),
            "model_id": "gpt-6.2-sol",
            "effect": "high",
            "prompt": "stale epoch probe",
            "env_context": {
                "workspace_id": _WORKSPACE_ID,
                "dag_run_id": e2e3_dag_id,
            },
            "driver_epoch": 0,
        },
    )
    assert stale_epoch.status_code == status.HTTP_409_CONFLICT, stale_epoch.text

    prof_before_resp = await http.get(
        f"{cluster.orch_url}/internal/v1/agent-profiles/{agy_profile}",
        headers=orch_headers,
    )
    assert prof_before_resp.status_code == status.HTTP_200_OK, prof_before_resp.text
    prof_before = prof_before_resp.json()

    agy_run = await http.post(
        f"{cluster.orch_url}/v1/workspaces/{_WORKSPACE_ID}/dag-runs/launch",
        headers=orch_headers,
        json={
            "requestId": str(uuid4()),
            "title": "E2E3 Agy Non-Quota Failover",
            "prompt": "TRIGGER_AGY_NON_QUOTA_FAILURE complete safely.",
            "count": 1,
            "coordinatorProvider": "agy",
            "coordinatorModelId": "gemini-4-neon",
            "coordinatorEffect": "high",
            "approvalMode": "read-only",
            "defaultWorktreePath": str(cluster.workspace_dir),
            "organizationId": org_id,
            "teamId": team_b_id,
            "settlementMode": "STRUCTURED_DECISION_RECEIPT",
        },
    )
    assert agy_run.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED), agy_run.text
    agy_dag_id = str(agy_run.json()["run"]["dagRunId"])
    await _wait_for_dag_run_status(
        client=http,
        orch_url=cluster.orch_url,
        headers=orch_headers,
        dag_run_id=agy_dag_id,
    )
    invs_after_agy = _read_invocations(path=cluster.invocation_log)
    agy_fail_idx = next(
        (
            idx
            for idx, item in enumerate(invs_after_agy)
            if item.get("provider") == "agy" and item.get("event") == "agy_fail"
        ),
        None,
    )
    assert agy_fail_idx is not None, invs_after_agy
    assert any(
        item.get("provider") in ("codex", "claude") and item.get("event") == "completed"
        for item in invs_after_agy[agy_fail_idx + 1 :]
    ), invs_after_agy[agy_fail_idx:]
    prof_after_resp = await http.get(
        f"{cluster.orch_url}/internal/v1/agent-profiles/{agy_profile}",
        headers=orch_headers,
    )
    assert prof_after_resp.status_code == status.HTTP_200_OK
    prof_after = prof_after_resp.json()
    assert prof_after["preferredModel"] == prof_before["preferredModel"]
    assert prof_after["revision"] == prof_before["revision"]
