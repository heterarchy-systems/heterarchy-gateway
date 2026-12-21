"""Wire-safe type aliases for R2 unified MCP catalog schemas."""

from functools import partial
from typing import Annotated

from pydantic import BeforeValidator

from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    McpAccessClassEnum,
    McpDiagnosticProbeStatusEnum,
    McpDiscoverySourceEnum,
    McpRegistryTransportEnum,
    McpRoleScopeTargetEnum,
    McpScopeEnum,
)
from app.shared.types.wire_scalar_types import parse_wire_enum

type WireMcpRegistryTransport = Annotated[
    McpRegistryTransportEnum,
    BeforeValidator(partial(parse_wire_enum, McpRegistryTransportEnum)),
]

type WireMcpAccessClass = Annotated[
    McpAccessClassEnum,
    BeforeValidator(partial(parse_wire_enum, McpAccessClassEnum)),
]

type WireMcpRoleScopeTarget = Annotated[
    McpRoleScopeTargetEnum,
    BeforeValidator(partial(parse_wire_enum, McpRoleScopeTargetEnum)),
]

type WireMcpScope = Annotated[
    McpScopeEnum,
    BeforeValidator(partial(parse_wire_enum, McpScopeEnum)),
]

type WireMcpDiscoverySource = Annotated[
    McpDiscoverySourceEnum,
    BeforeValidator(partial(parse_wire_enum, McpDiscoverySourceEnum)),
]

type WireMcpDiagnosticProbeStatus = Annotated[
    McpDiagnosticProbeStatusEnum,
    BeforeValidator(partial(parse_wire_enum, McpDiagnosticProbeStatusEnum)),
]
