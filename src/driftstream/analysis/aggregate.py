# src/driftstream/analysis/aggregate.py
"""Collect finished runs into tables (ROADMAP T6.1, pulled forward for E0).

Reads only stored outputs (``summary.json``, ``config.yaml``,
``metrics.parquet``); it never runs a simulation (import contract
``analysis-never-simulates``). Only directories holding ``_DONE`` count.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from driftstream.theory.from_config import random_share

__all__ = ["load_config", "load_metrics", "load_runs", "run_dirs"]

DONE = "_DONE"


def run_dirs(root: Path, experiment: str) -> list[Path]:
    """Completed run directories of one experiment, sorted."""
    base = Path(root) / experiment
    return sorted(p.parent for p in base.glob(f"*/seed=*/{DONE}"))


@lru_cache(maxsize=4096)
def load_config(run_dir: Path) -> dict[str, Any]:
    """The resolved config of a run."""
    data = yaml.safe_load((Path(run_dir) / "config.yaml").read_text())
    assert isinstance(data, dict)
    return data


def load_metrics(run_dir: Path) -> pd.DataFrame:
    """The windowed metric series of a run."""
    return pd.read_parquet(Path(run_dir) / "metrics.parquet")


def _row(run_dir: Path) -> dict[str, Any]:
    s = json.loads((run_dir / "summary.json").read_text())
    cfg = load_config(run_dir)
    meta = s.get("stream_meta", {})
    det = s.get("detection") or {}
    first = (det.get("onsets") or [{}])[0]
    ds = cfg["dataset"]
    return {
        "experiment": cfg.get("experiment"),
        "config_hash": run_dir.parent.name,
        "seed": int(s["seed"]),
        "run_dir": str(run_dir),
        "dataset": s["dataset"],
        "delta_eps": ds.get("target_delta_eps"),
        "learner": s["learner"],
        "detector": s["detector"],
        "detector_name": str(cfg["detector"].get("_target_", "none")).rsplit(
            ".", 1
        )[-1],
        "policy": s["policy"],
        "selector": s["selector"],
        "rho": 1.0 if s["oracle_reference"] else random_share(cfg["selector"]),
        "oracle_reference": bool(s["oracle_reference"]),
        "delay": float(s["delay_seconds"]),
        "budget": float(s["budget"]),
        "bucket_capacity": float(s["bucket_capacity"]),
        "n_flows": int(s["n_flows"]),
        "labels_spent": int(s["labels_spent"]),
        "budget_respected": bool(s["budget_respected"]),
        "error_rate": s["error_rate"],
        "n_alarms": int(s["n_alarms"]),
        "promotions": int(s["promotions"]),
        "detected": bool(first.get("detected", False)),
        "tau_det": first.get("delay", math.nan),
        "false_alarms_per_day": det.get("false_alarms_per_day", math.nan),
        "t0": meta.get("t0", math.nan),
        "stream_start": meta.get("stream_start", math.nan),
        "stream_end": meta.get("stream_end", math.nan),
        "rate": meta.get("rate", math.nan),
        "n_pre_flows": meta.get("n_pre_flows", math.nan),
        "n_stream": meta.get("n_stream", s["n_flows"]),
    }


def load_runs(root: Path, experiments: Iterable[str]) -> pd.DataFrame:
    """One row per completed run of the given experiments.

    Args:
        root: Output root (``results/runs``).
        experiments: Experiment names.

    Returns:
        Factors, scalars and first-onset detection of every run.
    """
    rows = [_row(d) for e in experiments for d in run_dirs(Path(root), e)]
    return pd.DataFrame(rows)
