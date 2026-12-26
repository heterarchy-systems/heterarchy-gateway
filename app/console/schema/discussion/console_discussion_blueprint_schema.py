"""Strict schemas for G1 typed DAG blueprint handoffs and preflight coverage gates."""

from typing import Annotated, Self

from pydantic import Field, JsonValue, field_validator, model_validator

from app.console.schema.common.console_input_schema import ConsoleInputModel
from app.console.schema.dag_run.console_dag_convergence_schema import ConvergenceLoopSpecSchema
from app.console.schema.dag_run.console_dag_run_schema import ConsoleLaunchAgentSlotSchema
from app.console.schema.types.console_discussion_types import (
    WireAutopilotCoverageAxis,
    WireAutopilotCoverageStatus,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    DagRunAcceptanceCriterionInputSchema,
    require_unique_acceptance_criterion_ids,
)
from app.orchestration.schema.types.dag_run_types import DagRunLaunchSlotRole, DagRunTaskLane
from app.shared.base_schema import StrictSchemaModel
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    MAX_DAG_RUN_ACCEPTANCE_CRITERIA,
    DagRunLaunchSlotRoleEnum,
)
from app.shared.types.wire_scalar_types import (
    fill_optional_wire_keys,
    reject_control_chars,
    require_non_blank_str,
)

_BLUEPRINT_SLICE_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("waveIndex", 0),
    ("writeFiles", []),
    ("nodeAcceptanceCriteria", []),
)
_BLUEPRINT_HANDOFF_OPTIONAL_KEYS: tuple[tuple[str, JsonValue], ...] = (
    ("nodeAcceptanceCriteria", {}),
    ("taskLane", None),
    ("convergenceLoop", {"maxRounds": 3, "requireReviewerGate": True}),
)
_READ_ONLY_SLICE_ROLES: tuple[DagRunLaunchSlotRoleEnum, ...] = (
    DagRunLaunchSlotRoleEnum.COORDINATOR,
    DagRunLaunchSlotRoleEnum.RESEARCHER,
    DagRunLaunchSlotRoleEnum.REVIEWER,
    DagRunLaunchSlotRoleEnum.VERIFIER,
    DagRunLaunchSlotRoleEnum.SYNTHESIZER,
)


def _normalize_slice_write_path(*, raw_path: str) -> str:
    """Validate and normalize one workspace-relative writeFiles path for disjointness checks.

    Args:
        raw_path: Raw relative file or directory path declared by a blueprint slice.
    Return:
        Canonical workspace-relative POSIX path free of traversal or control chars.
    """
    cleaned = reject_control_chars(
        value=raw_path, allow_newlines=False, label="Blueprint writeFiles"
    ).strip()
    if not cleaned:
        raise ValueError("Blueprint writeFiles entries must not be blank")
    if cleaned.startswith("/") or "\\" in cleaned:
        raise ValueError(f"Blueprint writeFiles path '{cleaned}' must be workspace-relative POSIX")
    normalized = cleaned.removeprefix("./").rstrip("/")
    segments = normalized.split("/")
    if not normalized or any(seg in {"", ".", ".."} for seg in segments):
        raise ValueError(f"Blueprint writeFiles path '{raw_path}' contains invalid path segments")
    return normalized


def _paths_overlap(*, left: str, right: str) -> bool:
    """Return True when two normalized workspace-relative paths are identical or nested.

    Args:
        left: Normalized workspace-relative path A.
        right: Normalized workspace-relative path B.
    Return:
        True when editing both paths in parallel could touch overlapping files.
    """
    result = left == right or left.startswith(f"{right}/") or right.startswith(f"{left}/")
    return result


def _validate_slice_constraints(
    *,
    slice_id: str,
    title: str,
    objective: str,
    role: DagRunLaunchSlotRoleEnum,
    write_files: list[str],
    criteria: list[DagRunAcceptanceCriterionInputSchema],
) -> None:
    """Validate read-only boundaries, relative writeFiles, and unique slice criteria.

    Args:
        slice_id: Unique identifier of this blueprint slice.
        title: Non-blank slice title.
        objective: Non-blank slice objective instructions.
        role: Target 6-role DAG-run slot role assigned to this slice.
        write_files: Workspace-relative paths writable by this slice.
        criteria: Per-slice acceptance criteria items.
    """
    require_non_blank_str(value=slice_id, label="blueprint.sliceId")
    require_non_blank_str(value=title, label=f"blueprint.slices[{slice_id}].title")
    require_non_blank_str(value=objective, label=f"blueprint.slices[{slice_id}].objective")
    for raw_path in write_files:
        _normalize_slice_write_path(raw_path=raw_path)
    if role in _READ_ONLY_SLICE_ROLES and write_files:
        raise ValueError(
            f"Read-only blueprint slice '{slice_id}' ({role.value}) must not declare writeFiles"
        )
    require_unique_acceptance_criterion_ids(criteria=criteria)


def validate_disjoint_parallel_slice_write_files(
    *,
    slices: list[BlueprintSliceSchema],
    node_acceptance_criteria: dict[str, list[DagRunAcceptanceCriterionInputSchema]],
) -> None:
    """Fail closed if same-wave parallel slices share or nest writeFiles paths.

    Args:
        slices: Ordered execution slices in a typed DAG blueprint.
        node_acceptance_criteria: Optional per-slice criterion dictionary.
    """
    slice_ids: set[str] = set()
    wave_paths: dict[int, list[tuple[str, list[str]]]] = {}
    for item in slices:
        if item.slice_id in slice_ids:
            raise ValueError(f"Duplicate blueprint sliceId '{item.slice_id}'")
        slice_ids.add(item.slice_id)
        normalized = [_normalize_slice_write_path(raw_path=p) for p in item.write_files]
        if normalized:
            wave_paths.setdefault(item.wave_index, []).append((item.slice_id, normalized))
    for wave_idx, entries in wave_paths.items():
        for left_idx, (left_slice, left_paths) in enumerate(entries):
            for right_slice, right_paths in entries[left_idx + 1 :]:
                for left_path in left_paths:
                    for right_path in right_paths:
                        if _paths_overlap(left=left_path, right=right_path):
                            raise ValueError(
                                f"Wave {wave_idx} parallel slices '{left_slice}' and "
                                f"'{right_slice}' declare overlapping writeFiles "
                                f"('{left_path}' vs '{right_path}')"
                            )
    for key, criteria in node_acceptance_criteria.items():
        if key not in slice_ids:
            raise ValueError(f"nodeAcceptanceCriteria references unknown sliceId '{key}'")
        require_unique_acceptance_criterion_ids(criteria=criteria)


class BlueprintSliceSchema(StrictSchemaModel):
    """Typed single execution slice inside a Discussion-compiled DAG blueprint."""

    slice_id: Annotated[
        str, Field(alias="sliceId", min_length=1, max_length=64, description="Unique slice ID.")
    ]
    title: Annotated[str, Field(min_length=1, max_length=160, description="Slice display title.")]
    wave_index: Annotated[
        int, Field(alias="waveIndex", ge=0, le=32, description="0-based execution wave index.")
    ]
    role: Annotated[
        DagRunLaunchSlotRole,
        Field(description="6-role slot assignment executing this slice."),
    ]
    objective: Annotated[
        str, Field(min_length=1, max_length=8_000, description="Slice execution objective.")
    ]
    write_files: Annotated[
        list[str],
        Field(
            alias="writeFiles",
            max_length=64,
            description="Mutually disjoint workspace-relative write paths owned by this slice.",
        ),
    ]
    node_acceptance_criteria: Annotated[
        list[DagRunAcceptanceCriterionInputSchema],
        Field(
            alias="nodeAcceptanceCriteria",
            max_length=MAX_DAG_RUN_ACCEPTANCE_CRITERIA,
            description="Node-scoped verification criteria for this slice.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Supply defaults when optional slice waveIndex, writeFiles, or criteria are omitted.

        Args:
            value: Unvalidated blueprint slice JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_BLUEPRINT_SLICE_OPTIONAL_KEYS)
        return result

    @model_validator(mode="after")
    def validate_slice(self) -> Self:
        """Enforce non-blank slice text, relative write paths, and read-only role restrictions.

        Args:
            None.
        Return:
            Validated BlueprintSliceSchema instance.
        """
        _validate_slice_constraints(
            slice_id=self.slice_id,
            title=self.title,
            objective=self.objective,
            role=DagRunLaunchSlotRoleEnum(self.role),
            write_files=self.write_files,
            criteria=self.node_acceptance_criteria,
        )
        result = self
        return result


class DagBlueprintHandoffSchema(StrictSchemaModel):
    """Typed Discussion-to-DAG blueprint enforcing disjoint parallel writeFiles."""

    slices: Annotated[
        list[BlueprintSliceSchema],
        Field(min_length=1, max_length=24, description="Ordered typed execution slices."),
    ]
    node_acceptance_criteria: Annotated[
        dict[str, list[DagRunAcceptanceCriterionInputSchema]],
        Field(
            alias="nodeAcceptanceCriteria",
            description="Optional slice-indexed acceptance criteria map.",
        ),
    ]
    recommended_roster: Annotated[
        list[ConsoleLaunchAgentSlotSchema],
        Field(
            alias="recommendedRoster",
            min_length=1,
            max_length=12,
            description="Recommended 6-role roster slots derived from Discussion.",
        ),
    ]
    task_lane: Annotated[
        DagRunTaskLane | None,
        Field(alias="taskLane", description="Optional G2 task-lane routing recommendation."),
    ]
    convergence_loop: Annotated[
        ConvergenceLoopSpecSchema,
        Field(
            alias="convergenceLoop",
            description="Bounded Worker<->Reviewer->Verifier convergence loop spec.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def normalize_optional_fields(cls, value: JsonValue) -> JsonValue:
        """Populate omitted optional blueprint map, lane, or default convergenceLoop spec.

        Args:
            value: Unvalidated DAG blueprint JSON object.
        Return:
            Normalized payload ready for strict validation.
        """
        result = fill_optional_wire_keys(value=value, defaults=_BLUEPRINT_HANDOFF_OPTIONAL_KEYS)
        return result

    @model_validator(mode="after")
    def validate_blueprint_invariants(self) -> Self:
        """Enforce unique slices and disjoint same-wave writeFiles fail-closed.

        Args:
            None.
        Return:
            Validated DagBlueprintHandoffSchema instance.
        """
        validate_disjoint_parallel_slice_write_files(
            slices=self.slices,
            node_acceptance_criteria=self.node_acceptance_criteria,
        )
        result = self
        return result


class AutopilotCoverageAnswerInput(ConsoleInputModel):
    """Single user interview answer closing one missing preflight coverage axis."""

    axis: Annotated[
        WireAutopilotCoverageAxis,
        Field(description="Target coverage axis answered by the user."),
    ]
    answer: Annotated[
        str,
        Field(
            min_length=1,
            max_length=2_000,
            description="Concise operator constraint or verification answer.",
        ),
    ]

    @field_validator("answer")
    @classmethod
    def validate_non_blank_answer(cls, value: str) -> str:
        """Reject whitespace-only or control-character interview answers.

        Args:
            value: Raw interview answer text.
        Return:
            Validated trimmed answer string.
        """
        cleaned = reject_control_chars(
            value=value, allow_newlines=False, label="interviewAnswers.answer"
        ).strip()
        require_non_blank_str(value=cleaned, label="interviewAnswers.answer")
        return cleaned


class AutopilotCoverageQuestionSchema(StrictSchemaModel):
    """Focused preflight coverage interview prompt returned when an axis is uncovered."""

    axis: Annotated[
        WireAutopilotCoverageAxis,
        Field(description="Uncovered coverage axis needing clarification."),
    ]
    prompt: Annotated[
        str, Field(min_length=1, max_length=400, description="Question displayed to operator.")
    ]
    suggested_options: Annotated[
        list[str],
        Field(
            alias="suggestedOptions",
            min_length=1,
            max_length=6,
            description="Suggested quick-pick answers.",
        ),
    ]


class AutopilotPreflightCoverageRequest(ConsoleInputModel):
    """Evaluate 3-axis goal coverage and compile structured DAG acceptance criteria."""

    goal_prompt: Annotated[
        str,
        Field(
            alias="goalPrompt",
            min_length=1,
            max_length=32_000,
            description="Operator goal prompt evaluated prior to DAG launch.",
        ),
    ]
    explicit_acceptance_criteria: Annotated[
        tuple[DagRunAcceptanceCriterionInputSchema, ...],
        Field(
            alias="explicitAcceptanceCriteria",
            max_length=MAX_DAG_RUN_ACCEPTANCE_CRITERIA,
            description="Already declared structured acceptance criteria.",
        ),
    ] = ()
    interview_answers: Annotated[
        tuple[AutopilotCoverageAnswerInput, ...],
        Field(
            alias="interviewAnswers",
            max_length=6,
            description="Answers closing previously flagged coverage gaps.",
        ),
    ] = ()
    skip_interview: Annotated[
        bool,
        Field(
            alias="skipInterview",
            description="Expert bypass allowing immediate launch even when axes remain implicit.",
        ),
    ] = False
    task_lane: Annotated[
        DagRunTaskLane | None,
        Field(
            alias="taskLane",
            description="G2 task-lane routing context; required, null when no lane is chosen.",
        ),
    ]

    @model_validator(mode="after")
    def validate_request_invariants(self) -> Self:
        """Ensure goalPrompt is non-blank and explicit criteria IDs are unique.

        Args:
            None.
        Return:
            Validated AutopilotPreflightCoverageRequest instance.
        """
        require_non_blank_str(value=self.goal_prompt, label="goalPrompt")
        require_unique_acceptance_criterion_ids(criteria=list(self.explicit_acceptance_criteria))
        result = self
        return result


class AutopilotPreflightCoverageResponse(StrictSchemaModel):
    """Outcome of G1 preflight goal coverage check and compiled acceptance criteria."""

    status: Annotated[
        WireAutopilotCoverageStatus,
        Field(description="complete, needs_interview, or skipped_by_expert."),
    ]
    ready_to_launch: Annotated[
        bool,
        Field(
            alias="readyToLaunch",
            description="True when DAG launch may proceed without further clarification.",
        ),
    ]
    covered_axes: Annotated[
        list[WireAutopilotCoverageAxis],
        Field(alias="coveredAxes", description="Coverage axes satisfied by prompt or answers."),
    ]
    missing_axes: Annotated[
        list[WireAutopilotCoverageAxis],
        Field(alias="missingAxes", description="Coverage axes still missing explicit details."),
    ]
    interview_questions: Annotated[
        list[AutopilotCoverageQuestionSchema],
        Field(
            alias="interviewQuestions",
            description="Focused questions to close remaining missing axes.",
        ),
    ]
    compiled_acceptance_criteria: Annotated[
        list[DagRunAcceptanceCriterionInputSchema],
        Field(
            alias="compiledAcceptanceCriteria",
            max_length=MAX_DAG_RUN_ACCEPTANCE_CRITERIA,
            description="Structured acceptanceCriteria ready for POST .../dag-runs/launch.",
        ),
    ]
    task_lane: Annotated[
        DagRunTaskLane | None,
        Field(alias="taskLane", description="Echoed optional task-lane routing hint."),
    ]
