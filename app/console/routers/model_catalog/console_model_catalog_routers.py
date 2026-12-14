"""HTTP route serving the authoritative Orchestration model catalog to Console clients."""

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, status

from app.console.application.console_model_catalog_app import ConsoleModelCatalogApplication
from app.console.exceptions.console_exceptions import CONSOLE_ERROR_RESPONSES
from app.console.schema.model_catalog.console_model_catalog_schema import ModelCatalogResponse
from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

router = APIRouter(
    prefix="/diagnostics/console",
    tags=["console-model-catalog"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.get(
    "/model-catalog",
    response_model=ModelCatalogResponse,
    response_model_by_alias=True,
    response_model_exclude_none=True,
    status_code=status.HTTP_200_OK,
    responses=CONSOLE_ERROR_RESPONSES,
)
async def read_model_catalog_route(
    orchestration_calling: FromDishka[OrchestrationCalling],
) -> ModelCatalogResponse:
    """Serve the authoritative model catalog from Orchestration SSOT for local and remote Console sessions.

    Args:
        orchestration_calling: Request-scoped Orchestration HTTP caller.
    Return:
        Validated ModelCatalogResponse serialized with canonical wire aliases.
    """
    result = await ConsoleModelCatalogApplication(
        orchestration_calling=orchestration_calling
    ).read_catalog()
    return result
