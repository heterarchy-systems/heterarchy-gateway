"""Hold test sources to the harness narrow-type source guard."""

import ast
from pathlib import Path

from guardrails.source_guardrails import WideTypeGuard


def test_test_sources_preserve_the_same_narrow_type_boundary() -> None:
    test_root = Path(__file__).resolve().parents[1]
    violations: list[str] = []
    for path in sorted(test_root.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        guard = WideTypeGuard(source, str(path))
        guard.visit(ast.parse(source))
        violations.extend(
            f"{violation.path}:{violation.line} {violation.message}"
            for violation in guard.violations
        )
    assert not violations, "\n".join(violations)
