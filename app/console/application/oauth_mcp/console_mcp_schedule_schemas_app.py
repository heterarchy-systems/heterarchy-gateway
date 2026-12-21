"""MCP JSON Schema input declarations for autonomous schedule management tools."""

from __future__ import annotations

from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    McpToolArrayPropertySchema,
    McpToolInputSchema,
    McpToolPropertySchema,
)


def list_schedules_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_list_schedules.

    Args:
        None.
    Return:
        McpToolInputSchema with optional workspace_id, team_id, and approval_state filters.
    """
    return McpToolInputSchema(
        type="object",
        properties={
            "workspace_id": McpToolPropertySchema(
                type="string",
                description="Optional workspace UUID or project ID filter.",
            ),
            "team_id": McpToolPropertySchema(
                type="string",
                description="Optional Organization Team UUID filter.",
            ),
            "organization_id": McpToolPropertySchema(
                type="string",
                description="Optional native Organization UUID filter.",
            ),
            "approval_state": McpToolPropertySchema(
                type="string",
                description="Optional approval_state filter: approved, pending_ceo_approval, or rejected.",
            ),
        },
        required=[],
        additional_properties=False,
    )


def create_schedule_input_schema() -> McpToolInputSchema:
    """Build agent-friendly input schema for heterarchy_create_schedule.

    Args:
        None.
    Return:
        McpToolInputSchema declaring title, action_kind, prompt, cadence, team, and approval fields.
    """
    return McpToolInputSchema(
        type="object",
        properties={
            "title": McpToolPropertySchema(
                type="string",
                description="Schedule title (1..160 chars).",
            ),
            "action_kind": McpToolPropertySchema(
                type="string",
                description="Scheduled execution kind: 'discussion', 'chat', or 'dag'.",
            ),
            "prompt": McpToolPropertySchema(
                type="string",
                description="Discussion agenda, CLI chat prompt, or autonomous DAG objective.",
            ),
            "trigger_kind": McpToolPropertySchema(
                type="string",
                description="Trigger cadence kind: 'cron' or 'once' (inferred if omitted).",
            ),
            "cron_expression": McpToolPropertySchema(
                type="string",
                description="Five-field cron expression (e.g. '0 9 * * 1') when trigger_kind is 'cron'.",
            ),
            "offset_minutes": McpToolPropertySchema(
                type="integer",
                description="Minutes from now for 'once' trigger when run_at_ms is omitted (default 60).",
            ),
            "run_at_ms": McpToolPropertySchema(
                type="integer",
                description="Explicit future UTC epoch milliseconds for 'once' trigger.",
            ),
            "timezone": McpToolPropertySchema(
                type="string",
                description="IANA timezone identifier (default 'Asia/Seoul').",
            ),
            "frequency_label": McpToolPropertySchema(
                type="string",
                description="Optional human-readable cadence label.",
            ),
            "workspace_id": McpToolPropertySchema(
                type="string",
                description="Optional workspace UUID (required for 'dag' actions).",
            ),
            "workspace_name": McpToolPropertySchema(
                type="string",
                description="Optional workspace display name (default 'General').",
            ),
            "workspace_path": McpToolPropertySchema(
                type="string",
                description="Optional absolute local workspace directory path.",
            ),
            "team_id": McpToolPropertySchema(
                type="string",
                description="Optional Organization Team UUID to staff Discussion/Chat/DAG dynamically.",
            ),
            "team_name": McpToolPropertySchema(
                type="string",
                description="Optional Organization Team display name.",
            ),
            "organization_id": McpToolPropertySchema(
                type="string",
                description=(
                    "Optional native Organization UUID owning team_id (requires team_id); the "
                    "Organization ledger supplies the team roster and organizer."
                ),
            ),
            "organizer_profile_id": McpToolPropertySchema(
                type="string",
                description=(
                    "Agent Profile UUID of the party placing or hosting this schedule (e.g. CEO "
                    "orchestrator or calling team member). Recorded and convened as organizer (주최자)."
                ),
            ),
            "caller_dag_run_id": McpToolPropertySchema(
                type="string",
                description=(
                    "Optional originating DAG run UUID to auto-resolve the calling member's "
                    "profileId as organizer_profile_id."
                ),
            ),
            "caller_dag_member_id": McpToolPropertySchema(
                type="string",
                description=(
                    "Optional originating DAG member UUID or rosterName (e.g. 'coordinator', "
                    "'worker-1') paired with caller_dag_run_id."
                ),
            ),
            "provider": McpToolPropertySchema(
                type="string",
                description=(
                    "Explicit CLI provider ('claude', 'agy', or 'codex') when scheduling outside "
                    "an organization without organizer_profile_id (no default model exists)."
                ),
            ),
            "model_id": McpToolPropertySchema(
                type="string",
                description=(
                    "Explicit active model identifier when scheduling outside an organization "
                    "without organizer_profile_id (no default model exists)."
                ),
            ),
            "effect": McpToolPropertySchema(
                type="string",
                description="Optional reasoning effort slug (e.g. 'high', 'medium', 'extra') for explicit model_id.",
            ),
            "skill_package_id": McpToolPropertySchema(
                type="string",
                description="Optional Skill Package ID to attach.",
            ),
            "discussion_max_rounds": McpToolPropertySchema(
                type="integer",
                description="Max discussion rounds (2..16, default 3) for 'discussion' actions.",
            ),
            "dag_write_access": McpToolPropertySchema(
                type="boolean",
                description="Enable workspace writes (approve_for_me) for 'dag' actions (<60m cron escalates to CEO).",
            ),
            "full_access": McpToolPropertySchema(
                type="boolean",
                description="Request full host access (always escalates to pending_ceo_approval).",
            ),
            "inject_prior_summary": McpToolPropertySchema(
                type="boolean",
                description="Prepend latest completed occurrence result_summary on next run (default true).",
            ),
            "requires_ceo_approval": McpToolPropertySchema(
                type="boolean",
                description="Explicitly hold schedule in pending_ceo_approval for CEO sign-off.",
            ),
            "escalation_reason": McpToolPropertySchema(
                type="string",
                description="Optional explanation when requires_ceo_approval or full_access is set.",
            ),
            "source_session_id": McpToolPropertySchema(
                type="string",
                description="Optional originating Discussion or chat session ID.",
            ),
            "on_parked": McpToolPropertySchema(
                type="string",
                description="Behavior when an earlier occurrence is parked: skip, continue, or safe_mode_tick.",
            ),
            "max_tick_duration_seconds": McpToolPropertySchema(
                type="integer",
                description="Optional per-tick runtime cap in seconds (<= 85% min cron interval).",
            ),
            "max_consecutive_failures": McpToolPropertySchema(
                type="integer",
                description="Consecutive failure/degraded cap opening circuit breaker (0..100, 0 disables).",
            ),
            "settlement_mode": McpToolPropertySchema(
                type="string",
                description="Optional DAG settlement mode: FORGE_WORKTREE_COMMIT or STRUCTURED_DECISION_RECEIPT.",
            ),
            "ceo_full_delegation": McpToolPropertySchema(
                type="boolean",
                description="Whether the CEO delegated bounded degraded DAG settlement authority.",
            ),
            "allow_degraded_ceo_settlement": McpToolPropertySchema(
                type="boolean",
                description="Whether eligible partial-roster degraded DAG settlement is permitted.",
            ),
            "forced_full_audit_every_k": McpToolPropertySchema(
                type="integer",
                description="Optional cadence K (1..1000) forcing full LLM audit every K ticks.",
            ),
        },
        required=["title", "action_kind", "prompt"],
        additional_properties=False,
    )


def update_schedule_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_update_schedule.

    Args:
        None.
    Return:
        McpToolInputSchema declaring schedule_id and mutable schedule fields.
    """
    return McpToolInputSchema(
        type="object",
        properties={
            "schedule_id": McpToolPropertySchema(
                type="string",
                description="Target schedule identifier (e.g. 'sched-...').",
            ),
            "title": McpToolPropertySchema(type="string", description="Optional updated title."),
            "prompt": McpToolPropertySchema(
                type="string",
                description="Optional updated agenda/message/DAG prompt.",
            ),
            "trigger_kind": McpToolPropertySchema(
                type="string",
                description="Optional updated trigger kind: 'cron' or 'once'.",
            ),
            "cron_expression": McpToolPropertySchema(
                type="string",
                description="Optional updated five-field cron expression.",
            ),
            "offset_minutes": McpToolPropertySchema(
                type="integer",
                description="Optional minutes from now to reschedule as a one-shot trigger.",
            ),
            "run_at_ms": McpToolPropertySchema(
                type="integer",
                description="Optional explicit future UTC epoch ms for one-shot trigger.",
            ),
            "timezone": McpToolPropertySchema(
                type="string",
                description="Optional updated IANA timezone.",
            ),
            "frequency_label": McpToolPropertySchema(
                type="string",
                description="Optional updated cadence label.",
            ),
            "team_id": McpToolPropertySchema(
                type="string",
                description="Optional updated Team UUID (empty string clears).",
            ),
            "team_name": McpToolPropertySchema(
                type="string",
                description="Optional updated Team display name (empty string clears).",
            ),
            "organization_id": McpToolPropertySchema(
                type="string",
                description=(
                    "Optional updated native Organization UUID (empty string clears; requires "
                    "team_id)."
                ),
            ),
            "organizer_profile_id": McpToolPropertySchema(
                type="string",
                description=(
                    "Optional updated Agent Profile UUID of the schedule organizer (주최자)."
                ),
            ),
            "enabled": McpToolPropertySchema(
                type="boolean",
                description="Optional enabled toggle (cannot self-approve pending/rejected schedules).",
            ),
            "dag_write_access": McpToolPropertySchema(
                type="boolean",
                description="Optional updated workspace write flag for DAG schedules.",
            ),
            "full_access": McpToolPropertySchema(
                type="boolean",
                description="Optional full host access request (triggers CEO approval gate).",
            ),
            "inject_prior_summary": McpToolPropertySchema(
                type="boolean",
                description="Optional prior summary continuity toggle.",
            ),
            "requires_ceo_approval": McpToolPropertySchema(
                type="boolean",
                description="Optional explicit CEO approval escalation flag.",
            ),
            "escalation_reason": McpToolPropertySchema(
                type="string",
                description="Optional updated escalation reason.",
            ),
            "on_parked": McpToolPropertySchema(
                type="string",
                description="Optional updated parked policy: skip, continue, or safe_mode_tick.",
            ),
            "max_tick_duration_seconds": McpToolPropertySchema(
                type="integer",
                description="Optional updated per-tick runtime cap in seconds (<= 85% min cron interval).",
            ),
            "max_consecutive_failures": McpToolPropertySchema(
                type="integer",
                description="Optional updated circuit breaker threshold (0..100, 0 disables).",
            ),
            "settlement_mode": McpToolPropertySchema(
                type="string",
                description="Optional updated DAG settlement mode: FORGE_WORKTREE_COMMIT or STRUCTURED_DECISION_RECEIPT.",
            ),
            "ceo_full_delegation": McpToolPropertySchema(
                type="boolean",
                description="Optional updated CEO full delegation flag for DAG schedules.",
            ),
            "allow_degraded_ceo_settlement": McpToolPropertySchema(
                type="boolean",
                description="Optional updated degraded CEO settlement flag for DAG schedules.",
            ),
            "forced_full_audit_every_k": McpToolPropertySchema(
                type="integer",
                description="Optional updated cadence K (1..1000) forcing full LLM audit every K ticks.",
            ),
        },
        required=["schedule_id"],
        additional_properties=False,
    )


def schedule_id_only_input_schema(*, allow_request_id: bool) -> McpToolInputSchema:
    """Build input schema for heterarchy_delete_schedule or heterarchy_run_schedule_now.

    Args:
        allow_request_id: When True, allow an optional idempotent request_id UUID parameter.
    Return:
        McpToolInputSchema requiring schedule_id.
    """
    props: dict[str, McpToolPropertySchema | McpToolArrayPropertySchema] = {
        "schedule_id": McpToolPropertySchema(
            type="string",
            description="Target schedule identifier (e.g. 'sched-...').",
        )
    }
    if allow_request_id:
        props["request_id"] = McpToolPropertySchema(
            type="string",
            description="Optional idempotent UUID for this manual execution trigger.",
        )
    return McpToolInputSchema(
        type="object",
        properties=props,
        required=["schedule_id"],
        additional_properties=False,
    )
