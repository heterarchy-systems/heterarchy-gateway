"""Typed FastAPI response metadata and HTTP status predicates shared by route families."""

from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass
from types import UnionType

import httpx
from fastapi import status
from pydantic import BaseModel
from typing_extensions import TypedDict

from app.shared.ingredient_element.gateway.sse_enums import SseMediaTypeEnum
from app.shared.types.base_types import JsonObject

type ResponseModel = type[BaseModel] | UnionType
type SseAsgiMessageValue = str | int | bool | bytes | list[tuple[bytes, bytes]]
type SseAsgiMessage = MutableMapping[str, SseAsgiMessageValue]
type SseAsgiSend = Callable[[SseAsgiMessage], Awaitable[None]]

_BUSY_HTTP_STATUSES: tuple[int, int] = (
    status.HTTP_429_TOO_MANY_REQUESTS,
    status.HTTP_503_SERVICE_UNAVAILABLE,
)


def is_http_2xx_success(*, status_code: int) -> bool:
    """Return whether ``status_code`` falls in the HTTP 2xx success range.

    Args:
        status_code: Observed HTTP status code integer.
    Return:
        True when ``status_code`` is at least 200 and below 300.
    """
    result = status.HTTP_200_OK <= status_code < status.HTTP_300_MULTIPLE_CHOICES
    return result


def is_http_error_status(*, status_code: int) -> bool:
    """Return whether ``status_code`` represents a 4xx or 5xx HTTP error.

    Args:
        status_code: Observed HTTP status code integer.
    Return:
        True when ``status_code`` is 400 or higher.
    """
    result = status_code >= status.HTTP_400_BAD_REQUEST
    return result


def is_http_busy_status(*, status_code: int) -> bool:
    """Return whether ``status_code`` indicates transient upstream backoff or saturation.

    Args:
        status_code: Observed HTTP status code integer.
    Return:
        True for HTTP 429 Too Many Requests or HTTP 503 Service Unavailable.
    """
    result = status_code in _BUSY_HTTP_STATUSES
    return result


async def read_response_prefix(*, response: httpx.Response, max_bytes: int) -> bytes:
    """Read at most ``max_bytes`` of an open streaming response.

    Args:
        response: Open streaming HTTP response owned by the caller.
        max_bytes: Largest body prefix to buffer.
    Return:
        Body prefix of at most ``max_bytes`` bytes.
    """
    prefix = bytearray()
    async for chunk in response.aiter_bytes():
        prefix.extend(chunk[: max_bytes - len(prefix)])
        if len(prefix) >= max_bytes:
            break
    result = bytes(prefix)
    return result


class ModelResponseMetadata(TypedDict, total=True, closed=True):
    """FastAPI response metadata carrying one schema model or model union."""

    model: ResponseModel


class ContentResponseMetadata(TypedDict, total=True, closed=True):
    """FastAPI response metadata carrying a custom documented content schema."""

    description: str
    content: JsonObject


type ResponseMetadataValue = ResponseModel | str | JsonObject
type ResponseModels = dict[int | str, dict[str, ResponseMetadataValue]]
type ResponseDefinition = ResponseModelDefinition | ContentResponseDefinition


@dataclass(frozen=True, slots=True, kw_only=True)
class ResponseModelDefinition:
    """One documented HTTP response status and its Pydantic model."""

    status_code: int | str
    model: ResponseModel

    def to_dict(self) -> ModelResponseMetadata:
        """Build FastAPI's typed model metadata shape.

        Args:
            None.
        Return:
            Closed FastAPI model response metadata.
        """
        result = ModelResponseMetadata(model=self.model)
        return result


@dataclass(frozen=True, slots=True, kw_only=True)
class ContentResponseDefinition:
    """One documented HTTP response status with explicit OpenAPI content."""

    status_code: int | str
    description: str
    content: JsonObject

    def to_dict(self) -> ContentResponseMetadata:
        """Build FastAPI's typed custom-content metadata shape.

        Args:
            None.
        Return:
            Closed FastAPI description and content metadata.
        """
        result = ContentResponseMetadata(
            description=self.description,
            content=self.content,
        )
        return result


def build_response_models(
    definitions: tuple[ResponseDefinition, ...],
) -> ResponseModels:
    """Build a FastAPI response map from closed typed response definitions.

    Args:
        definitions: Distinct status definitions for one route family.
    Return:
        Status-keyed FastAPI response metadata.
    """
    result: ResponseModels = {}
    for definition in definitions:
        metadata = dict(definition.to_dict())
        result[definition.status_code] = metadata
    return result


def merge_response_models(*maps: ResponseModels) -> ResponseModels:
    """Merge multiple FastAPI response metadata maps in left-to-right order.

    Args:
        maps: Ordered ResponseModels mappings to combine.
    Return:
        Combined ResponseModels dictionary with later maps overriding matching keys.
    """
    merged: ResponseModels = {}
    for mapping in maps:
        merged.update(mapping)
    result = merged
    return result


def build_sse_stream_responses(
    *,
    description: str,
    error_responses: ResponseModels,
) -> ResponseModels:
    """Build OpenAPI response metadata for a 200 text/event-stream route and its error map.

    Args:
        description: OpenAPI description for the 200 SSE response.
        error_responses: Pre-stream error response metadata map.
    Return:
        Combined FastAPI response metadata including 200 text/event-stream.
    """
    stream_ok = build_response_models(
        definitions=(
            ContentResponseDefinition(
                status_code=status.HTTP_200_OK,
                description=description,
                content={
                    SseMediaTypeEnum.EVENT_STREAM.value: {"schema": {"type": "string"}},
                },
            ),
        )
    )
    result = merge_response_models(error_responses, stream_ok)
    return result
