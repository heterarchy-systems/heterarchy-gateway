"""Closed wire dictionaries owned by the corresponding internal DTOs."""

from typing_extensions import TypedDict

from app.shared.ingredient_element.orchestration.realtime_enums import (
    RealtimeResyncUnitReasonEnum,
)


class OrchestrationRealtimeEventDict(TypedDict, total=True, closed=True):
    """Exact seven-field source event body."""

    epoch: int
    sequence: int
    kind: str
    resourceId: str
    resourceRevision: int
    workspaceId: str | None
    occurredAtMs: int


class RealtimeLagDetailsDict(TypedDict, total=True, closed=True):
    """Lag count nested under the source's external enum tag."""

    missedEvents: int


class RealtimeLagReasonDict(TypedDict, total=True, closed=True):
    """Externally tagged source lag reason."""

    lag: RealtimeLagDetailsDict


type OrchestrationRealtimeResyncReasonDict = RealtimeLagReasonDict | RealtimeResyncUnitReasonEnum


class OrchestrationResyncNoticeDict(TypedDict, total=True, closed=True):
    """Exact source terminal resync data body."""

    reason: OrchestrationRealtimeResyncReasonDict
    currentEpoch: int
    lastDeliveredSequence: int
