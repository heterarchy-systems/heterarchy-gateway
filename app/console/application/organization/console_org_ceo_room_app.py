"""CEO Report Inbox aggregation and 1:1 Executive Chat execution for Native Organizations."""

import time
from uuid import UUID, uuid4

from sqlalchemy import delete, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.console_cli_app import load_cli_paths
from app.console.application.console_model_catalog_app import resolve_runner_effect
from app.console.application.inner_dto.types.console_wire_types import (
    RunnerCliConfigWireDict,
    RunnerMcpMountPolicyWireDict,
    RunnerRunEnvContextWireDict,
    RunnerRunRequestWireDict,
)
from app.console.application.mcp_registry.console_mcp_role_mount_app import (
    compute_mcp_profile_hash,
    resolve_role_mcp_mount,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    build_runner_mcp_servers_payload,
    is_runner_sync_eligible_server,
    load_ordered_mcp_servers,
    reconcile_runner_mcp_config_if_needed,
    require_runner_mcp_config_applied,
)
from app.console.application.organization.console_org_control_app import (
    _fetch_org_ledger,
    _list_workspace_dag_runs,
)
from app.console.application.runtime.console_runtime_settings_app import (
    assert_cli_providers_enabled,
    build_runner_cli_config_body,
    load_stored_excluded_build_root,
)
from app.console.database.console_hub_orm import (
    ConsoleItemMetaORM,
    ConsoleProjectORM,
    OrganizationCeoMessageORM,
    ScheduleORM,
)
from app.console.schema.hub.console_org_control_schema import (
    CeoChatMessageItem,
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
from app.orchestration.application.dag_run.dag_run_run_app import DagRunApplication
from app.orchestration.application.organization_collab.organization_collab_app import (
    OrganizationCollabApplication,
)
from app.orchestration.application.profile_app import ProfileApplication
from app.orchestration.schema.dag_run.orchestration_dag_run_state_schema import DagRunSchema
from app.orchestration.schema.organization.orchestration_native_organization_schema import (
    OrganizationLedgerResponse,
)
from app.orchestration.schema.organization_collab.orchestration_organization_collab_schema import (
    OrganizationCollabInspectionResponse,
    OrganizationCollabListResponse,
)
from app.orchestration.schema.profile.orchestration_profile_schema import ProfileResponse
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.api_calling_box.runner_calling import RunnerCalling
from app.shared.exception import BaseExcept, OrchestrationExcept
from app.shared.filter_module.orchestration_filter import OrganizationCollabListFilter
from app.shared.ingredient_element.gateway.console_chat_enums import (
    ConsoleChatApprovalModeEnum,
    ConsoleChatExecutionStatusEnum,
    ConsoleCliProviderEnum,
)
from app.shared.ingredient_element.gateway.console_hub_enums import (
    CeoChatMessageRoleEnum,
    CeoExecutiveReportKindEnum,
    ConsoleItemKindEnum,
)
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    ConsoleMcpRegistryBudgetEnum,
    McpAccessClassEnum,
    McpRoleScopeTargetEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.settings_modules.gateway_settings import GatewayRuntimeSettings
from app.shared.types.base_types import JsonValue
from app.shared.types.http_types import is_http_2xx_success
from app.shared.types.json_contract import validate_json_object

_CEO_MCP_ALLOWLIST: tuple[str, ...] = ("alexandria", "heterarchy-alexandria")
_REPORT_PACKET_KINDS: tuple[str, ...] = (
    CeoExecutiveReportKindEnum.EXECUTIVE_REPORT.value,
    CeoExecutiveReportKindEnum.CEO_ARBITRATION.value,
)
_PRIOR_CHAT_TURNS_IN_PROMPT = 12
_MAX_COLLAB_SESSIONS_TO_INSPECT = 10
_MAX_DAG_SUMMARY_REPORTS = 12
_MAX_DAG_RUNS_TO_INSPECT = 6
_MAX_CHAT_HISTORY_ROWS = 100


async def _resolve_ceo_orchestrator_summary(
    *,
    orchestration_calling: OrchestrationCalling,
    ledger: OrganizationLedgerResponse,
) -> CeoOrchestratorSummary:
    """Resolve the Organization CEO Orchestrator profile configuration for display and execution.

    Args:
        orchestration_calling: Request-scoped Orchestration caller.
        ledger: Validated OrganizationLedgerResponse.
    Return:
        CeoOrchestratorSummary containing resolved engine, model, reasoning effort, and persona.
    """
    orch = ledger.organization.orchestrator
    cli_engine = ConsoleCliProviderEnum.CLAUDE.value
    model_id = "claude-fable-5-2"
    reasoning_effort = "high"
    persona_skill_id: str | None = None
    display_name: str = orch.display_name or "Team-Orchestrator"
    try:
        outcome = await ProfileApplication(
            orchestration_calling=orchestration_calling
        ).fetch_profile(profile_id=orch.profile_id)
        if outcome.body_kind is UpstreamReplyKind.RESULT:
            profile = ProfileResponse.model_validate(outcome.response)
            display_name = profile.display_name or display_name
            persona_skill_id = profile.persona_skill_id
            pref = profile.execution_preference
            if pref is not None:
                cli_engine = str(pref.cli_engine)
                model_id = pref.preferred_model or profile.preferred_model or model_id
                reasoning_effort = (
                    pref.preferred_reasoning or profile.preferred_reasoning or reasoning_effort
                )
            else:
                model_id = profile.preferred_model or model_id
                reasoning_effort = profile.preferred_reasoning or reasoning_effort
    except BaseExcept, OrchestrationExcept, ValueError:
        pass
    return CeoOrchestratorSummary(
        profile_id=str(orch.profile_id),
        display_name=display_name,
        cli_engine=cli_engine,
        model_id=model_id,
        reasoning_effort=reasoning_effort,
        persona_skill_id=persona_skill_id,
    )


async def _load_deleted_dag_ids(*, session: AsyncSession) -> set[str]:
    """Load soft-deleted DAG item IDs from console_item_metadata.

    Args:
        session: Open async console database session.
    Return:
        Set of soft-deleted DAG run identifiers.
    """
    rows = await session.scalars(
        select(ConsoleItemMetaORM.item_id).where(
            ConsoleItemMetaORM.item_kind == ConsoleItemKindEnum.DAG.value,
            ConsoleItemMetaORM.is_deleted.is_(True),
        )
    )
    return {item.removeprefix("dag-run-") for item in rows}


async def _collect_ceo_reports(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    ledger: OrganizationLedgerResponse,
    runs: list[DagRunSchema],
) -> list[CeoExecutiveReportItem]:
    """Aggregate EXECUTIVE_REPORT / CEO_ARBITRATION packets and recent team DAG summaries.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
        ledger: Validated OrganizationLedgerResponse.
        runs: Workspace DAG runs fetched from Orchestration.
    Return:
        Newest-first list of CeoExecutiveReportItem entries.
    """
    org_id = ledger.organization.organization_id
    workspace_id = ledger.organization.workspace_id
    team_name_by_id = {str(entry.team.team_id): entry.team.name for entry in ledger.teams}
    deleted_dag_ids = await _load_deleted_dag_ids(session=session)
    reports: list[CeoExecutiveReportItem] = []
    covered_dag_ids: set[str] = set()

    collab_app = OrganizationCollabApplication(calling=orchestration_calling)
    try:
        list_outcome = await collab_app.list_collaborations(
            organization_id=org_id,
            filters=OrganizationCollabListFilter(limit=_MAX_COLLAB_SESSIONS_TO_INSPECT),
        )
        if list_outcome.body_kind is UpstreamReplyKind.RESULT:
            collab_list = OrganizationCollabListResponse.model_validate(list_outcome.response)
            for collab_session in collab_list.sessions[:_MAX_COLLAB_SESSIONS_TO_INSPECT]:
                inspect_outcome = await collab_app.inspect_collaboration(
                    organization_id=org_id,
                    collab_session_id=collab_session.collab_session_id,
                )
                if inspect_outcome.body_kind is not UpstreamReplyKind.RESULT:
                    continue
                inspected = OrganizationCollabInspectionResponse.model_validate(
                    inspect_outcome.response
                )
                for packet in inspected.packets:
                    kind_str = str(packet.packet_kind)
                    if kind_str not in _REPORT_PACKET_KINDS:
                        continue
                    source_run = (
                        str(packet.source_dag_run_id)
                        if packet.source_dag_run_id is not None
                        else None
                    )
                    if source_run is not None and source_run in deleted_dag_ids:
                        continue
                    if source_run is not None:
                        covered_dag_ids.add(source_run)
                    team_uuid = packet.from_team_id or packet.to_team_id
                    team_id_str = str(team_uuid) if team_uuid is not None else None
                    team_label = (
                        team_name_by_id.get(team_id_str, packet.from_display_name)
                        if team_id_str is not None
                        else packet.from_display_name
                    )
                    body_parts = [packet.body_markdown.strip()]
                    if packet.risk_and_status and packet.risk_and_status.strip():
                        body_parts.append(f"### 리스크 및 상태\n{packet.risk_and_status.strip()}")
                    if packet.decision_request and packet.decision_request.strip():
                        body_parts.append(f"### 의사결정 요청\n{packet.decision_request.strip()}")
                    reports.append(
                        CeoExecutiveReportItem(
                            report_id=f"packet-{packet.packet_id}",
                            kind=CeoExecutiveReportKindEnum(kind_str),
                            team_id=team_id_str,
                            team_name=team_label or "Team",
                            dag_run_id=source_run,
                            title=inspected.session.title,
                            summary=packet.summary.strip() or inspected.session.title,
                            body_markdown="\n\n".join(part for part in body_parts if part),
                            status=str(inspected.session.state),
                            created_at_ms=packet.created_at_ms,
                        )
                    )
    except BaseExcept, OrchestrationExcept, ValueError:
        pass

    org_id_str = str(org_id)
    org_runs = [
        run
        for run in runs
        if (
            (run.organization_id is not None and str(run.organization_id) == org_id_str)
            or (run.team_id is not None and str(run.team_id) in team_name_by_id)
        )
        and str(run.dag_run_id) not in deleted_dag_ids
        and str(run.dag_run_id) not in covered_dag_ids
    ]
    run_app = DagRunApplication(calling=orchestration_calling)
    inspected_count = 0
    for run in org_runs[:_MAX_DAG_SUMMARY_REPORTS]:
        run_id_str = str(run.dag_run_id)
        team_id_str = str(run.team_id) if run.team_id is not None else None
        team_label = (
            team_name_by_id.get(team_id_str, "Team")
            if team_id_str is not None
            else ledger.organization.display_name
        )
        terminal_summary: str | None = None
        if workspace_id is not None and inspected_count < _MAX_DAG_RUNS_TO_INSPECT:
            inspected_count += 1
            try:
                detail_outcome = await run_app.inspect_dag_run(
                    workspace_id=workspace_id,
                    dag_run_id=run.dag_run_id,
                )
                if (
                    detail_outcome.body_kind is UpstreamReplyKind.RESULT
                    and "terminalSummary" in detail_outcome.response
                ):
                    raw_summary = detail_outcome.response["terminalSummary"]
                    if isinstance(raw_summary, str) and raw_summary.strip():
                        terminal_summary = raw_summary.strip()
            except BaseExcept, OrchestrationExcept:
                pass
        fallback_summary = f"상태: {run.state} · 턴 {run.total_turns_used}/{run.max_total_turns}"
        summary_text = terminal_summary[:280] if terminal_summary is not None else fallback_summary
        body_md = (
            terminal_summary
            if terminal_summary is not None
            else f"**{run.title}**\n\n- 상태: `{run.state}`\n- 턴 사용량: `{run.total_turns_used}/{run.max_total_turns}`"
        )
        reports.append(
            CeoExecutiveReportItem(
                report_id=f"dag-{run_id_str}",
                kind=CeoExecutiveReportKindEnum.DAG_SUMMARY,
                team_id=team_id_str,
                team_name=team_label,
                dag_run_id=run_id_str,
                title=run.title,
                summary=summary_text,
                body_markdown=body_md,
                status=str(run.state),
                created_at_ms=run.updated_at_ms or run.created_at_ms,
            )
        )

    reports.sort(key=lambda item: item.created_at_ms, reverse=True)
    return reports


async def _load_ceo_messages(
    *,
    session: AsyncSession,
    organization_id: str,
) -> list[CeoChatMessageItem]:
    """Load persisted CEO Executive Chat messages for an Organization in chronological order.

    Args:
        session: Open async console database session.
        organization_id: Canonical Organization UUID string.
    Return:
        Chronological list of CeoChatMessageItem entries.
    """
    rows = list(
        await session.scalars(
            select(OrganizationCeoMessageORM)
            .where(OrganizationCeoMessageORM.organization_id == organization_id)
            .order_by(
                OrganizationCeoMessageORM.created_at_ms.desc(),
                OrganizationCeoMessageORM.message_id.desc(),
            )
            .limit(_MAX_CHAT_HISTORY_ROWS)
        )
    )
    rows.reverse()
    return [
        CeoChatMessageItem(
            message_id=row.message_id,
            role=CeoChatMessageRoleEnum(row.role),
            content=row.content,
            author_label=row.author_label,
            model_receipt=row.model_receipt,
            created_at_ms=row.created_at_ms,
        )
        for row in rows
    ]


async def read_ceo_room(
    *,
    session: AsyncSession,
    orchestration_calling: OrchestrationCalling,
    organization_id: UUID,
) -> CeoRoomResponse:
    """Read the CEO Orchestrator identity, aggregated report inbox, and 1:1 chat history.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
        organization_id: Target Native Organization UUID.
    Return:
        CeoRoomResponse snapshot.
    """
    ledger = await _fetch_org_ledger(
        orchestration_calling=orchestration_calling,
        organization_id=organization_id,
    )
    orchestrator = await _resolve_ceo_orchestrator_summary(
        orchestration_calling=orchestration_calling,
        ledger=ledger,
    )
    workspace_id = ledger.organization.workspace_id
    runs = (
        await _list_workspace_dag_runs(
            orchestration_calling=orchestration_calling,
            workspace_id=workspace_id,
        )
        if workspace_id is not None
        else []
    )
    reports = await _collect_ceo_reports(
        session=session,
        orchestration_calling=orchestration_calling,
        ledger=ledger,
        runs=runs,
    )
    messages = await _load_ceo_messages(
        session=session,
        organization_id=str(organization_id),
    )
    return CeoRoomResponse(
        organization_id=str(organization_id),
        orchestrator=orchestrator,
        reports=reports,
        messages=messages,
    )


async def _resolve_ceo_readonly_mcp_mount(
    *,
    session: AsyncSession,
    workspace_id: str,
    configured_cli_paths: dict[str, str],
) -> tuple[str | None, RunnerMcpMountPolicyWireDict | None, RunnerCliConfigWireDict | None]:
    """Mount read-only alexandria and heterarchy MCP servers for CEO 1:1 executive chat.

    Args:
        session: Open async console database session.
        workspace_id: Target workspace UUID string.
        configured_cli_paths: Persisted CLI binary path overrides.
    Return:
        Tuple of ``(mcp_profile_hash, mcp_mount_policy, runner_sync_body)``.
    """
    excluded_build_root = await load_stored_excluded_build_root(session=session)
    servers = await load_ordered_mcp_servers(session=session)
    sync_eligible = [
        item
        for item in servers
        if is_runner_sync_eligible_server(server=item, excluded_build_root=excluded_build_root)
    ][: int(ConsoleMcpRegistryBudgetEnum.RUNNER_MAX_MCP_SERVERS)]
    requested_ids = [
        item.server_id
        for item in sync_eligible
        if item.enabled
        and item.server_id in _CEO_MCP_ALLOWLIST
        and item.access_class == McpAccessClassEnum.READ_ONLY.value
    ]
    runner_mcp_payload = build_runner_mcp_servers_payload(
        servers=sync_eligible,
        excluded_build_root=excluded_build_root,
    )
    runner_sync_body = build_runner_cli_config_body(
        configured=configured_cli_paths,
        excluded_build_root=excluded_build_root,
        mcp_servers=runner_mcp_payload,
        include_empty_mcp_servers=True,
    )
    if not requested_ids:
        empty_policy = RunnerMcpMountPolicyWireDict(
            server_ids=[],
            require_read_only_mcp=True,
        )
        return (None, empty_policy, runner_sync_body)
    resolved = resolve_role_mcp_mount(
        role=McpRoleScopeTargetEnum.CHAT,
        servers=sync_eligible,
        requested_server_ids=requested_ids,
        workspace_id_str=workspace_id,
        force_read_only=True,
        excluded_build_root=excluded_build_root,
    )
    profile_hash = compute_mcp_profile_hash(
        scope_label=f"ceo-room:{workspace_id}",
        servers=resolved.mounted_servers,
    )
    server_ids_wire: list[JsonValue] = [item.server_id for item in resolved.mounted_servers]
    policy = RunnerMcpMountPolicyWireDict(
        server_ids=server_ids_wire,
        require_read_only_mcp=True,
    )
    return (profile_hash, policy, runner_sync_body)


def _build_ceo_executive_prompt(
    *,
    ledger: OrganizationLedgerResponse,
    orchestrator: CeoOrchestratorSummary,
    runs: list[DagRunSchema],
    reports: list[CeoExecutiveReportItem],
    schedules: list[ScheduleORM],
    prior_messages: list[CeoChatMessageItem],
    owner_message: str,
) -> str:
    """Compose the Executive Context Prompt combining ledger, runs, reports, schedules, and chat.

    Args:
        ledger: Authoritative Native Organization ledger.
        orchestrator: Resolved CEO Orchestrator profile summary.
        runs: Recent workspace DAG runs.
        reports: Latest aggregated CEO executive reports.
        schedules: Persisted schedules bound to this Organization or its teams.
        prior_messages: Prior CEO chat transcript rows.
        owner_message: Current message from the human owner.
    Return:
        Structured Korean executive prompt string for read-only CEO reasoning.
    """
    persona_prefix = (
        f"${orchestrator.persona_skill_id}\n\n" if orchestrator.persona_skill_id else ""
    )
    team_lines = [
        f"- {entry.team.name} (id={entry.team.team_id}, state={entry.team.state}, members={len(entry.members)}): {entry.team.purpose[:160]}"
        for entry in ledger.teams
    ] or ["- (등록된 팀 없음)"]
    run_lines = [
        f"- [{run.state}] {run.title[:100]} (id={run.dag_run_id}, team={run.team_id}, turns={run.total_turns_used}/{run.max_total_turns})"
        for run in runs[:10]
    ] or ["- (최근 실행 DAG 없음)"]
    report_lines = [
        f"- [{rep.kind}] {rep.team_name} | {rep.title[:80]} | 상태={rep.status}\n  요약: {rep.summary[:240]}"
        for rep in reports[:6]
    ] or ["- (수신된 팀 보고서 없음)"]
    schedule_lines = [
        f"- {sched.title} (id={sched.schedule_id}, enabled={sched.enabled}, cron={sched.cron_expression}, last={sched.last_run_status})"
        for sched in schedules[:12]
    ] or ["- (등록된 스케줄 없음)"]
    history_lines = [
        f"{'오너' if str(msg.role) == CeoChatMessageRoleEnum.USER.value else orchestrator.display_name}: {msg.content[:800]}"
        for msg in prior_messages[-_PRIOR_CHAT_TURNS_IN_PROMPT:]
    ]
    history_block = "\n".join(history_lines) if history_lines else "(이전 대화 없음)"
    return (
        f"{persona_prefix}"
        f"너는 `{ledger.organization.display_name}` 조직(id={ledger.organization.organization_id})의 "
        f"CEO 오케스트레이터 `{orchestrator.display_name}`이다. "
        f"조직 목적: {ledger.organization.purpose}\n"
        "현재 인간 오너와 1:1 임원 보고·대화창(읽기 전용 모드)에서 대화하고 있다. "
        "파일을 수정하거나 외부 쓰기 작업을 수행하지 말고, 조직 원장·팀 보고·DAG 현황·스케줄 상태와 "
        "필요시 읽기 전용 Alexandria/Heterarchy MCP 조회 결과를 근거로 사실에 기반해 간결하고 명확하게 보고·답변하라.\n\n"
        f"## 1. 조직 팀 구성\n" + "\n".join(team_lines) + "\n\n"
        "## 2. 최근 워크스페이스 DAG 실행 현황\n" + "\n".join(run_lines) + "\n\n"
        "## 3. 최근 팀 보고서 수신함\n" + "\n".join(report_lines) + "\n\n"
        "## 4. 조직 스케줄 현황\n" + "\n".join(schedule_lines) + "\n\n"
        f"## 5. 직전 CEO 1:1 대화 기록\n{history_block}\n\n"
        f"## 6. 현재 오너 메시지\n{owner_message}\n"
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
    """Persist an owner message, invoke the CEO Orchestrator via Runner in read-only mode, and return state.

    Args:
        session: Open async console database session.
        orchestration_calling: Request-scoped Orchestration caller.
        runner_calling: Pooled heterarchy-runner HTTP caller.
        runtime_settings: Gateway runtime settings for runner URL and timeouts.
        organization_id: Target Native Organization UUID.
        payload: Validated SendCeoChatMessageRequest carrying workspace_id and message content.
    Return:
        Updated CeoRoomResponse including the owner message and CEO reply.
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
    runs = (
        await _list_workspace_dag_runs(
            orchestration_calling=orchestration_calling,
            workspace_id=workspace_id,
        )
        if workspace_id is not None
        else []
    )
    reports = await _collect_ceo_reports(
        session=session,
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
            created_at_ms=user_at_ms,
        )
    )
    await session.commit()

    prompt = _build_ceo_executive_prompt(
        ledger=ledger,
        orchestrator=orchestrator,
        runs=runs,
        reports=reports,
        schedules=schedules,
        prior_messages=prior_messages,
        owner_message=payload.content,
    )
    configured_paths: dict[str, str]
    try:
        configured_paths = await load_cli_paths(session=session)
    except OSError, SQLAlchemyError:
        configured_paths = {}
    mcp_profile_hash, mcp_mount_policy, runner_sync_body = await _resolve_ceo_readonly_mcp_mount(
        session=session,
        workspace_id=payload.workspace_id,
        configured_cli_paths=configured_paths,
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
        approval_mode=ConsoleChatApprovalModeEnum.READ_ONLY.value,
        enable_web_search=False,
        prompt=prompt,
        timeout_ms=None,
        image_paths=[],
        env_context=RunnerRunEnvContextWireDict(workspace_id=payload.workspace_id),
    )
    if mcp_profile_hash is not None:
        run_payload["mcp_profile_hash"] = mcp_profile_hash
    if mcp_mount_policy is not None:
        run_payload["mcp_mount_policy"] = mcp_mount_policy

    started = time.perf_counter()
    http_timeout = runner_http_timeout_seconds(
        turn_timeout_seconds=None,
        default_http_timeout_seconds=runtime_settings.http_timeout_seconds,
    )
    try:
        sync_status = await reconcile_runner_mcp_config_if_needed(
            runner_calling=runner_calling,
            runner_sync_body=runner_sync_body,
        )
        require_runner_mcp_config_applied(sync_status=sync_status)
        exchange = await runner_calling.execute_run(
            body=validate_json_object(value=run_payload),
            timeout_seconds=http_timeout,
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        if is_http_2xx_success(status_code=exchange.status_code):
            runner_result = parse_runner_run_response(
                payload=exchange.payload,
                fallback_run_id=run_id,
                fallback_latency_ms=elapsed_ms,
            )
        else:
            runner_result = runner_http_failure_result(
                run_id=run_id,
                status_code=exchange.status_code,
                latency_ms=elapsed_ms,
            )
    except BaseExcept as error:
        runner_result, _ = runner_transport_failure_result(
            run_id=run_id,
            error=error,
            runner_url=runtime_settings.runner_url,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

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
        f"{orchestrator.cli_engine}/{orchestrator.model_id} · "
        f"{orchestrator.reasoning_effort} · {runner_result.latency_ms}ms"
    )
    reply_at_ms = max(now_epoch_ms(), user_at_ms + 1)
    session.add(
        OrganizationCeoMessageORM(
            message_id=f"ceo-msg-{uuid4().hex}",
            organization_id=org_id_str,
            role=CeoChatMessageRoleEnum.ASSISTANT.value,
            content=reply_text,
            author_label=orchestrator.display_name,
            model_receipt=receipt,
            created_at_ms=reply_at_ms,
        )
    )
    await session.commit()

    updated_messages = await _load_ceo_messages(session=session, organization_id=org_id_str)
    return CeoRoomResponse(
        organization_id=org_id_str,
        orchestrator=orchestrator,
        reports=reports,
        messages=updated_messages,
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
