"""HTTP routes for R2 pre-registered unified MCP catalog and workspace/role mounts."""

from typing import Annotated
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.mcp_registry.cli_sync.console_mcp_cli_sync_app import (
    read_mcp_cli_sync_overview,
    sync_mcp_server_to_clis,
)
from app.console.application.mcp_registry.cli_sync.console_mcp_preflight_app import (
    run_mcp_registry_preflight,
)
from app.console.application.mcp_registry.console_mcp_registry_app import (
    ConsoleMcpCatalogMutationApplication,
    ConsoleMcpCatalogReadApplication,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.mcp_registry.console_mcp_cli_sync_schema import (
    McpCliSyncOverviewResponse,
    McpRegistryPreflightRequest,
    McpRegistryPreflightResponse,
    SyncMcpServerCliTargetsRequest,
)
from app.console.schema.mcp_registry.console_mcp_registry_schema import (
    ConsoleMcpRegistryProbeRequest,
    ConsoleMcpRegistryProbeResponse,
    ConsoleMcpRegistryResponse,
    ResolveMcpRoleMountRequest,
    ResolveMcpRoleMountResponse,
    UpsertMcpRegistryServerRequest,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.redis.redis_store import RedisCacheStore

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-mcp-registry"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.get(
    "/mcp-registry",
    response_model=ConsoleMcpRegistryResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def list_mcp_registry_route(
    session: FromDishka[AsyncSession],
    workspace_id: Annotated[UUID | None, Query(alias="workspaceId")] = None,
    include_discovered: Annotated[bool, Query(alias="includeDiscovered")] = False,
) -> ConsoleMcpRegistryResponse:
    """List pre-registered unified MCP catalog servers with optional workspace filter & discovery.

    Args:
        session: Request-scoped Console database session.
        workspace_id: Optional target workspace UUID filtering global + workspace servers.
        include_discovered: When True, include auto-discovered local/workspace MCP candidates.
    Return:
        ConsoleMcpRegistryResponse containing registered servers, profile hash, and candidates.
    """
    result = await ConsoleMcpCatalogReadApplication(session=session).list_registry(
        workspace_id=workspace_id,
        include_discovered=include_discovered,
        runner_sync_snapshot_hash=None,
    )
    return result


@router.get(
    "/mcp-registry/cli-status",
    response_model=McpCliSyncOverviewResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_mcp_registry_cli_status_route(
    session: FromDishka[AsyncSession],
    workspace_id: Annotated[UUID | None, Query(alias="workspaceId")] = None,
) -> McpCliSyncOverviewResponse:
    """Inspect host Codex, Claude, and Gemini CLI connection status for registered MCP servers.

    Args:
        session: Request-scoped Console database session.
        workspace_id: Optional target workspace UUID scoping project-local CLI checks.
    Return:
        McpCliSyncOverviewResponse containing host config paths and per-server booleans.
    """
    result = await read_mcp_cli_sync_overview(session=session, workspace_id=workspace_id)
    return result


@router.post(
    "/mcp-registry/preflight",
    response_model=McpRegistryPreflightResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def preflight_mcp_registry_route(
    payload: McpRegistryPreflightRequest,
    session: FromDishka[AsyncSession],
    runner_calling: FromDishka[RunnerCalling],
) -> McpRegistryPreflightResponse:
    """Reconcile Runner MCP snapshot and execute concurrent live preflight probes.

    Args:
        payload: Optional workspaceId and explicit serverIds subset.
        session: Request-scoped Console database session.
        runner_calling: Pooled local heterarchy-runner JSON caller.
    Return:
        McpRegistryPreflightResponse carrying sync status, live tool names, and failure details.
    """
    result = await run_mcp_registry_preflight(
        session=session,
        runner_calling=runner_calling,
        request=payload,
    )
    return result


@router.post(
    "/mcp-registry/{server_id}/cli-sync",
    response_model=McpCliSyncOverviewResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def sync_mcp_registry_server_clis_route(
    server_id: str,
    payload: SyncMcpServerCliTargetsRequest,
    session: FromDishka[AsyncSession],
    cache_store: FromDishka[RedisCacheStore],
) -> McpCliSyncOverviewResponse:
    """Connect and/or disconnect one registered MCP server across host Codex, Claude, Gemini CLIs.

    Args:
        server_id: Canonical registered MCP server identifier slug.
        payload: CLI targets to connect/disconnect plus optional workspaceId.
        session: Request-scoped Console database session.
        cache_store: Application-scoped RedisCacheStore for discovery cache eviction.
    Return:
        Updated McpCliSyncOverviewResponse reflecting post-mutation host CLI configs.
    """
    result = await sync_mcp_server_to_clis(
        session=session,
        cache_store=cache_store,
        server_id=server_id,
        request=payload,
    )
    return result


@router.post(
    "/mcp-registry/{server_id}/probe",
    response_model=ConsoleMcpRegistryProbeResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def probe_mcp_registry_server_route(
    server_id: str,
    payload: ConsoleMcpRegistryProbeRequest,
    session: FromDishka[AsyncSession],
    runner_calling: FromDishka[RunnerCalling],
) -> ConsoleMcpRegistryProbeResponse:
    """Manually probe one enabled persisted MCP registration through Runner.

    Args:
        server_id: Exact persisted MCP server identifier.
        payload: Optional target workspace binding.
        session: Request-scoped Console database session.
        runner_calling: Pooled local heterarchy-runner caller.
    Return:
        Closed diagnostic result without tool names or upstream detail.
    """
    result = await ConsoleMcpCatalogMutationApplication(
        session=session,
        runner_calling=runner_calling,
    ).probe_server(
        server_id=server_id,
        request=payload,
    )
    return result


@router.post(
    "/mcp-registry/{server_id}/sync-pins",
    response_model=ConsoleMcpRegistryResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def sync_mcp_registry_pins_route(
    server_id: str,
    session: FromDishka[AsyncSession],
    runner_calling: FromDishka[RunnerCalling],
) -> ConsoleMcpRegistryResponse:
    """Scan one enabled bridged MCP server via Runner and persist refreshed tool pins.

    Args:
        server_id: Exact persisted MCP server identifier slug.
        session: Request-scoped Console database session.
        runner_calling: Pooled local heterarchy-runner caller.
    Return:
        Updated ConsoleMcpRegistryResponse snapshot including synced pinnedTools.
    """
    result = await ConsoleMcpCatalogMutationApplication(
        session=session,
        runner_calling=runner_calling,
    ).sync_pins(server_id=server_id)
    return result


@router.put(
    "/mcp-registry/{server_id}",
    response_model=ConsoleMcpRegistryResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def upsert_mcp_registry_server_route(
    server_id: str,
    payload: UpsertMcpRegistryServerRequest,
    session: FromDishka[AsyncSession],
    runner_calling: FromDishka[RunnerCalling],
) -> ConsoleMcpRegistryResponse:
    """Register or update one pre-registered unified MCP server entry.

    Args:
        server_id: Canonical MCP server identifier slug from URL path.
        payload: Strict MCP server specification without secret values.
        session: Request-scoped Console database session.
        runner_calling: Pooled heterarchy-runner caller for live MCP hub sync.
    Return:
        Updated ConsoleMcpRegistryResponse snapshot.
    """
    result = await ConsoleMcpCatalogMutationApplication(
        session=session,
        runner_calling=runner_calling,
    ).upsert_server(
        server_id=server_id,
        request=payload,
    )
    return result


@router.delete(
    "/mcp-registry/{server_id}",
    response_model=ConsoleMcpRegistryResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def delete_mcp_registry_server_route(
    server_id: str,
    session: FromDishka[AsyncSession],
    runner_calling: FromDishka[RunnerCalling],
) -> ConsoleMcpRegistryResponse:
    """Delete one pre-registered unified MCP server entry idempotently.

    Args:
        server_id: Canonical MCP server identifier slug to remove.
        session: Request-scoped Console database session.
        runner_calling: Pooled heterarchy-runner caller for live MCP hub sync.
    Return:
        Updated ConsoleMcpRegistryResponse snapshot.
    """
    result = await ConsoleMcpCatalogMutationApplication(
        session=session,
        runner_calling=runner_calling,
    ).delete_server(
        server_id=server_id,
    )
    return result


@router.post(
    "/mcp-registry/resolve-role-mount",
    response_model=ResolveMcpRoleMountResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def resolve_mcp_role_mount_route(
    payload: ResolveMcpRoleMountRequest,
    session: FromDishka[AsyncSession],
) -> ResolveMcpRoleMountResponse:
    """Resolve workspace- and role-filtered MCP mounts while blocking forbidden mounts.

    Args:
        payload: Role target, optional workspaceId, and optional requestedServerIds filter.
        session: Request-scoped Console database session.
    Return:
        ResolveMcpRoleMountResponse containing allowed servers, exclusions, and profile digest.
    """
    result = await ConsoleMcpCatalogReadApplication(session=session).resolve_for_role(
        request=payload,
    )
    return result
