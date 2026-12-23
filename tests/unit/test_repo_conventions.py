# tests/unit/test_repo_conventions.py
"""Repository-wide conventions that are cheap to enforce automatically.

Project rule: every file starts with a comment that holds its path
relative to the repository root. This test keeps the rule true as the
repository grows.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]

# Generated lock file and formats without a comment syntax.
# ca_bundle.empty must stay empty: it is the default build secret for the
# Spark image (Dockerfile.spark installs it only when non-empty).
SKIP_FILES = {"uv.lock", ".coverage", "ca_bundle.empty"}
SKIP_SUFFIXES = {".json", ".parquet", ".png", ".pdf", ".docx", ".csv"}
GENERATED_DIRS = {
    REPO_ROOT / "data" / "processed",
    REPO_ROOT / "data" / "interim",
    REPO_ROOT / "data" / "raw",
    REPO_ROOT / "results",
}


def _repository_files() -> list[Path]:
    # Include new files during local development and respect Git's ignore
    # rules for datasets, editor files, environments, and generated outputs.
    result = subprocess.run(
        [
            "git",
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
        ],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    paths = {REPO_ROOT / name for name in result.stdout.split("\0") if name}
    return sorted(
        path
        for path in paths
        if path.is_file()
        and not path.is_symlink()
        and GENERATED_DIRS.isdisjoint(path.parents)
        and path.name not in SKIP_FILES
        and path.suffix not in SKIP_SUFFIXES
    )


@pytest.mark.parametrize(
    "path",
    _repository_files(),
    ids=lambda p: p.relative_to(REPO_ROOT).as_posix(),
)
def test_first_line_names_relative_path(path: Path) -> None:
    rel = path.relative_to(REPO_ROOT).as_posix()
    lines = path.read_text(encoding="utf-8").splitlines()
    first = lines[0].strip() if lines else ""
    # Documented exception (docs/decision_log.md, 2026-11-25): Hydra reads
    # a `# @package` directive only on the first line, so such configs
    # carry the path comment on line 2.
    if first.startswith("# @package "):
        first = lines[1].strip() if len(lines) > 1 else ""
    accepted = {f"# {rel}", f"<!-- {rel} -->"}
    # Languages whose comment marker is not `#` (decision log, 2026-12-04).
    if path.suffix in {".tex", ".bib", ".sty", ".cls"}:
        accepted.add(f"% {rel}")
    if path.suffix == ".lua":
        accepted.add(f"-- {rel}")
    assert first in accepted, f"{rel}: first line is {first!r}"
