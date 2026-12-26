"""Shared verified Alexandria note upsert and receipt extraction helpers."""

from collections.abc import Mapping

from fastapi import status

from app.console.schema.discussion.console_discussion_schema import DiscussionAdrReceiptSchema
from app.console.utils.json_field_utils import as_json_object, optional_non_empty_str
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_memory_enums import ConsoleMemoryBudgetEnum
from app.shared.types.base_types import JsonValue
from app.shared.types.upstream_exchange import UpstreamJsonExchange


def alexandria_error_from_exchange(*, exchange: UpstreamJsonExchange) -> BaseExcept:
    """Translate an unexpected Alexandria HTTP error into a sanitized BaseExcept.

    Args:
        exchange: Captured upstream HTTP status code and decoded JSON body.
    Return:
        Structured BaseExcept preserving Alexandria status and diagnostic message.
    """
    obj = as_json_object(value=exchange.payload) or {}
    detail = as_json_object(value=obj.get("detail")) or {}
    code = optional_non_empty_str(value=obj.get("code")) or "ALEXANDRIA_REQUEST_FAILED"
    message = (
        optional_non_empty_str(value=obj.get("message"))
        or optional_non_empty_str(value=obj.get("detail"))
        or optional_non_empty_str(value=detail.get("error_code"))
        or f"Alexandria ADR upsert failed with HTTP {exchange.status_code}"
    )
    retryable = exchange.status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR
    result = BaseExcept(
        status_code=exchange.status_code,
        code=code,
        message=message,
        retryable=retryable,
    )
    return result


def extract_alexandria_note_receipt(*, payload: JsonValue) -> DiscussionAdrReceiptSchema:
    """Extract and validate receipt fields from Alexandria ObsidianNoteWriteResponse.

    Args:
        payload: Decoded JSON response from POST /obsidian/notes/update.
    Return:
        Validated DiscussionAdrReceiptSchema recording persisted note metadata.
    """
    root = as_json_object(value=payload)
    note = as_json_object(value=root.get("note")) if root is not None else None
    if note is None:
        raise BaseExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="ALEXANDRIA_INVALID_PAYLOAD",
            message="Alexandria ADR upsert response did not include note metadata",
            retryable=False,
        )
    note_id = optional_non_empty_str(value=note.get("id"))
    note_path = optional_non_empty_str(value=note.get("path"))
    content_hash = optional_non_empty_str(value=note.get("content_hash"))
    wikilink = optional_non_empty_str(value=note.get("wikilink"))
    if note_id is None or note_path is None or content_hash is None or wikilink is None:
        raise BaseExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="ALEXANDRIA_INVALID_PAYLOAD",
            message="Alexandria ADR upsert response omitted required receipt fields",
            retryable=False,
        )
    result = DiscussionAdrReceiptSchema(
        noteId=note_id,
        path=note_path,
        contentHash=content_hash,
        wikilink=wikilink,
        savedAtMs=now_epoch_ms(),
    )
    return result


async def upsert_verified_alexandria_note(
    *,
    alexandria_calling: AlexandriaCalling,
    body: Mapping[str, JsonValue],
    timeout_seconds: float = float(ConsoleMemoryBudgetEnum.ALEXANDRIA_EXCHANGE_TIMEOUT_SECONDS),
    max_response_bytes: int = int(ConsoleMemoryBudgetEnum.ALEXANDRIA_MAX_RESPONSE_BYTES),
) -> DiscussionAdrReceiptSchema:
    """Execute bounded Alexandria note upsert and fail closed unless receipt fields verify.

    Args:
        alexandria_calling: Pooled caller targeting Alexandria HTTP API.
        body: Validated ``ObsidianWriteNoteRequest`` JSON body with ``upsert`` set to true.
        timeout_seconds: Upstream request deadline in seconds.
        max_response_bytes: Maximum accepted response body size in bytes.
    Return:
        Verified DiscussionAdrReceiptSchema with noteId, path, contentHash, and wikilink.
    """
    exchange = await alexandria_calling.upsert_obsidian_note(
        body=body,
        timeout_seconds=timeout_seconds,
        max_response_bytes=max_response_bytes,
    )
    if exchange.status_code not in (status.HTTP_200_OK, status.HTTP_201_CREATED):
        raise alexandria_error_from_exchange(exchange=exchange)
    result = extract_alexandria_note_receipt(payload=exchange.payload)
    return result
