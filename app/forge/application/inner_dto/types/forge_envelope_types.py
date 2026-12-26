"""Closed wire dictionaries owned by the corresponding internal DTOs."""

from typing import Literal
from uuid import UUID

from pydantic import JsonValue
from typing_extensions import TypedDict

from app.forge.schema.types.forge_types import Int64
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeErrorCodeEnum,
    ForgeReadbackKindEnum,
)


class ForgeLocatorDict(TypedDict, total=True, closed=True):
    """Serialized Source locator fields."""

    location_id: str
    expected_revision: Int64
    relative_root: str


class ForgeWorkspaceScopeDict(TypedDict, total=True, closed=True):
    """Serialized resolved Workspace scope."""

    workspace_id: str
    workspace_revision: Int64
    locator: ForgeLocatorDict


class ForgeTrustedStdioPrincipalDict(TypedDict, total=True, closed=True):
    """Serialized trusted_stdio principal omitting token_id and grant_id."""

    kind: Literal["trusted_stdio"]


class ForgeDirectTokenPrincipalDict(TypedDict, total=True, closed=True):
    """Serialized direct_token principal carrying only token_id."""

    kind: Literal["direct_token"]
    token_id: str


class ForgeOAuthGrantPrincipalDict(TypedDict, total=True, closed=True):
    """Serialized oauth_grant principal carrying only grant_id."""

    kind: Literal["oauth_grant"]
    grant_id: str


type ForgePrincipalDict = (
    ForgeTrustedStdioPrincipalDict | ForgeDirectTokenPrincipalDict | ForgeOAuthGrantPrincipalDict
)


class ForgeSessionActorDict(TypedDict, total=True, closed=True):
    """Serialized caller session, principal, and Workspace identity."""

    session_id: str
    principal: ForgePrincipalDict
    workspace_id: str


class ForgeCommandEnvelopeDict(TypedDict, total=True, closed=True):
    """Serialized versioned Forge request envelope."""

    forge_api: int
    request_id: str
    op: str
    payload: JsonValue


class ForgeDagRunWorkspaceReadbackDict(TypedDict, total=True, closed=True):
    """Readback identity for DAG-run workspace operations."""

    kind: Literal[ForgeReadbackKindEnum.DAG_RUN_WORKSPACE]
    workspace_id: UUID
    dag_run_id: UUID
    member_id: UUID


class ForgeDagRunSettlementReadbackDict(TypedDict, total=True, closed=True):
    """Readback identity for DAG-run settlement operations."""

    kind: Literal[ForgeReadbackKindEnum.DAG_RUN_SETTLEMENT]
    workspace_id: UUID
    dag_run_id: UUID
    settlement_id: UUID


type ForgeReadbackDict = ForgeDagRunWorkspaceReadbackDict | ForgeDagRunSettlementReadbackDict


class ForgeWireErrorDict(TypedDict, total=True, closed=True):
    """Sanitized upstream Forge failure body."""

    code: ForgeErrorCodeEnum
    message: str
    category: str
    retryable: bool
    recovery_action: str
    recovery_hint: str
    readback: ForgeReadbackDict | None


class ForgeSuccessEnvelopeDict[ResultDictT](TypedDict, total=True, closed=True):
    """Serialized successful Forge reply envelope."""

    forge_api: int
    request_id: UUID
    ok: Literal[True]
    result: ResultDictT


class ForgeFailureEnvelopeDict(TypedDict, total=True, closed=True):
    """Serialized failed Forge reply envelope."""

    forge_api: int
    request_id: UUID
    ok: Literal[False]
    error: ForgeWireErrorDict


type ForgeCommandResponseDict[ResultDictT] = (
    ForgeSuccessEnvelopeDict[ResultDictT] | ForgeFailureEnvelopeDict
)


class ForgeCommandOutcomeDict[ResultDictT](TypedDict, total=True, closed=True):
    """Validated upstream response body and status retained for the HTTP route."""

    status_code: int
    response: ForgeCommandResponseDict[ResultDictT]


type ForgeErrorReadbackDict = ForgeReadbackDict


type ForgeErrorDtoDict = ForgeWireErrorDict
