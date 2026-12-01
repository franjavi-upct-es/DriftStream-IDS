# src/driftstream/simulate/runner.py
"""Run one config + seed, or a whole sweep (ROADMAP T3.8).

A run is identified by the hash of its resolved config (without ``seed``,
``output_root``, ``track_mlflow`` and ``hydra``) plus its seed; its outputs
go to ``<output_root>/<experiment>/<config_hash>/seed=<seed>/``. A run
whose directory holds ``_DONE`` is skipped (``skip_if_done``); a partial
directory is deleted and the run starts again.

Sweeps read ``hydra.sweeper.params`` (comma lists and ``range(a,b)``),
compose one config per combination in the parent process and run them in
a joblib process pool of ``hydra.launcher.n_jobs`` workers.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import logging
import math
import platform
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from driftstream.core.errors import ConfigError
from driftstream.evaluation.onsets import match_alarms
from driftstream.evaluation.writer import clear_partial, is_done, write_run
from driftstream.seeds import child_seeds
from driftstream.simulate.builder import build

__all__ = [
    "RunOutcome",
    "config_hash",
    "expand_sweep",
    "run_config",
    "run_dir_for",
    "run_many",
]

log = logging.getLogger(__name__)
_IDENTITY_EXCLUDED = (
    "seed",
    "output_root",
    "track_mlflow",
    "hydra",
    "skip_if_done",
)
_RANGE = re.compile(r"^range\((-?\d+)\s*,\s*(-?\d+)(?:\s*,\s*(-?\d+))?\)$")


def config_hash(cfg: Mapping[str, Any]) -> str:
    """First 8 hex digits of the SHA-256 of the canonical config."""
    ident = {k: v for k, v in cfg.items() if k not in _IDENTITY_EXCLUDED}
    text = yaml.safe_dump(ident, sort_keys=True, default_flow_style=False)
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def run_dir_for(cfg: Mapping[str, Any]) -> Path:
    """Output directory of a config."""
    return (
        Path(cfg["output_root"])
        / str(cfg["experiment"])
        / config_hash(cfg)
        / f"seed={int(cfg['seed'])}"
    )


@dataclass(frozen=True, slots=True)
class RunOutcome:
    """Result of :func:`run_config`.

    Attributes:
        status: ``"done"`` or ``"skipped"``.
        run_dir: Output directory.
        summary: Scalars of the run (empty when skipped).
    """

    status: str
    run_dir: Path
    summary: dict[str, Any]


def _git() -> tuple[str | None, bool | None]:
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "status", "--porcelain"],
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            ).stdout.strip()
        )
        return sha, dirty
    except (OSError, subprocess.SubprocessError):
        return None, None


def _file_sha(path: Path) -> str | None:
    if not path.is_file():
        return None
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _summary(cfg: Mapping[str, Any], built: Any, result: Any) -> dict[str, Any]:
    ev = result.evaluator
    metrics = ev.metrics_frame()
    meta = built.stream.meta
    oracle = cfg["oracle"]
    budget = 1.0 if built.oracle_reference else float(oracle["budget"])
    cap = max(1.0, float(oracle.get("bucket_capacity", 50)))
    stream_start = float(meta.get("stream_start", math.nan))
    stream_end = float(meta.get("stream_end", math.nan))
    out: dict[str, Any] = {
        "dataset": cfg["dataset"]["name"],
        "learner": built.engine.learner.name,
        "detector": cfg["detector"].get("kind", "none")
        if not built.oracle_reference
        else "none",
        "policy": getattr(
            built.engine.policy, "name", type(built.engine.policy).__name__
        ),
        "selector": str(cfg["selector"].get("_target_", "")).rsplit(".", 1)[-1],
        "oracle_reference": built.oracle_reference,
        "delay_seconds": 0.0
        if built.oracle_reference
        else float(oracle["delay"]["mean_seconds"]),
        "budget": budget,
        "bucket_capacity": cap,
        "seed": int(cfg["seed"]),
        "n_flows": result.n_flows,
        "labels_spent": result.labels_spent,
        "labels_released": result.labels_released,
        "budget_respected": result.labels_spent
        <= budget * result.n_flows + cap,
        "errors": ev.errors,
        "error_rate": ev.errors / result.n_flows
        if result.n_flows
        else math.nan,
        "mean_macro_f1": float(metrics["macro_f1"].mean())
        if len(metrics)
        else math.nan,
        "final_macro_f1": float(metrics["macro_f1"].iloc[-1])
        if len(metrics)
        else math.nan,
        "n_alarms": len(result.alarms),
        "promotions": result.promotions,
        "gate_decisions": result.gate_decisions,
        "label_stats": result.label_stats,
        "family_recall": ev.family_recall(),
        "stream_meta": meta,
    }
    onsets = built.stream.onsets
    if onsets and math.isfinite(stream_start):
        det = match_alarms(
            [a.detected_at for a in result.alarms],
            onsets,
            stream_start=stream_start,
            stream_end=stream_end,
            h_cap=float(cfg["evaluation"].get("h_match_seconds", 86_400)),
        )
        out["detection"] = {
            "onsets": [
                {
                    "name": o.name,
                    "t0": o.t0,
                    "detected": o.detected,
                    "delay": o.delay,
                }
                for o in det.onsets
            ],
            "detection_rate": det.detection_rate,
            "false_alarms": det.false_alarms,
            "false_alarms_per_day": det.false_alarms_per_day,
        }
    return out


def _theory(cfg: Mapping[str, Any], built: Any) -> dict[str, Any] | None:
    """Analytic predictions when the stream knows its error jump (E0)."""
    meta = built.stream.meta
    if built.oracle_reference or "eps0" not in meta or "t0" not in meta:
        return None
    from driftstream.theory.bounds import predict  # noqa: PLC0415
    from driftstream.theory.from_config import (  # noqa: PLC0415
        StreamQuantities,
        inputs_from_config,
    )

    n_pre = int(meta.get("n_pre_flows", 0))
    q = StreamQuantities(
        rate=float(meta["rate"]),
        eps0=float(meta["eps0"]),
        eps1=float(meta["eps1"]),
        # Provisional until E0 calibrates m_a (pre-registration §4.3).
        m_a=float(cfg["dataset"].get("m_min", 500)),
        n_pre_flows=max(n_pre, 1),
        n_flows=int(meta.get("n_stream", 1)),
    )
    inputs = inputs_from_config(dict(cfg), q)
    return {"provisional_m_a": True, "prediction": predict(inputs).to_dict()}


def run_config(cfg: Mapping[str, Any], *, force: bool = False) -> RunOutcome:
    """Run one resolved config (``cfg["seed"]`` is the run seed).

    Args:
        cfg: Resolved config as a plain mapping.
        force: Run even if a completed run exists.

    Returns:
        The outcome; outputs are in ``outcome.run_dir``.
    """
    rd = run_dir_for(cfg)
    if not force and cfg.get("skip_if_done", True) and is_done(rd):
        return RunOutcome("skipped", rd, {})
    if force and rd.exists():
        import shutil  # noqa: PLC0415

        shutil.rmtree(rd)
    clear_partial(rd)
    seed = int(cfg["seed"])
    started = datetime.now(UTC)
    built = build(cfg, seed)
    result = built.engine.run(built.stream.flows)
    finished = datetime.now(UTC)
    summary = _summary(cfg, built, result)
    sha, dirty = _git()
    ds = cfg["dataset"]
    manifest = {
        "run_id": f"{cfg['experiment']}/{config_hash(cfg)}/seed={seed}",
        "experiment": cfg["experiment"],
        "config_hash": config_hash(cfg),
        "git_sha": sha,
        "git_dirty": dirty,
        "data_checksums": {
            ds["name"]: _file_sha(
                Path(str(ds.get("processed_dir", ""))) / "CHECKSUMS.sha256"
            )
        },
        "uv_lock_sha256": _file_sha(Path("uv.lock")),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "seed": seed,
        "child_seeds": child_seeds(seed),
        "started_utc": started.isoformat(),
        "finished_utc": finished.isoformat(),
        "wall_seconds": (finished - started).total_seconds(),
        "flows_processed": result.n_flows,
        "labels_spent": result.labels_spent,
        # Timings live here, not in summary.json, so that the summary of a
        # config + seed is byte-identical across runs (ARCHITECTURE §15).
        "loop_seconds": result.wall_seconds,
        "flows_per_second": result.flows_per_second,
    }
    ev = result.evaluator
    preds = None
    if ev.save_predictions:
        import pandas as pd  # noqa: PLC0415

        preds = pd.DataFrame(
            ev.predictions,
            columns=["flow_id", "event_time", "score", "pred", "model_version"],
        )
    write_run(
        rd,
        config_yaml=yaml.safe_dump(dict(cfg), sort_keys=True),
        metrics=ev.metrics_frame(),
        events=ev.events_frame(),
        summary=summary,
        manifest=manifest,
        theory=_theory(cfg, built),
        predictions=preds,
    )
    if cfg.get("track_mlflow"):
        from driftstream.tracking.mlflow_utils import log_run  # noqa: PLC0415

        log_run(rd, dict(cfg), summary)
    return RunOutcome("done", rd, summary)


# ------------------------------------------------------------------- sweeps
def _values(spec: str) -> list[str]:
    spec = str(spec).strip()
    m = _RANGE.match(spec)
    if m:
        a, b, step = int(m.group(1)), int(m.group(2)), int(m.group(3) or 1)
        return [str(v) for v in range(a, b, step)]
    return [v.strip() for v in spec.split(",") if v.strip()]


def expand_sweep(params: Mapping[str, Any]) -> list[list[str]]:
    """Cartesian product of sweep parameters as override lists.

    Args:
        params: ``{"oracle.budget": "0.01,0.05", "seed": "range(0,3)"}``.

    Returns:
        One override list per combination, in a deterministic order.
    """
    if not params:
        return [[]]
    keys = list(params)
    grids = [_values(params[k]) for k in keys]
    if any(not g for g in grids):
        raise ConfigError(f"empty sweep values in {dict(params)}")
    return [
        [f"{k}={v}" for k, v in zip(keys, combo, strict=True)]
        for combo in itertools.product(*grids)
    ]


def _worker(cfg: dict[str, Any], force: bool) -> tuple[str, str, str | None]:
    try:
        out = run_config(cfg, force=force)
        return out.status, str(out.run_dir), None
    except Exception as err:
        return "failed", str(run_dir_for(cfg)), f"{type(err).__name__}: {err}"


def run_many(
    cfgs: Sequence[dict[str, Any]], *, n_jobs: int = 1, force: bool = False
) -> list[tuple[str, str, str | None]]:
    """Run many resolved configs, in parallel when ``n_jobs != 1``.

    Returns:
        ``(status, run_dir, error)`` per config, in input order.
    """
    if n_jobs == 1 or len(cfgs) == 1:
        return [_worker(c, force) for c in cfgs]
    from joblib import Parallel, delayed  # noqa: PLC0415

    results: list[tuple[str, str, str | None]] = Parallel(n_jobs=n_jobs)(
        delayed(_worker)(c, force) for c in cfgs
    )
    return results


def summary_line(results: Sequence[tuple[str, str, str | None]]) -> str:
    """One-line tally of sweep results."""
    tally: dict[str, int] = {}
    for status, _, _ in results:
        tally[status] = tally.get(status, 0) + 1
    return json.dumps(tally, sort_keys=True)
