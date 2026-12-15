"""Read-only MCP tool exposing deduplicated installed Antigravity and Codex skills."""

import asyncio
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.console.application.oauth_mcp.console_mcp_organization_tools_app import render_mcp_json
from app.console.application.oauth_mcp.tools.console_mcp_tool_arg_helpers import (
    optional_bool_argument,
)
from app.console.schema.hub.console_hub_schema import ClientSkillItem
from app.console.schema.oauth_mcp.console_oauth_mcp_schema import (
    McpInstalledSkillItem,
    McpInstalledSkillsResult,
    McpToolInputSchema,
    McpToolPropertySchema,
)
from app.console.schema.types.console_oauth_mcp_types import ToolArguments
from app.console.utils.skill_scan_utils import read_antigravity_skills, read_codex_skills
from app.shared.api_calling_box.orchestration_calling import OrchestrationCalling

LIST_INSTALLED_SKILLS_DESCRIPTION = (
    "List installed global Antigravity and Codex skills deduplicated by skill ID, with "
    "display name, description, installing clients (['antigravity', 'codex']), and "
    "is_persona flag (true for persona-* Mission Persona skills). Read-only."
)


@dataclass(frozen=True, slots=True, kw_only=True)
class _MergedSkillEntry:
    """Immutable entry merging identical skill IDs discovered across multiple clients."""

    skill_id: str
    name: str
    description: str
    clients: tuple[str, ...]


def list_installed_skills_input_schema() -> McpToolInputSchema:
    """Build input schema for heterarchy_list_installed_skills.

    Args:
        None.
    Return:
        McpToolInputSchema accepting an optional only_personas boolean filter.
    """
    result = McpToolInputSchema(
        type="object",
        properties={
            "only_personas": McpToolPropertySchema(
                type="boolean",
                description="When true, return only skills whose id starts with 'persona-'.",
            )
        },
        required=[],
        additional_properties=False,
    )
    return result


def _merge_skill_item(*, merged: dict[str, _MergedSkillEntry], item: ClientSkillItem) -> None:
    """Insert or merge one discovered ClientSkillItem into the deduplication table.

    Args:
        merged: Mutable mapping from skill ID to immutable merged entry.
        item: Discovered skill metadata from one client scanner.
    Return:
        None.
    """
    existing = merged.get(item.id)
    if existing is None:
        merged[item.id] = _MergedSkillEntry(
            skill_id=item.id,
            name=item.name,
            description=item.description,
            clients=(item.client,),
        )
        return
    clients = (
        existing.clients
        if item.client in existing.clients
        else tuple(sorted((*existing.clients, item.client)))
    )
    description = existing.description if existing.description else item.description
    merged[item.id] = _MergedSkillEntry(
        skill_id=existing.skill_id,
        name=existing.name,
        description=description,
        clients=clients,
    )


def _collect_installed_skills(*, only_personas: bool) -> McpInstalledSkillsResult:
    """Scan local Antigravity and Codex skill directories and deduplicate by skill ID.

    Args:
        only_personas: When True, filter to skills whose ID starts with 'persona-'.
    Return:
        Structured McpInstalledSkillsResult sorted with persona skills first.
    """
    merged: dict[str, _MergedSkillEntry] = {}
    for item in (*read_antigravity_skills(), *read_codex_skills()):
        _merge_skill_item(merged=merged, item=item)
    items = [
        McpInstalledSkillItem(
            id=entry.skill_id,
            name=entry.name,
            description=entry.description,
            clients=sorted(entry.clients),
            is_persona=entry.skill_id.startswith("persona-"),
        )
        for entry in merged.values()
        if not only_personas or entry.skill_id.startswith("persona-")
    ]
    items.sort(key=lambda skill: (not skill.is_persona, skill.id.lower()))
    persona_count = sum(1 for skill in items if skill.is_persona)
    result = McpInstalledSkillsResult(
        skills=items,
        total=len(items),
        persona_count=persona_count,
    )
    return result


async def list_installed_skills_mcp_tool(
    arguments: ToolArguments,
    _session: AsyncSession,
    _orchestration_calling: OrchestrationCalling,
) -> str:
    """Discover and return deduplicated Antigravity and Codex installed skills.

    Args:
        arguments: Tool arguments optionally carrying only_personas.
        _session: Unused console database session.
        _orchestration_calling: Unused Orchestration caller.
    Return:
        JSON text of McpInstalledSkillsResult.
    """
    only_personas = optional_bool_argument(
        arguments=arguments,
        name="only_personas",
        default=False,
    )
    collected = await asyncio.to_thread(
        _collect_installed_skills,
        only_personas=only_personas,
    )
    result = render_mcp_json(model=collected)
    return result
