# src/driftstream/evaluation/writer.py
"""Run outputs: metrics, events, summary, manifest (PROJECT_STRUCTURE §7.2).

``_DONE`` is written last: its presence means the run completed. A run
directory without ``_DONE`` is partial and is deleted before a re-run.
"""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from typing import Any

import pandas as pd

__all__ = ["DONE", "clear_partial", "is_done", "json_safe", "write_run"]

DONE = "_DONE"


def json_safe(value: Any) -> Any:
    """Recursively replace non-finite floats by ``None``."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [json_safe(v) for v in value]
    return value


def is_done(run_dir: Path) -> bool:
    """Whether a completed run exists in ``run_dir``."""
    return (Path(run_dir) / DONE).is_file()


def clear_partial(run_dir: Path) -> None:
    """Delete a run directory that has no ``_DONE`` marker."""
    run_dir = Path(run_dir)
    if run_dir.exists() and not is_done(run_dir):
        shutil.rmtree(run_dir)


def _dump(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(json_safe(payload), indent=2, sort_keys=True, default=str)
        + "\n",
        encoding="utf-8",
    )


def write_run(
    run_dir: Path,
    *,
    config_yaml: str,
    metrics: pd.DataFrame,
    events: pd.DataFrame,
    summary: dict[str, Any],
    manifest: dict[str, Any],
    theory: dict[str, Any] | None = None,
    predictions: pd.DataFrame | None = None,
) -> Path:
    """Write every output of one run, ``_DONE`` last.

    Args:
        run_dir: Target directory (created).
        config_yaml: Fully resolved config.
        metrics: Windowed metric series.
        events: System events.
        summary: Scalar results.
        manifest: Provenance.
        theory: Analytic predictions for the config, if available.
        predictions: Per-flow predictions, if saved.

    Returns:
        ``run_dir``.
    """
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "config.yaml").write_text(config_yaml, encoding="utf-8")
    metrics.to_parquet(run_dir / "metrics.parquet", index=False)
    events.to_parquet(run_dir / "events.parquet", index=False)
    if predictions is not None:
        predictions.to_parquet(run_dir / "predictions.parquet", index=False)
    _dump(run_dir / "summary.json", summary)
    _dump(run_dir / "manifest.json", manifest)
    if theory is not None:
        _dump(run_dir / "theory.json", theory)
    (run_dir / DONE).write_text("", encoding="utf-8")
    return run_dir
