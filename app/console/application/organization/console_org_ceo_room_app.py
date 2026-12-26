"""CEO 1:1 Executive Chat turn preparation, execution, finalization, and history clearing."""

import time
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import delete, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_model_catalog_app import resolve_runner_effect
from app.console.application.inner_dto.console_chat_dto import RunnerChatResult
from app.console.application.inner_dto.types.console_wire_types import (
    RunnerCliConfigWireDict,
    RunnerRunEnvContextWireDict,
    RunnerRunRequestWireDict,
)
from app.console.application.mcp_registry.console_mcp_receipt_enrichment import (
    enrich_runner_chat_result_mcp_receipt,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    reconcile_runner_mcp_config_if_needed,
    require_runner_mcp_config_applied,
)
from app.console.application.organization.console_org_ceo_room_context_app import (
    _build_ceo_executive_prompt,
    _collect_ceo_reports,
    _load_ceo_messages,
    _resolve_ceo_mcp_mount,
    _resolve_ceo_orchestrator_summary,
)
from app.console.application.organization.console_org_control_app import (
    _fetch_org_ledger,
    _list_workspace_dag_runs,
)
from app.console.application.runtime.console_runtime_settings_app import (
    assert_cli_providers_enabled,
    load_cli_paths,
)
from app.console.database.console_hub_orm import (
    ConsoleProjectORM,
    OrganizationCeoMessageORM,
    ScheduleORM,
)
from app.console.schema.hub.console_org_control_schema import (
    CeoExecutiveReportItem,
    CeoOrchestratorSummary,
    CeoRoomResponse,
    ClearCeoChatMessagesResponse,
    SendCeoChatMessageRequest,
)
from app.console.utils.runner_proxy_utils import (
    parse_runner_run_response,
    runner_http_failure_result,
    runner_http_timeout_seconds,
    runner_transport_failure_result,
)
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatApprovalModeEnum,
    ConsoleChatExecutionStatusEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import CeoChatMessageRoleEnum
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.types.http_types import is_http_2xx_success
from app.shared.types.json_contract import validate_json_object


@dataclass(frozen=True, slots=True, kw_only=True)
class CeoTurnPreparation:
    """Prepared CEO 1:1 chat execution state ready for blocking or streaming Runner dispatch."""

    organization_id: str
    orchestrator: CeoOrchestratorSummary
    reports: tuple[CeoExecutiveReportItem, ...]
    user_at_ms: int
    run_id: str
    run_payload: RunnerRunRequestWireDict
    runner_sync_body: RunnerCliConfigWireDict
    mounted_mcp_server_ids: tuple[str, ...]
    workspace_bound: bool


async def prepare_ceo_chat_turn(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    organization_id: UUID,
    payload: SendCeoChatMessageRequest,
) -> CeoTurnPreparation:
    """Persist owner message and prepare Runner payload and MCP sync body for a CEO turn.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
        organization_id: Target Native Organization UUID.
        payload: Validated SendCeoChatMessageRequest.
    Return:
        CeoTurnPreparation containing committed user timestamp, Runner payload, and MCP sync body.
    """
    org_id_str = str(organization_id)
    ledger = await _fetch_org_ledger(
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
    )
    orchestrator = await _resolve_ceo_orchestrator_summary(
        orchestration_calling=orchestration_calling,
        ledger=ledger,
    )
    await assert_cli_providers_enabled(session=session, providers=(orchestrator.cli_engine,))
    workspace_id = ledger.organization.workspace_id
    canonical_workspace_id = str(workspace_id) if workspace_id is not None else payload.workspace_id
    runs = (
        await _list_workspace_dag_runs(
            orchestration_calling=orchestration_calling,
            workspace_id=workspace_id,
        )
        if workspace_id is not None
        else []
    )
    reports = await _collect_ceo_reports(
        orchestration_calling=orchestration_calling,
        ledger=ledger,
        runs=runs,
    )
    prior_messages = await _load_ceo_messages(session=session, organization_id=org_id_str)

    team_ids = {str(entry.team.team_id) for entry in ledger.teams}
    sched_cond = (
        or_(ScheduleORM.organization_id == org_id_str, ScheduleORM.team_id.in_(team_ids))
        if team_ids
        else ScheduleORM.organization_id == org_id_str
    )
    schedules = list(await session.scalars(select(ScheduleORM).where(sched_cond)))

    resolved_ws_path = payload.workspace_path
    if resolved_ws_path is None:
        project_row = await session.scalar(
            select(ConsoleProjectORM)
            .where(
                or_(
                    ConsoleProjectORM.adopted_workspace_id == canonical_workspace_id,
                    ConsoleProjectORM.project_id == canonical_workspace_id,
                    ConsoleProjectORM.adopted_workspace_id == payload.workspace_id,
                    ConsoleProjectORM.project_id == payload.workspace_id,
                )
            )
            .limit(1)
        )
        if project_row is not None:
            resolved_ws_path = project_row.host_path

    user_at_ms = now_epoch_ms()
    session.add(
        OrganizationCeoMessageORM(
            message_id=f"ceo-msg-{uuid4().hex}",
            organization_id=org_id_str,
            role=CeoChatMessageRoleEnum.USER.value,
            content=payload.content,
            author_label="오너",
            model_receipt=None,
            mcp_receipt_json=None,
            created_at_ms=user_at_ms,
        )
    )
    await session.commit()

    configured_paths: dict[str, str]
    try:
        configured_paths = await load_cli_paths(session=session)
    except OSError, SQLAlchemyError:
        configured_paths = {}
    (
        mcp_profile_hash,
        mcp_mount_policy,
        runner_sync_body,
        mounted_server_ids,
    ) = await _resolve_ceo_mcp_mount(
        session=session,
        workspace_id=canonical_workspace_id,
        configured_cli_paths=configured_paths,
    )
    prompt = _build_ceo_executive_prompt(
        ledger=ledger,
        orchestrator=orchestrator,
        runs=runs,
        reports=reports,
        schedules=schedules,
        prior_messages=prior_messages,
        owner_message=payload.content,
        mounted_mcp_server_ids=mounted_server_ids,
    )
    runner_effect = await resolve_runner_effect(
        orchestration_calling=orchestration_calling,
        effect=orchestrator.reasoning_effort,
    )
    run_id = f"ceo-run-{uuid4().hex[:16]}"
    run_payload = RunnerRunRequestWireDict(
        run_id=run_id,
        provider=orchestrator.cli_engine,
        binary_override=configured_paths.get(orchestrator.cli_engine),
        model_id=orchestrator.model_id,
        effect=runner_effect,
        workspace_path=resolved_ws_path,
        approval_mode=ConsoleChatApprovalModeEnum.WORKSPACE_WRITE.value,
        enable_web_search=False,
        prompt=prompt,
        timeout_ms=None,
        image_paths=[],
        env_context=RunnerRunEnvContextWireDict(workspace_id=canonical_workspace_id),
        mcp_mount_policy=mcp_mount_policy,
    )
    if mcp_profile_hash is not None:
        run_payload["mcp_profile_hash"] = mcp_profile_hash
    return CeoTurnPreparation(
        organization_id=org_id_str,
        orchestrator=orchestrator,
        reports=tuple(reports),
        user_at_ms=user_at_ms,
        run_id=run_id,
        run_payload=run_payload,
        runner_sync_body=runner_sync_body,
        mounted_mcp_server_ids=mounted_server_ids,
        workspace_bound=resolved_ws_path is not None,
    )


async def finalize_ceo_chat_turn(
    *,
    session: AsyncSession,
    prepared: CeoTurnPreparation,
    runner_result: RunnerChatResult,
) -> CeoRoomResponse:
    """Persist the CEO assistant reply and verified MCP receipt, returning updated CeoRoomResponse.

    Args:
        session: Open async console database session.
        prepared: Prepared CEO turn metadata and report snapshot.
        runner_result: Validated RunnerChatResult from blocking or streaming execution.
    Return:
        Updated CeoRoomResponse including the newly persisted assistant message and MCP receipt.
    """
    if (
        runner_result.execution_status == ConsoleChatExecutionStatusEnum.COMPLETED
        and runner_result.reply is not None
        and runner_result.reply.strip()
    ):
        reply_text = runner_result.reply.strip()
    else:
        reason = runner_result.diagnostic or str(
            runner_result.error_code or runner_result.execution_status
        )
        reply_text = f"[CEO 응답 생성 실패] Runner 실행이 완료되지 않았습니다 ({reason})."
    receipt = (
        f"{prepared.orchestrator.cli_engine}/{prepared.orchestrator.model_id} · "
        f"{prepared.orchestrator.reasoning_effort} · {runner_result.latency_ms}ms"
    )
    mcp_receipt_json = (
        validate_json_object(value=runner_result.mcp_receipt.model_dump(mode="json"))
        if runner_result.mcp_receipt is not None
        else None
    )
    reply_at_ms = max(now_epoch_ms(), prepared.user_at_ms + 1)
    session.add(
        OrganizationCeoMessageORM(
            message_id=f"ceo-msg-{uuid4().hex}",
            organization_id=prepared.organization_id,
            role=CeoChatMessageRoleEnum.ASSISTANT.value,
            content=reply_text,
            author_label=prepared.orchestrator.display_name,
            model_receipt=receipt,
            mcp_receipt_json=mcp_receipt_json,
            created_at_ms=reply_at_ms,
        )
    )
    await session.commit()
    updated_messages = await _load_ceo_messages(
        session=session,
        organization_id=prepared.organization_id,
    )
    return CeoRoomResponse(
        organization_id=prepared.organization_id,
        orchestrator=prepared.orchestrator,
        reports=list(prepared.reports),
        messages=updated_messages,
    )


async def send_ceo_room_message(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    runner_calling: RunnerCalling,
    runtime_settings: GatewayRuntimeSettings,
    organization_id: UUID,
    payload: SendCeoChatMessageRequest,
) -> CeoRoomResponse:
    """Persist an owner message, invoke the CEO Orchestrator via Runner, and return room state.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
        runner_calling: Pooled heterarchy-runner HTTP caller.
        runtime_settings: Gateway runtime settings for runner URL and timeouts.
        organization_id: Target Native Organization UUID.
        payload: Validated SendCeoChatMessageRequest carrying workspace_id and message content.
    Return:
        Updated CeoRoomResponse including the owner message, CEO reply, and verified MCP receipt.
    """
    prepared = await prepare_ceo_chat_turn(
        session=session,
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
        payload=payload,
    )
    started = time.perf_counter()
    http_timeout = runner_http_timeout_seconds(
        turn_timeout_seconds=None,
        default_http_timeout_seconds=runtime_settings.http_timeout_seconds,
    )
    try:
        sync_status = await reconcile_runner_mcp_config_if_needed(
            runner_calling=runner_calling,
            runner_sync_body=prepared.runner_sync_body,
        )
        require_runner_mcp_config_applied(sync_status=sync_status)
        exchange = await runner_calling.execute_run(
            body=validate_json_object(value=prepared.run_payload),
            timeout_seconds=http_timeout,
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        if is_http_2xx_success(status_code=exchange.status_code):
            runner_result = parse_runner_run_response(
                payload=exchange.payload,
                fallback_run_id=prepared.run_id,
                fallback_latency_ms=elapsed_ms,
            )
            runner_result = await enrich_runner_chat_result_mcp_receipt(
                runner_result=runner_result,
                runner_sync_body=prepared.runner_sync_body,
            )
        else:
            runner_result = runner_http_failure_result(
                run_id=prepared.run_id,
                status_code=exchange.status_code,
                latency_ms=elapsed_ms,
            )
    except BaseExcept as error:
        runner_result, _ = runner_transport_failure_result(
            run_id=prepared.run_id,
            error=error,
            runner_url=runtime_settings.runner_url,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    return await finalize_ceo_chat_turn(
        session=session,
        prepared=prepared,
        runner_result=runner_result,
    )


async def clear_ceo_room_messages(
    *,
    session: AsyncSession,
    organization_id: UUID,
) -> ClearCeoChatMessagesResponse:
    """Clear all persisted 1:1 CEO Executive Chat messages for an Organization.

    Args:
        session: Open async console database session.
        organization_id: Target Native Organization UUID.
    Return:
        ClearCeoChatMessagesResponse reporting how many messages were deleted.
    """
    org_id_str = str(organization_id)
    deleted_ids = list(
        await session.scalars(
            delete(OrganizationCeoMessageORM)
            .where(OrganizationCeoMessageORM.organization_id == org_id_str)
            .returning(OrganizationCeoMessageORM.message_id)
        )
    )
    await session.commit()
    return ClearCeoChatMessagesResponse(
        organization_id=org_id_str,
        cleared_count=len(deleted_ids),
    )
