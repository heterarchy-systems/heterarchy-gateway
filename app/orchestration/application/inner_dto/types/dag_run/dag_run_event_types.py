"""Closed wire dictionaries owned by the corresponding internal DAG-run event DTOs."""

from __future__ import annotations

from typing import NotRequired
from uuid import UUID

from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.types.dag_run.dag_run_state_types import (
    DagRunConvergenceGateDict,
    DagRunDict,
    DagRunEventDict,
)
from app.orchestration.schema.types.orchestration_types import UInt32, UInt64


class PostDagRunEventRequestDict(TypedDict, total=True, closed=True):
    """Source-shaped DAG-run event request with omitted optional keys."""

    eventId: str
    authorMemberId: NotRequired[str]
    body: str


class CreateDagRunPanelRequestDict(TypedDict, total=True, closed=True):
    """Source-shaped verification panel request."""

    requestId: str
    authorMemberIds: list[str]
    verifierMemberIds: list[str]
    requiredQuorum: UInt32


class RecordDagRunVerdictRequestDict(TypedDict, total=True, closed=True):
    """Source-shaped verdict request with an omitted absent panel ID."""

    requestId: str
    panelId: NotRequired[str]
    verifierMemberId: str
    outcome: str
    reviewedDiffDigestHex: str
    rationale: str


class ConvergeDagRunRequestDict(TypedDict, total=True, closed=True):
    """Source-shaped convergence request."""

    requestId: str
    convergedCommitOid: str
    convergedTreeBlake3Hex: str
    convergedDiffDigestHex: str
    targetState: NotRequired[str]
    stageCandidateOnly: bool


class SettleDagRunRequestDict(TypedDict, total=True, closed=True):
    """Source-shaped settlement request."""

    requestId: str


class AbortDagRunRequestDict(TypedDict, total=True, closed=True):
    """Explicit empty DAG-run abort request body."""


class PostDagRunEventResponseDict(TypedDict, total=True, closed=True):
    """Typed event post outcome."""

    event: DagRunEventDict
    wokenMemberIds: list[UUID]
    coalescedWakeMemberIds: list[UUID]
    replayed: bool


class DagRunEventsPageResponseDict(TypedDict, total=True, closed=True):
    """Typed incremental DAG-run events page."""

    events: list[DagRunEventDict]
    nextAfterSeq: UInt64 | None
    hasMore: bool


class ConvergeDagRunResponseDict(TypedDict, total=True, closed=True):
    """Typed convergence or settlement outcome."""

    run: DagRunDict
    settled: bool
    gate: DagRunConvergenceGateDict | None
