"""Strict G3 request and response contracts for bounded turn-start context pack assembly."""

from pathlib import PurePosixPath
from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, field_validator, model_validator

from app.console.schema.types.console_dag_run_types import (
    DagRunContextPackDegradedSource,
    DagRunContextPackDeliveryStatus,
    DagRunContextPackStatus,
)
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    DagRunContextPackBudgetEnum,
)
from app.shared.types.wire_scalar_types import (
    fill_optional_wire_keys,
    reject_control_chars,
    require_non_blank_str,
)

_MAX_CG_BYTES = int(DagRunContextPackBudgetEnum.MAX_CODEGRAPH_SLICE_BYTES)
_MAX_ALEX_BYTES = int(DagRunContextPackBudgetEnum.MAX_ALEXANDRIA_BRIEF_BYTES)
_MAX_ALEX_RECORDS = int(DagRunContextPackBudgetEnum.MAX_ALEXANDRIA_RECORDS)
_DEFAULT_TIMEOUT_MS = int(DagRunContextPackBudgetEnum.UPSTREAM_TIMEOUT_MS)
_MAX_PATH_SEEDS = int(DagRunContextPackBudgetEnum.MAX_PATH_SEEDS)
_MAX_PREV_DELIVERED = int(DagRunContextPackBudgetEnum.MAX_PREVIOUSLY_DELIVERED)

_CONTEXT_PACK_OPTIONS_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("writeFiles", []),
    ("citedPaths", []),
    ("project", None),
    ("previouslyDelivered", []),
    ("codeGraphByteBudget", _MAX_CG_BYTES),
    ("alexandriaByteBudget", _MAX_ALEX_BYTES),
    ("alexandriaRecordBudget", _MAX_ALEX_RECORDS),
    ("timeoutMs", _DEFAULT_TIMEOUT_MS),
)

_ASSEMBLE_PACK_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("writeFiles", []),
    ("citedPaths", []),
    ("workspaceId", None),
    ("project", None),
    ("workspaceHostPath", None),
    ("nodeId", None),
    ("roundOrdinal", 1),
    ("previouslyDelivered", []),
    ("codeGraphByteBudget", _MAX_CG_BYTES),
    ("alexandriaByteBudget", _MAX_ALEX_BYTES),
    ("alexandriaRecordBudget", _MAX_ALEX_RECORDS),
    ("timeoutMs", _DEFAULT_TIMEOUT_MS),
)


def normalize_seed_paths(*, paths: list[str], label: str) -> list[str]:
    """Validate and deduplicate relative seed file paths for CodeGraph queries.

    Args:
        paths: Candidate relative workspace file paths.
        label: Field name used in diagnostic validation messages.
    Return:
        Deduplicated normalized POSIX relative paths safe for CLI arguments.
    """
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        cleaned = reject_control_chars(value=raw, allow_newlines=False, label=label).strip()
        require_non_blank_str(value=cleaned, label=label)
        if cleaned.startswith("-"):
            raise ValueError(f"{label} entry must not start with '-'")
        posix = cleaned.replace("\\", "/")
        pure = PurePosixPath(posix)
        if pure.is_absolute() or ".." in pure.parts:
            raise ValueError(f"{label} entry '{raw}' must be a normalized workspace-relative path")
        rel = pure.as_posix()
        if rel not in (".", "") and rel not in seen:
            seen.add(rel)
            normalized.append(rel)
    result = normalized
    return result


def _validate_host_path_string(*, value: str | None) -> str | None:
    """Validate optional absolute workspace host directory syntax without filesystem probing.

    Args:
        value: Optional raw workspace host path.
    Return:
        Cleaned host path string or None.
    """
    if value is None:
        return None
    cleaned = reject_control_chars(
        value=value, allow_newlines=False, label="workspaceHostPath"
    ).strip()
    require_non_blank_str(value=cleaned, label="workspaceHostPath")
    result = cleaned
    return result


class DeliveredContextHashSchema(StrictSchemaModel):
    """Member-scoped `(contextId, contentHash)` identity pair used for Round 2+ dedup."""

    context_id: Annotated[
        str,
        Field(
            alias="contextId",
            min_length=1,
            max_length=256,
            description="Canonical Alexandria context note identifier.",
        ),
    ]
    content_hash: Annotated[
        str,
        Field(
            alias="contentHash",
            min_length=1,
            max_length=256,
            description="Content digest delivered in an earlier turn/round.",
        ),
    ]


class CodeGraphSignatureRecordSchema(StrictSchemaModel):
    """Compact impacted CodeGraph symbol signature extracted for turn injection."""

    symbol_name: Annotated[str, Field(alias="symbolName")]
    qualified_name: Annotated[str, Field(alias="qualifiedName")]
    kind: Annotated[str, Field(description="Symbol kind (function, class, method, etc.).")]
    file_path: Annotated[str, Field(alias="filePath")]
    start_line: Annotated[int, Field(alias="startLine", ge=1)]
    signature: Annotated[str, Field(description="Compact function or type signature.")]
    symbol_digest: Annotated[str, Field(alias="symbolDigest")]


class CodeGraphHopRelationSchema(StrictSchemaModel):
    """Compact 1-hop caller or callee callgraph relationship."""

    direction: Annotated[Literal["caller", "callee"], Field(description="1-hop direction.")]
    symbol_name: Annotated[str, Field(alias="symbolName")]
    target_name: Annotated[str, Field(alias="targetName")]
    file_path: Annotated[str, Field(alias="filePath")]
    line: Annotated[int, Field(ge=0)]


class CodeGraphSliceSchema(StrictSchemaModel):
    """Bounded CodeGraph context slice capped strictly at <= 12,000 UTF-8 bytes."""

    signatures: Annotated[
        list[CodeGraphSignatureRecordSchema],
        Field(description="Impacted symbol signatures ordered by seed file relevance."),
    ]
    hop_relations: Annotated[
        list[CodeGraphHopRelationSchema],
        Field(alias="hopRelations", description="Bounded 1-hop caller/callee edges."),
    ]
    affected_tests: Annotated[
        list[str],
        Field(alias="affectedTests", description="Minimal affected test paths."),
    ]
    rendered_markdown: Annotated[
        str,
        Field(alias="renderedMarkdown", description="Rendered CodeGraph prompt section."),
    ]
    byte_budget: Annotated[int, Field(alias="byteBudget", ge=256, le=_MAX_CG_BYTES)]
    total_bytes: Annotated[int, Field(alias="totalBytes", ge=0, le=_MAX_CG_BYTES)]
    truncated: Annotated[bool, Field(description="True when bounded by byte or record limits.")]

    @model_validator(mode="after")
    def validate_byte_budget(self) -> Self:
        """Enforce exact UTF-8 byte accounting within the 12,000-byte CodeGraph slice ceiling.

        Args:
            None.
        Return:
            Validated CodeGraphSliceSchema instance.
        """
        actual_bytes = len(self.rendered_markdown.encode("utf-8"))
        if actual_bytes > self.byte_budget or actual_bytes != self.total_bytes:
            raise ValueError(
                f"codeGraphSlice totalBytes ({self.total_bytes}) mismatch or exceeds "
                f"byteBudget ({self.byte_budget})"
            )
        result = self
        return result


class AlexandriaBriefEntrySchema(StrictSchemaModel):
    """One active ADR or CURRENT compact entry delivered inside Alexandria brief slice."""

    context_id: Annotated[str, Field(alias="contextId")]
    title: Annotated[str, Field(description="Delivered context title.")]
    score: Annotated[float, Field(description="HYBRID retrieval relevance score.")]
    content_hash: Annotated[str, Field(alias="contentHash")]
    delivery_status: Annotated[
        DagRunContextPackDeliveryStatus,
        Field(alias="deliveryStatus", description="new or changed vs previouslyDelivered."),
    ]
    summary_markdown: Annotated[str, Field(alias="summaryMarkdown")]
    delivered_bytes: Annotated[int, Field(alias="deliveredBytes", ge=0)]


class AlexandriaBriefSliceSchema(StrictSchemaModel):
    """Bounded HYBRID Alexandria brief capped at 16,000 UTF-8 bytes and 8 records."""

    strategy: Annotated[str, Field(description="Retrieval strategy (HYBRID).")]
    byte_budget: Annotated[int, Field(alias="byteBudget", ge=256, le=_MAX_ALEX_BYTES)]
    record_budget: Annotated[int, Field(alias="recordBudget", ge=1, le=_MAX_ALEX_RECORDS)]
    total_bytes: Annotated[int, Field(alias="totalBytes", ge=0, le=_MAX_ALEX_BYTES)]
    entries: Annotated[list[AlexandriaBriefEntrySchema], Field(max_length=_MAX_ALEX_RECORDS)]
    suppressed_already_delivered: Annotated[
        list[DeliveredContextHashSchema],
        Field(
            alias="suppressedAlreadyDelivered",
            description="Unchanged (contextId, contentHash) notes suppressed in Round 2+.",
        ),
    ]
    omitted_context_ids: Annotated[
        list[str],
        Field(alias="omittedContextIds", description="Notes truncated due to byte/record caps."),
    ]
    context_brief_markdown: Annotated[
        str,
        Field(alias="contextBriefMarkdown", description="Rendered Alexandria brief Markdown."),
    ]
    truncated: Annotated[bool, Field(description="True when entries or bytes were truncated.")]

    @model_validator(mode="after")
    def validate_brief_budgets(self) -> Self:
        """Enforce exact UTF-8 byte ceiling and record ceiling on Alexandria brief output.

        Args:
            None.
        Return:
            Validated AlexandriaBriefSliceSchema instance.
        """
        actual_bytes = len(self.context_brief_markdown.encode("utf-8"))
        if actual_bytes > self.byte_budget or actual_bytes != self.total_bytes:
            raise ValueError(
                f"alexandriaBriefSlice totalBytes ({self.total_bytes}) mismatch or exceeds "
                f"byteBudget ({self.byte_budget})"
            )
        if len(self.entries) > self.record_budget:
            raise ValueError("alexandriaBriefSlice entries exceed recordBudget")
        result = self
        return result


class ContextPackDegradedReasonSchema(StrictSchemaModel):
    """Fail-open auxiliary degradation metadata explaining an empty or partial slice."""

    source: Annotated[
        DagRunContextPackDegradedSource,
        Field(description="Auxiliary source (codegraph or alexandria)."),
    ]
    reason_code: Annotated[
        str, Field(alias="reasonCode", description="Machine-readable degraded reason code.")
    ]
    message: Annotated[str, Field(description="Concise sanitized diagnostic summary.")]


class TurnContextPackSchema(StrictSchemaModel):
    """Bounded, deduped turn-start context pack combining CodeGraph and Alexandria slices."""

    pack_id: Annotated[str, Field(alias="packId")]
    status: Annotated[DagRunContextPackStatus, Field(description="complete or degraded status.")]
    code_graph_slice: Annotated[CodeGraphSliceSchema, Field(alias="codeGraphSlice")]
    alexandria_brief_slice: Annotated[
        AlexandriaBriefSliceSchema, Field(alias="alexandriaBriefSlice")
    ]
    delivered_context_hashes: Annotated[
        list[DeliveredContextHashSchema],
        Field(
            alias="deliveredContextHashes",
            description="Cumulative (contextId, contentHash) identities active for Round 2+ dedup.",
        ),
    ]
    degraded_reasons: Annotated[
        list[ContextPackDegradedReasonSchema],
        Field(alias="degradedReasons", description="Fail-open auxiliary diagnostic reasons."),
    ]
    rendered_prompt_section: Annotated[
        str,
        Field(
            alias="renderedPromptSection",
            description="Combined bounded Markdown prompt section ready for #seq injection.",
        ),
    ]
    total_bytes: Annotated[int, Field(alias="totalBytes", ge=0)]
    assembled_at_ms: Annotated[int, Field(alias="assembledAtMs", ge=0)]

    @model_validator(mode="after")
    def validate_total_bytes(self) -> Self:
        """Enforce exact byte count on the rendered prompt section.

        Args:
            None.
        Return:
            Validated TurnContextPackSchema instance.
        """
        actual = len(self.rendered_prompt_section.encode("utf-8"))
        if actual != self.total_bytes:
            raise ValueError(
                "TurnContextPackSchema.totalBytes must match renderedPromptSection bytes"
            )
        result = self
        return result


class ConsoleLaunchContextPackOptionsSchema(StrictSchemaModel):
    """Optional G3 seed and budget options passed cleanly inside Console DAG launch."""

    write_files: Annotated[list[str], Field(alias="writeFiles", max_length=_MAX_PATH_SEEDS)]
    cited_paths: Annotated[list[str], Field(alias="citedPaths", max_length=_MAX_PATH_SEEDS)]
    project: Annotated[str | None, Field(max_length=160)]
    previously_delivered: Annotated[
        list[DeliveredContextHashSchema],
        Field(alias="previouslyDelivered", max_length=_MAX_PREV_DELIVERED),
    ]
    code_graph_byte_budget: Annotated[
        int, Field(alias="codeGraphByteBudget", ge=256, le=_MAX_CG_BYTES)
    ]
    alexandria_byte_budget: Annotated[
        int, Field(alias="alexandriaByteBudget", ge=256, le=_MAX_ALEX_BYTES)
    ]
    alexandria_record_budget: Annotated[
        int, Field(alias="alexandriaRecordBudget", ge=1, le=_MAX_ALEX_RECORDS)
    ]
    timeout_ms: Annotated[int, Field(alias="timeoutMs", ge=100, le=_DEFAULT_TIMEOUT_MS)]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Populate defaults for omitted optional launch context-pack parameters.

        Args:
            value: Unvalidated launch context-pack options JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_CONTEXT_PACK_OPTIONS_OPTIONAL_KEYS)
        return result

    @field_validator("write_files")
    @classmethod
    def normalize_write_files(cls, value: list[str]) -> list[str]:
        """Validate workspace-relative path syntax on launch context-pack writeFiles.

        Args:
            value: Raw candidate relative write file paths.
        Return:
            Normalized deduplicated relative path list.
        """
        result = normalize_seed_paths(paths=value, label="writeFiles")
        return result

    @field_validator("cited_paths")
    @classmethod
    def normalize_cited_paths(cls, value: list[str]) -> list[str]:
        """Validate workspace-relative path syntax on launch context-pack citedPaths.

        Args:
            value: Raw candidate relative cited file paths.
        Return:
            Normalized deduplicated relative path list.
        """
        result = normalize_seed_paths(paths=value, label="citedPaths")
        return result


class AssembleTurnContextPackRequest(StrictSchemaModel):
    """Assemble or preview a bounded G3 TurnContextPack for a node or convergence turn."""

    goal: Annotated[str, Field(min_length=1, max_length=16_000)]
    write_files: Annotated[list[str], Field(alias="writeFiles", max_length=_MAX_PATH_SEEDS)]
    cited_paths: Annotated[list[str], Field(alias="citedPaths", max_length=_MAX_PATH_SEEDS)]
    workspace_id: Annotated[str | None, Field(alias="workspaceId", max_length=128)]
    project: Annotated[str | None, Field(max_length=160)]
    workspace_host_path: Annotated[str | None, Field(alias="workspaceHostPath", max_length=1_024)]
    node_id: Annotated[str | None, Field(alias="nodeId", max_length=128)]
    round_ordinal: Annotated[int, Field(alias="roundOrdinal", ge=1, le=32)]
    previously_delivered: Annotated[
        list[DeliveredContextHashSchema],
        Field(alias="previouslyDelivered", max_length=_MAX_PREV_DELIVERED),
    ]
    code_graph_byte_budget: Annotated[
        int, Field(alias="codeGraphByteBudget", ge=256, le=_MAX_CG_BYTES)
    ]
    alexandria_byte_budget: Annotated[
        int, Field(alias="alexandriaByteBudget", ge=256, le=_MAX_ALEX_BYTES)
    ]
    alexandria_record_budget: Annotated[
        int, Field(alias="alexandriaRecordBudget", ge=1, le=_MAX_ALEX_RECORDS)
    ]
    timeout_ms: Annotated[int, Field(alias="timeoutMs", ge=100, le=_DEFAULT_TIMEOUT_MS)]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply explicit defaults for omitted optional G3 assembly parameters.

        Args:
            value: Unvalidated turn context pack assembly request JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_ASSEMBLE_PACK_OPTIONAL_KEYS)
        return result

    @field_validator("goal")
    @classmethod
    def validate_goal_text(cls, value: str) -> str:
        """Reject blank or control-character goals for G3 assembly.

        Args:
            value: Candidate goal objective string.
        Return:
            Cleaned non-blank goal string.
        """
        cleaned = reject_control_chars(value=value, allow_newlines=True, label="goal").strip()
        require_non_blank_str(value=cleaned, label="goal")
        result = cleaned
        return result

    @field_validator("write_files")
    @classmethod
    def normalize_write_files(cls, value: list[str]) -> list[str]:
        """Validate workspace-relative path syntax on G3 writeFiles.

        Args:
            value: Raw candidate relative write file paths.
        Return:
            Normalized deduplicated relative path list.
        """
        result = normalize_seed_paths(paths=value, label="writeFiles")
        return result

    @field_validator("cited_paths")
    @classmethod
    def normalize_cited_paths(cls, value: list[str]) -> list[str]:
        """Validate workspace-relative path syntax on G3 citedPaths.

        Args:
            value: Raw candidate relative cited file paths.
        Return:
            Normalized deduplicated relative path list.
        """
        result = normalize_seed_paths(paths=value, label="citedPaths")
        return result

    @field_validator("workspace_host_path")
    @classmethod
    def normalize_host_path(cls, value: str | None) -> str | None:
        """Validate optional host path syntax cleanly before model freeze.

        Args:
            value: Optional raw workspace host path.
        Return:
            Cleaned host path string or None.
        """
        result = _validate_host_path_string(value=value)
        return result
