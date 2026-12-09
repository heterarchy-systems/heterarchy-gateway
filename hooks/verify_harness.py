"""Verify that the private harness is present and its machine config matches the manifest.

Exit status 0 means the manifest-bound machine config digest matches. Exit status 1 means
the harness, its manifest, or the bound machine config is missing, or the digest differs.
Guard execution belongs to ``make bff-rules``; this script only checks integrity.
"""

import argparse
import hashlib
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

_HARNESS_RELATIVE_DIR = Path(".agents") / "python_bff_harness"
_MANIFEST_NAME = "HARNESS_MANIFEST.toml"


def _fail(reason: str) -> int:
    print(f"verify_harness: {reason}", file=sys.stderr)
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Check the harness manifest binding under the given repository root."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    arguments = parser.parse_args(argv)
    root: Path = arguments.root
    harness = root / _HARNESS_RELATIVE_DIR
    if not harness.is_dir():
        return _fail(f"{_HARNESS_RELATIVE_DIR.as_posix()} is missing under {root}")

    manifest_path = harness / _MANIFEST_NAME
    if not manifest_path.is_file():
        return _fail(f"{_HARNESS_RELATIVE_DIR.as_posix()}/{_MANIFEST_NAME} is missing")
    try:
        manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        return _fail(f"{_MANIFEST_NAME} is not valid TOML: {error}")

    binding = manifest.get("project_binding")
    if not isinstance(binding, dict):
        return _fail(f"{_MANIFEST_NAME} has no [project_binding] table")
    machine_config = binding.get("machine_config")
    recorded = binding.get("machine_config_sha256")
    if not isinstance(machine_config, str) or not isinstance(recorded, str):
        return _fail(
            f"{_MANIFEST_NAME} [project_binding] needs string machine_config "
            "and machine_config_sha256"
        )

    config_path = harness / machine_config
    if not config_path.is_file():
        return _fail(
            f"machine_config {_HARNESS_RELATIVE_DIR.as_posix()}/{machine_config} is missing"
        )
    actual = hashlib.sha256(config_path.read_bytes()).hexdigest()
    if actual != recorded:
        return _fail(
            f"{machine_config} digest mismatch: manifest records {recorded}, actual {actual}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
