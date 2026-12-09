"""Refuse a push unless the full gate checks exactly what is being pushed.

pre-commit runs this push-stage hook before ``make check``. It exposes the commit being
pushed as ``PRE_COMMIT_TO_REF``; the gate checks the working tree, so the pushed commit must
be HEAD and tracked files must have no uncommitted changes.
"""

import os
import subprocess
import sys

_NOT_HEAD = (
    "pre-push: the commit being pushed is not HEAD; "
    "check out that commit so the harness gate checks what is pushed"
)
_DIRTY = (
    "pre-push: tracked files have uncommitted changes; "
    "the harness gate would check something other than what is pushed"
)
_NO_REF = (
    "pre-push: PRE_COMMIT_TO_REF is not set, so the pushed commit cannot be compared "
    "with the checked tree; push through the installed pre-commit pre-push hook"
)


def _git(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed git arguments from this script.
        ["git", *arguments],  # noqa: S607 - git is resolved from the hook environment.
        capture_output=True,
        text=True,
        check=False,
    )


def main() -> int:
    """Return 0 only when the pushed commit is HEAD and the tracked tree is clean."""
    pushed = os.environ.get("PRE_COMMIT_TO_REF", "")
    if not pushed:
        print(_NO_REF, file=sys.stderr)
        return 1
    head = _git("rev-parse", "HEAD")
    pushed_commit = _git("rev-parse", "--verify", f"{pushed}^{{commit}}")
    if (
        head.returncode != 0
        or pushed_commit.returncode != 0
        or pushed_commit.stdout.strip() != head.stdout.strip()
    ):
        print(_NOT_HEAD, file=sys.stderr)
        return 1
    if _git("diff", "--quiet", "HEAD", "--").returncode != 0:
        print(_DIRTY, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
