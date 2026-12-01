"""Base input model for console hub and OAuth/MCP client payloads."""

from pydantic import BaseModel, ConfigDict


class ConsoleInputModel(BaseModel):
    """Lenient, immutable input base for console and OAuth/MCP client payloads.

    External OAuth/MCP clients and the console page send optional fields and vendor
    extensions, so these inputs ignore unknown keys and allow documented defaults while
    every response still uses the strict schema base.
    """

    model_config = ConfigDict(extra="ignore", frozen=True)
