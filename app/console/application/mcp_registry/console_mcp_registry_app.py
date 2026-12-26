"""Application service managing R2 pre-registered MCP catalog CRUD and Runner hub sync."""

from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.mcp_registry.console_mcp_discovery_candidates_app import (
    discover_mcp_candidates,
)
from app.console.application.mcp_registry.console_mcp_https_probe import (
    is_remote_https_mcp_url,
    map_https_probe_to_diagnostic_status,
    probe_https_mcp_server,
)
from app.console.application.mcp_registry.console_mcp_pin_sync_app import (
    auto_probe_and_persist_mcp_pins,
    canonicalize_mcp_workspace_ids,
    require_auto_pin_persisted,
    require_scannable_bridged_mcp_server,
    resolve_canonical_mcp_workspace_id,
    should_auto_pin_after_upsert,
)
from app.console.application.mcp_registry.console_mcp_role_mount_app import (
    compute_mcp_profile_hash,
    require_valid_mcp_server_id,
    resolve_role_mcp_mount,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    build_runner_mcp_servers_payload,
    is_runner_sync_eligible_server,
    load_ordered_mcp_servers,
    push_runner_mcp_config,
    resolve_stdio_command_path,
    runner_mcp_config_snapshot_hash,
)
from app.console.application.runtime.console_runtime_settings_app import (
    build_runner_cli_config_body,
    load_cli_paths,
    load_stored_excluded_build_root,
)
from app.console.database.console_mcp_registry_orm import ConsoleMcpServerORM
from app.console.exceptions.console_exceptions import (
    console_bad_request_error,
    console_conflict_error,
    console_service_unavailable_error,
)
from app.console.schema.mcp_registry.console_mcp_registry_schema import (
    ConsoleMcpRegistryProbeRequest,
    ConsoleMcpRegistryProbeResponse,
    ConsoleMcpRegistryResponse,
    ConsoleMcpServerItem,
    ResolveMcpRoleMountRequest,
    ResolveMcpRoleMountResponse,
    UpsertMcpRegistryServerRequest,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    ConsoleMcpRegistryBudgetEnum,
    McpDiagnosticProbeStatusEnum,
    McpRegistryTransportEnum,
    McpRoleScopeTargetEnum,
    McpRunnerSyncStatusEnum,
    McpScopeEnum,
)
from app.shared.types.json_contract import validate_json_object
from app.shared.types.upstream_exchange import UpstreamJsonExchange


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
    canonical_workspace_ids: list[str] = (
        await canonicalize_mcp_workspace_ids(session=session, workspace_ids=request.workspace_ids)
        if request.scope == McpScopeEnum.WORKSPACE.value
        else []
    )
    now_ms = now_epoch_ms()
    existing = await session.get(ConsoleMcpServerORM, server_id)
    if existing is not None:
        existing_target = (
            existing.transport,
            existing.command,
            tuple(existing.args_json),
            existing.url,
            existing.access_class,
            existing.scope,
            tuple(item.strip().lower() for item in existing.workspace_ids_json),
        )
        requested_target = (
            str(request.transport),
            command,
            tuple(request.args),
            url,
            str(request.access_class),
            str(request.scope),
            tuple(canonical_workspace_ids),
        )
        if (
            existing.pinned_tools_json
            and existing_target != requested_target
            and not request.pinned_tools
        ):
            raise console_conflict_error(
                message=(
                    "Transport, command, URL, access, or workspace scope changed. "
                    "Submit an explicit non-empty pinnedTools review for this target."
                )
            )
    pinned_tools_json: list[dict[str, str]] = (
        [
            {
                "tool_name": item.tool_name,
                "input_schema_hash": item.input_schema_hash,
                "access": str(item.access),
            }
            for item in request.pinned_tools
        ]
        if request.pinned_tools is not None
        else list(existing.pinned_tools_json)
        if existing is not None
        else []
    )
    if existing is None:
        existing_count = len((await session.scalars(select(ConsoleMcpServerORM.server_id))).all())
        if existing_count >= int(ConsoleMcpRegistryBudgetEnum.MAX_SERVERS):
            raise console_bad_request_error(
                message=(
                    f"Cannot register more than {int(ConsoleMcpRegistryBudgetEnum.MAX_SERVERS)} "
                    "unified MCP servers"
                )
            )
        row = ConsoleMcpServerORM(
            server_id=server_id,
            display_name=display_name,
            transport=str(request.transport),
            command=command,
            args_json=list(request.args),
            url=url,
            env_keys_json=list(request.env_keys),
            pinned_tools_json=pinned_tools_json,
            access_class=str(request.access_class),
            scope=str(request.scope),
            workspace_ids_json=list(canonical_workspace_ids),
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
        existing.pinned_tools_json = pinned_tools_json
        existing.access_class = str(request.access_class)
        existing.scope = str(request.scope)
        existing.workspace_ids_json = list(canonical_workspace_ids)
        existing.enabled = request.enabled
        existing.description = request.description.strip()
        existing.updated_at_ms = now_ms
    await session.flush()


async def best_effort_sync_runner_mcp_servers(
    *,
    session: AsyncSession,
    runner_calling: RunnerCalling,
    excluded_build_root: str | None,
) -> tuple[McpRunnerSyncStatusEnum, str | None]:
    """Push the committed registry snapshot and report whether Runner applied it.

    Args:
        session: Open async console database session.
        runner_calling: Pooled heterarchy-runner caller.
        excluded_build_root: Optional active excluded build root path.
    Return:
        Status and the full catalog hash for the exact snapshot sent to Runner.
    """
    configured = await load_cli_paths(session=session)
    servers = await load_ordered_mcp_servers(session=session)
    mcp_servers = build_runner_mcp_servers_payload(
        servers=servers,
        excluded_build_root=excluded_build_root,
    )
    snapshot_hash = runner_mcp_config_snapshot_hash(
        servers=[validate_json_object(value=item) for item in mcp_servers]
    )
    if snapshot_hash is None:
        return McpRunnerSyncStatusEnum.PENDING, None
    runner_body = build_runner_cli_config_body(
        configured=configured,
        excluded_build_root=excluded_build_root,
        mcp_servers=mcp_servers,
    )
    applied = await push_runner_mcp_config(
        runner_calling=runner_calling,
        runner_sync_body=runner_body,
    )
    result = McpRunnerSyncStatusEnum.APPLIED if applied else McpRunnerSyncStatusEnum.PENDING
    return result, snapshot_hash


def _mcp_probe_response(
    *,
    server_id: str,
    probe_status: McpDiagnosticProbeStatusEnum,
    tools_count: int | None,
) -> ConsoleMcpRegistryProbeResponse:
    """Build one validated diagnostic response with no upstream detail.

    Args:
        server_id: Exact persisted identifier bound to the request.
        probe_status: Closed diagnostic result.
        tools_count: Tool count from successful initialization and tools/list, else None.
    Return:
        Validated Gateway diagnostic response.
    """
    result = ConsoleMcpRegistryProbeResponse(
        serverId=server_id,
        status=probe_status,
        toolsCount=tools_count,
    )
    return result


def _persisted_mcp_probe_status(
    *,
    server: ConsoleMcpServerItem | None,
    workspace_id: UUID | None,
    excluded_build_root: str | None,
) -> McpDiagnosticProbeStatusEnum | None:
    """Classify persisted eligibility and workspace scope before contacting Runner.

    Args:
        server: Exact persisted catalog row, or None when the ID is not registered.
        workspace_id: Optional selected workspace UUID.
        excluded_build_root: Persisted exclusion used by Runner eligibility checks.
    Return:
        Disabled or not_synced status, or None when one Runner check is allowed.
    """
    if server is None:
        result = McpDiagnosticProbeStatusEnum.NOT_SYNCED
    elif not server.enabled:
        result = McpDiagnosticProbeStatusEnum.DISABLED
    elif (
        server.scope == McpScopeEnum.WORKSPACE
        and (
            workspace_id is None
            or str(workspace_id).lower() not in {item.lower() for item in server.workspace_ids}
        )
    ) or not is_runner_sync_eligible_server(server=server, excluded_build_root=excluded_build_root):
        result = McpDiagnosticProbeStatusEnum.NOT_SYNCED
    else:
        result = None
    return result


def _decode_mcp_probe_exchange(
    *,
    server_id: str,
    exchange: UpstreamJsonExchange,
) -> ConsoleMcpRegistryProbeResponse:
    """Decode the closed Runner response and map stale registrations without details.

    Args:
        server_id: Expected persisted registration identifier.
        exchange: One bounded Runner HTTP response.
    Return:
        Validated Gateway diagnostic response without Runner detail.
    """
    if exchange.status_code in {404, 409}:
        result = _mcp_probe_response(
            server_id=server_id,
            probe_status=McpDiagnosticProbeStatusEnum.NOT_SYNCED,
            tools_count=None,
        )
    elif exchange.status_code != 200:
        raise console_service_unavailable_error(message="Runner MCP diagnostic failed")
    else:
        try:
            result = ConsoleMcpRegistryProbeResponse.model_validate(exchange.payload)
        except ValidationError as error:
            raise console_service_unavailable_error(
                message="Runner returned an invalid MCP diagnostic response"
            ) from error
        if result.server_id != server_id:
            raise console_service_unavailable_error(
                message="Runner MCP diagnostic response ID did not match the request"
            )
    return result


async def _resolve_https_probe_if_unverified(
    *,
    server: ConsoleMcpServerItem,
    server_id: str,
    runner_result: ConsoleMcpRegistryProbeResponse,
) -> ConsoleMcpRegistryProbeResponse:
    """Upgrade Runner's unverified HTTPS response using Gateway's lightweight HTTPS probe.

    Args:
        server: Enabled Runner-eligible persisted catalog item.
        server_id: Exact persisted server slug.
        runner_result: Decoded diagnostic response returned by Runner.
    Return:
        Upgraded ConsoleMcpRegistryProbeResponse when Runner reported unverified on HTTPS.
    """
    should_probe_https = (
        runner_result.status == McpDiagnosticProbeStatusEnum.UNVERIFIED.value
        and server.transport == McpRegistryTransportEnum.STREAMABLE_HTTP.value
        and is_remote_https_mcp_url(url=server.url)
        and server.url is not None
    )
    if not should_probe_https or server.url is None:
        return runner_result
    probe = await probe_https_mcp_server(url=server.url)
    probe_status, tools_count = map_https_probe_to_diagnostic_status(probe=probe)
    result = _mcp_probe_response(
        server_id=server_id,
        probe_status=probe_status,
        tools_count=tools_count,
    )
    return result


async def _run_persisted_mcp_probe(
    *,
    runner_calling: RunnerCalling,
    server: ConsoleMcpServerItem,
    server_id: str,
    workspace_id: UUID | None,
    excluded_build_root: str | None,
) -> ConsoleMcpRegistryProbeResponse:
    """Call Runner once with a sanitized payload for the exact persisted server.

    Args:
        runner_calling: Pooled Runner caller.
        server: Enabled Runner-eligible persisted catalog row.
        server_id: Validated exact server slug from the route.
        workspace_id: Optional authorized workspace binding.
        excluded_build_root: Persisted executable-path exclusion.
    Return:
        Closed status and count from the single Runner diagnostic request.
    """
    payloads = build_runner_mcp_servers_payload(
        servers=[server],
        excluded_build_root=excluded_build_root,
    )
    if not payloads:
        result = _mcp_probe_response(
            server_id=server_id,
            probe_status=McpDiagnosticProbeStatusEnum.NOT_SYNCED,
            tools_count=None,
        )
    else:
        exchange = await runner_calling.diagnostic_probe_mcp_server(
            server_id=server_id,
            workspace_id=str(workspace_id) if workspace_id is not None else None,
            body=validate_json_object(value=payloads[0]),
            timeout_seconds=100.0,
        )
        decoded = _decode_mcp_probe_exchange(server_id=server_id, exchange=exchange)
        result = await _resolve_https_probe_if_unverified(
            server=server,
            server_id=server_id,
            runner_result=decoded,
        )
    return result


class ConsoleMcpCatalogReadApplication:
    """Read-only BFF service for R2 unified MCP catalog listing, discovery, and role mounts."""

    def __init__(self, *, session: AsyncSession) -> None:
        """Bind request-scoped Console database session.

        Args:
            session: Active AsyncSession reading unified MCP server rows.
        Return:
            None.
        """
        self._session = session

    async def list_registry(
        self,
        *,
        workspace_id: UUID | None = None,
        include_discovered: bool = False,
        runner_sync_status: McpRunnerSyncStatusEnum = McpRunnerSyncStatusEnum.NOT_CHECKED,
        runner_sync_snapshot_hash: str | None = None,
    ) -> ConsoleMcpRegistryResponse:
        """List registered MCP servers (optionally workspace-filtered) and discovered candidates.

        Args:
            workspace_id: Optional target workspace UUID filtering returned catalog items.
            include_discovered: When True, populate 1-click discovery candidates.
            runner_sync_status: Current request's observed Runner config application state.
            runner_sync_snapshot_hash: Runner payload hash for the exact sent snapshot.
        Return:
            ConsoleMcpRegistryResponse ordered deterministically by serverId.
        """
        all_servers = await load_ordered_mcp_servers(session=self._session)
        excluded_build_root = (
            await load_stored_excluded_build_root(session=self._session)
            if include_discovered
            or (
                runner_sync_status == McpRunnerSyncStatusEnum.APPLIED
                and runner_sync_snapshot_hash is not None
            )
            else None
        )
        if (
            runner_sync_status == McpRunnerSyncStatusEnum.APPLIED
            and runner_sync_snapshot_hash is not None
        ):
            current_runner_servers = build_runner_mcp_servers_payload(
                servers=all_servers,
                excluded_build_root=excluded_build_root,
            )
            current_snapshot_hash = runner_mcp_config_snapshot_hash(
                servers=[validate_json_object(value=item) for item in current_runner_servers]
            )
            if current_snapshot_hash != runner_sync_snapshot_hash:
                runner_sync_status = McpRunnerSyncStatusEnum.PENDING
        ws_raw = str(workspace_id) if workspace_id is not None else None
        ws_str = await resolve_canonical_mcp_workspace_id(
            session=self._session, workspace_id=ws_raw
        )
        filtered_servers = (
            [
                item
                for item in all_servers
                if item.scope == McpScopeEnum.GLOBAL.value
                or ws_str in {entry.strip().lower() for entry in item.workspace_ids}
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
                excluded_build_root=excluded_build_root,
            )
            if include_discovered
            else []
        )
        result = ConsoleMcpRegistryResponse(
            servers=filtered_servers,
            catalogProfileHash=profile_hash,
            discoveredCandidates=discovered,
            runnerSyncStatus=runner_sync_status,
            runnerSyncSnapshotHash=runner_sync_snapshot_hash,
        )
        return result

    async def resolve_for_role(
        self,
        *,
        request: ResolveMcpRoleMountRequest,
    ) -> ResolveMcpRoleMountResponse:
        """Compute Runner-eligible workspace/role mounts without asserting auth or connection.

        Args:
            request: Target role, optional workspaceId, and optional requestedServerIds.
        Return:
            ResolveMcpRoleMountResponse with the effective Runner set and profile hash.
        """
        excluded_build_root = await load_stored_excluded_build_root(session=self._session)
        servers = await load_ordered_mcp_servers(session=self._session)
        role = McpRoleScopeTargetEnum(request.role)
        raw_ws_str = str(request.workspace_id) if request.workspace_id is not None else None
        workspace_id_str = await resolve_canonical_mcp_workspace_id(
            session=self._session,
            workspace_id=raw_ws_str,
        )
        result = resolve_role_mcp_mount(
            role=role,
            servers=servers,
            requested_server_ids=request.requested_server_ids,
            workspace_id_str=workspace_id_str,
            excluded_build_root=excluded_build_root,
        )
        return result


class ConsoleMcpCatalogMutationApplication:
    """Runner-synchronized BFF service for R2 MCP server probe, pin-sync, upsert, and delete."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        runner_calling: RunnerCalling,
    ) -> None:
        """Bind request-scoped Console database session and required Runner caller.

        Args:
            session: Active AsyncSession managing unified MCP server rows.
            runner_calling: Pooled heterarchy-runner caller for live hub sync and probes.
        Return:
            None.
        """
        self._session = session
        self._runner_calling = runner_calling

    async def probe_server(
        self,
        *,
        server_id: str,
        request: ConsoleMcpRegistryProbeRequest,
    ) -> ConsoleMcpRegistryProbeResponse:
        """Probe one enabled persisted MCP registration without exposing upstream detail.

        Args:
            server_id: Exact persisted MCP server identifier from the route.
            request: Optional workspace scope for the one-server diagnostic.
        Return:
            Closed status and tool count for one manually requested probe.
        """
        normalized_server_id = require_valid_mcp_server_id(server_id=server_id)
        servers = await load_ordered_mcp_servers(session=self._session)
        server = next((item for item in servers if item.server_id == normalized_server_id), None)
        excluded_build_root = await load_stored_excluded_build_root(session=self._session)
        canonical_probe_ws = await resolve_canonical_mcp_workspace_id(
            session=self._session,
            workspace_id=str(request.workspace_id) if request.workspace_id is not None else None,
        )
        effective_probe_ws = UUID(canonical_probe_ws) if canonical_probe_ws is not None else None
        if server is None:
            result = _mcp_probe_response(
                server_id=normalized_server_id,
                probe_status=McpDiagnosticProbeStatusEnum.NOT_SYNCED,
                tools_count=None,
            )
        else:
            probe_status = _persisted_mcp_probe_status(
                server=server,
                workspace_id=effective_probe_ws,
                excluded_build_root=excluded_build_root,
            )
            if probe_status is not None:
                result = _mcp_probe_response(
                    server_id=normalized_server_id,
                    probe_status=probe_status,
                    tools_count=None,
                )
            else:
                result = await _run_persisted_mcp_probe(
                    runner_calling=self._runner_calling,
                    server=server,
                    server_id=normalized_server_id,
                    workspace_id=effective_probe_ws,
                    excluded_build_root=excluded_build_root,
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
                message=(
                    f"Path serverId '{normalized_path_id}' must match payload serverId "
                    f"'{request.server_id}'"
                )
            )
        excluded_build_root = await load_stored_excluded_build_root(session=self._session)
        await _upsert_server_row(
            session=self._session,
            server_id=normalized_path_id,
            request=request,
            excluded_build_root=excluded_build_root,
        )
        await self._session.commit()
        runner_sync_status, runner_sync_snapshot_hash = await best_effort_sync_runner_mcp_servers(
            session=self._session,
            runner_calling=self._runner_calling,
            excluded_build_root=excluded_build_root,
        )
        saved_row = await self._session.get(ConsoleMcpServerORM, normalized_path_id)
        if should_auto_pin_after_upsert(
            sync_applied=runner_sync_status == McpRunnerSyncStatusEnum.APPLIED,
            pinned_tools_supplied=request.pinned_tools is not None,
            saved_row=saved_row,
        ) and await auto_probe_and_persist_mcp_pins(
            session=self._session,
            runner_calling=self._runner_calling,
            server_id=normalized_path_id,
            preserve_existing_access=False,
        ):
            (
                runner_sync_status,
                runner_sync_snapshot_hash,
            ) = await best_effort_sync_runner_mcp_servers(
                session=self._session,
                runner_calling=self._runner_calling,
                excluded_build_root=excluded_build_root,
            )
        result = await ConsoleMcpCatalogReadApplication(session=self._session).list_registry(
            runner_sync_status=runner_sync_status,
            runner_sync_snapshot_hash=runner_sync_snapshot_hash,
        )
        return result

    async def sync_pins(self, *, server_id: str) -> ConsoleMcpRegistryResponse:
        """Probe one enabled bridged MCP server through Runner and persist updated tool pins.

        Args:
            server_id: Canonical MCP server identifier slug to probe and pin.
        Return:
            Updated ConsoleMcpRegistryResponse snapshot containing refreshed pins.
        """
        normalized_server_id = require_valid_mcp_server_id(server_id=server_id)
        await require_scannable_bridged_mcp_server(
            session=self._session,
            server_id=normalized_server_id,
        )
        excluded_build_root = await load_stored_excluded_build_root(session=self._session)
        runner_sync_status, _ = await best_effort_sync_runner_mcp_servers(
            session=self._session,
            runner_calling=self._runner_calling,
            excluded_build_root=excluded_build_root,
        )
        await require_auto_pin_persisted(
            session=self._session,
            runner_calling=self._runner_calling,
            server_id=normalized_server_id,
            sync_applied=runner_sync_status == McpRunnerSyncStatusEnum.APPLIED,
        )
        runner_sync_status, runner_sync_snapshot_hash = await best_effort_sync_runner_mcp_servers(
            session=self._session,
            runner_calling=self._runner_calling,
            excluded_build_root=excluded_build_root,
        )
        result = await ConsoleMcpCatalogReadApplication(session=self._session).list_registry(
            runner_sync_status=runner_sync_status,
            runner_sync_snapshot_hash=runner_sync_snapshot_hash,
        )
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
        runner_sync_status, runner_sync_snapshot_hash = await best_effort_sync_runner_mcp_servers(
            session=self._session,
            runner_calling=self._runner_calling,
            excluded_build_root=excluded_build_root,
        )
        result = await ConsoleMcpCatalogReadApplication(session=self._session).list_registry(
            runner_sync_status=runner_sync_status,
            runner_sync_snapshot_hash=runner_sync_snapshot_hash,
        )
        return result
