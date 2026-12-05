"""Application service forwarding the authoritative model catalog from Orchestration."""

from fastapi import status

from app.console.exceptions.console_exceptions import (
    console_bad_request_error,
    console_service_unavailable_error,
)
from app.console.schema.model_catalog.console_model_catalog_schema import ModelCatalogResponse
from app.console.utils.discussion_payload_utils import forward_orchestration_json
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import OrchestrationExcept
from app.shared.utils.model_policy import NATIVE_RUNNER_EFFORTS

_RETRYABLE_UNAVAILABLE_CODES: frozenset[str] = frozenset(
    {
        "orchestration_transport_error",
        "orchestration_timeout",
    }
)


def _map_model_catalog_upstream_error(*, error: OrchestrationExcept) -> OrchestrationExcept:
    """Normalize upstream 503 and unreachable transport failures to retryable HTTP 503.

    Args:
        error: Upstream OrchestrationExcept raised while fetching ``/v1/model-catalog``.
    Return:
        Retryable HTTP 503 OrchestrationExcept for 503/unreachable errors, or the original error.
    """
    if (
        error.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        or error.code in _RETRYABLE_UNAVAILABLE_CODES
    ):
        mapped = OrchestrationExcept(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code=error.code,
            message=error.message,
            retryable=True,
            workspace_id=error.workspace_id,
        )
        return mapped
    return error


class ConsoleModelCatalogApplication:
    """BFF application serving the Orchestration-owned model catalog."""

    def __init__(self, *, orchestration_calling: OrchestrationCalling) -> None:
        """Bind the request-scoped Orchestration caller.

        Args:
            orchestration_calling: Pooled caller carrying forwarded operator authorization.
        Return:
            None.
        """
        self._calling = orchestration_calling

    async def read_catalog(self) -> ModelCatalogResponse:
        """Fetch and strictly validate the authoritative model catalog from Orchestration.

        Args:
            None.
        Return:
            Validated ModelCatalogResponse served directly from Orchestration SSOT.
        """
        try:
            result = await forward_orchestration_json(
                calling=self._calling,
                method="GET",
                path="/v1/model-catalog",
                model=ModelCatalogResponse,
                expected_statuses=(status.HTTP_200_OK,),
            )
        except OrchestrationExcept as error:
            raise _map_model_catalog_upstream_error(error=error) from error
        return result


async def resolve_runner_effect(
    *,
    effect: str,
    orchestration_calling: OrchestrationCalling | None,
) -> str:
    """Resolve a catalog reasoning effect key to a native heterarchy-runner effort token.

    Native runner efforts return immediately with zero upstream catalog I/O. Custom catalog
    effects are resolved via Orchestration ``GET /v1/model-catalog`` and fail closed with HTTP 400
    (unknown effect) or HTTP 503 (catalog unavailable).

    Args:
        effect: Requested reasoning effect slug from the Console client.
        orchestration_calling: Optional request-scoped Orchestration caller for custom effects.
    Return:
        Validated native CLI runner effort token accepted by heterarchy-runner.
    """
    normalized = effect.strip().lower()
    if normalized in NATIVE_RUNNER_EFFORTS:
        return normalized
    if orchestration_calling is None:
        raise console_service_unavailable_error(
            message=f"Model catalog is unavailable to resolve custom reasoning effect '{effect}'."
        )
    try:
        catalog = await ConsoleModelCatalogApplication(
            orchestration_calling=orchestration_calling
        ).read_catalog()
    except OrchestrationExcept as error:
        raise console_service_unavailable_error(
            message=f"Model catalog is unavailable to resolve custom reasoning effect '{effect}'."
        ) from error
    resolved = catalog.effect_runner_efforts.get(normalized)
    if resolved is None:
        raise console_bad_request_error(
            message=f"Unknown reasoning effect '{effect}' is not declared in the model catalog."
        )
    return resolved
