"""Regression coverage for typed Orchestration exchange and query boundaries."""

import asyncio
from collections.abc import Callable
from uuid import UUID

import httpx
import pytest
from fastapi import status
from pydantic import TypeAdapter
from starlette.datastructures import QueryParams
from typing_extensions import TypedDict

from app.orchestration.application.inner_dto.orchestration_outcome_dto import (
    OrchestrationOutcomeDto,
)
from app.orchestration.application.inner_dto.types.orchestration_outcome_types import (
    OrchestrationBackendErrorDict,
)
from app.orchestration.application.orchestration_command_utils import (
    execute_orchestration_operation,
)
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept
from app.shared.ingredient_element.gateway.upstream_reply_enums import (
    UpstreamReplyKind,
)
from app.shared.types.base_types import JsonValue
from app.shared.utils.query_validation import query_shape_matches

_WORKSPACE_ID = UUID("11111111-1111-4111-8111-111111111111")


class _ProbeResultDict(TypedDict, total=True, closed=True):
    """Small typed operation result for the shared boundary tests."""

    count: int
    enabled: bool


_PROBE_RESULT_ADAPTER: TypeAdapter[_ProbeResultDict] = TypeAdapter(_ProbeResultDict)


def _parse_probe_result(payload: JsonValue) -> _ProbeResultDict:
    """Validate a strict typed result without wrapping it in an application DTO."""
    result = _PROBE_RESULT_ADAPTER.validate_python(payload, strict=True)
    return result


def _json_response_handler(
    status_code: int,
    payload: JsonValue,
) -> Callable[[httpx.Request], httpx.Response]:
    """Build an isolated MockTransport response for one source exchange."""

    def handler(request: httpx.Request) -> httpx.Response:
        result = httpx.Response(status_code, json=payload, request=request)
        return result

    return handler


def _run_operation(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    result_statuses: tuple[int, ...] = (status.HTTP_200_OK,),
    workspace_id: UUID | None,
) -> OrchestrationOutcomeDto[_ProbeResultDict]:
    """Exercise one real caller against a fresh in-memory HTTP transport."""

    async def exercise() -> OrchestrationOutcomeDto[_ProbeResultDict]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            calling = OrchestrationCalling(
                client,
                "https://orchestration.test",
                authorization=None,
                trace=None,
                session_id=None,
            )
            result = await execute_orchestration_operation(
                calling,
                "GET",
                "/probe",
                _parse_probe_result,
                result_statuses=result_statuses,
                workspace_id=workspace_id,
                body=None,
                params=None,
                validate_result_status=None,
            )
            return result

    outcome = asyncio.run(exercise())
    return outcome


def test_orchestration_conflict_can_be_a_domain_result_or_backend_error_fallback() -> None:
    result_payload: JsonValue = {"count": 3, "enabled": False}
    error_payload: JsonValue = {
        "code": "CONFLICT",
        "message": "The revision changed.",
        "retryable": False,
    }
    expected_error: OrchestrationBackendErrorDict = {
        "code": "CONFLICT",
        "message": "The revision changed.",
        "retryable": False,
    }
    cases: dict[
        str,
        tuple[
            JsonValue,
            UpstreamReplyKind,
            _ProbeResultDict | OrchestrationBackendErrorDict,
        ],
    ] = {
        "domain result": (
            result_payload,
            UpstreamReplyKind.RESULT,
            {"count": 3, "enabled": False},
        ),
        "backend error": (error_payload, UpstreamReplyKind.ERROR, expected_error),
    }

    for _case_name, (payload, expected_kind, expected_body) in cases.items():
        outcome = _run_operation(
            _json_response_handler(status.HTTP_409_CONFLICT, payload),
            result_statuses=(status.HTTP_200_OK, status.HTTP_409_CONFLICT),
            workspace_id=None,
        )
        assert outcome.status_code == status.HTTP_409_CONFLICT
        assert outcome.body_kind is expected_kind
        assert outcome.response == expected_body


def test_malformed_or_unexpected_orchestration_replies_become_correlated_502s() -> None:
    cases: dict[str, tuple[int, JsonValue]] = {
        "boolean is not an integer result": (
            status.HTTP_200_OK,
            {"count": True, "enabled": True},
        ),
        "integer is not a boolean result": (
            status.HTTP_200_OK,
            {"count": 4, "enabled": 1},
        ),
        "fraction is not an integer result": (
            status.HTTP_200_OK,
            {"count": 4.5, "enabled": True},
        ),
        "incomplete backend error": (
            status.HTTP_400_BAD_REQUEST,
            {"code": "INVALID_INPUT"},
        ),
        "unexpected accepted response": (
            status.HTTP_202_ACCEPTED,
            {
                "code": "UNKNOWN_OUTCOME",
                "message": "The command outcome is unknown.",
                "retryable": False,
            },
        ),
    }

    for _case_name, (status_code, payload) in cases.items():
        with pytest.raises(OrchestrationExcept) as error:
            _run_operation(
                _json_response_handler(status_code, payload),
                workspace_id=_WORKSPACE_ID,
            )
        assert error.value.status_code == status.HTTP_502_BAD_GATEWAY
        assert error.value.workspace_id == _WORKSPACE_ID


def test_orchestration_transport_errors_keep_workspace_correlation() -> None:
    def unavailable_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection failed", request=request)

    with pytest.raises(OrchestrationExcept) as error:
        _run_operation(unavailable_handler, workspace_id=_WORKSPACE_ID)

    assert error.value.status_code == status.HTTP_502_BAD_GATEWAY
    assert error.value.workspace_id == _WORKSPACE_ID


def test_query_shape_matches_required_optional_unknown_and_duplicate_keys() -> None:
    cases: dict[str, tuple[str, bool]] = {
        "required key": ("limit=20", True),
        "optional key": ("limit=20&cursor=next", True),
        "missing required key": ("cursor=next", False),
        "unknown key": ("limit=20&unexpected=true", False),
        "duplicate required key": ("limit=20&limit=30", False),
        "duplicate optional key": ("limit=20&cursor=next&cursor=last", False),
    }

    for _case_name, (query, expected) in cases.items():
        result = query_shape_matches(
            QueryParams(query),
            required=("limit",),
            optional=("cursor",),
        )
        assert result is expected
