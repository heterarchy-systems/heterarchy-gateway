"""Closed wire dictionaries owned by the corresponding internal DTOs."""

from typing import Literal
from uuid import UUID

from pydantic import JsonValue
from typing_extensions import TypedDict

from app.shared.ingredient_element.forge.forge_enums import (
    ForgeErrorCodeEnum,
)


class ForgeCommandEnvelopeDict(TypedDict, total=True, closed=True):
    """Serialized versioned Forge request envelope."""

    forge_api: int
    request_id: str
    op: str
    payload: JsonValue


class ForgeWireErrorDict(TypedDict, total=True, closed=True):
    """Sanitized upstream Forge failure body."""

    code: ForgeErrorCodeEnum
    message: str
    category: str
    retryable: bool
    recovery_action: str
    recovery_hint: str
    readback: None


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
