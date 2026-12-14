"""Application service managing R2 pre-registered MCP catalog CRUD and Runner hub sync."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.mcp_registry.console_mcp_discovery_candidates_app import (
    discover_mcp_candidates,
)
from app.console.application.mcp_registry.console_mcp_role_mount_app import (
    compute_mcp_profile_hash,
    require_valid_mcp_server_id,
    resolve_role_mcp_mount,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    load_ordered_mcp_servers,
    load_runner_sync_mcp_servers,
    resolve_stdio_command_path,
)
from app.console.application.runtime.console_runtime_settings_app import (
    build_runner_cli_config_body,
    load_cli_paths,
    load_stored_excluded_build_root,
)
from app.console.database.console_mcp_registry_orm import ConsoleMcpServerORM
from app.console.exceptions.console_exceptions import console_bad_request_error
from app.console.schema.mcp_registry.console_mcp_registry_schema import (
    ConsoleMcpRegistryResponse,
    ResolveMcpRoleMountRequest,
    ResolveMcpRoleMountResponse,
    UpsertMcpRegistryServerRequest,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    ConsoleMcpRegistryBudgetEnum,
    McpRegistryTransportEnum,
    McpRoleScopeTargetEnum,
    McpScopeEnum,
)
from app.shared.types.json_contract import validate_json_object


async def _upsert_server_row(
    *,
    session: AsyncSession,
    server_id: str,
    request: UpsertMcpRegistryServerRequest,
    excluded_build_root: str | None,
) -> None:
    """Insert or update one normalized ConsoleMcpServerORM row in PostgreSQL.

    Args:
        session: Open async console database session.
        server_id: Validated canonical server identifier slug.
        request: Validated MCP server registration request.
        excluded_build_root: Optional active excluded build root path.
    Return:
        None.
    """
    display_name = (
        request.display_name.strip()
        if request.display_name is not None and request.display_name.strip()
        else server_id
    )
    command: str | None = None
    if request.command is not None:
        cleaned_cmd = request.command.strip()
        command = (
            resolve_stdio_command_path(command=cleaned_cmd, extra_excluded_root=excluded_build_root)
            if request.transport == McpRegistryTransportEnum.STDIO.value
            else cleaned_cmd
        )
    url = request.url.strip() if request.url is not None else None
    now_ms = now_epoch_ms()
    existing = await session.get(ConsoleMcpServerORM, server_id)
    if existing is None:
        existing_count = len((await session.scalars(select(ConsoleMcpServerORM.server_id))).all())
        if existing_count >= int(ConsoleMcpRegistryBudgetEnum.MAX_SERVERS):
            raise console_bad_request_error(
                f"Cannot register more than {int(ConsoleMcpRegistryBudgetEnum.MAX_SERVERS)} "
                "unified MCP servers"
            )
        row = ConsoleMcpServerORM(
            server_id=server_id,
            display_name=display_name,
            transport=str(request.transport),
            command=command,
            args_json=list(request.args),
            url=url,
            env_keys_json=list(request.env_keys),
            access_class=str(request.access_class),
            scope=str(request.scope),
            workspace_ids_json=list(request.workspace_ids),
            enabled=request.enabled,
            description=request.description.strip(),
            updated_at_ms=now_ms,
        )
        session.add(row)
    else:
        existing.display_name = display_name
        existing.transport = str(request.transport)
        existing.command = command
        existing.args_json = list(request.args)
        existing.url = url
        existing.env_keys_json = list(request.env_keys)
        existing.access_class = str(request.access_class)
        existing.scope = str(request.scope)
        existing.workspace_ids_json = list(request.workspace_ids)
        existing.enabled = request.enabled
        existing.description = request.description.strip()
        existing.updated_at_ms = now_ms
    await session.flush()


async def _best_effort_sync_runner_mcp_servers(
    *,
    session: AsyncSession,
    runner_calling: RunnerCalling | None,
    excluded_build_root: str | None,
) -> None:
    """Best-effort sync CLI overrides and Runner-eligible MCP servers to PUT /v1/cli/config.

    Args:
        session: Open async console database session.
        runner_calling: Optional pooled heterarchy-runner caller.
        excluded_build_root: Optional active excluded build root path.
    Return:
        None.
    """
    if runner_calling is None:
        return
    configured = await load_cli_paths(session=session)
    mcp_servers = await load_runner_sync_mcp_servers(
        session=session,
        excluded_build_root=excluded_build_root,
    )
    runner_body = build_runner_cli_config_body(
        configured=configured,
        excluded_build_root=excluded_build_root,
        mcp_servers=mcp_servers,
        include_empty_mcp_servers=True,
    )
    try:
        await runner_calling.update_cli_config(body=validate_json_object(value=runner_body))
    except BaseExcept:
        return


class ConsoleMcpRegistryApplication:
    """BFF service owning R2 unified MCP catalog CRUD, discovery, and scope filtering."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        runner_calling: RunnerCalling | None = None,
    ) -> None:
        """Bind request-scoped Console database session and optional Runner caller.

        Args:
            session: Active AsyncSession managing unified MCP server rows.
            runner_calling: Optional pooled heterarchy-runner caller for live hub sync.
        Return:
            None.
        """
        self._session = session
        self._runner_calling = runner_calling

    async def list_registry(
        self,
        *,
        workspace_id: UUID | None = None,
        include_discovered: bool = False,
    ) -> ConsoleMcpRegistryResponse:
        """List registered MCP servers (optionally workspace-filtered) and discovered candidates.

        Args:
            workspace_id: Optional target workspace UUID filtering returned catalog items.
            include_discovered: When True, populate 1-click discovery candidates.
        Return:
            ConsoleMcpRegistryResponse ordered deterministically by serverId.
        """
        all_servers = await load_ordered_mcp_servers(session=self._session)
        ws_str = str(workspace_id) if workspace_id is not None else None
        filtered_servers = (
            [
                item
                for item in all_servers
                if item.scope == McpScopeEnum.GLOBAL.value or ws_str in item.workspace_ids
            ]
            if ws_str is not None
            else all_servers
        )
        scope_label = f"catalog:{ws_str}" if ws_str is not None else "catalog"
        profile_hash = compute_mcp_profile_hash(scope_label=scope_label, servers=filtered_servers)
        discovered = (
            await discover_mcp_candidates(
                session=self._session,
                registered_servers=all_servers,
                excluded_build_root=await load_stored_excluded_build_root(session=self._session),
                workspace_id=workspace_id,
            )
            if include_discovered
            else []
        )
        result = ConsoleMcpRegistryResponse(
            servers=filtered_servers,
            catalogProfileHash=profile_hash,
            discoveredCandidates=discovered,
        )
        return result

    async def upsert_server(
        self,
        *,
        server_id: str,
        request: UpsertMcpRegistryServerRequest,
    ) -> ConsoleMcpRegistryResponse:
        """Validate, upsert, sync to Runner, and return the updated MCP catalog.

        Args:
            server_id: URL path server identifier slug matching ``request.server_id``.
            request: Strictly validated MCP server configuration payload.
        Return:
            Updated ConsoleMcpRegistryResponse snapshot.
        """
        normalized_path_id = require_valid_mcp_server_id(server_id=server_id)
        if normalized_path_id != request.server_id:
            raise console_bad_request_error(
                f"Path serverId '{normalized_path_id}' must match payload serverId "
                f"'{request.server_id}'"
            )
        excluded_build_root = await load_stored_excluded_build_root(session=self._session)
        await _upsert_server_row(
            session=self._session,
            server_id=normalized_path_id,
            request=request,
            excluded_build_root=excluded_build_root,
        )
        await self._session.commit()
        await _best_effort_sync_runner_mcp_servers(
            session=self._session,
            runner_calling=self._runner_calling,
            excluded_build_root=excluded_build_root,
        )
        result = await self.list_registry()
        return result

    async def delete_server(self, *, server_id: str) -> ConsoleMcpRegistryResponse:
        """Idempotently remove a registered MCP server entry, sync Runner, and return catalog.

        Args:
            server_id: URL path server identifier slug to remove.
        Return:
            Updated ConsoleMcpRegistryResponse snapshot.
        """
        normalized_path_id = require_valid_mcp_server_id(server_id=server_id)
        existing = await self._session.get(ConsoleMcpServerORM, normalized_path_id)
        if existing is not None:
            await self._session.delete(existing)
            await self._session.commit()
            excluded_build_root = await load_stored_excluded_build_root(session=self._session)
            await _best_effort_sync_runner_mcp_servers(
                session=self._session,
                runner_calling=self._runner_calling,
                excluded_build_root=excluded_build_root,
            )
        result = await self.list_registry()
        return result

    async def resolve_for_role(
        self,
        *,
        request: ResolveMcpRoleMountRequest,
    ) -> ResolveMcpRoleMountResponse:
        """Compute workspace- and role-scoped MCP mounts enforcing scope and read-only limits.

        Args:
            request: Target role, optional workspaceId, and optional requestedServerIds.
        Return:
            ResolveMcpRoleMountResponse with filtered servers and runner mcpProfileHash.
        """
        servers = await load_ordered_mcp_servers(session=self._session)
        result = resolve_role_mcp_mount(
            role=McpRoleScopeTargetEnum(request.role),
            servers=servers,
            requested_server_ids=request.requested_server_ids,
            workspace_id_str=str(request.workspace_id)
            if request.workspace_id is not None
            else None,
        )
        return result
