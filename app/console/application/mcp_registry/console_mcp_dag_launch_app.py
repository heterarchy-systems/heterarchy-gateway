"""Workspace-scoped R2 MCP catalog resolution and Runner sync for DAG-run launches."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.types.console_wire_types import RunnerCliConfigWireDict
from app.console.application.mcp_registry.console_mcp_pin_sync_app import (
    contains_read_pinned_tool,
    is_bridged_mcp_server,
    resolve_canonical_mcp_workspace_id,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    build_runner_mcp_servers_payload,
    is_runner_sync_eligible_server,
    load_ordered_mcp_servers,
    reconcile_runner_mcp_config_if_needed,
    require_runner_mcp_config_applied,
)
from app.console.application.runtime.console_runtime_settings_app import (
    build_runner_cli_config_body,
    load_cli_paths,
    load_stored_excluded_build_root,
)
from app.console.database.console_db_engine import ConsoleDatabase
from app.console.schema.mcp_registry.console_mcp_registry_schema import ConsoleMcpServerItem
from app.orchestration.schema.dag_run.orchestration_dag_run_mcp_schema import (
    LaunchDagRunMcpServerSchema,
)
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    McpAccessClassEnum,
    McpRegistryTransportEnum,
    McpScopeEnum,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import MAX_DAG_RUN_MCP_SERVERS


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedWorkspaceDagRunMcpContext:
    """Workspace-scoped DAG-run MCP servers and optional Runner hub sync payload."""

    mcp_servers: list[LaunchDagRunMcpServerSchema]
    runner_sync_body: RunnerCliConfigWireDict | None


def to_launch_dag_run_mcp_server(*, server: ConsoleMcpServerItem) -> LaunchDagRunMcpServerSchema:
    """Convert one Runner-eligible ConsoleMcpServerItem into a DAG-run launch MCP wire item.

    Args:
        server: Persisted R2 MCP catalog item.
    Return:
        Strictly validated LaunchDagRunMcpServerSchema.
    """
    transport = McpRegistryTransportEnum(server.transport)
    is_stdio = transport == McpRegistryTransportEnum.STDIO
    result = LaunchDagRunMcpServerSchema(
        serverId=server.server_id,
        transport=transport,
        command=server.command if is_stdio else None,
        args=list(server.args) if is_stdio else [],
        url=None if is_stdio else server.url,
        accessClass=McpAccessClassEnum(server.access_class),
        hasReadPin=is_bridged_mcp_server(server=server)
        and contains_read_pinned_tool(server=server),
    )
    return result


def _select_workspace_launch_mcp_servers(
    *,
    servers: list[ConsoleMcpServerItem],
    workspace_id: UUID,
    excluded_build_root: str | None,
) -> list[LaunchDagRunMcpServerSchema]:
    """Filter enabled Runner-eligible R2 catalog items in scope for ``workspace_id``.

    Args:
        servers: Ordered registered MCP catalog servers.
        workspace_id: Target workspace UUID.
        excluded_build_root: Optional persisted excluded build root path.
    Return:
        Bounded ordered list of LaunchDagRunMcpServerSchema items (at most 16).
    """
    ws_str = str(workspace_id).strip().lower()
    selected: list[LaunchDagRunMcpServerSchema] = []
    for item in servers:
        if not item.enabled:
            continue
        normalized_ws_ids = {entry.strip().lower() for entry in item.workspace_ids}
        if item.scope != McpScopeEnum.GLOBAL.value and ws_str not in normalized_ws_ids:
            continue
        if not is_runner_sync_eligible_server(
            server=item,
            excluded_build_root=excluded_build_root,
        ):
            continue
        try:
            converted = to_launch_dag_run_mcp_server(server=item)
        except ValidationError:
            continue
        selected.append(converted)
        if len(selected) >= MAX_DAG_RUN_MCP_SERVERS:
            break
    return selected


async def resolve_workspace_dag_run_mcp_context(
    *,
    session: AsyncSession,
    workspace_id: UUID,
) -> ResolvedWorkspaceDagRunMcpContext:
    """Resolve workspace-scoped DAG-run MCP servers and Runner CLI sync payload from DB.

    Args:
        session: Open async console database session.
        workspace_id: Target workspace UUID.
    Return:
        ResolvedWorkspaceDagRunMcpContext containing DAG-run servers and optional Runner body.
    """
    excluded_build_root = await load_stored_excluded_build_root(session=session)
    servers = await load_ordered_mcp_servers(session=session)
    canonical_ws_str = await resolve_canonical_mcp_workspace_id(
        session=session,
        workspace_id=str(workspace_id),
    )
    effective_ws_id = UUID(canonical_ws_str) if canonical_ws_str is not None else workspace_id
    mcp_servers = _select_workspace_launch_mcp_servers(
        servers=servers,
        workspace_id=effective_ws_id,
        excluded_build_root=excluded_build_root,
    )
    runner_mcp_payload = build_runner_mcp_servers_payload(
        servers=servers,
        excluded_build_root=excluded_build_root,
    )
    configured = await load_cli_paths(session=session)
    runner_sync_body: RunnerCliConfigWireDict = build_runner_cli_config_body(
        configured=configured,
        excluded_build_root=excluded_build_root,
        mcp_servers=runner_mcp_payload,
    )
    result = ResolvedWorkspaceDagRunMcpContext(
        mcp_servers=mcp_servers,
        runner_sync_body=runner_sync_body,
    )
    return result


async def resolve_launch_mcp_servers_from_database(
    *,
    database: ConsoleDatabase,
    workspace_id: UUID,
    runner_calling: RunnerCalling,
) -> list[LaunchDagRunMcpServerSchema]:
    """Load workspace MCP servers with a short-lived DB session and reconcile Runner config.

    Args:
        database: Application-scoped ConsoleDatabase owner.
        workspace_id: Target workspace UUID.
        runner_calling: Pooled heterarchy-runner caller for mandatory MCP config sync.
    Return:
        Bounded ordered list of LaunchDagRunMcpServerSchema entries.
    """
    await database.ensure_schema()
    async with database.create_session() as read_session:
        mcp_context = await resolve_workspace_dag_run_mcp_context(
            session=read_session,
            workspace_id=workspace_id,
        )
    sync_status = await reconcile_runner_mcp_config_if_needed(
        runner_calling=runner_calling,
        runner_sync_body=mcp_context.runner_sync_body,
    )
    require_runner_mcp_config_applied(sync_status=sync_status)
    return mcp_context.mcp_servers
