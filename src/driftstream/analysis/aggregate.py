# src/driftstream/analysis/aggregate.py
"""Collect finished runs into tables (ROADMAP T6.1, pulled forward for E0).

Reads only stored outputs (``summary.json``, ``config.yaml``,
``metrics.parquet``); it never runs a simulation (import contract
``analysis-never-simulates``). Only directories holding ``_DONE`` count.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from driftstream.core.identity import run_hash
from driftstream.theory.from_config import random_share

__all__ = [
    "ORACLE_LEARNER",
    "aggregate_stream",
    "load_config",
    "load_metrics",
    "load_runs",
    "load_summary",
    "run_dirs",
    "stream_signature",
]

DONE = "_DONE"
#: Learner of the pre-registered oracle (ARCHITECTURE.md §4.5): regret,
#: recovery and the Kyoto change points are measured against it. Other
#: ``D = 0, B = 1`` references (``batch_oracle``) are within-class only.
ORACLE_LEARNER = "arf"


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


def load_summary(run_dir: Path) -> dict[str, Any]:
    """The ``summary.json`` of a run."""
    data = json.loads((Path(run_dir) / "summary.json").read_text())
    assert isinstance(data, dict)
    return data


def stream_signature(cfg: dict[str, Any]) -> str:
    """Hash of everything that decides which flows a run sees, in order.

    Dataset node, feature profile, injection, slice and seed: two runs
    with the same signature stream the same flows, so a run is paired
    with the oracle reference of its signature (recovery, regret). Delay,
    budget, learner, detector and policy are not part of it.
    """
    inj = cfg.get("injection") or {}
    payload = {
        "dataset": cfg["dataset"],
        "features": (cfg.get("features") or {}).get("profile"),
        "injection": inj if inj.get("family") else None,
        "slice": cfg.get("slice"),
        "seed": int(cfg["seed"]),
    }
    text = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()[:12]


def load_metrics(run_dir: Path) -> pd.DataFrame:
    """The windowed metric series of a run."""
    return pd.read_parquet(Path(run_dir) / "metrics.parquet")


def _row(run_dir: Path) -> dict[str, Any]:
    s = load_summary(run_dir)
    cfg = load_config(run_dir)
    delay = cfg["oracle"]["delay"]
    inj = cfg.get("injection") or {}
    labels = s.get("label_stats") or {}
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
        "gate": bool((cfg.get("run") or {}).get("gate", False)),
        "burst_factor": (cfg.get("policy") or {}).get("factor", math.nan)
        if s["policy"] == "budget_burst"
        else math.nan,
        "features": (cfg.get("features") or {}).get("profile"),
        "prevalence": float(inj["prevalence"])
        if inj.get("family")
        else math.nan,
        "injected_family": str(inj["family"]) if inj.get("family") else None,
        "attack_duration": float(inj["duration_seconds"])
        if inj.get("family") and inj.get("duration_seconds") is not None
        else math.nan,
        "fast_share": float(delay.get("fast_share", math.nan)),
        "fast_delay": float(delay.get("fast_seconds", math.nan)),
        "delay_kind": str(delay.get("_target_", "")).rsplit(".", 1)[-1],
        "delay_sigma": float(delay.get("sigma", math.nan)),
        "stream_signature": stream_signature(cfg),
        "selector": s["selector"],
        "rho": 1.0 if s["oracle_reference"] else random_share(cfg["selector"]),
        "oracle_reference": bool(s["oracle_reference"]),
        "delay": float(s["delay_seconds"]),
        "budget": float(s["budget"]),
        "bucket_capacity": float(s["bucket_capacity"]),
        "n_flows": int(s["n_flows"]),
        "labels_spent": int(s["labels_spent"]),
        "labels_released": int(s.get("labels_released", 0)),
        "n_onsets": len(det.get("onsets") or []),
        "detection_rate": det.get("detection_rate", math.nan),
        "label_n_random": (labels.get("random") or {}).get("n", math.nan),
        "label_err_random": (labels.get("random") or {}).get(
            "errors", math.nan
        ),
        "label_n_uncertainty": (labels.get("uncertainty") or {}).get(
            "n", math.nan
        ),
        "label_err_uncertainty": (labels.get("uncertainty") or {}).get(
            "errors", math.nan
        ),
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

    Raises:
        ValueError: Two directories hold the same run (same experiment,
            identity hash and seed), e.g. copies written under an older
            hashing rule; counting both would inflate every sample size.
    """
    dirs = [d for e in experiments for d in run_dirs(Path(root), e)]
    seen: dict[tuple[str, str, str], Path] = {}
    dups: list[tuple[Path, Path]] = []
    for d in dirs:
        key = (d.parent.parent.name, run_hash(load_config(d)), d.name)
        if key in seen:
            dups.append((seen[key], d))
        else:
            seen[key] = d
    if dups:
        a, b = dups[0]
        raise ValueError(
            f"{len(dups)} duplicate run copies under {root} "
            f"(e.g. {a} and {b}): keep one copy of each run"
        )
    return pd.DataFrame([_row(d) for d in dirs])


STREAM_SUMMARIES = {
    "e5_parity": "parity_summary.csv",
    "e6_perf": "perf_summary.csv",
}


def aggregate_stream(stream_root: Path, out_dir: Path) -> dict[str, int]:
    """Collect the Phase 5 stream summaries into parquet tables.

    Reads ``<stream_root>/<experiment>/{parity,perf}_summary.csv`` (written
    by ``driftstream stream run``) and writes ``e5_parity.parquet`` and
    ``e6_perf.parquet`` under ``<out_dir>/stream`` with an ``experiment``
    column. Nested fields stay JSON strings.

    Returns:
        Rows written per table (0 if no summary exists).
    """
    target = Path(out_dir) / "stream"
    counts: dict[str, int] = {}
    for name, csv in STREAM_SUMMARIES.items():
        parts = [
            pd.read_csv(p).assign(experiment=p.parent.name)
            for p in sorted(Path(stream_root).glob(f"*/{csv}"))
        ]
        counts[name] = sum(len(p) for p in parts)
        if parts:
            target.mkdir(parents=True, exist_ok=True)
            frame = pd.concat(parts, ignore_index=True)
            frame.to_parquet(target / f"{name}.parquet", index=False)
    return counts
