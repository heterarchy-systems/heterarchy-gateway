"""Application service managing R2 pre-registered MCP catalog and role-scope filtering."""

import hashlib
import json

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.database.console_mcp_registry_orm import ConsoleMcpServerORM
from app.console.exceptions.console_exceptions import console_bad_request_error
from app.console.schema.mcp_registry.console_mcp_registry_schema import (
    ConsoleMcpRegistryResponse,
    ConsoleMcpServerItem,
    ResolveMcpRoleMountRequest,
    ResolveMcpRoleMountResponse,
    UpsertMcpRegistryServerRequest,
    validate_mcp_server_id,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    READ_ONLY_MCP_ROLES,
    ConsoleMcpRegistryBudgetEnum,
    McpAccessClassEnum,
    McpRegistryTransportEnum,
    McpRoleScopeTargetEnum,
)


def compute_mcp_profile_hash(*, scope_label: str, servers: list[ConsoleMcpServerItem]) -> str:
    """Compute a deterministic runner-compatible ``sha256:...`` digest for a mounted MCP set.

    Args:
        scope_label: Logical scope (role name or ``catalog``) included in fingerprint.
        servers: Ordered enabled MCP server items permitted in this profile.
    Return:
        Compact ``sha256:<hex>`` identifier using only ``[A-Za-z0-9._:-]``.
    """
    canonical = {
        "scope": scope_label,
        "servers": [
            {
                "serverId": item.server_id,
                "transport": item.transport,
                "command": item.command,
                "args": item.args,
                "url": item.url,
                "envKeys": item.env_keys,
                "accessClass": item.access_class,
            }
            for item in sorted(servers, key=lambda entry: entry.server_id)
            if item.enabled
        ],
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    result = f"sha256:{digest[:40]}"
    return result


def _orm_to_server_item(*, row: ConsoleMcpServerORM) -> ConsoleMcpServerItem:
    """Project one persisted ConsoleMcpServerORM row into a canonical schema item.

    Args:
        row: Persisted database record.
    Return:
        Validated ConsoleMcpServerItem with redacted envKeys only.
    """
    result = ConsoleMcpServerItem(
        serverId=row.server_id,
        displayName=row.display_name,
        transport=McpRegistryTransportEnum(row.transport),
        command=row.command,
        args=list(row.args_json),
        url=row.url,
        envKeys=list(row.env_keys_json),
        accessClass=McpAccessClassEnum(row.access_class),
        enabled=row.enabled,
        description=row.description,
        updatedAtMs=row.updated_at_ms,
    )
    return result


async def _load_ordered_servers(*, session: AsyncSession) -> list[ConsoleMcpServerItem]:
    """Load all registered unified MCP servers ordered deterministically by server_id.

    Args:
        session: Open async console database session.
    Return:
        Ordered list of ConsoleMcpServerItem snapshots.
    """
    stmt = (
        select(ConsoleMcpServerORM)
        .order_by(ConsoleMcpServerORM.server_id.asc())
        .limit(int(ConsoleMcpRegistryBudgetEnum.MAX_SERVERS))
    )
    rows = (await session.scalars(stmt)).all()
    result = [_orm_to_server_item(row=row) for row in rows]
    return result


def _require_valid_path_server_id(*, server_id: str) -> str:
    """Validate an MCP server slug from a path or service argument, raising HTTP 400 if invalid.

    Args:
        server_id: Candidate MCP server identifier slug.
    Return:
        Canonical validated server identifier slug.
    """
    try:
        result = validate_mcp_server_id(server_id=server_id)
    except ValueError as exc:
        raise console_bad_request_error(str(exc)) from exc
    return result


def _validate_explicit_server_subset(
    *,
    role: McpRoleScopeTargetEnum,
    read_only_enforced: bool,
    requested_server_ids: list[str],
    by_id: dict[str, ConsoleMcpServerItem],
) -> list[ConsoleMcpServerItem]:
    """Verify explicit MCP mount selection against catalog existence, enabled flag, and role policy.

    Args:
        role: Target execution role requesting explicit MCP mounts.
        read_only_enforced: True when ``role`` prohibits ``write_capable`` MCP servers.
        requested_server_ids: Caller-supplied ordered server IDs.
        by_id: Registered MCP catalog indexed by serverId.
    Return:
        Deduplicated ordered list of permitted ConsoleMcpServerItem entries.
    """
    mounted: list[ConsoleMcpServerItem] = []
    for raw_id in dict.fromkeys(item.strip() for item in requested_server_ids):
        normalized_id = _require_valid_path_server_id(server_id=raw_id)
        server = by_id.get(normalized_id)
        if server is None:
            raise BaseExcept(
                status_code=status.HTTP_404_NOT_FOUND,
                code="MCP_SERVER_NOT_FOUND",
                message=(
                    f"Requested MCP server '{normalized_id}' is not registered in Console catalog"
                ),
                retryable=False,
            )
        if not server.enabled:
            raise console_bad_request_error(
                f"Requested MCP server '{normalized_id}' is disabled in Console catalog"
            )
        if read_only_enforced and server.access_class == McpAccessClassEnum.WRITE_CAPABLE.value:
            raise BaseExcept(
                status_code=status.HTTP_403_FORBIDDEN,
                code="MCP_WRITE_CAPABLE_FORBIDDEN_FOR_ROLE",
                message=(
                    f"Role '{role.value}' is read-only and cannot mount write_capable "
                    f"MCP server '{normalized_id}'"
                ),
                retryable=False,
            )
        mounted.append(server)
    return mounted


def resolve_role_mcp_mount(
    *,
    role: McpRoleScopeTargetEnum,
    servers: list[ConsoleMcpServerItem],
    requested_server_ids: list[str] | None,
) -> ResolveMcpRoleMountResponse:
    """Enforce mechanical role-scope MCP filtering and compute Runner mcpProfileHash.

    Args:
        role: Target execution role (chat or DAG 6-role member).
        servers: Complete registered catalog items ordered by serverId.
        requested_server_ids: Optional explicit requested server ID subset.
    Return:
        ResolveMcpRoleMountResponse with permitted servers, excluded IDs, and profile digest.
    """
    read_only_enforced = role in READ_ONLY_MCP_ROLES
    by_id = {item.server_id: item for item in servers}

    if requested_server_ids is not None:
        mounted = _validate_explicit_server_subset(
            role=role,
            read_only_enforced=read_only_enforced,
            requested_server_ids=requested_server_ids,
            by_id=by_id,
        )
        mounted_ids = {item.server_id for item in mounted}
        excluded = [item.server_id for item in servers if item.server_id not in mounted_ids]
    else:
        mounted = []
        excluded = []
        for item in servers:
            allowed_access = (
                not read_only_enforced or item.access_class == McpAccessClassEnum.READ_ONLY.value
            )
            if item.enabled and allowed_access:
                mounted.append(item)
            else:
                excluded.append(item.server_id)

    profile_hash = compute_mcp_profile_hash(scope_label=role.value, servers=mounted)
    result = ResolveMcpRoleMountResponse(
        role=role,
        readOnlyEnforced=read_only_enforced,
        mountedServers=mounted,
        excludedServerIds=excluded,
        mcpProfileHash=profile_hash,
    )
    return result


async def _upsert_server_row(
    *,
    session: AsyncSession,
    server_id: str,
    request: UpsertMcpRegistryServerRequest,
) -> None:
    """Insert or update one normalized ConsoleMcpServerORM row in Postgres.

    Args:
        session: Open async console database session.
        server_id: Validated canonical server identifier slug.
        request: Validated MCP server registration request.
    Return:
        None.
    """
    display_name = (
        request.display_name.strip()
        if request.display_name is not None and request.display_name.strip()
        else server_id
    )
    command = request.command.strip() if request.command is not None else None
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
        existing.enabled = request.enabled
        existing.description = request.description.strip()
        existing.updated_at_ms = now_ms
    await session.flush()


class ConsoleMcpRegistryApplication:
    """BFF service owning R2 pre-registered MCP catalog CRUD and mechanical role-scope mount filtering."""

    def __init__(self, *, session: AsyncSession) -> None:
        """Bind the request-scoped Console database session.

        Args:
            session: Active AsyncSession managing unified MCP server rows.
        Return:
            None.
        """
        self._session = session

    async def list_registry(self) -> ConsoleMcpRegistryResponse:
        """List all pre-registered MCP servers with redacted envKeys and profile digest.

        Args:
            None.
        Return:
            ConsoleMcpRegistryResponse ordered deterministically by serverId.
        """
        servers = await _load_ordered_servers(session=self._session)
        profile_hash = compute_mcp_profile_hash(scope_label="catalog", servers=servers)
        result = ConsoleMcpRegistryResponse(
            servers=servers,
            catalogProfileHash=profile_hash,
        )
        return result

    async def upsert_server(
        self,
        *,
        server_id: str,
        request: UpsertMcpRegistryServerRequest,
    ) -> ConsoleMcpRegistryResponse:
        """Validate, upsert, and return the updated pre-registered MCP catalog.

        Args:
            server_id: URL path server identifier slug matching ``request.server_id``.
            request: Strictly validated MCP server configuration payload.
        Return:
            Updated ConsoleMcpRegistryResponse snapshot.
        """
        normalized_path_id = _require_valid_path_server_id(server_id=server_id)
        if normalized_path_id != request.server_id:
            raise console_bad_request_error(
                f"Path serverId '{normalized_path_id}' must match payload serverId "
                f"'{request.server_id}'"
            )
        await _upsert_server_row(
            session=self._session,
            server_id=normalized_path_id,
            request=request,
        )
        await self._session.commit()
        result = await self.list_registry()
        return result

    async def delete_server(self, *, server_id: str) -> ConsoleMcpRegistryResponse:
        """Idempotently remove a registered MCP server entry and return updated catalog.

        Args:
            server_id: URL path server identifier slug to remove.
        Return:
            Updated ConsoleMcpRegistryResponse snapshot.
        """
        normalized_path_id = _require_valid_path_server_id(server_id=server_id)
        existing = await self._session.get(ConsoleMcpServerORM, normalized_path_id)
        if existing is not None:
            await self._session.delete(existing)
            await self._session.commit()
        result = await self.list_registry()
        return result

    async def resolve_for_role(
        self,
        *,
        request: ResolveMcpRoleMountRequest,
    ) -> ResolveMcpRoleMountResponse:
        """Compute permitted role-scoped MCP mounts, rejecting write_capable mounts on read-only roles.

        Args:
            request: Target role and optional explicit requestedServerIds filter.
        Return:
            ResolveMcpRoleMountResponse with filtered servers and runner mcpProfileHash.
        """
        servers = await _load_ordered_servers(session=self._session)
        result = resolve_role_mcp_mount(
            role=McpRoleScopeTargetEnum(request.role),
            servers=servers,
            requested_server_ids=request.requested_server_ids,
        )
        return result
