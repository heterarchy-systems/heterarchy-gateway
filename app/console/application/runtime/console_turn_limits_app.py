"""Forward the operator turn limits owned by Orchestration."""

from fastapi import status

from app.console.application.runtime.console_runtime_settings_app import (
    ORCHESTRATION_CLI_CONFIG_EXCHANGE_POLICY,
)
from app.console.exceptions.console_exceptions import console_invalid_error
from app.console.schema.runtime.console_runtime_schema import (
    ConsoleTurnLimitsResponse,
    UpdateConsoleTurnLimitsRequest,
)
from app.console.utils.discussion_upstream_utils import forward_orchestration_json
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept

_TURN_LIMITS_PATH = "/internal/v1/turn-limits"


async def read_turn_limits(
    *,
    orchestration_calling: OrchestrationCalling,
) -> ConsoleTurnLimitsResponse:
    """Read the turn limits in force from Orchestration.

    Args:
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        Validated limits, default and bounds.
    """
    result = await forward_orchestration_json(
        calling=orchestration_calling,
        method="GET",
        path=_TURN_LIMITS_PATH,
        model=ConsoleTurnLimitsResponse,
        expected_statuses=(status.HTTP_200_OK,),
        policy=ORCHESTRATION_CLI_CONFIG_EXCHANGE_POLICY,
        body=None,
        params=None,
        normalizer=None,
    )
    return result


async def update_turn_limits(
    *,
    payload: UpdateConsoleTurnLimitsRequest,
    orchestration_calling: OrchestrationCalling,
) -> ConsoleTurnLimitsResponse:
    """Change the turn limits in Orchestration, which alone decides the bounds.

    Args:
        payload: Requested limits.
        orchestration_calling: Request-scoped Orchestration caller.
    Return:
        Validated limits now in force, default and bounds.
    Raises:
        HTTPException: 422 with Orchestration's message when it refuses the value.
    """
    try:
        result = await forward_orchestration_json(
            calling=orchestration_calling,
            method="PUT",
            path=_TURN_LIMITS_PATH,
            model=ConsoleTurnLimitsResponse,
            expected_statuses=(status.HTTP_200_OK,),
            policy=ORCHESTRATION_CLI_CONFIG_EXCHANGE_POLICY,
            body=payload.model_dump(mode="json", by_alias=True),
            params=None,
            normalizer=None,
        )
    except OrchestrationExcept as error:
        if error.status_code == status.HTTP_400_BAD_REQUEST:
            raise console_invalid_error(message=error.message) from error
        raise
    return result
