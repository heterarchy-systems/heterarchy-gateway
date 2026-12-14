"""Deterministic G1 preflight goal coverage evaluator and acceptance-criteria compiler."""

from collections.abc import Sequence

from app.console.schema.discussion.console_discussion_blueprint_schema import (
    AutopilotCoverageAnswerInput,
    AutopilotCoverageQuestionSchema,
    AutopilotPreflightCoverageRequest,
    AutopilotPreflightCoverageResponse,
)
from app.orchestration.schema.dag_run.orchestration_dag_run_driver_schema import (
    DagRunAcceptanceCriterionInputSchema,
)
from app.shared.ingredient_element.gateway.console_discussion_enums import (
    AutopilotCoverageAxisEnum,
    AutopilotCoverageStatusEnum,
)
from app.shared.ingredient_element.orchestration.dag_run_enums import (
    MAX_DAG_RUN_ACCEPTANCE_CRITERIA,
    MAX_DAG_RUN_ACCEPTANCE_CRITERION_TEXT_CHARS,
)

_AXIS_MARKERS: tuple[tuple[AutopilotCoverageAxisEnum, tuple[str, ...]], ...] = (
    (
        AutopilotCoverageAxisEnum.MODIFICATION_SCOPE,
        (
            "/",
            ".py",
            ".rs",
            ".ts",
            ".tsx",
            "app/",
            "src/",
            "crates/",
            "module",
            "router",
            "schema",
            "endpoint",
            "모듈",
            "파일",
            "경로",
            "범위",
            "라우트",
            "컴포넌트",
        ),
    ),
    (
        AutopilotCoverageAxisEnum.PRESERVATION_INVARIANTS,
        (
            "must not",
            "do not",
            "never",
            "without breaking",
            "preserve",
            "backward compat",
            "compatible",
            "read-only",
            "read_only",
            "기존",
            "유지",
            "보존",
            "금지",
            "하위 호환",
            "깨지지",
            "호환성",
        ),
    ),
    (
        AutopilotCoverageAxisEnum.ACCEPTANCE_CRITERIA,
        (
            "pytest",
            "cargo test",
            "vitest",
            "npm test",
            "make check",
            "ruff",
            "pyrefly",
            "typecheck",
            "verify",
            "assert",
            "pass",
            "검증",
            "테스트",
            "통과",
            "완료 기준",
            "확인",
        ),
    ),
)

_AXIS_QUESTIONS: dict[AutopilotCoverageAxisEnum, tuple[str, tuple[str, ...]]] = {
    AutopilotCoverageAxisEnum.MODIFICATION_SCOPE: (
        "어느 디렉터리 또는 모듈만 수정하도록 작업 범위를 제한할까요?",
        (
            "지정한 대상 파일/모듈만 수정하고 타 저장소는 변경하지 않음",
            "백엔드(Gateway/Orchestration) BFF 계약과 단위 테스트만 수정",
            "프런트엔드 UI 컴포넌트와 대응 테스트만 수정",
        ),
    ),
    AutopilotCoverageAxisEnum.PRESERVATION_INVARIANTS: (
        "반드시 보존해야 하는 기존 계약이나 금지 조건은 무엇인가요?",
        (
            "기존 API 하위 호환성과 읽기 전용 역할 권한을 그대로 보존",
            "라이브 데몬 재시작 및 git commit/push 금지, 외부 의존성 추가 금지",
            "기존 영속 스키마 및 인증/권한 경계 무변경",
        ),
    ),
    AutopilotCoverageAxisEnum.ACCEPTANCE_CRITERIA: (
        "작업 완료를 기계적으로 판정할 검증 명령 또는 통과 기준을 선택하세요.",
        (
            "lint, typecheck, harness-gate 및 대상 단위·통합 테스트 100% 통과",
            "신규 계약 경계·실패 거부 회귀 테스트 추가 및 전체 스위트 통과",
            "컴파일/빌드 성공 및 API 스키마 라운드트립 검증 통과",
        ),
    ),
}

_AXIS_ID_PREFIXES: dict[AutopilotCoverageAxisEnum, str] = {
    AutopilotCoverageAxisEnum.MODIFICATION_SCOPE: "scope",
    AutopilotCoverageAxisEnum.PRESERVATION_INVARIANTS: "invariant",
    AutopilotCoverageAxisEnum.ACCEPTANCE_CRITERIA: "verify",
}


def _collect_answer_map(
    *,
    answers: Sequence[AutopilotCoverageAnswerInput],
) -> dict[AutopilotCoverageAxisEnum, list[str]]:
    """Group non-empty user interview answers by coverage axis preserving insertion order.

    Args:
        answers: Validated coverage interview answers supplied by caller.
    Return:
        Mapping from coverage axis to ordered trimmed answer texts.
    """
    grouped: dict[AutopilotCoverageAxisEnum, list[str]] = {}
    for entry in answers:
        axis = AutopilotCoverageAxisEnum(entry.axis)
        grouped.setdefault(axis, []).append(entry.answer.strip())
    return grouped


def _axis_is_covered_by_prompt(
    *,
    axis: AutopilotCoverageAxisEnum,
    lower_prompt: str,
    explicit_criteria_count: int,
) -> bool:
    """Detect whether the goal prompt or explicit criteria already satisfies one axis.

    Args:
        axis: Coverage axis under inspection.
        lower_prompt: Lowercase goal prompt text.
        explicit_criteria_count: Count of explicitly supplied structured criteria.
    Return:
        True when prompt tokens or explicit criteria satisfy the axis.
    """
    if axis == AutopilotCoverageAxisEnum.ACCEPTANCE_CRITERIA and explicit_criteria_count > 0:
        return True
    for candidate_axis, markers in _AXIS_MARKERS:
        if candidate_axis == axis:
            return any(marker in lower_prompt for marker in markers)
    return False


def _sanitize_criterion_text(*, raw: str) -> str:
    """Normalize criterion text to single-line bounded characters without control chars.

    Args:
        raw: Candidate criterion text string.
    Return:
        Single-line text clamped to ``MAX_DAG_RUN_ACCEPTANCE_CRITERION_TEXT_CHARS``.
    """
    single_line = " ".join(raw.split())
    max_chars = MAX_DAG_RUN_ACCEPTANCE_CRITERION_TEXT_CHARS
    result = single_line[:max_chars] if len(single_line) > max_chars else single_line
    return result


def _compile_acceptance_criteria(
    *,
    explicit: Sequence[DagRunAcceptanceCriterionInputSchema],
    answer_map: dict[AutopilotCoverageAxisEnum, list[str]],
    goal_prompt: str,
) -> list[DagRunAcceptanceCriterionInputSchema]:
    """Compile explicit criteria and axis interview answers into unique bounded DAG criteria.

    Args:
        explicit: Already-declared acceptance criteria preserved first.
        answer_map: Axis-grouped user interview answers.
        goal_prompt: Original goal prompt used when expert bypass compiles fallback criteria.
    Return:
        Up to 12 deduplicated DagRunAcceptanceCriterionInputSchema entries.
    """
    compiled: list[DagRunAcceptanceCriterionInputSchema] = list(explicit)
    used_ids: set[str] = {item.id for item in compiled}
    max_items = MAX_DAG_RUN_ACCEPTANCE_CRITERIA

    for axis in (
        AutopilotCoverageAxisEnum.MODIFICATION_SCOPE,
        AutopilotCoverageAxisEnum.PRESERVATION_INVARIANTS,
        AutopilotCoverageAxisEnum.ACCEPTANCE_CRITERIA,
    ):
        prefix = _AXIS_ID_PREFIXES[axis]
        for idx, text_val in enumerate(answer_map.get(axis, ()), start=1):
            if len(compiled) >= max_items:
                break
            seq = idx
            candidate_id = f"{prefix}-{seq}"
            while candidate_id in used_ids:
                seq += 1
                candidate_id = f"{prefix}-{seq}"
            used_ids.add(candidate_id)
            compiled.append(
                DagRunAcceptanceCriterionInputSchema(
                    id=candidate_id,
                    text=_sanitize_criterion_text(raw=text_val),
                )
            )

    if not compiled:
        summary = _sanitize_criterion_text(raw=f"Verify goal completion: {goal_prompt}")
        compiled.append(
            DagRunAcceptanceCriterionInputSchema(
                id="verify-1",
                text=summary,
            )
        )
    result = compiled[:max_items]
    return result


def evaluate_autopilot_preflight_coverage(
    *,
    request: AutopilotPreflightCoverageRequest,
) -> AutopilotPreflightCoverageResponse:
    """Evaluate 3-axis goal coverage and return interview prompts or compiled criteria.

    Args:
        request: Validated preflight coverage evaluation request.
    Return:
        AutopilotPreflightCoverageResponse indicating readiness, missing questions, and criteria.
    """
    lower_prompt = request.goal_prompt.strip().lower()
    answer_map = _collect_answer_map(answers=request.interview_answers)
    covered: list[AutopilotCoverageAxisEnum] = []
    missing: list[AutopilotCoverageAxisEnum] = []
    questions: list[AutopilotCoverageQuestionSchema] = []

    for axis in (
        AutopilotCoverageAxisEnum.MODIFICATION_SCOPE,
        AutopilotCoverageAxisEnum.PRESERVATION_INVARIANTS,
        AutopilotCoverageAxisEnum.ACCEPTANCE_CRITERIA,
    ):
        is_covered = bool(answer_map.get(axis)) or _axis_is_covered_by_prompt(
            axis=axis,
            lower_prompt=lower_prompt,
            explicit_criteria_count=len(request.explicit_acceptance_criteria),
        )
        if is_covered:
            covered.append(axis)
        else:
            missing.append(axis)
            prompt_text, options = _AXIS_QUESTIONS[axis]
            questions.append(
                AutopilotCoverageQuestionSchema(
                    axis=axis,
                    prompt=prompt_text,
                    suggestedOptions=list(options),
                )
            )

    if missing and not request.skip_interview:
        return AutopilotPreflightCoverageResponse(
            status=AutopilotCoverageStatusEnum.NEEDS_INTERVIEW,
            readyToLaunch=False,
            coveredAxes=covered,
            missingAxes=missing,
            interviewQuestions=questions,
            compiledAcceptanceCriteria=list(request.explicit_acceptance_criteria),
            taskLane=request.task_lane,
        )

    final_status = (
        AutopilotCoverageStatusEnum.SKIPPED_BY_EXPERT
        if missing and request.skip_interview
        else AutopilotCoverageStatusEnum.COMPLETE
    )
    compiled = _compile_acceptance_criteria(
        explicit=request.explicit_acceptance_criteria,
        answer_map=answer_map,
        goal_prompt=request.goal_prompt,
    )
    return AutopilotPreflightCoverageResponse(
        status=final_status,
        readyToLaunch=True,
        coveredAxes=covered,
        missingAxes=missing,
        interviewQuestions=[],
        compiledAcceptanceCriteria=compiled,
        taskLane=request.task_lane,
    )
