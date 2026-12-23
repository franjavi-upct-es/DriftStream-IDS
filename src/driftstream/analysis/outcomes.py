# src/driftstream/analysis/outcomes.py
"""Per-onset outcomes of every run, paired with its oracle (ROADMAP T6.1).

For each non-reference run and each drift onset ``k`` of its stream (one
for E0/E3/E4b, several chained onsets for E1/E2), over the interval
``[t0_k, t_{k+1})`` (the next onset or the end of the stream):

* ``tau_det``: detection delay of the onset (from ``summary.json``);
* ``tau_rec``: recovery time against the oracle reference of the **same
  stream signature** (:func:`aggregate.stream_signature`), right-censored
  at ``t_{k+1}``;
* ``regret_1000``: excess errors over the oracle per 1,000 flows of the
  interval;
* ``floor``: the H3 recovery floor with the calibrated per-onset ``m_a``
  (median over calibration seeds; procedure v2), the interval's own
  arrival rate ``lambda_k`` and the run's ``D``, ``B`` and ``C``. With
  log-normal delays the floor is the expected log-normal floor. When the
  calibration could not measure ``m_a`` for that onset the floor falls
  back to ``D`` (the delay alone), which is still a valid lower bound.

Kyoto has no labelled onsets (pre-registration §4.2): for families with
``change_points: oracle`` the onsets are change points estimated on the
oracle run of the same stream (:func:`change_points`, binary segmentation
of its windowed error, degradations only); they have no detection
outcome and no calibrated ``m_a`` (the floor is ``D``).

Runs whose signature has no oracle keep their detection outcomes; their
recovery and regret are ``NaN`` (e.g. the A-FEAT/A-ATT ablations, whose
streams differ from every reference).
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from driftstream.analysis.aggregate import (
    ORACLE_LEARNER,
    load_config,
    load_metrics,
    load_runs,
    load_summary,
)
from driftstream.evaluation.calibration import cell_key
from driftstream.evaluation.recovery import recovery_time
from driftstream.evaluation.regret import paired_regret
from driftstream.theory.bounds import (
    recovery_floor,
    recovery_floor_lognormal,
    recovery_floor_two_tier,
)

__all__ = [
    "Family",
    "FloorTable",
    "change_points",
    "load_families",
    "onset_outcomes",
    "series_frame",
    "window_counts",
]

LABEL_FREE = frozenset({"none"})  # policies that never use labels


@dataclass(frozen=True, slots=True)
class Family:
    """One analysis family: runs, their references and calibration.

    Attributes:
        name: Family name (``E1``, ``E4_burst``...).
        runs: Experiments whose runs are analysed.
        refs: Experiments holding the oracle/static references.
        calibration: Calibration JSON (per-onset ``m_a``), if any.
        controls: Control experiments (E0 only).
    """

    name: str
    runs: tuple[str, ...]
    refs: tuple[str, ...] = ()
    calibration: Path | None = None
    controls: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)


def load_families(path: Path) -> dict[str, Family]:
    """Read the experiment-to-family mapping (``configs/analysis``)."""
    data = yaml.safe_load(Path(path).read_text())["families"]
    out: dict[str, Family] = {}
    for name, spec in data.items():
        cal = spec.get("calibration")
        out[name] = Family(
            name=name,
            runs=tuple(spec["runs"]),
            refs=tuple(spec.get("refs", ())),
            calibration=Path(cal) if cal else None,
            controls=tuple(spec.get("controls", ())),
            extra={
                k: v
                for k, v in spec.items()
                if k not in {"runs", "refs", "calibration", "controls"}
            },
        )
    return out


class FloorTable:
    """Calibrated per-onset ``m_a`` (median over seeds) by cell and onset."""

    def __init__(self, path: Path | None) -> None:
        self._m: dict[tuple[str, str], float | None] = {}
        self._censored: dict[tuple[str, str], bool] = {}
        self._delta_eps: dict[str, float] = {}
        if path is None or not Path(path).is_file():
            return
        data = json.loads(Path(path).read_text())
        for cell in data["cells"]:
            key = json.dumps(cell["key"], sort_keys=True)
            recs = pd.DataFrame(cell["records"])
            if recs.empty:
                continue
            gap = pd.to_numeric(recs["eps1"], errors="coerce") - pd.to_numeric(
                recs["eps0"], errors="coerce"
            )
            if gap.notna().any():
                self._delta_eps[key] = float(gap.median())
            for onset, grp in recs.groupby("onset"):
                vals = pd.to_numeric(grp["m_a"], errors="coerce").dropna()
                self._m[(key, str(onset))] = (
                    float(vals.median()) if len(vals) else None
                )
                cens = grp.get("m_a_censored", pd.Series(dtype=bool))
                self._censored[(key, str(onset))] = bool(
                    cens.fillna(False).any()
                )

    def m_a(self, cfg: Mapping[str, Any], onset: str) -> float | None:
        """Median calibrated ``m_a`` of an onset (``None`` if unknown)."""
        key = json.dumps(cell_key(cfg), sort_keys=True)
        return self._m.get((key, onset))

    def delta_eps(self, cfg: Mapping[str, Any]) -> float:
        """Median calibrated ``eps1 - eps0`` of a cell (all onsets, seeds)."""
        key = json.dumps(cell_key(cfg), sort_keys=True)
        return self._delta_eps.get(key, math.nan)

    def censored(self, cfg: Mapping[str, Any], onset: str) -> bool:
        """Whether any calibration seed censored ``m_a`` for the onset."""
        key = json.dumps(cell_key(cfg), sort_keys=True)
        return self._censored.get((key, onset), False)


def _floor(
    cfg: Mapping[str, Any],
    row: Mapping[str, Any],
    m_a: float | None,
    rate: float,
) -> float:
    delay = float(row["delay"])
    if not math.isfinite(rate) or rate <= 0:
        return math.nan
    m = 0.0 if m_a is None else float(m_a)
    budget, cap = float(row["budget"]), float(row["bucket_capacity"])
    sigma = float(cfg["oracle"]["delay"].get("sigma", 0.0) or 0.0)
    if row["delay_kind"] == "LogNormalDelay" and delay > 0 and sigma > 0:
        return recovery_floor_lognormal(delay, sigma, m, budget, rate, cap)
    if row["delay_kind"] == "TwoTierDelay":
        node = cfg["oracle"]["delay"]
        return recovery_floor_two_tier(
            float(node["fast_seconds"]),
            delay,
            float(node["fast_share"]),
            m,
            budget,
            rate,
            cap,
        )
    return recovery_floor(delay, m, budget, rate, cap)


def _interval_rate(run: pd.DataFrame, lo: float, hi: float) -> float:
    t, n = run["t"].to_numpy(float), run["n"].to_numpy(float)
    inside = np.flatnonzero((t >= lo) & (t <= hi))
    if inside.size < 2 or hi <= lo:  # noqa: PLR2004
        return math.nan
    first = inside[0] - 1 if inside[0] > 0 else inside[0]
    return float((n[inside[-1]] - n[first]) / (t[inside[-1]] - t[first]))


def window_counts(
    metrics: pd.DataFrame, t0: float, t1: float
) -> tuple[float, float, float]:
    """Errors, flows and attack flows of a run inside ``[t0, t1]`` (E7).

    Differences of the cumulative counters between the last sample before
    ``t0`` (or the stream start) and the last sample at or before ``t1``.
    """
    t = metrics["t"].to_numpy(float)
    end = np.flatnonzero(t <= t1)
    if end.size == 0 or not t1 > t0:
        return math.nan, math.nan, math.nan
    before = np.flatnonzero(t < t0)
    out = []
    for col in ("cum_errors", "n", "cum_attacks"):
        x = metrics[col].to_numpy(float)
        out.append(float(x[end[-1]] - (x[before[-1]] if before.size else 0.0)))
    return out[0], out[1], out[2]


def change_points(
    t: np.ndarray,
    err: np.ndarray,
    *,
    min_gap: float,
    min_jump: float,
    max_points: int = 200,
) -> list[float]:
    """Degradation change points of an error series (binary segmentation).

    A segment is split at the maximum of its CUSUM statistic when both
    halves last at least ``min_gap`` seconds and their means differ by at
    least ``min_jump``. Only splits where the error **increases** are
    returned (drift onsets); recovery splits still recurse.

    Args:
        t: Sample times, seconds (increasing).
        err: Error series (``1 - macro_f1``).
        min_gap: Minimum segment duration, seconds.
        min_jump: Minimum change of the mean error.
        max_points: Cap on the number of splits examined.

    Returns:
        Sorted onset times.
    """
    t = np.asarray(t, dtype=float)
    err = np.asarray(err, dtype=float)
    ok = np.isfinite(t) & np.isfinite(err)
    t, err = t[ok], err[ok]
    found: list[float] = []
    stack = [(0, len(err))]
    examined = 0
    while stack and examined < max_points:
        lo, hi = stack.pop()
        seg = err[lo:hi]
        if seg.size < 4:  # noqa: PLR2004
            continue
        examined += 1
        csum = np.cumsum(seg - seg.mean())[:-1]
        k = np.arange(1, seg.size)
        stat = np.abs(csum) / np.sqrt(k * (seg.size - k))
        order = np.argsort(stat)[::-1]
        split = None
        for idx in order[:50]:
            cut = lo + int(idx) + 1
            if t[cut] - t[lo] < min_gap or t[hi - 1] - t[cut] < min_gap:
                continue
            jump = err[cut:hi].mean() - err[lo:cut].mean()
            if abs(jump) >= min_jump:
                split = (cut, jump)
            break
        if split is None:
            continue
        cut, jump = split
        if jump > 0:
            found.append(float(t[cut]))
        stack.extend([(lo, cut), (cut, hi)])
    return sorted(found)


def _estimated_onsets(
    oracle: pd.DataFrame | None, family: Family
) -> list[dict[str, Any]]:
    if oracle is None or family.extra.get("change_points") != "oracle":
        return []
    cps = change_points(
        oracle["t"].to_numpy(float),
        1.0 - oracle["macro_f1"].to_numpy(float),
        min_gap=float(family.extra.get("cp_min_gap_seconds", 604_800)),
        min_jump=float(family.extra.get("cp_min_jump", 0.02)),
    )
    return [
        {"name": f"cp-{i:02d}", "t0": t0, "detected": False, "delay": None}
        for i, t0 in enumerate(cps, start=1)
    ]


def _onsets(summary: Mapping[str, Any]) -> list[dict[str, Any]]:
    det = summary.get("detection") or {}
    return sorted(det.get("onsets") or [], key=lambda o: float(o["t0"]))


def _one_run(
    row: Mapping[str, Any],
    oracle: pd.DataFrame | None,
    floors: FloorTable,
    estimated: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    run_dir = Path(str(row["run_dir"]))
    cfg = load_config(run_dir)
    ev = cfg["evaluation"]
    onsets = _onsets(load_summary(run_dir)) or estimated
    source = "labelled" if not estimated or onsets is not estimated else "cp"
    run = load_metrics(run_dir)
    both = (
        run.merge(oracle, on="last_flow_id", suffixes=("", "_o"))
        if oracle is not None
        else None
    )
    end = float(row["stream_end"])
    out: list[dict[str, Any]] = []
    for k, o in enumerate(onsets):
        t0 = float(o["t0"])
        t_next = float(onsets[k + 1]["t0"]) if k + 1 < len(onsets) else end
        rate = _interval_rate(run, t0, t_next)
        m_a = floors.m_a(cfg, str(o["name"]))
        rec: dict[str, Any] = {
            "run_dir": str(run_dir),
            "onset": str(o["name"]),
            "onset_index": k,
            "onset_source": source,
            "onset_t0": t0,
            "onset_t_end": t_next,
            "detected": bool(o["detected"]),
            "tau_det": float(o["delay"])
            if o.get("delay") is not None
            else math.nan,
            "det_horizon": min(
                t_next - t0,
                float(ev.get("h_match_seconds", math.inf)),
            ),
            "rate_k": rate,
            "m_a": math.nan if m_a is None else m_a,
            "m_a_known": m_a is not None,
            "m_a_censored": floors.censored(cfg, str(o["name"])),
            "label_dependent": row["policy"] not in LABEL_FREE
            and not row["oracle_reference"],
            "floor": _floor(cfg, row, m_a, rate),
            "tol": float(ev["sample_every"]) / rate
            if math.isfinite(rate) and rate > 0
            else math.nan,
            "tau_rec": math.nan,
            "rec_censored": True,
            "regret_1000": math.nan,
            "excess_errors": math.nan,
        }
        if both is not None and oracle is not None and len(both):
            r = recovery_time(
                both["t"].to_numpy(float),
                both["macro_f1"].to_numpy(float),
                both["macro_f1_o"].to_numpy(float),
                t0=t0,
                t_end=t_next,
                kappa=float(ev.get("recovery_kappa", 0.05)),
                w_stab=int(ev.get("recovery_stable_samples", 5)),
            )
            reg = paired_regret(run, oracle, t_start=t0, t_end=t_next)
            rec.update(
                tau_rec=r.tau,
                rec_censored=r.censored,
                regret_1000=reg.per_1000,
                excess_errors=reg.excess_errors,
            )
        out.append(rec)
    return out


def _whole_run(
    row: Mapping[str, Any], oracle: pd.DataFrame | None
) -> tuple[float, float]:
    """Whole-stream regret: (per 1,000 flows, excess errors)."""
    if oracle is None:
        return math.nan, math.nan
    run = load_metrics(Path(str(row["run_dir"])))
    start = float(row["stream_start"])
    try:
        reg = paired_regret(
            run, oracle, t_start=start if math.isfinite(start) else None
        )
    except ValueError as err:
        raise ValueError(f"{row['run_dir']} vs its oracle: {err}") from err
    return reg.per_1000, reg.excess_errors


def _with_attack_window(runs: pd.DataFrame) -> pd.DataFrame:
    """Add window errors/flows/attacks for runs with a finite attack (E7)."""
    if (
        "attack_duration" not in runs
        or not runs["attack_duration"].notna().any()
    ):
        return runs
    cols: dict[str, list[float]] = {"win_errors": [], "win_flows": []}
    cols["win_attacks"] = []
    cols["win_seconds"] = []
    for r in runs.to_dict("records"):
        a, t0 = float(r["attack_duration"]), float(r["t0"])
        if not (math.isfinite(a) and math.isfinite(t0)):
            vals: tuple[float, ...] = (math.nan,) * 4
        else:
            t1 = min(t0 + a, float(r["stream_end"]))
            m = load_metrics(Path(str(r["run_dir"])))
            vals = (*window_counts(m, t0, t1), t1 - t0)
        for k, v in zip(cols, vals, strict=True):
            cols[k].append(v)
    return runs.assign(**cols)


def onset_outcomes(
    runs_root: Path, family: Family
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Run-level and per-onset outcome tables of one family.

    Args:
        runs_root: Output root of the simulator (``results/runs``).
        family: The family to analyse.

    Returns:
        ``(runs, onsets)``. ``runs`` has one row per run (references
        included, flagged by ``oracle_reference``/``learner``) with the
        whole-stream ``regret_1000`` against the pre-registered oracle
        (``ORACLE_LEARNER``) and ``regret_1000_within`` against the
        ``D = 0, B = 1`` reference of the run's own learner, if the family
        has one; ``onsets`` has one row per (non-reference run, onset)
        joined with the run's factors.
    """
    runs = load_runs(runs_root, family.runs)
    refs = load_runs(runs_root, family.refs) if family.refs else pd.DataFrame()
    if runs.empty:
        return runs, pd.DataFrame()
    # (stream signature, learner) -> directory of its D = 0, B = 1 reference
    within_dirs: dict[tuple[str, str], Path] = {}
    if not refs.empty:
        orc = refs[refs["oracle_reference"]]
        within_dirs = {
            (str(r["stream_signature"]), str(r["learner"])): Path(
                str(r["run_dir"])
            )
            for r in orc.to_dict("records")
        }
    oracle_dirs = {
        sig: d
        for (sig, lrn), d in within_dirs.items()
        if lrn == ORACLE_LEARNER
    }
    cache: dict[Path, pd.DataFrame] = {}
    cps: dict[str, list[dict[str, Any]]] = {}

    def metrics_of(d: Path | None) -> pd.DataFrame | None:
        if d is None:
            return None
        if d not in cache:
            cache[d] = load_metrics(d)
        return cache[d]

    def oracle_of(sig: str) -> pd.DataFrame | None:
        return metrics_of(oracle_dirs.get(sig))

    floors = FloorTable(family.calibration)
    all_runs = (
        pd.concat([runs, refs], ignore_index=True) if len(refs) else runs
    )
    regrets: list[tuple[float, float]] = []
    within: list[tuple[float, float]] = []
    delta_eps: list[float] = []
    rows: list[dict[str, Any]] = []
    for rec in all_runs.to_dict("records"):
        r = {str(k): v for k, v in rec.items()}
        sig = str(r["stream_signature"])
        own = within_dirs.get((sig, str(r["learner"])))
        ref = oracle_of(sig)
        is_own_ref = own is not None and own == Path(str(r["run_dir"]))
        # The ARF oracle has zero regret against itself; another reference
        # (batch_oracle) keeps its regret against it: the model-class gap.
        primary = r["oracle_reference"] and r["learner"] == ORACLE_LEARNER
        regrets.append((0.0, 0.0) if primary else _whole_run(r, ref))
        within.append(
            (0.0, 0.0) if is_own_ref else _whole_run(r, metrics_of(own))
        )
        delta_eps.append(
            floors.delta_eps(load_config(Path(str(r["run_dir"]))))
        )
        if r["oracle_reference"]:
            continue
        if sig not in cps:
            cps[sig] = _estimated_onsets(ref, family)
        rows.extend(_one_run(r, ref, floors, cps[sig]))
    all_runs = all_runs.assign(
        family=family.name,
        regret_1000=[g[0] for g in regrets],
        excess_errors_run=[g[1] for g in regrets],
        regret_1000_within=[g[0] for g in within],
        excess_errors_within=[g[1] for g in within],
        delta_eps_cal=delta_eps,
        has_oracle=[
            str(s) in oracle_dirs for s in all_runs["stream_signature"]
        ],
        has_oracle_within=[
            (str(s), str(lrn)) in within_dirs
            for s, lrn in zip(
                all_runs["stream_signature"], all_runs["learner"], strict=True
            )
        ],
    )
    all_runs = _with_attack_window(all_runs)
    per = pd.DataFrame(rows)
    if per.empty:
        return all_runs, per
    keep = [
        c for c in all_runs.columns if c not in per.columns or c == "run_dir"
    ]
    per = per.merge(all_runs[keep], on="run_dir", how="left")
    return all_runs, per


def series_frame(runs: pd.DataFrame, *, max_points: int = 200) -> pd.DataFrame:
    """Down-sampled metric series of the given runs (for the figures).

    Args:
        runs: Run table (needs ``run_dir``, ``config_hash``, ``seed``,
            ``experiment``).
        max_points: Points kept per run (evenly spaced samples).

    Returns:
        Long frame: ``run_dir``, ``config_hash``, ``seed``, ``experiment``,
        ``t``, ``macro_f1``, ``cum_errors``, ``n``.
    """
    parts: list[pd.DataFrame] = []
    for r in runs.to_dict("records"):
        m = load_metrics(Path(str(r["run_dir"])))
        if m.empty:
            continue
        idx = np.unique(np.linspace(0, len(m) - 1, min(max_points, len(m))))
        sub = m.iloc[idx.astype(int)][["t", "n", "macro_f1", "cum_errors"]]
        parts.append(
            sub.assign(
                run_dir=str(r["run_dir"]),
                config_hash=str(r["config_hash"]),
                seed=int(r["seed"]),
                experiment=str(r["experiment"]),
            )
        )
    if not parts:
        return pd.DataFrame(
            columns=[
                "t",
                "n",
                "macro_f1",
                "cum_errors",
                "run_dir",
                "config_hash",
                "seed",
                "experiment",
            ]
        )
    return pd.concat(parts, ignore_index=True)


def aggregate_family(
    runs_root: Path, family: Family, out_dir: Path
) -> dict[str, int]:
    """Write ``runs``/``onsets``/``series`` parquet files of a family.

    Returns:
        Row counts written.
    """
    runs, onsets = onset_outcomes(runs_root, family)
    target = Path(out_dir) / family.name
    target.mkdir(parents=True, exist_ok=True)
    runs.to_parquet(target / "runs.parquet", index=False)
    onsets.to_parquet(target / "onsets.parquet", index=False)
    series = series_frame(runs) if len(runs) else pd.DataFrame()
    series.to_parquet(target / "series.parquet", index=False)
    return {"runs": len(runs), "onsets": len(onsets), "series": len(series)}


def iter_families(
    families: Mapping[str, Family], names: Iterable[str] | None = None
) -> list[Family]:
    """Families selected by name (all of them by default)."""
    if names is None:
        return list(families.values())
    return [families[n] for n in names]
