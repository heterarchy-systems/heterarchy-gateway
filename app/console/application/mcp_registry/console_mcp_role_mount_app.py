"""2-stage workspace and role-scope MCP mount resolution and profile hashing."""

import hashlib
import json

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.types.console_wire_types import (
    RunnerCliConfigWireDict,
    RunnerMcpMountPolicyWireDict,
)
from app.console.application.mcp_registry.console_mcp_pin_sync_app import (
    is_mcp_server_mountable_for_role,
    resolve_canonical_mcp_workspace_id,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    build_runner_mcp_servers_payload,
    is_runner_sync_eligible_server,
    load_ordered_mcp_servers,
)
from app.console.application.runtime.console_runtime_settings_app import (
    build_runner_cli_config_body,
    load_stored_excluded_build_root,
)
from app.console.exceptions.console_exceptions import console_bad_request_error
from app.console.schema.mcp_registry.console_mcp_registry_schema import (
    ConsoleMcpServerItem,
    ResolveMcpRoleMountResponse,
)
from app.console.schema.mcp_registry.console_mcp_registry_validators import (
    validate_mcp_server_id,
)
from app.console.utils.runner_proxy_utils import parse_optional_workspace_uuid_str
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleChatApprovalModeEnum
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    READ_ONLY_MCP_ROLES,
    ConsoleMcpRegistryBudgetEnum,
    McpRoleScopeTargetEnum,
    McpScopeEnum,
)
from app.shared.types.base_types import JsonValue


def compute_mcp_profile_hash(*, scope_label: str, servers: list[ConsoleMcpServerItem]) -> str:
    """Compute a deterministic runner-compatible ``sha256:...`` digest for a mounted MCP set.

    Args:
        scope_label: Logical scope (role:workspace or catalog) included in fingerprint.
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
                "scope": item.scope,
                "workspaceIds": item.workspace_ids,
                "pinnedTools": [
                    {
                        "toolName": pin.tool_name,
                        "inputSchemaHash": pin.input_schema_hash,
                        "access": pin.access,
                    }
                    for pin in sorted(item.pinned_tools, key=lambda value: value.tool_name)
                ],
            }
            for item in sorted(servers, key=lambda entry: entry.server_id)
            if item.enabled
        ],
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    result = f"sha256:{digest[:40]}"
    return result


def require_valid_mcp_server_id(*, server_id: str) -> str:
    """Validate an MCP server slug from a path or service argument, raising HTTP 400 if invalid.

    Args:
        server_id: Candidate MCP server identifier slug.
    Return:
        Canonical validated server identifier slug.
    """
    try:
        result = validate_mcp_server_id(server_id=server_id)
    except ValueError as exc:
        raise console_bad_request_error(message=str(exc)) from exc
    return result


def _partition_workspace_scope(
    *,
    servers: list[ConsoleMcpServerItem],
    workspace_id_str: str | None,
) -> tuple[list[ConsoleMcpServerItem], list[str], set[str]]:
    """Apply Stage 1 workspace scope filtering across ordered catalog items.

    Args:
        servers: Complete registered catalog items ordered by serverId.
        workspace_id_str: Canonical target workspace UUID string or None.
    Return:
        Tuple of ``(in_scope_servers, out_of_scope_server_ids, out_of_scope_set)``.
    """
    in_scope: list[ConsoleMcpServerItem] = []
    out_of_scope_ids: list[str] = []
    normalized_target = (
        workspace_id_str.strip().lower()
        if workspace_id_str is not None and workspace_id_str.strip()
        else None
    )
    for item in servers:
        normalized_ws_ids = {entry.strip().lower() for entry in item.workspace_ids}
        is_in_scope = item.scope == McpScopeEnum.GLOBAL.value or (
            normalized_target is not None and normalized_target in normalized_ws_ids
        )
        if is_in_scope:
            in_scope.append(item)
        else:
            out_of_scope_ids.append(item.server_id)
    result = (in_scope, out_of_scope_ids, set(out_of_scope_ids))
    return result


def _validate_explicit_server_subset(
    *,
    role: McpRoleScopeTargetEnum,
    workspace_id_str: str | None,
    read_only_enforced: bool,
    requested_server_ids: list[str],
    by_id: dict[str, ConsoleMcpServerItem],
    out_of_scope_set: set[str],
) -> list[ConsoleMcpServerItem]:
    """Verify explicit MCP mount selection against catalog existence, workspace scope, and role.

    Args:
        role: Target execution role requesting explicit MCP mounts.
        workspace_id_str: Optional target workspace UUID string.
        read_only_enforced: True when ``role`` prohibits ``write_capable`` MCP servers.
        requested_server_ids: Caller-supplied ordered server IDs.
        by_id: Registered MCP catalog indexed by serverId.
        out_of_scope_set: Set of server IDs failing Stage 1 workspace scope filtering.
    Return:
        Deduplicated ordered list of permitted ConsoleMcpServerItem entries.
    """
    mounted: list[ConsoleMcpServerItem] = []
    for raw_id in dict.fromkeys(item.strip() for item in requested_server_ids):
        normalized_id = require_valid_mcp_server_id(server_id=raw_id)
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
        if normalized_id in out_of_scope_set:
            target_desc = workspace_id_str or "global"
            raise BaseExcept(
                status_code=status.HTTP_403_FORBIDDEN,
                code="MCP_WORKSPACE_SCOPE_FORBIDDEN",
                message=(
                    f"MCP server '{normalized_id}' is not scoped for target workspace "
                    f"'{target_desc}'"
                ),
                retryable=False,
            )
        if not server.enabled:
            raise console_bad_request_error(
                message=f"Requested MCP server '{normalized_id}' is disabled in Console catalog"
            )
        if not is_mcp_server_mountable_for_role(
            server=server,
            read_only_enforced=read_only_enforced,
        ):
            raise BaseExcept(
                status_code=status.HTTP_403_FORBIDDEN,
                code="MCP_WRITE_CAPABLE_FORBIDDEN_FOR_ROLE",
                message=(
                    f"Role '{role.value}' is read-only and cannot mount write_capable "
                    f"MCP server '{normalized_id}' without bridged READ pins"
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
    workspace_id_str: str | None = None,
    force_read_only: bool = False,
    excluded_build_root: str | None = None,
) -> ResolveMcpRoleMountResponse:
    """Enforce 2-stage workspace and role-scope MCP filtering and compute Runner mcpProfileHash.

    Args:
        role: Target execution role (chat or DAG 6-role member).
        servers: Complete registered catalog items ordered by serverId.
        requested_server_ids: Optional explicit requested server ID subset.
        workspace_id_str: Optional target workspace UUID string.
        force_read_only: Optional strict read-only override (e.g. read-only chat turns).
        excluded_build_root: Optional protected root used for Runner executable eligibility.
    Return:
        ResolveMcpRoleMountResponse with permitted servers, out-of-scope IDs, and digest.
    """
    read_only_enforced = force_read_only or (role in READ_ONLY_MCP_ROLES)
    by_id = {item.server_id: item for item in servers}
    in_scope_servers, out_of_scope_ids, out_of_scope_set = _partition_workspace_scope(
        servers=servers,
        workspace_id_str=workspace_id_str,
    )

    if requested_server_ids is not None:
        mounted = _validate_explicit_server_subset(
            role=role,
            workspace_id_str=workspace_id_str,
            read_only_enforced=read_only_enforced,
            requested_server_ids=requested_server_ids,
            by_id=by_id,
            out_of_scope_set=out_of_scope_set,
        )
        mounted_ids = {item.server_id for item in mounted}
        excluded = [
            item.server_id for item in in_scope_servers if item.server_id not in mounted_ids
        ]
    else:
        mounted = []
        excluded = []
        for item in in_scope_servers:
            allowed_access = is_mcp_server_mountable_for_role(
                server=item,
                read_only_enforced=read_only_enforced,
            )
            if item.enabled and allowed_access:
                mounted.append(item)
            else:
                excluded.append(item.server_id)

    runner_ineligible_ids = [
        item.server_id
        for item in mounted
        if not is_runner_sync_eligible_server(
            server=item,
            excluded_build_root=excluded_build_root,
        )
    ]
    mounted = [item for item in mounted if item.server_id not in runner_ineligible_ids]
    excluded = list(dict.fromkeys([*excluded, *runner_ineligible_ids]))

    profile_hash = compute_mcp_profile_hash(
        scope_label=f"{role.value}:{workspace_id_str or 'global'}",
        servers=mounted,
    )
    result = ResolveMcpRoleMountResponse(
        role=role,
        workspaceId=workspace_id_str,
        readOnlyEnforced=read_only_enforced,
        mountedServers=mounted,
        outOfScopeServerIds=out_of_scope_ids,
        excludedServerIds=excluded,
        mcpProfileHash=profile_hash,
    )
    return result


async def resolve_chat_runner_mcp_mount(
    *,
    session: AsyncSession,
    workspace_id: str | None,
    approval_mode: ConsoleChatApprovalModeEnum,
    configured_cli_paths: dict[str, str] | None = None,
) -> tuple[str | None, RunnerMcpMountPolicyWireDict, RunnerCliConfigWireDict]:
    """Resolve workspace- and approval-scoped MCP mount policy and Runner sync payload for chat.

    Args:
        session: Open async console database session.
        workspace_id: Optional target workspace identifier from ConsoleChatRequest.
        approval_mode: Chat execution approval mode governing read-only MCP confinement.
        configured_cli_paths: Optional persisted CLI binary overrides loaded during DB read phase.
    Return:
        Tuple ``(mcp_profile_hash, mcp_mount_policy, runner_sync_body)`` with an explicit
        ``RunnerMcpMountPolicyWireDict`` even when no enabled sync-eligible servers exist.
    """
    excluded_build_root = await load_stored_excluded_build_root(session=session)
    servers = await load_ordered_mcp_servers(session=session)
    sync_eligible = [
        item
        for item in servers
        if is_runner_sync_eligible_server(server=item, excluded_build_root=excluded_build_root)
    ][: int(ConsoleMcpRegistryBudgetEnum.RUNNER_MAX_MCP_SERVERS)]
    runner_mcp_payload = build_runner_mcp_servers_payload(
        servers=sync_eligible,
        excluded_build_root=excluded_build_root,
    )
    runner_sync_body = build_runner_cli_config_body(
        configured=configured_cli_paths if configured_cli_paths is not None else {},
        excluded_build_root=excluded_build_root,
        mcp_servers=runner_mcp_payload,
    )
    require_read_only = approval_mode == ConsoleChatApprovalModeEnum.READ_ONLY
    if not any(item.enabled for item in sync_eligible):
        empty_policy = RunnerMcpMountPolicyWireDict(
            server_ids=[],
            require_read_only_mcp=require_read_only,
        )
        empty_result: tuple[
            str | None,
            RunnerMcpMountPolicyWireDict,
            RunnerCliConfigWireDict,
        ] = (None, empty_policy, runner_sync_body)
        return empty_result
    raw_ws_str = parse_optional_workspace_uuid_str(workspace_id=workspace_id)
    ws_str = await resolve_canonical_mcp_workspace_id(session=session, workspace_id=raw_ws_str)
    resolved = resolve_role_mcp_mount(
        role=McpRoleScopeTargetEnum.CHAT,
        servers=sync_eligible,
        requested_server_ids=None,
        workspace_id_str=ws_str,
        force_read_only=require_read_only,
        excluded_build_root=excluded_build_root,
    )
    server_ids_wire: list[JsonValue] = [item.server_id for item in resolved.mounted_servers]
    policy = RunnerMcpMountPolicyWireDict(
        server_ids=server_ids_wire,
        require_read_only_mcp=require_read_only,
    )
    result = (resolved.mcp_profile_hash, policy, runner_sync_body)
    return result
