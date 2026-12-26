"""Transport-free Streamable HTTP MCP authentication, metadata, and JSON-RPC dispatch."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.hub.console_project_lock_registry import KeyedProjectLockRegistry
from app.console.application.hub.console_schedule_runner import ConsoleScheduleRunner
from app.console.application.inner_dto.console_oauth_mcp_dto import (
    McpHttpRequestContext,
    McpInfoOutcome,
    McpRpcOutcome,
)
from app.console.application.oauth_mcp.console_mcp_tools_app import (
    MCP_TOOL_NAMES,
    call_mcp_tool,
    list_mcp_tools,
    mcp_tool_exists,
)
from app.console.application.oauth_mcp.console_oauth_mcp_store import access_token_is_active
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.exceptions.console_exceptions import console_unauthorized_error
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    MCP_PROTOCOL_VERSION,
    MCP_SERVER_NAME,
    MCP_SERVER_VERSION,
    McpEndpointInfoResponse,
    McpJsonRpcResponse,
    McpPingResult,
    McpToolsListResult,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.console.utils.json_field_utils import (
    as_json_object,
    optional_non_empty_str,
    optional_strict_int_or_str,
)
from app.console.utils.oauth_http_utils import (
    AUTH_SCHEME,
    build_initialize_result,
    rpc_error_response,
    rpc_result_response,
)
from app.shared.api_calling_box.forge_calling import ForgeCalling
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.ingredient_element.gateway.oauth_mcp_enums import (
    McpJsonRpcErrorCodeEnum,
    McpRpcMethodEnum,
)
from app.shared.redis.redis_store import RedisCacheStore
from app.shared.types.base_types import JsonValue
from app.shared.types.json_contract import decode_json


def _mcp_auth_required(*, context: McpHttpRequestContext, mcp_require_oauth: bool) -> bool:
    """Decide whether the MCP endpoint requires an active OAuth bearer token.

    Args:
        context: Transport-free MCP request context.
        mcp_require_oauth: Explicit GatewayRuntimeSettings flag requiring OAuth on local requests.
    Return:
        True when bearer authentication is mandatory.
    """
    result = mcp_require_oauth or context.is_proxied
    return result


async def enforce_mcp_auth(
    *,
    session: AsyncSession,
    context: McpHttpRequestContext,
    mcp_require_oauth: bool,
) -> None:
    """Validate the bearer token or raise 401 pointing at protected resource metadata.

    Args:
        session: Open async console database session.
        context: Transport-free MCP request context.
        mcp_require_oauth: Explicit GatewayRuntimeSettings flag requiring OAuth on local requests.
    Return:
        None.
    Raises:
        HTTPException: 401 with a WWW-Authenticate challenge.
    """
    scheme, _, token = context.authorization.partition(" ")
    presented = token.strip() if scheme.lower() == "bearer" else ""
    if presented and await access_token_is_active(session=session, token=presented):
        return
    if presented or _mcp_auth_required(context=context, mcp_require_oauth=mcp_require_oauth):
        challenge = f'{AUTH_SCHEME} resource_metadata="{context.origin}/.well-known/oauth-protected-resource/mcp"'
        raise console_unauthorized_error(
            message="a valid OAuth bearer token is required for this MCP endpoint",
            challenge=challenge,
        )


def handle_mcp_info(*, context: McpHttpRequestContext) -> McpInfoOutcome:
    """Describe the Streamable HTTP MCP endpoint or signal 405 for SSE-only GET requests.

    Args:
        context: Transport-free MCP GET request context.
    Return:
        McpInfoOutcome.
    """
    accept = context.accept.lower()
    if "text/event-stream" in accept and "application/json" not in accept:
        return McpInfoOutcome(info=None, reject_sse=True)
    result = McpInfoOutcome(
        info=McpEndpointInfoResponse(
            protocol_version=MCP_PROTOCOL_VERSION,
            server_name=MCP_SERVER_NAME,
            server_version=MCP_SERVER_VERSION,
            transport="streamable-http",
            oauth_protected_resource=f"{context.origin}/.well-known/oauth-protected-resource/mcp",
            tools=list(MCP_TOOL_NAMES),
        ),
        reject_sse=False,
    )
    return result


async def _tools_call(
    *,
    request_id: int | str | None,
    params: dict[str, JsonValue],
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    forge_calling: ForgeCalling,
    schedule_runner: ConsoleScheduleRunner,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    cache_store: RedisCacheStore,
    broker_probe_loopback_host: str | None = None,
) -> McpJsonRpcResponse:
    """Execute tools/call over async ORM state and upstream callers.

    Args:
        request_id: Request id.
        params: tools/call params.
        session: Open async console database session.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        forge_calling: Forge caller for DAG schedule and Organization scope lookups.
        schedule_runner: ConsoleScheduleRunner woken on schedule mutations.
        database: Application-scoped ConsoleDatabase owner for Organization creation.
        lock_registry: Project/workspace lock registry for Organization creation.
        cache_store: Shared RedisCacheStore for Broker probe caching.
        broker_probe_loopback_host: Compose-only alias for loopback Broker probes.
    Return:
        McpJsonRpcResponse.
    """
    raw_name = params.get("name")
    name = optional_non_empty_str(value=raw_name)
    arguments: ToolArguments = as_json_object(value=params.get("arguments")) or {}
    if name is None or not mcp_tool_exists(name=name):
        return rpc_error_response(
            request_id=request_id,
            code=McpJsonRpcErrorCodeEnum.INVALID_PARAMS,
            message=f"Unknown tool: {raw_name}",
        )
    tool_output = await call_mcp_tool(
        name=name,
        arguments=arguments,
        session=session,
        orchestration_calling=orchestration_calling,
        forge_calling=forge_calling,
        schedule_runner=schedule_runner,
        database=database,
        lock_registry=lock_registry,
        cache_store=cache_store,
        broker_probe_loopback_host=broker_probe_loopback_host,
    )
    result = rpc_result_response(request_id=request_id, result_payload=tool_output)
    return result


async def _dispatch_rpc(
    *,
    message: dict[str, JsonValue],
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    forge_calling: ForgeCalling,
    schedule_runner: ConsoleScheduleRunner,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    cache_store: RedisCacheStore,
    broker_probe_loopback_host: str | None = None,
) -> McpJsonRpcResponse:
    """Dispatch one JSON-RPC request to its MCP method handler.

    Args:
        message: JSON-RPC request object carrying an id.
        session: Open async console database session.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        forge_calling: Forge caller for DAG schedule and Organization scope lookups.
        schedule_runner: ConsoleScheduleRunner woken on schedule mutations.
        database: Application-scoped ConsoleDatabase owner for Organization creation.
        lock_registry: Project/workspace lock registry for Organization creation.
        cache_store: Shared RedisCacheStore for Broker probe caching.
        broker_probe_loopback_host: Compose-only alias for loopback Broker probes.
    Return:
        McpJsonRpcResponse.
    """
    request_id = optional_strict_int_or_str(value=message.get("id"))
    method = message.get("method")
    params: dict[str, JsonValue] = as_json_object(value=message.get("params")) or {}
    if method == McpRpcMethodEnum.INITIALIZE.value:
        return rpc_result_response(
            request_id=request_id,
            result_payload=build_initialize_result(params=params),
        )
    if method == McpRpcMethodEnum.PING.value:
        return rpc_result_response(request_id=request_id, result_payload=McpPingResult())
    if method == McpRpcMethodEnum.TOOLS_LIST.value:
        return rpc_result_response(
            request_id=request_id,
            result_payload=McpToolsListResult(tools=list_mcp_tools()),
        )
    if method == McpRpcMethodEnum.TOOLS_CALL.value:
        return await _tools_call(
            request_id=request_id,
            params=params,
            session=session,
            orchestration_calling=orchestration_calling,
            forge_calling=forge_calling,
            schedule_runner=schedule_runner,
            database=database,
            lock_registry=lock_registry,
            cache_store=cache_store,
            broker_probe_loopback_host=broker_probe_loopback_host,
        )
    result = rpc_error_response(
        request_id=request_id,
        code=McpJsonRpcErrorCodeEnum.METHOD_NOT_FOUND,
        message=f"Method not found: {method}",
    )
    return result


async def handle_mcp_rpc(
    *,
    session: AsyncSession,
    context: McpHttpRequestContext,
    orchestration_calling: OrchestrationCalling,
    forge_calling: ForgeCalling,
    schedule_runner: ConsoleScheduleRunner,
    database: ConsoleDatabase,
    lock_registry: KeyedProjectLockRegistry,
    cache_store: RedisCacheStore,
    mcp_require_oauth: bool,
    broker_probe_loopback_host: str | None = None,
) -> McpRpcOutcome:
    """Verify OAuth when required and execute one Streamable HTTP MCP JSON-RPC request.

    Args:
        session: Open async console database session.
        context: Transport-free MCP request context carrying raw JSON body.
        orchestration_calling: Shared Orchestration caller carrying pool and authorization.
        forge_calling: Forge caller for DAG schedule and Organization scope lookups.
        schedule_runner: ConsoleScheduleRunner woken on schedule mutations.
        database: Application-scoped ConsoleDatabase owner for Organization creation.
        lock_registry: Project/workspace lock registry for Organization creation.
        cache_store: Shared RedisCacheStore for Broker probe caching.
        mcp_require_oauth: Explicit GatewayRuntimeSettings flag requiring OAuth on local requests.
        broker_probe_loopback_host: Compose-only alias for loopback Broker probes.
    Return:
        McpRpcOutcome carrying JSON-RPC response or notification acceptance signal.
    """
    await enforce_mcp_auth(
        session=session,
        context=context,
        mcp_require_oauth=mcp_require_oauth,
    )
    try:
        message = decode_json(payload=context.raw_body)
    except ValueError:
        return McpRpcOutcome(
            response=rpc_error_response(
                request_id=None,
                code=McpJsonRpcErrorCodeEnum.PARSE_ERROR,
                message="Parse error",
            ),
            accepted_notification=False,
        )
    message_obj = as_json_object(value=message)
    if message_obj is None:
        return McpRpcOutcome(
            response=rpc_error_response(
                request_id=None,
                code=McpJsonRpcErrorCodeEnum.INVALID_REQUEST,
                message="Invalid Request: batches are not supported",
            ),
            accepted_notification=False,
        )
    method = message_obj.get("method")
    if "id" not in message_obj or not isinstance(method, str):
        return McpRpcOutcome(response=None, accepted_notification=True)
    response = await _dispatch_rpc(
        message=message_obj,
        session=session,
        orchestration_calling=orchestration_calling,
        forge_calling=forge_calling,
        schedule_runner=schedule_runner,
        database=database,
        lock_registry=lock_registry,
        cache_store=cache_store,
        broker_probe_loopback_host=broker_probe_loopback_host,
    )
    result = McpRpcOutcome(response=response, accepted_notification=False)
    return result


class ConsoleMcpInfoApplication:
    """Serve Streamable HTTP MCP endpoint discovery metadata without stateful dependencies."""

    def inspect_info(self, *, context: McpHttpRequestContext) -> McpInfoOutcome:
        """Describe the Streamable HTTP MCP endpoint or signal 405 for SSE-only GET requests.

        Args:
            context: Transport-free MCP GET request context.
        Return:
            McpInfoOutcome.
        """
        result = handle_mcp_info(context=context)
        return result


class ConsoleMcpRpcApplication:
    """Coordinate Streamable HTTP MCP JSON-RPC 2.0 execution with required collaborators."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        orchestration_calling: OrchestrationCalling,
        forge_calling: ForgeCalling,
        schedule_runner: ConsoleScheduleRunner,
        database: ConsoleDatabase,
        lock_registry: KeyedProjectLockRegistry,
        cache_store: RedisCacheStore,
        mcp_require_oauth: bool,
        broker_probe_loopback_host: str | None = None,
    ) -> None:
        """Bind required request-scoped session, upstream callers, cache, and auth policy.

        Args:
            session: Open async console database session for POST /mcp.
            orchestration_calling: Shared Orchestration caller for POST /mcp.
            forge_calling: Forge caller for DAG schedule and Organization scope lookups.
            schedule_runner: ConsoleScheduleRunner woken on schedule mutations.
            database: Application-scoped ConsoleDatabase owner for Organization creation.
            lock_registry: Project/workspace lock registry for Organization creation.
            cache_store: Shared RedisCacheStore for Broker probe caching.
            mcp_require_oauth: Explicit GatewayRuntimeSettings flag requiring OAuth locally.
            broker_probe_loopback_host: Compose-only alias for loopback Broker probes.
        Return:
            None.
        """
        self._session = session
        self._orchestration_calling = orchestration_calling
        self._forge_calling = forge_calling
        self._schedule_runner = schedule_runner
        self._database = database
        self._lock_registry = lock_registry
        self._cache_store = cache_store
        self._mcp_require_oauth = mcp_require_oauth
        self._broker_probe_loopback_host = broker_probe_loopback_host

    async def dispatch_rpc(self, *, context: McpHttpRequestContext) -> McpRpcOutcome:
        """Verify OAuth and execute one Streamable HTTP MCP JSON-RPC request.

        Args:
            context: Transport-free MCP POST request context.
        Return:
            McpRpcOutcome.
        """
        result = await handle_mcp_rpc(
            session=self._session,
            context=context,
            orchestration_calling=self._orchestration_calling,
            forge_calling=self._forge_calling,
            schedule_runner=self._schedule_runner,
            database=self._database,
            lock_registry=self._lock_registry,
            cache_store=self._cache_store,
            mcp_require_oauth=self._mcp_require_oauth,
            broker_probe_loopback_host=self._broker_probe_loopback_host,
        )
        return result
