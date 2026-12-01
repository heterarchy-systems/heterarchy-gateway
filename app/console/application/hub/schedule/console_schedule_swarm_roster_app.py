"""Roster planning and Orchestration AgentProfile binding for scheduled Swarms."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import status

from app.console.schema.hub.console_schedule_schema import (
    ScheduledAgentSlot,
    ScheduledSwarmRequest,
)
from app.orchestration.application.inner_dto.types.profile_types import ProfileDict
from app.orchestration.application.profile_app import ProfileApplication
from app.orchestration.schema.execution.orchestration_execution_schema import (
    ExecutionPreferenceSchema,
)
from app.orchestration.schema.profile.orchestration_profile_schema import CreateProfileRequest
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling
from app.shared.filter_module.orchestration_filter import ProfileListFilter
from app.shared.ingredient_element.gateway.upstream_reply_enums import UpstreamReplyKind
from app.shared.ingredient_element.orchestration.profile_enums import CliEngineEnum
from app.shared.ingredient_element.orchestration.swarm_enums import SwarmRoleKindEnum


@dataclass(frozen=True, slots=True, kw_only=True)
class PlannedSwarmRosterSlot:
    """Resolved Swarm roster member slot ready for profile binding and admission."""

    member_id: UUID
    roster_name: str
    role_kind: SwarmRoleKindEnum
    provider: str
    model_id: str
    effect: str
    objective: str
    allow_subagents: bool
    profile_id: UUID


def _map_configured_slot(
    *,
    slot: ScheduledAgentSlot,
    fallback_prompt: str,
) -> tuple[str, SwarmRoleKindEnum, str, str, str, str, bool]:
    """Normalize one configured ScheduledAgentSlot into Orchestration role kinds."""
    role_map: dict[str, SwarmRoleKindEnum] = {
        "COORDINATOR": SwarmRoleKindEnum.COORDINATOR,
        "VERIFIER": SwarmRoleKindEnum.VERIFIER,
        "WORKER": SwarmRoleKindEnum.WORKER,
        "LEADER_CANDIDATE": SwarmRoleKindEnum.WORKER,
    }
    role_kind = role_map.get(str(slot.role), SwarmRoleKindEnum.WORKER)
    return (
        slot.roster_name,
        role_kind,
        str(slot.provider),
        slot.model_id,
        slot.effect,
        slot.objective or fallback_prompt,
        bool(slot.allow_subagents),
    )


def _build_raw_slots(
    *,
    request: ScheduledSwarmRequest,
) -> list[tuple[str, SwarmRoleKindEnum, str, str, str, str, bool]]:
    """Build ordered (roster_name, role_kind, provider, model_id, effect, objective, allow_subagents)."""
    provider = str(request.provider)
    if request.staged_dag_waves and len(request.agent_slots) <= 1:
        worker_count = max(1, min(4, request.count - 2)) if request.count >= 3 else 1
        slots: list[tuple[str, SwarmRoleKindEnum, str, str, str, str, bool]] = [
            (
                "coordinator",
                SwarmRoleKindEnum.COORDINATOR,
                provider,
                request.model_id,
                request.effect,
                "Stage 1: Frame acceptance criteria and decompose the scheduled task.",
                False,
            )
        ]
        for idx in range(1, worker_count + 1):
            slots.append(
                (
                    f"worker-{idx}",
                    SwarmRoleKindEnum.WORKER,
                    provider,
                    request.model_id,
                    request.effect,
                    f"Stage 2 (Worker {idx}): Execute assigned investigation/implementation slice.",
                    False,
                )
            )
        slots.append(
            (
                "verifier-1",
                SwarmRoleKindEnum.VERIFIER,
                provider,
                request.model_id,
                request.effect,
                "Stage 3: Independently verify worker evidence and state VERDICT: PASS or FAIL.",
                False,
            )
        )
        return slots
    if request.agent_slots:
        return [
            _map_configured_slot(slot=slot, fallback_prompt=request.prompt)
            for slot in request.agent_slots
        ]
    if not request.autonomous_coordinator and request.count >= 3:
        manual_slots: list[tuple[str, SwarmRoleKindEnum, str, str, str, str, bool]] = [
            (
                "coordinator",
                SwarmRoleKindEnum.COORDINATOR,
                provider,
                request.model_id,
                request.effect,
                request.prompt,
                False,
            )
        ]
        for idx in range(1, request.count - 1):
            manual_slots.append(
                (
                    f"worker-{idx}",
                    SwarmRoleKindEnum.WORKER,
                    provider,
                    request.model_id,
                    request.effect,
                    request.prompt,
                    False,
                )
            )
        manual_slots.append(
            (
                "verifier-1",
                SwarmRoleKindEnum.VERIFIER,
                provider,
                request.model_id,
                request.effect,
                "Independently verify worker evidence and state VERDICT: PASS or FAIL.",
                False,
            )
        )
        return manual_slots
    return [
        (
            "coordinator",
            SwarmRoleKindEnum.COORDINATOR,
            provider,
            request.model_id,
            request.effect,
            request.prompt,
            True,
        )
    ]


async def resolve_planned_roster_slots(
    *,
    orchestration_calling: OrchestrationCalling,
    request: ScheduledSwarmRequest,
) -> list[PlannedSwarmRosterSlot]:
    """Bind each planned Swarm slot to an active Orchestration AgentProfile.

    Args:
        orchestration_calling: Authenticated Orchestration caller.
        request: Validated ScheduledSwarmRequest.
    Return:
        Ordered list of PlannedSwarmRosterSlot entries with distinct verifier profiles.
    """
    profile_app = ProfileApplication(orchestration_calling=orchestration_calling)
    listed = await profile_app.fetch_profiles(filters=ProfileListFilter(limit=64))
    existing: list[ProfileDict] = (
        listed.response
        if listed.status_code == status.HTTP_200_OK
        and listed.body_kind is UpstreamReplyKind.RESULT
        and isinstance(listed.response, list)
        else []
    )
    used_non_verifier_ids: set[str] = set()
    used_verifier_ids: set[str] = set()
    planned: list[PlannedSwarmRosterSlot] = []
    for (
        roster_name,
        role_kind,
        provider,
        model_id,
        effect,
        objective,
        allow_sub,
    ) in _build_raw_slots(request=request):
        is_verifier = role_kind is SwarmRoleKindEnum.VERIFIER
        blocked = used_non_verifier_ids if is_verifier else used_verifier_ids
        matched = [
            entry
            for entry in existing
            if entry["lifecycleState"] == "active"
            and entry["executionPreference"] is not None
            and entry["executionPreference"]["cliEngine"] == provider
            and entry["executionPreference"]["preferredModel"] == model_id
            and entry["executionPreference"]["preferredReasoning"] == effect
            and str(entry["profileId"]) not in blocked
        ]
        if matched:
            profile_id = UUID(str(matched[0]["profileId"]))
        else:
            cli_engine = (
                CliEngineEnum.AGY if provider == CliEngineEnum.AGY.value else CliEngineEnum.CODEX
            )
            created = await profile_app.create_profile(
                request=CreateProfileRequest(
                    requestId=uuid4(),
                    stableName=f"sched-{provider}-{uuid4()}",
                    displayName=f"{model_id} · {effect}",
                    preferredModel=model_id,
                    preferredReasoning=effect,
                    baseCapabilities=[],
                    executionPreference=ExecutionPreferenceSchema(
                        cliEngine=cli_engine,
                        preferredModel=model_id,
                        preferredReasoning=effect,
                        capabilities=[],
                        rolePromptDigestHex=None,
                    ),
                )
            )
            created_response = created.response
            if (
                created.status_code not in {status.HTTP_200_OK, status.HTTP_201_CREATED}
                or created.body_kind is not UpstreamReplyKind.RESULT
                or "profile" not in created_response
            ):
                raise RuntimeError("Could not provision AgentProfile for scheduled Swarm slot")
            profile_id = UUID(str(created_response["profile"]["profileId"]))
        target_set = used_verifier_ids if is_verifier else used_non_verifier_ids
        target_set.add(str(profile_id))
        planned.append(
            PlannedSwarmRosterSlot(
                member_id=uuid4(),
                roster_name=roster_name,
                role_kind=role_kind,
                provider=provider,
                model_id=model_id,
                effect=effect,
                objective=objective,
                allow_subagents=allow_sub,
                profile_id=profile_id,
            )
        )
    return planned
