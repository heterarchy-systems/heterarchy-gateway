"""Canonical workspace ID resolution, role mountability, and Runner probe-and-pin sync."""

from collections.abc import Sequence

from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.database.console_hub_orm import ConsoleProjectORM
from app.console.database.console_mcp_registry_orm import ConsoleMcpServerORM
from app.console.exceptions.console_exceptions import (
    console_bad_request_error,
    console_service_unavailable_error,
)
from app.console.schema.mcp_registry.console_mcp_registry_schema import (
    ConsoleMcpServerItem,
    McpPinnedToolSchema,
    mcp_pin_set_rejection_reason,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.base_calling import UpstreamExchangePolicy
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    McpAccessClassEnum,
    McpRegistryTransportEnum,
    McpToolAccessEnum,
)
from app.shared.types.base_types import JsonValue
from app.shared.types.http_types import is_http_2xx_success

_PROBE_RESPONSE_MAX_BYTES = 1_048_576
_PROBE_TIMEOUT_SECONDS = 30.0


class _AutoPinEligibility(StrictSchemaModel):
    """Required-field state snapshot compared for automatic MCP probe-and-pin eligibility."""

    sync_applied: bool
    pinned_tools_supplied: bool
    enabled: bool
    has_existing_pins: bool
    is_https_endpoint: bool


_AUTO_PIN_ELIGIBLE = _AutoPinEligibility(
    sync_applied=True,
    pinned_tools_supplied=False,
    enabled=True,
    has_existing_pins=False,
    is_https_endpoint=False,
)


def is_https_mcp_url(*, transport: str, url: str | None) -> bool:
    """Return True when an MCP endpoint uses direct remote HTTPS transport.

    Args:
        transport: Persisted or wire MCP transport value.
        url: Optional HTTP(S) MCP endpoint URL.
    Return:
        True when transport is ``streamable_http`` targeting ``https://``.
    """
    return (
        transport == McpRegistryTransportEnum.STREAMABLE_HTTP.value
        and url is not None
        and url.strip().lower().startswith("https://")
    )


def is_https_mcp_server(*, server: ConsoleMcpServerItem) -> bool:
    """Return True when a catalog server item uses direct remote HTTPS transport.

    Args:
        server: Catalog MCP server item.
    Return:
        True for ``https://`` ``streamable_http`` servers.
    """
    return is_https_mcp_url(transport=str(server.transport), url=server.url)


def is_bridged_mcp_server(*, server: ConsoleMcpServerItem) -> bool:
    """Return True when Runner proxies this server through ``RunnerMcpHub``.

    Args:
        server: Catalog MCP server item.
    Return:
        True for ``stdio`` and loopback ``http://`` servers.
    """
    return not is_https_mcp_server(server=server)


def contains_read_pinned_tool(*, server: ConsoleMcpServerItem) -> bool:
    """Return True when at least one tool pin on ``server`` grants READ access.

    Args:
        server: Catalog MCP server item.
    Return:
        True when ``pinned_tools`` contains at least one ``READ`` entry.
    """
    return any(pin.access == McpToolAccessEnum.READ.value for pin in server.pinned_tools)


def is_mcp_server_mountable_for_role(
    *,
    server: ConsoleMcpServerItem,
    read_only_enforced: bool,
) -> bool:
    """Mirror Runner's single mountability rule across Gateway resolvers.

    Read-only roles allow ``read_only`` servers as well as bridged (non-HTTPS)
    ``write_capable`` servers carrying at least one reviewed ``READ`` pin.

    Args:
        server: Catalog MCP server item.
        read_only_enforced: True when the executing role forbids write tools.
    Return:
        True when this server may be mounted for the role.
    """
    return (
        not read_only_enforced
        or server.access_class == McpAccessClassEnum.READ_ONLY.value
        or (is_bridged_mcp_server(server=server) and contains_read_pinned_tool(server=server))
    )


async def resolve_canonical_mcp_workspace_id(
    *,
    session: AsyncSession,
    workspace_id: str | None,
) -> str | None:
    """Map either ``project_id`` or ``adopted_workspace_id`` to one canonical lowercase UUID.

    Args:
        session: Open async console database session.
        workspace_id: Optional raw project or workspace identifier string.
    Return:
        Canonical lowercase ``adopted_workspace_id or project_id``, or None when blank.
    """
    if workspace_id is None:
        return None
    cleaned = workspace_id.strip().lower()
    if not cleaned:
        return None
    rows = (
        await session.execute(
            select(ConsoleProjectORM.project_id, ConsoleProjectORM.adopted_workspace_id).where(
                or_(
                    func.lower(ConsoleProjectORM.project_id) == cleaned,
                    func.lower(ConsoleProjectORM.adopted_workspace_id) == cleaned,
                )
            )
        )
    ).all()
    for project_id, adopted_workspace_id in rows:
        canonical = (adopted_workspace_id or project_id).strip().lower()
        if canonical:
            return canonical
    return cleaned


async def canonicalize_mcp_workspace_ids(
    *,
    session: AsyncSession,
    workspace_ids: Sequence[str],
) -> list[str]:
    """Canonicalize and deduplicate workspace bindings preserving first-seen order.

    Args:
        session: Open async console database session.
        workspace_ids: Raw project or workspace UUID strings from registration input.
    Return:
        Deduplicated list of lowercase canonical workspace IDs.
    """
    canonicalized: list[str] = []
    seen: set[str] = set()
    for raw_id in workspace_ids:
        resolved = await resolve_canonical_mcp_workspace_id(session=session, workspace_id=raw_id)
        if resolved is not None and resolved not in seen:
            seen.add(resolved)
            canonicalized.append(resolved)
    return canonicalized


def _extract_existing_pin_access_map(
    *,
    existing_pins: Sequence[dict[str, str]],
) -> dict[str, str]:
    """Build a tool-name-to-access mapping from persisted pin rows.

    Args:
        existing_pins: Persisted ``pinned_tools_json`` list on ``ConsoleMcpServerORM``.
    Return:
        Dictionary mapping exact tool names to ``READ`` or ``WRITE``.
    """
    access_map: dict[str, str] = {}
    for entry in existing_pins:
        name = entry.get("tool_name")
        access = entry.get("access")
        if name and access in {McpToolAccessEnum.READ.value, McpToolAccessEnum.WRITE.value}:
            access_map[name] = access
    return access_map


def _parse_probed_tool_pins(
    *,
    tool_schemas_raw: JsonValue,
    access_class: str,
    existing_access_map: dict[str, str],
    preserve_existing_access: bool,
) -> list[McpPinnedToolSchema]:
    """Convert Runner ``probe.tool_schemas`` into validated ``McpPinnedToolSchema`` entries.

    - ``read_only`` servers keep only tools classified ``READ`` (never storing ``WRITE`` pins).
    - ``write_capable`` servers default new tools to ``WRITE`` (strict F5 fail-closed) and
      preserve operator-reviewed ``READ``/``WRITE`` decisions when ``preserve_existing_access``
      is True.

    Args:
        tool_schemas_raw: Unvalidated JSON value from Runner probe response ``tool_schemas``.
        access_class: Server ``access_class`` (``read_only`` or ``write_capable``).
        existing_access_map: Prior operator-assigned tool access decisions.
        preserve_existing_access: Keep prior access level per matching tool name.
    Return:
        Validated list of ``McpPinnedToolSchema`` entries.
    """
    if not isinstance(tool_schemas_raw, list):
        return []
    is_read_only = access_class == McpAccessClassEnum.READ_ONLY.value
    pins: list[McpPinnedToolSchema] = []
    seen_names: set[str] = set()
    for item in tool_schemas_raw:
        if not isinstance(item, dict):
            continue
        raw_name = item.get("tool_name")
        raw_hash = item.get("input_schema_hash")
        raw_suggested = item.get("suggested_access")
        if not isinstance(raw_name, str) or not isinstance(raw_hash, str):
            continue
        if raw_name in seen_names:
            continue
        resolved_access: McpToolAccessEnum
        if is_read_only:
            if raw_suggested != McpToolAccessEnum.READ.value:
                continue
            resolved_access = McpToolAccessEnum.READ
        elif preserve_existing_access and existing_access_map.get(raw_name) == (
            McpToolAccessEnum.READ.value
        ):
            resolved_access = McpToolAccessEnum.READ
        elif preserve_existing_access and existing_access_map.get(raw_name) == (
            McpToolAccessEnum.WRITE.value
        ):
            resolved_access = McpToolAccessEnum.WRITE
        elif raw_suggested == McpToolAccessEnum.READ.value:
            resolved_access = McpToolAccessEnum.READ
        else:
            resolved_access = McpToolAccessEnum.WRITE
        try:
            pin = McpPinnedToolSchema(
                toolName=raw_name,
                inputSchemaHash=raw_hash,
                access="READ" if resolved_access is McpToolAccessEnum.READ else "WRITE",
            )
        except ValidationError:
            continue
        seen_names.add(raw_name)
        pins.append(pin)
    return pins


async def auto_probe_and_persist_mcp_pins(
    *,
    session: AsyncSession,
    runner_calling: RunnerCalling,
    server_id: str,
    preserve_existing_access: bool,
) -> bool:
    """Probe one enabled bridged server via Runner and persist validated tool pins.

    Args:
        session: Open async console database session.
        runner_calling: Pooled heterarchy-runner caller.
        server_id: Canonical MCP server slug already synced into Runner.
        preserve_existing_access: Preserve existing per-tool READ/WRITE overrides on re-probe.
    Return:
        True when pins were persisted from a healthy Runner probe, False otherwise.
    """
    row = await session.get(ConsoleMcpServerORM, server_id)
    if row is None or not row.enabled:
        return False
    if is_https_mcp_url(transport=row.transport, url=row.url):
        return False
    exchange = await runner_calling.execute_json_exchange(
        method="POST",
        path=f"/v1/mcp/servers/{server_id}/probe",
        policy=UpstreamExchangePolicy(
            max_response_bytes=_PROBE_RESPONSE_MAX_BYTES,
            max_request_bytes=None,
            timeout_seconds=_PROBE_TIMEOUT_SECONDS,
            unbounded_read_timeout=False,
        ),
    )
    if not is_http_2xx_success(status_code=exchange.status_code):
        return False
    payload = exchange.payload
    if not isinstance(payload, dict) or payload.get("healthy") is not True:
        return False
    existing_access_map = _extract_existing_pin_access_map(existing_pins=row.pinned_tools_json)
    pins = _parse_probed_tool_pins(
        tool_schemas_raw=payload.get("tool_schemas"),
        access_class=row.access_class,
        existing_access_map=existing_access_map,
        preserve_existing_access=preserve_existing_access,
    )
    if not pins:
        return False
    if row.access_class not in {item.value for item in McpAccessClassEnum}:
        return False
    if row.transport not in {item.value for item in McpRegistryTransportEnum}:
        return False
    if (
        mcp_pin_set_rejection_reason(
            access_class=McpAccessClassEnum(row.access_class),
            transport=McpRegistryTransportEnum(row.transport),
            url=row.url,
            pinned_tools=pins,
        )
        is not None
    ):
        return False
    row.pinned_tools_json = [
        {
            "tool_name": pin.tool_name,
            "input_schema_hash": pin.input_schema_hash,
            "access": str(pin.access),
        }
        for pin in pins
    ]
    row.updated_at_ms = now_epoch_ms()
    await session.commit()
    return True


def require_scannable_bridged_mcp_row(
    *,
    server_id: str,
    row: ConsoleMcpServerORM | None,
) -> str | None:
    """Return an error message if ``row`` cannot be probed for pins, else None.

    Args:
        server_id: Validated canonical MCP server slug.
        row: Loaded ORM row or None when unregistered.
    Return:
        Human-readable rejection reason, or None when eligible for scanning.
    """
    if row is None:
        return f"MCP server '{server_id}' is not registered"
    if not row.enabled:
        return f"MCP server '{server_id}' must be enabled before scanning tools"
    if is_https_mcp_url(transport=row.transport, url=row.url):
        return "Runner cannot probe or enforce pinned tools over remote HTTPS MCP endpoints"
    return None


def should_auto_pin_after_upsert(
    *,
    sync_applied: bool,
    pinned_tools_supplied: bool,
    saved_row: ConsoleMcpServerORM | None,
) -> bool:
    """Return True when upsert should immediately probe and persist initial pins.

    Args:
        sync_applied: True when Runner confirmed the latest catalog snapshot.
        pinned_tools_supplied: True when the caller submitted explicit ``pinnedTools``.
        saved_row: Committed ``ConsoleMcpServerORM`` row.
    Return:
        True only for enabled, unpinned, bridged servers after Runner sync.
    """
    if saved_row is None:
        return False
    observed = _AutoPinEligibility(
        sync_applied=sync_applied,
        pinned_tools_supplied=pinned_tools_supplied,
        enabled=saved_row.enabled,
        has_existing_pins=bool(saved_row.pinned_tools_json),
        is_https_endpoint=is_https_mcp_url(transport=saved_row.transport, url=saved_row.url),
    )
    return observed == _AUTO_PIN_ELIGIBLE


async def require_scannable_bridged_mcp_server(
    *,
    session: AsyncSession,
    server_id: str,
) -> None:
    """Verify ``server_id`` is registered, enabled, and uses bridged transport.

    Args:
        session: Open async console database session.
        server_id: Validated canonical MCP server slug.
    Return:
        None.
    """
    row = await session.get(ConsoleMcpServerORM, server_id)
    rejection = require_scannable_bridged_mcp_row(server_id=server_id, row=row)
    if rejection is not None:
        raise console_bad_request_error(message=rejection)


async def require_auto_pin_persisted(
    *,
    session: AsyncSession,
    runner_calling: RunnerCalling,
    server_id: str,
    sync_applied: bool,
) -> None:
    """Ensure Runner sync applied and probe-and-pin succeeded for an explicit scan.

    Args:
        session: Open async console database session.
        runner_calling: Pooled heterarchy-runner caller.
        server_id: Validated canonical MCP server slug.
        sync_applied: True when Runner confirmed the pre-scan catalog snapshot.
    Return:
        None.
    """
    if not sync_applied:
        raise console_service_unavailable_error(
            message="Runner MCP configuration could not be synchronized before tool scan"
        )
    if not await auto_probe_and_persist_mcp_pins(
        session=session,
        runner_calling=runner_calling,
        server_id=server_id,
        preserve_existing_access=True,
    ):
        raise console_service_unavailable_error(
            message=f"Runner tool scan did not return valid tools for '{server_id}'"
        )
