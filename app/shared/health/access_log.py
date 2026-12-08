"""Suppress routine 200 Uvicorn access records for health and background polling endpoints."""

import logging
from typing import override

from fastapi import status

_SUPPRESSED_POLLING_PATHS: tuple[str, ...] = (
    "/health",
    "/healthz",
    "/health/live",
    "/health/ready",
    "/health/heartbeat",
    "/diagnostics/console/broker",
    "/diagnostics/console/cli/quotas",
    "/diagnostics/console/schedule-runs/pending",
    "/v1/discussion-completions",
)


class HealthAccessLogFilter(logging.Filter):
    """Suppress routine 200 polling access logs while keeping errors and business routes visible."""

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        """Filter Uvicorn's positional access record using method, path, and status code.

        Args:
            record: Uvicorn access log record.
        Return:
            Whether the record should be emitted.
        """
        args = record.args
        emit = True
        if not isinstance(args, tuple) or len(args) != 5:
            return emit
        _, method, target, _, status_code = args
        emit = not (
            method in ("GET", "HEAD")
            and isinstance(target, str)
            and target.partition("?")[0] in _SUPPRESSED_POLLING_PATHS
            and isinstance(status_code, int)
            and status_code == status.HTTP_200_OK
        )
        return emit
