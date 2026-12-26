"""Contract tests for forwarding the Orchestration-owned turn limits."""

import json

import httpx
import pytest
from fastapi import status

from app.shared.types.base_types import JsonObject, JsonValue
from tests.shared.gateway_test_builder import GatewayTestClientBuilder

_ROUTE = "/diagnostics/console/turn-limits"
_UPSTREAM_PATH = "/internal/v1/turn-limits"
_LOOPBACK_HEADERS = {"host": "127.0.0.1:7979"}
_LIMITS: JsonObject = {
    "verdictTurnMinutes": 90,
    "defaultVerdictTurnMinutes": 60,
    "minMinutes": 5,
    "maxMinutes": 720,
}


def _exchange(
    *, method: str, body: JsonObject | None, reply: tuple[int, JsonValue]
) -> tuple[httpx.Response, list[JsonValue]]:
    """Call the route once against a fake Orchestration; return its answer and the bodies sent."""
    sent: list[JsonValue] = []

    def record(request: httpx.Request) -> None:
        sent.append(json.loads(request.content) if request.content else None)

    with (
        GatewayTestClientBuilder()
        .with_route_table({(method, _UPSTREAM_PATH): reply}, on_match=record)
        .build_client()
    ) as client:
        response = client.request(method, _ROUTE, headers=_LOOPBACK_HEADERS, json=body)
    return response, sent


def test_update_forwards_the_body_and_returns_the_limits_in_force() -> None:
    """The value goes upstream unchanged, and the answer comes back in the same wire names."""
    response, sent = _exchange(
        method="PUT", body={"verdictTurnMinutes": 90}, reply=(status.HTTP_200_OK, _LIMITS)
    )
    assert sent == [{"verdictTurnMinutes": 90}]
    assert (response.status_code, response.json()) == (status.HTTP_200_OK, _LIMITS)


def test_a_value_orchestration_refuses_is_a_client_error_with_its_message() -> None:
    """The Gateway has no bounds of its own: the refusal and its text are Orchestration's."""
    message = "The request exceeds a bounded Orchestration contract."
    response, sent = _exchange(
        method="PUT",
        body={"verdictTurnMinutes": 721},
        reply=(
            status.HTTP_400_BAD_REQUEST,
            {"code": "INVALID_INPUT", "message": message, "retryable": False},
        ),
    )
    assert sent == [{"verdictTurnMinutes": 721}]
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {"detail": message}


@pytest.mark.parametrize(
    "answer",
    [
        {key: value for key, value in _LIMITS.items() if key != "maxMinutes"},
        {**_LIMITS, "reviewTurnMinutes": 30},
    ],
    ids=["missing_field", "extra_field"],
)
def test_an_answer_of_another_shape_is_an_upstream_error(answer: JsonObject) -> None:
    """A contract change in Orchestration is reported, never passed on or filled in."""
    response, _ = _exchange(method="GET", body=None, reply=(status.HTTP_200_OK, answer))
    assert response.status_code == status.HTTP_502_BAD_GATEWAY
    assert response.json()["code"] == "ORCHESTRATION_INVALID_PAYLOAD"
