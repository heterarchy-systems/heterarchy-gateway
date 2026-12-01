"""Shared optional-body filter schemas for Forge."""

from typing import Annotated

from pydantic import Field

from app.shared.filter_module.base_filter import BaseFilter
from app.shared.types.wire_scalar_types import WireUUID


class ForgePrincipalOptionalFilter(BaseFilter):
    """Optional principal identifiers omitted from Forge wire JSON when null."""

    token_id: Annotated[
        WireUUID | None,
        Field(description="Optional MCP token UUID."),
    ] = None
    grant_id: Annotated[
        WireUUID | None,
        Field(description="Optional authorization grant UUID."),
    ] = None


class ForgeConvergenceCandidateOptionalFilter(BaseFilter):
    """Optional convergence expectation fields omitted from Forge wire JSON when null."""

    expected_output_commit_oid: Annotated[
        str | None,
        Field(description="Optional expected output Git commit OID."),
    ] = None
    expected_diff_digest: Annotated[
        str | None,
        Field(description="Optional expected candidate diff digest."),
    ] = None
