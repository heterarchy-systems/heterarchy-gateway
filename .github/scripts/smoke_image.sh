#!/usr/bin/env bash
set -euo pipefail

if (( $# != 1 )); then
    printf 'Usage: %s <image-reference>\n' "$0" >&2
    exit 2
fi

image=$1
container="gateway-image-smoke-${GITHUB_RUN_ID:-local}-$$"
trap 'docker rm --force "$container" >/dev/null 2>&1 || true' EXIT

net_args=()
smoke_host="host.docker.internal"
if [[ "$(uname -s)" == "Linux" ]]; then
    net_args=(--network host)
    smoke_host="127.0.0.1"
else
    net_args=(--add-host=host.docker.internal:host-gateway)
fi

docker run --detach --init --platform linux/amd64 "${net_args[@]}" --name "$container" \
    --env HOME=/tmp \
    --env GATEWAY_FORGE_BASE_URL=http://127.0.0.1:8797/api/v1 \
    --env GATEWAY_ORCHESTRATION_BASE_URL=http://127.0.0.1:8798 \
    --env GATEWAY_DATABASE_URL="${GATEWAY_SMOKE_DATABASE_URL:-postgresql+asyncpg://heterarchy:heterarchy@${smoke_host}:5433/heterarchy_console_test}" \
    --env GATEWAY_DATABASE_POOL_SIZE=5 \
    --env GATEWAY_DATABASE_MAX_OVERFLOW=5 \
    --env GATEWAY_DATABASE_POOL_TIMEOUT_SECONDS=5.0 \
    --env GATEWAY_DATABASE_ECHO=false \
    --env GATEWAY_REDIS_URL="${GATEWAY_SMOKE_REDIS_URL:-redis://${smoke_host}:6379/0}" \
    --env GATEWAY_SCHEDULE_DAEMON_EXECUTION_ENABLED=false \
    --env GATEWAY_MCP_REQUIRE_OAUTH=false \
    --env GATEWAY_LOCAL_AUTH=null \
    --env GATEWAY_RUNNER_URL=http://127.0.0.1:8800 \
    --env GATEWAY_ALEXANDRIA_API_URL=http://127.0.0.1:8000 \
    --env GATEWAY_HTTP_TIMEOUT_SECONDS=10.0 \
    --env GATEWAY_MAX_CONNECTIONS=100 \
    --env GATEWAY_MAX_KEEPALIVE_CONNECTIONS=20 \
    --env GATEWAY_TRACE_CAPACITY=500 \
    --env 'GATEWAY_GLOBAL_SKILL_ROOTS=["~/.agents/skills","~/.gemini/config/skills","~/.codex/skills","~/.claude/skills"]' \
    --env 'GATEWAY_PLUGIN_SKILL_ROOTS=["~/.gemini/config/plugins/*/skills"]' \
    --env GATEWAY_HOST=127.0.0.1 \
    --env GATEWAY_PORT="${GATEWAY_SMOKE_PORT:-7979}" \
    "$image"

for attempt in {1..45}; do
    health=$(docker inspect --format '{{.State.Health.Status}}' "$container")
    if [[ "$health" == healthy ]]; then
        docker exec "$container" /app/.venv/bin/python \
            -c 'import sys; assert sys.version_info[:3] == (3, 14, 7); assert not sys._is_gil_enabled()'
        printf 'Gateway image runtime and /health/live verified.\n'
        exit 0
    fi
    state=$(docker inspect --format '{{.State.Status}}' "$container")
    if [[ "$state" != running ]]; then
        break
    fi
    sleep 2
done

docker inspect --format '{{json .State}}' "$container" >&2 || true
docker exec "$container" sh -c 'for p in /proc/[0-9]*/cmdline; do printf "%s: " "$p"; tr "\0" " " < "$p"; echo; done' >&2 || true
docker logs "$container" >&2
printf 'Gateway image health check failed.\n' >&2
exit 1
