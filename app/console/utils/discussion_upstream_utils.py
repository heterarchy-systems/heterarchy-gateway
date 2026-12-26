"""Shared Orchestration HTTP exchange policy, error mapping, and strict JSON forwarding."""

from collections.abc import Callable, Mapping

from fastapi import status
from pydantic import ValidationError

from app.console.utils.json_field_utils import as_json_object, optional_non_empty_str
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.base_schema import StrictSchemaModel
from app.shared.exception import OrchestrationExcept
from app.shared.ingredient_element.gateway.console_discussion_enums import DiscussionBudgetEnum
from app.shared.types.base_types import JsonValue
from app.shared.types.upstream_exchange import UpstreamExchangePolicy, UpstreamJsonExchange

type PayloadNormalizer = Callable[[JsonValue], JsonValue]

DISCUSSION_DEFAULT_EXCHANGE_POLICY = UpstreamExchangePolicy(
    max_response_bytes=int(DiscussionBudgetEnum.MAX_EXCHANGE_RESPONSE_BYTES),
    max_request_bytes=int(DiscussionBudgetEnum.MAX_EXCHANGE_REQUEST_BYTES),
    timeout_seconds=float(DiscussionBudgetEnum.EXCHANGE_TIMEOUT_SECONDS),
    unbounded_read_timeout=False,
)

DISCUSSION_SYNTHESIS_EXCHANGE_POLICY = UpstreamExchangePolicy(
    max_response_bytes=int(DiscussionBudgetEnum.MAX_EXCHANGE_RESPONSE_BYTES),
    max_request_bytes=int(DiscussionBudgetEnum.MAX_EXCHANGE_REQUEST_BYTES),
    timeout_seconds=float(DiscussionBudgetEnum.PLAN_OR_ADR_EXCHANGE_TIMEOUT_SECONDS),
    unbounded_read_timeout=False,
)


def upstream_error_from_exchange(*, exchange: UpstreamJsonExchange) -> OrchestrationExcept:
    """Translate an unexpected Orchestration JSON/status failure into OrchestrationExcept.

    Args:
        exchange: Captured upstream HTTP status code and decoded JSON body.
    Return:
        Structured OrchestrationExcept preserving status, code, message, and retryable flag.
    """
    obj = as_json_object(value=exchange.payload) or {}
    code = optional_non_empty_str(value=obj.get("code")) or "ORCHESTRATION_REQUEST_FAILED"
    message = (
        optional_non_empty_str(value=obj.get("message"))
        or optional_non_empty_str(value=obj.get("detail"))
        or f"Orchestration discussion request failed with HTTP {exchange.status_code}"
    )
    raw_retryable = obj.get("retryable")
    retryable = raw_retryable if isinstance(raw_retryable, bool) else False
    result = OrchestrationExcept(
        status_code=exchange.status_code,
        code=code,
        message=message,
        retryable=retryable,
        workspace_id=None,
    )
    return result


def validate_discussion_response_model[SchemaT: StrictSchemaModel](
    *,
    model: type[SchemaT],
    payload: JsonValue,
) -> SchemaT:
    """Validate an Orchestration JSON response against a strict Gateway schema.

    Args:
        model: Target StrictSchemaModel subclass.
        payload: Normalized JSON value returned by Orchestration.
    Return:
        Validated schema model instance.
    """
    try:
        validated = model.model_validate(payload)
    except ValidationError as error:
        summary_parts = [
            f"{'.'.join(str(part) for part in item['loc'])}: {item['type']}"
            for item in error.errors(include_input=False, include_url=False)
        ]
        sanitized = "; ".join(summary_parts) if summary_parts else "schema_validation_failed"
        raise OrchestrationExcept(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="ORCHESTRATION_INVALID_PAYLOAD",
            message=f"Upstream Orchestration returned invalid discussion payload ({sanitized})",
            retryable=False,
            workspace_id=None,
        ) from error
    result = validated
    return result


async def forward_orchestration_json[SchemaT: StrictSchemaModel](
    *,
    calling: OrchestrationCalling,
    method: str,
    path: str,
    model: type[SchemaT],
    expected_statuses: tuple[int, ...],
    policy: UpstreamExchangePolicy = DISCUSSION_DEFAULT_EXCHANGE_POLICY,
    body: Mapping[str, JsonValue] | None,
    params: Mapping[str, str] | None,
    normalizer: PayloadNormalizer | None,
) -> SchemaT:
    """Forward one JSON operation to Orchestration, normalize if needed, and validate strictly.

    Args:
        calling: Request-scoped Orchestration HTTP caller.
        method: Upstream HTTP method.
        path: Upstream Orchestration relative URL path.
        model: Strict response schema class.
        expected_statuses: HTTP status codes considered valid results.
        policy: Exchange byte and timeout limits.
        body: Optional JSON request body.
        params: Optional query string parameters.
        normalizer: Optional backward-compatible payload normalizer before validation.
    Return:
        Validated Pydantic response schema instance.
    """
    exchange = await calling.execute_json_exchange(
        method=method,
        path=path,
        body=body,
        params=params,
        policy=policy,
    )
    if exchange.status_code not in expected_statuses:
        raise upstream_error_from_exchange(exchange=exchange)
    normalized_payload = (
        normalizer(exchange.payload) if normalizer is not None else exchange.payload
    )
    result = validate_discussion_response_model(model=model, payload=normalized_payload)
    return result
