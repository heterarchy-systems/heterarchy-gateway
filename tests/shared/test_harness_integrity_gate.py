"""The harness integrity gate accepts only the manifest-bound machine config."""

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

_VERIFY_HARNESS_SCRIPT = Path(__file__).resolve().parents[2] / "hooks" / "verify_harness.py"


def _manifest(digest: str) -> str:
    return (
        f'[project_binding]\nmachine_config = "HARNESS.toml"\nmachine_config_sha256 = "{digest}"\n'
    )


def _run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed interpreter and repository script.
        [sys.executable, str(_VERIFY_HARNESS_SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_harness_integrity_gate_accepts_a_matching_digest_and_fails_closed_otherwise(
    tmp_path: Path,
) -> None:
    harness = tmp_path / ".agents" / "python_bff_harness"
    harness.mkdir(parents=True)
    (harness / "HARNESS.toml").write_text("[harness]\nname = 'x'\n", encoding="utf-8")
    digest = hashlib.sha256((harness / "HARNESS.toml").read_bytes()).hexdigest()
    manifest = harness / "HARNESS_MANIFEST.toml"

    manifest.write_text(_manifest(digest), encoding="utf-8")
    assert _run(tmp_path).returncode == 0

    manifest.write_text(_manifest("0" * 64), encoding="utf-8")
    mismatch = _run(tmp_path)
    assert mismatch.returncode == 1
    assert digest in mismatch.stderr and "0" * 64 in mismatch.stderr

    shutil.rmtree(harness)
    missing = _run(tmp_path)
    assert missing.returncode == 1
    assert ".agents/python_bff_harness" in missing.stderr
