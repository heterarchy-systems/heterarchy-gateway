"""HTTP routes for R2 pre-registered unified MCP catalog and role-scope mounts."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.mcp_registry.console_mcp_registry_app import (
    ConsoleMcpRegistryApplication,
)
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.mcp_registry.console_mcp_registry_schema import (
    ConsoleMcpRegistryResponse,
    ResolveMcpRoleMountRequest,
    ResolveMcpRoleMountResponse,
    UpsertMcpRegistryServerRequest,
)
from app.console.utils.cli_utils import ensure_local_cli_chat_request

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
) -> ConsoleMcpRegistryResponse:
    """List pre-registered unified MCP catalog servers with redacted envKeys.

    Args:
        session: Request-scoped Console database session.
    Return:
        ConsoleMcpRegistryResponse containing registered servers and profile fingerprint.
    """
    result = await ConsoleMcpRegistryApplication(session=session).list_registry()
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
) -> ConsoleMcpRegistryResponse:
    """Register or update one pre-registered unified MCP server entry.

    Args:
        server_id: Canonical MCP server identifier slug from URL path.
        payload: Strict MCP server specification without secret values.
        session: Request-scoped Console database session.
    Return:
        Updated ConsoleMcpRegistryResponse snapshot.
    """
    result = await ConsoleMcpRegistryApplication(session=session).upsert_server(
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
) -> ConsoleMcpRegistryResponse:
    """Delete one pre-registered unified MCP server entry idempotently.

    Args:
        server_id: Canonical MCP server identifier slug to remove.
        session: Request-scoped Console database session.
    Return:
        Updated ConsoleMcpRegistryResponse snapshot.
    """
    result = await ConsoleMcpRegistryApplication(session=session).delete_server(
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
    """Resolve role-filtered MCP mounts while blocking write_capable servers for read-only roles.

    Args:
        payload: Role target and optional explicit requestedServerIds filter.
        session: Request-scoped Console database session.
    Return:
        ResolveMcpRoleMountResponse containing allowed servers, exclusions, and profile digest.
    """
    result = await ConsoleMcpRegistryApplication(session=session).resolve_for_role(
        request=payload,
    )
    return result
