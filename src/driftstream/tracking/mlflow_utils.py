# src/driftstream/tracking/mlflow_utils.py
"""Optional MLflow logging of finished runs (ROADMAP T3.15).

The run directory written by :func:`driftstream.evaluation.writer.write_run`
is the source of truth; MLflow is only a browsing convenience, enabled with
``track_mlflow=true``. ``mlflow`` is imported lazily so the core package
never depends on it.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

__all__ = ["flatten", "log_run"]


def flatten(cfg: Mapping[str, Any], prefix: str = "") -> dict[str, str]:
    """Flatten a nested config into ``{"a.b.c": "value"}`` strings."""
    out: dict[str, str] = {}
    for key, value in cfg.items():
        name = f"{prefix}{key}"
        if isinstance(value, Mapping):
            out.update(flatten(value, f"{name}."))
        else:
            out[name] = str(value)
    return out


def log_run(
    run_dir: Path,
    cfg: Mapping[str, Any],
    summary: Mapping[str, Any],
    *,
    tracking_uri: str | None = None,
) -> None:
    """Log one finished run to MLflow.

    Args:
        run_dir: Completed run directory (its files become artifacts).
        cfg: Resolved config (logged as flattened params).
        summary: Run summary (numeric scalars become metrics).
        tracking_uri: MLflow tracking URI (default: ``./mlruns``).

    Raises:
        RuntimeError: If ``mlflow`` is not installed.
    """
    try:
        import mlflow  # noqa: PLC0415
    except ImportError as err:  # pragma: no cover - depends on the env
        raise RuntimeError(
            "track_mlflow=true needs mlflow: "
            "`uv sync --all-groups --extra tracking`"
        ) from err
    mlflow.set_tracking_uri(tracking_uri or Path("mlruns").resolve().as_uri())
    mlflow.set_experiment(str(cfg.get("experiment", "adhoc")))
    params = {k: v[:500] for k, v in flatten(cfg).items() if k != "hydra"}
    metrics = {
        k: float(v)
        for k, v in summary.items()
        if isinstance(v, int | float) and not isinstance(v, bool)
    }
    with mlflow.start_run(
        run_name=str(run_dir.relative_to(run_dir.parents[2]))
    ):
        mlflow.log_params(params)
        mlflow.log_metrics(metrics)
        mlflow.log_artifacts(str(run_dir))
