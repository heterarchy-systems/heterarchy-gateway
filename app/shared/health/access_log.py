"""Suppress successful Uvicorn health probe access records."""

import logging
from typing import override

from fastapi import status

_HEALTH_PATHS = ("/healthz", "/health/live", "/health/ready", "/health/heartbeat")


class HealthAccessLogFilter(logging.Filter):
    """Keep errors and other access records visible."""

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        """Filter Uvicorn's positional access record using the request path and status.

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
            and target.partition("?")[0] in _HEALTH_PATHS
            and isinstance(status_code, int)
            and status.HTTP_200_OK <= status_code < status.HTTP_400_BAD_REQUEST
        )
        return emit
