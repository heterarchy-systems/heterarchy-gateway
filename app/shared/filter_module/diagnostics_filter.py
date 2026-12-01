"""Query filter schemas for Gateway diagnostics endpoints."""

from typing import Annotated

from pydantic import Field

from app.shared.filter_module.base_filter import BaseFilter
from app.shared.ingredient_element.gateway.request_trace_enums import DiagnosticsBudgetEnum


class DaemonLogsFilter(BaseFilter):
    """Bounded tail-line query filter for GET /diagnostics/daemon-logs."""

    tail_lines: Annotated[
        int,
        Field(
            alias="tailLines",
            description="Maximum trailing log lines to read per daemon file.",
            ge=1,
            le=int(DiagnosticsBudgetEnum.MAX_TAIL_LINES),
        ),
    ] = int(DiagnosticsBudgetEnum.DEFAULT_TAIL_LINES)
