# src/driftstream/deploy/parity.py
"""Stream run vs. simulator: offline evaluation and parity (T5.6, E5).

The stream run is evaluated **offline** with the simulator's
:class:`~driftstream.evaluation.prequential.PrequentialEvaluator`: the
persisted ``flows.scored`` are paired with the ground truth of the same
(sliced) stream and recorded in event-time order, so both modes produce
the same metric series and can be compared sample by sample (the
evaluator samples every ``sample_every`` flows; ``last_flow_id`` checks
the pairing).

Parity metrics (ARCHITECTURE.md §11.7):

* ``mean_abs_delta_macro_f1``: mean |Δ windowed macro-F1| over samples
  (acceptance: ≤ 0.01 at a 1 s trigger), with max and p95;
* ``pred_disagreement``: share of flows with different decisions;
* ``delta_errors``: stream minus simulator cumulative errors at the end,
  which is the difference of their regrets against the same oracle run;
* alarm and promotion counts, and the time differences of matched alarms;
* model staleness: how far behind the simulator's model version the
  stream's scores were.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from driftstream.core.types import Prediction
from driftstream.deploy.metrics_sink import read_topic
from driftstream.deploy.topics import DRIFT, FLOWS_SCORED, MODEL_UPDATES
from driftstream.evaluation.prequential import PrequentialEvaluator
from driftstream.evaluation.writer import json_safe
from driftstream.simulate.builder import build_stream

__all__ = [
    "ACCEPT_MEAN_ABS_DF1",
    "compare",
    "evaluate_stream",
    "match_times",
    "write_parity",
]

#: E5 acceptance threshold at a 1 s trigger (ARCHITECTURE.md §11.7).
ACCEPT_MEAN_ABS_DF1 = 0.01


def evaluate_stream(
    cfg: Mapping[str, Any], seed: int, run_dir: Path
) -> dict[str, pd.DataFrame]:
    """Evaluate a stream run like the simulator evaluates itself.

    Args:
        cfg: Resolved config of the run.
        seed: Run seed.
        run_dir: Stream run directory (with ``topics/``).

    Returns:
        ``metrics``, ``events`` and ``predictions`` frames; also written to
        ``run_dir/eval/``.
    """
    run_dir = Path(run_dir)
    scored = read_topic(run_dir, FLOWS_SCORED)
    if scored.empty:
        raise ValueError(f"{run_dir}: no scored flows")
    scored = scored.drop_duplicates("flow_id", keep="first").set_index(
        "flow_id"
    )
    ev_cfg = cfg["evaluation"]
    ev = PrequentialEvaluator(
        window=int(ev_cfg["window"]),
        sample_every=int(ev_cfg["sample_every"]),
        fading_alpha=float(ev_cfg["fading_alpha"]),
        save_predictions=True,
    )
    score = scored["score"].to_dict()
    pred = scored["pred"].to_dict()
    version = scored["model_version"].to_dict()
    missing = 0
    stream = build_stream(cfg, seed)
    for flow in stream.flows:
        fid = flow.flow_id
        if fid not in score:
            missing += 1
            continue
        ev.record(
            flow,
            Prediction(
                fid,
                flow.event_time,
                float(score[fid]),
                int(pred[fid]),
                int(version[fid]),
            ),
        )
    for _, row in read_topic(run_dir, DRIFT).iterrows():
        ev.record_event(
            "alarm",
            float(row["detected_at"]),
            {
                "detector": row["detector"],
                "kind": row["kind"],
                "estimated_change_time": float(row["estimated_change_time"]),
            },
        )
    updates = read_topic(run_dir, MODEL_UPDATES)
    if not updates.empty:
        for _, row in updates[updates["kind"] == "promotion"].iterrows():
            ev.record_event(
                "promotion",
                float(row["registered_at"]),
                {
                    "version": int(row["version"]),
                    "n_train": int(row["n_train"]),
                },
            )
    frames = {
        "metrics": ev.metrics_frame(),
        "events": ev.events_frame(),
        "predictions": pd.DataFrame(
            ev.predictions,
            columns=[
                "flow_id",
                "event_time",
                "score",
                "pred",
                "model_version",
            ],
        ),
    }
    out = run_dir / "eval"
    out.mkdir(parents=True, exist_ok=True)
    for name, frame in frames.items():
        frame.to_parquet(out / f"{name}.parquet", index=False)
    (out / "coverage.json").write_text(
        json.dumps({"scored": len(scored), "missing": missing})
    )
    return frames


def match_times(
    reference: Sequence[float], other: Sequence[float], horizon: float
) -> list[float]:
    """Signed time differences of greedily matched events.

    Each reference event is matched to the nearest unused event of
    ``other`` within ``horizon`` seconds (``other - reference``).
    """
    left = sorted(other)
    used = [False] * len(left)
    out: list[float] = []
    for t in sorted(reference):
        best, best_d = -1, math.inf
        for i, u in enumerate(left):
            d = abs(u - t)
            if not used[i] and d <= horizon and d < best_d:
                best, best_d = i, d
        if best >= 0:
            used[best] = True
            out.append(left[best] - t)
    return out


def _events(frame: pd.DataFrame, kind: str) -> list[float]:
    if frame.empty:
        return []
    return [float(t) for t in frame.loc[frame["kind"] == kind, "t"]]


def compare(
    stream: Mapping[str, pd.DataFrame],
    sim_run_dir: Path,
    *,
    horizon_seconds: float = 3_600.0,
) -> dict[str, Any]:
    """Parity metrics of an evaluated stream run against a simulator run.

    Args:
        stream: Output of :func:`evaluate_stream`.
        sim_run_dir: Simulator run directory (``save_predictions: true``).
        horizon_seconds: Maximum time difference of matched alarms.

    Raises:
        ValueError: If the two runs did not see the same flows.
    """
    sim_dir = Path(sim_run_dir)
    sm = pd.read_parquet(sim_dir / "metrics.parquet")
    se = pd.read_parquet(sim_dir / "events.parquet")
    sp = pd.read_parquet(sim_dir / "predictions.parquet")
    tm, te, tp = stream["metrics"], stream["events"], stream["predictions"]
    k = min(len(sm), len(tm))
    if k == 0:
        raise ValueError("no metric samples to compare")
    a, b = sm.iloc[:k], tm.iloc[:k]
    if not np.array_equal(
        a["last_flow_id"].to_numpy(), b["last_flow_id"].to_numpy()
    ):
        raise ValueError("stream and simulator streamed different flows")
    d = (b["macro_f1"].to_numpy() - a["macro_f1"].to_numpy()).astype(float)
    d = d[np.isfinite(d)]
    joined = sp.merge(tp, on="flow_id", suffixes=("_sim", "_stream"))
    lag = joined["model_version_sim"] - joined["model_version_stream"]
    sim_alarms, st_alarms = _events(se, "alarm"), _events(te, "alarm")
    sim_promo, st_promo = _events(se, "promotion"), _events(te, "promotion")
    dt_alarm = match_times(sim_alarms, st_alarms, horizon_seconds)
    mean_abs = float(np.mean(np.abs(d))) if d.size else math.nan
    return {
        "samples": int(k),
        "flows_compared": len(joined),
        "mean_abs_delta_macro_f1": mean_abs,
        "max_abs_delta_macro_f1": float(np.max(np.abs(d)))
        if d.size
        else math.nan,
        "p95_abs_delta_macro_f1": float(np.quantile(np.abs(d), 0.95))
        if d.size
        else math.nan,
        "mean_macro_f1_sim": float(a["macro_f1"].mean()),
        "mean_macro_f1_stream": float(b["macro_f1"].mean()),
        "pred_disagreement": float(
            np.mean(joined["pred_sim"] != joined["pred_stream"])
        )
        if len(joined)
        else math.nan,
        "errors_sim": int(sm["cum_errors"].iloc[-1]),
        "errors_stream": int(tm["cum_errors"].iloc[-1]),
        "delta_errors": int(
            tm["cum_errors"].iloc[-1] - sm["cum_errors"].iloc[-1]
        ),
        "alarms_sim": len(sim_alarms),
        "alarms_stream": len(st_alarms),
        "alarms_matched": len(dt_alarm),
        "mean_abs_alarm_dt": float(np.mean(np.abs(dt_alarm)))
        if dt_alarm
        else None,
        "promotions_sim": len(sim_promo),
        "promotions_stream": len(st_promo),
        "promotion_dt": match_times(sim_promo, st_promo, horizon_seconds),
        "stale_share": float(np.mean(lag > 0)) if len(joined) else math.nan,
        "max_version_lag": int(lag.max()) if len(joined) else 0,
        "accepted": bool(mean_abs <= ACCEPT_MEAN_ABS_DF1),
    }


def write_parity(path: Path, payload: Mapping[str, Any]) -> None:
    """Write ``parity.json`` (sorted keys, JSON-safe)."""
    Path(path).write_text(
        json.dumps(json_safe(dict(payload)), indent=2, sort_keys=True)
    )
