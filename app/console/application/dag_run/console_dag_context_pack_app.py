"""G3 bounded turn-start context pack orchestrator combining CodeGraph and Alexandria."""

from __future__ import annotations

import asyncio
import hashlib
from uuid import UUID

from pydantic import ValidationError

from app.console.application.dag_run.console_dag_context_alexandria_app import (
    assemble_alexandria_brief_slice,
)
from app.console.application.dag_run.console_dag_context_codegraph_app import (
    assemble_codegraph_slice,
)
from app.console.schema.dag_run.console_dag_context_pack_schema import (
    AlexandriaBriefEntrySchema,
    AssembleTurnContextPackRequest,
    DeliveredContextHashSchema,
    TurnContextPackSchema,
    normalize_seed_paths,
)
from app.console.schema.dag_run.console_dag_run_schema import ConsoleLaunchDagRunRequest
from app.console.utils.time_utils import now_epoch_ms
from app.shared.api_calling_box.alexandria_calling import AlexandriaCalling
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunContextPackBudgetEnum,
    DagRunContextPackStatusEnum,
)


def _merge_delivered_hashes(
    *,
    previously_delivered: list[DeliveredContextHashSchema],
    entries: list[AlexandriaBriefEntrySchema],
    suppressed: list[DeliveredContextHashSchema],
) -> list[DeliveredContextHashSchema]:
    """Produce cumulative ``(contextId, contentHash)`` list preserving Round 1+ history.

    Args:
        previously_delivered: Caller-supplied cumulative hashes from prior rounds.
        entries: Newly delivered or updated Alexandria brief entries that fit the brief budget.
        suppressed: Previously delivered unchanged note markers retained across turns.
    Return:
        Deduplicated ordered list of active ``DeliveredContextHashSchema`` pairs.
    """
    by_id: dict[str, DeliveredContextHashSchema] = {}
    for item in previously_delivered:
        by_id[item.context_id] = item
    for item in suppressed:
        by_id[item.context_id] = item
    for entry in entries:
        by_id[entry.context_id] = DeliveredContextHashSchema(
            contextId=entry.context_id,
            contentHash=entry.content_hash,
        )
    result = list(by_id.values())
    return result


class ConsoleDagRunContextPackApplication:
    """G3 bounded TurnContextPack assembly service isolating CodeGraph and Alexandria."""

    def __init__(self, *, alexandria_calling: AlexandriaCalling | None) -> None:
        """Bind pooled Alexandria HTTP caller for bounded brief retrieval.

        Args:
            alexandria_calling: Pooled Alexandria HTTP caller, or None for fail-open CodeGraph-only.
        Return:
            None.
        """
        self._alexandria_calling = alexandria_calling

    async def assemble_context_pack(
        self,
        *,
        request: AssembleTurnContextPackRequest,
    ) -> TurnContextPackSchema:
        """Concurrently assemble CodeGraph + Alexandria slices within strict byte & 1.5s bounds.

        Args:
            request: Validated G3 assembly parameters including budgets and previouslyDelivered.
        Return:
            Fail-open TurnContextPackSchema ready for turn dispatch or #seq preview.
        """
        seed_paths = list(dict.fromkeys([*request.write_files, *request.cited_paths]))
        timeout_seconds = float(request.timeout_ms) / 1000.0
        (cg_slice, cg_reason), (alex_slice, alex_reason) = await asyncio.gather(
            assemble_codegraph_slice(
                goal=request.goal,
                seed_paths=seed_paths,
                workspace_host_path=request.workspace_host_path,
                byte_budget=request.code_graph_byte_budget,
                timeout_seconds=timeout_seconds,
            ),
            assemble_alexandria_brief_slice(
                alexandria_calling=self._alexandria_calling,
                goal=request.goal,
                project=request.project,
                workspace_id=request.workspace_id,
                previously_delivered=request.previously_delivered,
                byte_budget=request.alexandria_byte_budget,
                record_budget=request.alexandria_record_budget,
                timeout_seconds=timeout_seconds,
            ),
        )
        degraded = [item for item in (cg_reason, alex_reason) if item is not None]
        pack_status = (
            DagRunContextPackStatusEnum.COMPLETE
            if not degraded
            else (
                DagRunContextPackStatusEnum.DEGRADED_EMPTY
                if len(degraded) >= 2
                else DagRunContextPackStatusEnum.PARTIAL_DEGRADED
            )
        )
        sections = [
            part
            for part in (
                f"## Turn Context Pack (Round {request.round_ordinal})",
                cg_slice.rendered_markdown,
                alex_slice.context_brief_markdown,
            )
            if part
        ]
        rendered_prompt = "\n\n".join(sections)
        delivered_hashes = _merge_delivered_hashes(
            previously_delivered=request.previously_delivered,
            entries=alex_slice.entries,
            suppressed=alex_slice.suppressed_already_delivered,
        )
        digest_seed = f"{request.node_id or ''}:{request.round_ordinal}:{rendered_prompt}"
        pack_digest = hashlib.sha256(digest_seed.encode()).hexdigest()[:24]
        result = TurnContextPackSchema(
            packId=f"ctxp_{pack_digest}",
            status=pack_status,
            codeGraphSlice=cg_slice,
            alexandriaBriefSlice=alex_slice,
            deliveredContextHashes=delivered_hashes,
            degradedReasons=degraded,
            renderedPromptSection=rendered_prompt,
            totalBytes=len(rendered_prompt.encode()),
            assembledAtMs=now_epoch_ms(),
        )
        return result


async def assemble_optional_launch_turn_context_pack(
    *,
    workspace_id: UUID,
    request: ConsoleLaunchDagRunRequest,
    verified_root_path: str | None,
    alexandria_calling: AlexandriaCalling | None,
) -> TurnContextPackSchema | None:
    """Assemble an optional fail-open G3 TurnContextPack when opted into on Console DAG launch.

    Args:
        workspace_id: Target Workspace UUID from the HTTP launch path.
        request: Validated ConsoleLaunchDagRunRequest carrying optional G3 opt-in flags.
        verified_root_path: Authoritative host root path decoded from Forge workspace inventory.
        alexandria_calling: Optional pooled Alexandria HTTP caller.
    Return:
        TurnContextPackSchema when opted in, else None without adding preflight latency.
    """
    options = request.turn_context_pack_options
    if not request.include_turn_context_pack and options is None:
        return None
    slot_write_files: list[str] = []
    for slot in request.agent_slots or []:
        for path in slot.write_files or []:
            try:
                slot_write_files.extend(normalize_seed_paths(paths=[path], label="writeFiles"))
            except ValueError:
                continue
    max_seeds = int(DagRunContextPackBudgetEnum.MAX_PATH_SEEDS)
    write_files = list(
        dict.fromkeys([*(options.write_files if options else []), *slot_write_files])
    )[:max_seeds]
    bounded_goal = request.prompt.strip()[:16_000]
    try:
        pack_request = AssembleTurnContextPackRequest(
            goal=bounded_goal,
            writeFiles=write_files,
            citedPaths=options.cited_paths if options else [],
            workspaceId=str(workspace_id),
            project=options.project if options else None,
            workspaceHostPath=verified_root_path or request.workspace_host_path,
            nodeId=request.dag_target.node_id if request.dag_target is not None else None,
            roundOrdinal=1,
            previouslyDelivered=options.previously_delivered if options else [],
            codeGraphByteBudget=(
                options.code_graph_byte_budget
                if options
                else int(DagRunContextPackBudgetEnum.MAX_CODEGRAPH_SLICE_BYTES)
            ),
            alexandriaByteBudget=(
                options.alexandria_byte_budget
                if options
                else int(DagRunContextPackBudgetEnum.MAX_ALEXANDRIA_BRIEF_BYTES)
            ),
            alexandriaRecordBudget=(
                options.alexandria_record_budget
                if options
                else int(DagRunContextPackBudgetEnum.MAX_ALEXANDRIA_RECORDS)
            ),
            timeoutMs=(
                options.timeout_ms
                if options
                else int(DagRunContextPackBudgetEnum.UPSTREAM_TIMEOUT_MS)
            ),
        )
    except ValidationError:
        return None
    result = await ConsoleDagRunContextPackApplication(
        alexandria_calling=alexandria_calling,
    ).assemble_context_pack(request=pack_request)
    return result
