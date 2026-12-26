"""CEO Room read model, executive report aggregation, MCP mount resolution, and prompt builder."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.inner_dto.types.console_wire_types import (
    RunnerCliConfigWireDict,
    RunnerMcpMountPolicyWireDict,
)
from app.console.application.mcp_registry.console_mcp_pin_sync_app import (
    resolve_canonical_mcp_workspace_id,
)
from app.console.application.mcp_registry.console_mcp_role_mount_app import (
    compute_mcp_profile_hash,
    resolve_role_mcp_mount,
)
from app.console.application.mcp_registry.console_mcp_runner_sync_app import (
    build_runner_mcp_servers_payload,
    is_runner_sync_eligible_server,
    load_ordered_mcp_servers,
)
from app.console.application.organization.console_org_control_app import (
    _fetch_org_ledger,
    _list_workspace_dag_runs,
)
from app.console.application.runtime.console_runtime_settings_app import (
    build_runner_cli_config_body,
    load_stored_excluded_build_root,
)
from app.console.database.console_hub_orm import OrganizationCeoMessageORM, ScheduleORM
from app.console.schema.hub.console_org_control_schema import (
    CeoChatMessageItem,
    CeoExecutiveReportItem,
    CeoOrchestratorSummary,
    CeoRoomResponse,
)
from app.console.utils.runner_proxy_utils import parse_run_mcp_execution_receipt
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
    OrganizationCollabPacketSchema,
    OrganizationCollabSessionSchema,
)
from app.orchestration.schema.profile.orchestration_profile_schema import ProfileResponse
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.exception import BaseExcept, OrchestrationExcept
from app.shared.filter_module.orchestration_filter import OrganizationCollabListFilter
from app.shared.ingredient_element.gateway.console_chat_enums import ConsoleCliProviderEnum
from app.shared.ingredient_element.gateway.console_hub_enums import (
    CeoChatMessageRoleEnum,
    CeoExecutiveReportKindEnum,
)
from app.shared.ingredient_element.gateway.console_mcp_registry_enums import (
    ConsoleMcpRegistryBudgetEnum,
    McpRoleScopeTargetEnum,
)
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.types.base_types import JsonValue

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


def _packet_report(
    *,
    packet: OrganizationCollabPacketSchema,
    session: OrganizationCollabSessionSchema,
    team_name_by_id: dict[str, str],
) -> CeoExecutiveReportItem:
    """Project one collaboration packet onto an executive report."""
    team_uuid = packet.from_team_id or packet.to_team_id
    team_id = str(team_uuid) if team_uuid is not None else None
    team_name = packet.from_display_name
    if team_id is not None:
        team_name = team_name_by_id.get(team_id, packet.from_display_name)
    body_parts = [packet.body_markdown.strip()]
    if packet.risk_and_status and packet.risk_and_status.strip():
        body_parts.append(f"### 리스크 및 상태\n{packet.risk_and_status.strip()}")
    if packet.decision_request and packet.decision_request.strip():
        body_parts.append(f"### 의사결정 요청\n{packet.decision_request.strip()}")
    return CeoExecutiveReportItem(
        report_id=f"packet-{packet.packet_id}",
        kind=CeoExecutiveReportKindEnum(str(packet.packet_kind)),
        team_id=team_id,
        team_name=team_name or "Team",
        dag_run_id=(
            str(packet.source_dag_run_id) if packet.source_dag_run_id is not None else None
        ),
        title=session.title,
        summary=packet.summary.strip() or session.title,
        body_markdown="\n\n".join(part for part in body_parts if part),
        status=str(session.state),
        created_at_ms=packet.created_at_ms,
    )


async def _read_terminal_summary(
    *, run_app: DagRunApplication, workspace_id: UUID, dag_run_id: UUID
) -> str | None:
    """Return the run's terminal summary, or None when it is blank or unreadable."""
    try:
        outcome = await run_app.inspect_dag_run(workspace_id=workspace_id, dag_run_id=dag_run_id)
    except BaseExcept, OrchestrationExcept:
        return None
    if (
        outcome.body_kind is not UpstreamReplyKind.RESULT
        or "terminalSummary" not in outcome.response
    ):
        return None
    summary = outcome.response["terminalSummary"]
    return (summary.strip() or None) if isinstance(summary, str) else None


def _dag_run_report(
    *, run: DagRunSchema, team_name: str, terminal_summary: str | None
) -> CeoExecutiveReportItem:
    """Project one DAG run onto a report, falling back to its state and turn usage."""
    turns = f"{run.total_turns_used}/{run.max_total_turns}"
    summary = f"상태: {run.state} · 턴 {turns}"
    body = f"**{run.title}**\n\n- 상태: `{run.state}`\n- 턴 사용량: `{turns}`"
    if terminal_summary is not None:
        summary, body = terminal_summary[:280], terminal_summary
    run_id = str(run.dag_run_id)
    return CeoExecutiveReportItem(
        report_id=f"dag-{run_id}",
        kind=CeoExecutiveReportKindEnum.DAG_SUMMARY,
        team_id=str(run.team_id) if run.team_id is not None else None,
        team_name=team_name,
        dag_run_id=run_id,
        title=run.title,
        summary=summary,
        body_markdown=body,
        status=str(run.state),
        created_at_ms=run.updated_at_ms or run.created_at_ms,
    )


async def _collect_ceo_reports(
    *,
    orchestration_calling: OrchestrationCalling,
    ledger: OrganizationLedgerResponse,
    runs: list[DagRunSchema],
) -> list[CeoExecutiveReportItem]:
    """Aggregate EXECUTIVE_REPORT / CEO_ARBITRATION packets and recent team DAG summaries.

    Args:
        orchestration_calling: Request-scoped Orchestration caller.
        ledger: Validated OrganizationLedgerResponse.
        runs: Workspace DAG runs fetched from Orchestration.
    Return:
        Newest-first list of CeoExecutiveReportItem entries.
    """
    org_id = ledger.organization.organization_id
    workspace_id = ledger.organization.workspace_id
    team_name_by_id = {str(entry.team.team_id): entry.team.name for entry in ledger.teams}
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
                    if str(packet.packet_kind) not in _REPORT_PACKET_KINDS:
                        continue
                    if packet.source_dag_run_id is not None:
                        covered_dag_ids.add(str(packet.source_dag_run_id))
                    reports.append(
                        _packet_report(
                            packet=packet,
                            session=inspected.session,
                            team_name_by_id=team_name_by_id,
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
        and str(run.dag_run_id) not in covered_dag_ids
    ]
    run_app = DagRunApplication(calling=orchestration_calling)
    for index, run in enumerate(org_runs[:_MAX_DAG_SUMMARY_REPORTS]):
        terminal_summary = (
            await _read_terminal_summary(
                run_app=run_app, workspace_id=workspace_id, dag_run_id=run.dag_run_id
            )
            if workspace_id is not None and index < _MAX_DAG_RUNS_TO_INSPECT
            else None
        )
        team_label = (
            team_name_by_id.get(str(run.team_id), "Team")
            if run.team_id is not None
            else ledger.organization.display_name
        )
        reports.append(
            _dag_run_report(run=run, team_name=team_label, terminal_summary=terminal_summary)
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
            mcp_receipt=parse_run_mcp_execution_receipt(raw=row.mcp_receipt_json),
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


async def _resolve_ceo_mcp_mount(
    *,
    session: AsyncSession,
    workspace_id: str,
    configured_cli_paths: dict[str, str],
) -> tuple[str | None, RunnerMcpMountPolicyWireDict, RunnerCliConfigWireDict, tuple[str, ...]]:
    """Resolve all enabled global and workspace MCP servers for CEO 1:1 Executive Chat.

    Args:
        session: Open async console database session.
        workspace_id: Canonical Organization workspace UUID string.
        configured_cli_paths: Persisted CLI binary path overrides.
    Return:
        Tuple of ``(mcp_profile_hash, mcp_mount_policy, runner_sync_body, mounted_server_ids)``.
    """
    excluded_build_root = await load_stored_excluded_build_root(session=session)
    servers = await load_ordered_mcp_servers(session=session)
    sync_eligible = [
        item
        for item in servers
        if is_runner_sync_eligible_server(server=item, excluded_build_root=excluded_build_root)
    ][: int(ConsoleMcpRegistryBudgetEnum.RUNNER_MAX_MCP_SERVERS)]
    canonical_ws = await resolve_canonical_mcp_workspace_id(
        session=session,
        workspace_id=workspace_id,
    )
    runner_mcp_payload = build_runner_mcp_servers_payload(
        servers=sync_eligible,
        excluded_build_root=excluded_build_root,
    )
    runner_sync_body = build_runner_cli_config_body(
        configured=configured_cli_paths,
        excluded_build_root=excluded_build_root,
        mcp_servers=runner_mcp_payload,
    )
    resolved = resolve_role_mcp_mount(
        role=McpRoleScopeTargetEnum.CHAT,
        servers=sync_eligible,
        requested_server_ids=None,
        workspace_id_str=canonical_ws,
        force_read_only=False,
        excluded_build_root=excluded_build_root,
    )
    mounted_ids = tuple(item.server_id for item in resolved.mounted_servers)
    if not resolved.mounted_servers:
        empty_policy = RunnerMcpMountPolicyWireDict(
            server_ids=[],
            require_read_only_mcp=False,
        )
        return (None, empty_policy, runner_sync_body, mounted_ids)
    profile_hash = compute_mcp_profile_hash(
        scope_label=f"ceo-room:{canonical_ws or workspace_id}",
        servers=resolved.mounted_servers,
    )
    server_ids_wire: list[JsonValue] = list(mounted_ids)
    policy = RunnerMcpMountPolicyWireDict(
        server_ids=server_ids_wire,
        require_read_only_mcp=False,
    )
    return (profile_hash, policy, runner_sync_body, mounted_ids)


def _build_ceo_executive_prompt(
    *,
    ledger: OrganizationLedgerResponse,
    orchestrator: CeoOrchestratorSummary,
    runs: list[DagRunSchema],
    reports: list[CeoExecutiveReportItem],
    schedules: list[ScheduleORM],
    prior_messages: list[CeoChatMessageItem],
    owner_message: str,
    mounted_mcp_server_ids: tuple[str, ...],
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
        mounted_mcp_server_ids: Exact enabled MCP server IDs mounted for this CEO turn.
    Return:
        Structured Korean executive prompt string with explicit live-order governance guardrails.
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
    mounted_mcp_summary = (
        ", ".join(mounted_mcp_server_ids) if mounted_mcp_server_ids else "(마운트된 MCP 서버 없음)"
    )
    return (
        f"{persona_prefix}"
        f"너는 `{ledger.organization.display_name}` 조직(id={ledger.organization.organization_id})의 "
        f"CEO 오케스트레이터 `{orchestrator.display_name}`이다. "
        f"조직 목적: {ledger.organization.purpose}\n"
        "현재 인간 오너와 1:1 임원 보고·대화창에서 대화하고 있다. "
        "실거래 주문 발주/취소, 자금 집행, 승인 없는 파일·설정 직접 변경은 절대 임의로 수행하지 말고 "
        "(항상 인간 오너의 명시적 승인 및 거버넌스 게이트를 우선 준수), "
        "조직 원장·팀 보고·DAG 현황·스케줄 상태와 아래 마운트된 MCP 서버 조회 결과를 근거로 "
        "사실에 기반해 간결하고 명확하게 보고·답변하라.\n"
        f"- 현재 마운트된 MCP 서버: {mounted_mcp_summary}\n\n"
        "## 1. 조직 팀 구성\n" + "\n".join(team_lines) + "\n\n"
        "## 2. 최근 워크스페이스 DAG 실행 현황\n" + "\n".join(run_lines) + "\n\n"
        "## 3. 최근 팀 보고서 수신함\n" + "\n".join(report_lines) + "\n\n"
        "## 4. 조직 스케줄 현황\n" + "\n".join(schedule_lines) + "\n\n"
        f"## 5. 직전 CEO 1:1 대화 기록\n{history_block}\n\n"
        f"## 6. 현재 오너 메시지\n{owner_message}\n"
    )
