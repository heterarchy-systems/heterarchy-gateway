"""Typed HTTP entry points for Gateway contract, trace, and daemon-log diagnostics."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Query, Request

from app.console.utils.cli_utils import ensure_local_cli_chat_request
from app.diagnostics.application.diagnostics_app import DiagnosticsApplication
from app.diagnostics.exceptions.diagnostics_exceptions import DIAGNOSTICS_NOT_FOUND_RESPONSES
from app.diagnostics.schema.diagnostics_schema import (
    ContractValidationResponse,
    DaemonLogsResponse,
    SchemaCatalogResponse,
    ValidationPayload,
)
from app.shared.filter_module.diagnostics_filter import DaemonLogsFilter
from app.shared.ingredient_element.gateway.request_trace_enums import ContractName
from app.shared.tracing.request_trace import TraceSnapshot
from app.shared.utils.query_validation import checked_query_filter

router = APIRouter(
    prefix="/diagnostics",
    tags=["diagnostics"],
    route_class=DishkaRoute,
    dependencies=[Depends(ensure_local_cli_chat_request)],
)


@router.get("/contracts", response_model=SchemaCatalogResponse)
async def contracts_route(
    application: FromDishka[DiagnosticsApplication],
) -> SchemaCatalogResponse:
    """Return all composition-bound public contract JSON Schemas."""
    result = application.read_catalog()
    return result


@router.post(
    "/contracts/{contract}/validate",
    response_model=ContractValidationResponse,
    responses=DIAGNOSTICS_NOT_FOUND_RESPONSES,
)
async def validate_contract_route(
    contract: ContractName,
    payload: ValidationPayload,
    application: FromDishka[DiagnosticsApplication],
) -> ContractValidationResponse:
    """Validate an untrusted JSON payload against one registered contract."""
    result = application.validate_contract(contract=contract, payload=payload)
    return result


@router.get(
    "/traces/{trace_id}",
    response_model=TraceSnapshot,
    responses=DIAGNOSTICS_NOT_FOUND_RESPONSES,
)
async def trace_route(
    trace_id: str,
    application: FromDishka[DiagnosticsApplication],
) -> TraceSnapshot:
    """Return one retained BFF request trace snapshot by identifier."""
    result = application.read_trace(trace_id=trace_id)
    return result


@router.get("/daemon-logs", response_model=DaemonLogsResponse)
async def daemon_logs_route(
    request: Request,
    filters: Annotated[DaemonLogsFilter, Query()],
    application: FromDishka[DiagnosticsApplication],
) -> DaemonLogsResponse:
    """Return bounded daemon log file tails and recent request traces."""
    checked = checked_query_filter(request=request, filters=filters)
    result = application.read_daemon_logs(tail_lines=checked.tail_lines)
    return result
