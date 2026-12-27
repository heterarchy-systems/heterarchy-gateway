"""Closed wire dictionaries owned by the corresponding internal DTOs."""

from typing import Literal
from uuid import UUID

from pydantic import JsonValue
from typing_extensions import TypedDict

from app.forge.schema.types.forge_types import Int64
from app.shared.ingredient_element.forge.forge_enums import (
    ForgeErrorCodeEnum,
    ForgeLocationRemovalModeKindEnum,
    ForgeReadbackKindEnum,
)


class ForgeCommandEnvelopeDict(TypedDict, total=True, closed=True):
    """Serialized versioned Forge request envelope."""

    forge_api: int
    request_id: str
    op: str
    payload: JsonValue


class ForgeLocationRemovalReadbackDict(TypedDict, total=True, closed=True):
    """Readback hint of an unconfirmed location.remove; the last two fields are always null."""

    kind: Literal[ForgeReadbackKindEnum.LOCATION_REMOVAL]
    location_id: UUID
    expected_revision: Int64
    mode: Literal[ForgeLocationRemovalModeKindEnum.LIST_ONLY]
    expected_root_fingerprint: None
    expected_state: None


class ForgeWorkspaceRegistrationReadbackDict(TypedDict, total=True, closed=True):
    """Readback hint of an unconfirmed workspace.register."""

    kind: Literal[ForgeReadbackKindEnum.WORKSPACE_REGISTRATION]
    locator: str
    proposed_workspace_id: UUID
    expected_root_fingerprint: str


type ForgeReadbackDict = ForgeLocationRemovalReadbackDict | ForgeWorkspaceRegistrationReadbackDict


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
