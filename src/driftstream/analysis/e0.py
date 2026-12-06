# src/driftstream/analysis/e0.py
"""E0: theory vs. simulation, and the E0 parts of H1-H4 (ROADMAP T4.1).

Inputs (all stored outputs):

* runs of ``e0_theory`` (main factorial), ``e0_controls`` (SEA and the
  stationary stream) and ``e0_refs`` (oracle references);
* the calibration of ``driftstream calibrate experiment=e0_theory``
  (seeds 100-104, pre-registration §4.3).

For every main run it computes the observed detection delay, recovery
time (against the oracle of the same stream and seed) and regret after
the onset, and the analytic predictions of :func:`theory.bounds.predict`
fed with the *calibrated* stream quantities (medians over calibration
seeds). The report applies the pre-registered decision rules (§2) that
use E0; the E1-E4 parts are decided later (T6.2).
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from driftstream.analysis.aggregate import (
    ORACLE_LEARNER,
    load_config,
    load_metrics,
    load_runs,
)
from driftstream.evaluation.recovery import recovery_time
from driftstream.evaluation.regret import paired_regret
from driftstream.theory.bounds import predict
from driftstream.theory.from_config import StreamQuantities, inputs_from_config

__all__ = ["calibration_table", "e0_frame", "e0_report"]

MAIN, CONTROLS, REFS = "e0_theory", "e0_controls", "e0_refs"
_TOL_REL = 0.25  # pre-registered prediction-error bound (H1, H3)
_ALPHA = 0.05  # significance level (pre-registration §2)


def _key(dataset: str, delta_eps: Any, learner: str) -> tuple[str, float, str]:
    d = math.nan if delta_eps is None else round(float(delta_eps), 6)
    return dataset, d, learner


def calibration_table(
    path: Path,
) -> dict[tuple[str, float, str], dict[str, float]]:
    """Median calibrated quantities per (dataset, Δε, learner class)."""
    data = json.loads(Path(path).read_text())
    out: dict[tuple[str, float, str], dict[str, float]] = {}
    for cell in data["cells"]:
        k = cell["key"]
        recs = pd.DataFrame(cell["records"])
        if recs.empty:
            continue
        first = recs[recs["onset"] == recs["onset"].iloc[0]]
        med = {
            c: float(first[c].astype(float).median())
            for c in ("eps0", "eps1", "ks_distance", "m_a")
            if c in first and first[c].notna().any()
        }
        med["n_seeds"] = float(len(first))
        out[_key(k["dataset"], k["target_delta_eps"], k["learner"])] = med
    return out


_LEARNER_CLASS = {
    "batch": "BatchLearner",
    "static": "StaticLearner",
    "arf": "ARFLearner",
}


def _predict(row: pd.Series, cal: Mapping[str, float]) -> dict[str, float]:
    cfg = load_config(Path(row["run_dir"]))
    q = StreamQuantities(
        rate=float(row["rate"]),
        eps0=cal["eps0"],
        eps1=cal["eps1"],
        m_a=cal["m_a"],
        n_pre_flows=int(row["n_pre_flows"]),
        ks_distance=cal.get("ks_distance"),
        n_flows=int(row["n_stream"]),
    )
    p = predict(inputs_from_config(cfg, q))
    det = p.tau_det_sup if row["detector"] == "supervised" else p.tau_det_unsup
    return {
        "pred_tau_det": float(det),
        "pred_tau_rec": float(p.tau_rec.get(row["policy"], math.nan)),
        "floor": float(p.floor),
        "pred_regret_1000": float(
            p.regret_per_1000.get(row["policy"], math.nan)
        ),
        "eps0": cal["eps0"],
        "eps1": cal["eps1"],
        "m_a": cal["m_a"],
    }


def _observed(
    row: pd.Series, oracle: pd.DataFrame, cfg: Mapping[str, Any]
) -> dict[str, float]:
    run = load_metrics(Path(row["run_dir"]))
    both = run.merge(oracle, on="last_flow_id", suffixes=("", "_o"))
    ev = cfg["evaluation"]
    rec = recovery_time(
        both["t"].to_numpy(float),
        both["macro_f1"].to_numpy(float),
        both["macro_f1_o"].to_numpy(float),
        t0=float(row["t0"]),
        t_end=float(row["stream_end"]),
        kappa=float(ev.get("recovery_kappa", 0.05)),
        w_stab=int(ev.get("recovery_stable_samples", 5)),
    )
    reg = paired_regret(run, oracle, t_start=float(row["t0"]))
    n_stream = float(row["n_stream"])
    return {
        "tau_rec": rec.tau,
        "rec_censored": rec.censored,
        "excess_errors": reg.excess_errors,
        "regret_1000": 1000.0 * reg.excess_errors / n_stream,
        "tol": float(ev["sample_every"]) / float(row["rate"]),
    }


def e0_frame(runs_root: Path, calibration: Path) -> pd.DataFrame:
    """Observed and predicted quantities for every E0 main run."""
    runs = load_runs(runs_root, [MAIN])
    refs = load_runs(runs_root, [REFS])
    if runs.empty:
        raise FileNotFoundError(f"no completed {MAIN} runs under {runs_root}")
    if refs.empty:
        raise FileNotFoundError(f"no completed {REFS} runs under {runs_root}")
    cal = calibration_table(calibration)
    oracles = {
        (
            str(r["dataset"]),
            round(float(r["delta_eps"]), 6),
            int(r["seed"]),
        ): load_metrics(Path(str(r["run_dir"])))
        for r in refs.to_dict("records")
        if r["learner"] == ORACLE_LEARNER
    }
    rows: list[dict[str, Any]] = []
    for _, row in runs.iterrows():
        cfg = load_config(Path(row["run_dir"]))
        lk = _key(
            row["dataset"], row["delta_eps"], _LEARNER_CLASS[row["learner"]]
        )
        ok = (
            row["dataset"],
            round(float(row["delta_eps"]), 6),
            int(row["seed"]),
        )
        if lk not in cal or ok not in oracles:
            continue
        rows.append(
            {
                **{str(k): v for k, v in row.to_dict().items()},
                **_predict(row, cal[lk]),
                **_observed(row, oracles[ok], cfg),
            }
        )
    return pd.DataFrame(rows)


# ----------------------------------------------------------------- decisions
def _ols(frame: pd.DataFrame, y: str) -> Any:
    import statsmodels.formula.api as smf  # noqa: PLC0415

    data = frame.assign(inv_rho_b=1.0 / (frame["rho"] * frame["budget"]))
    model = smf.ols(f"{y} ~ delay + inv_rho_b", data=data)
    return model.fit(
        cov_type="cluster",
        cov_kwds={"groups": pd.factorize(data["config_hash"])[0]},
    )


def _rel_err(obs: pd.Series, pred: pd.Series) -> pd.Series:
    ok = np.isfinite(obs) & np.isfinite(pred) & (pred > 0)
    out: pd.Series = ((obs[ok] - pred[ok]).abs() / pred[ok]).astype(float)
    return out


def _coef(fit: Any, name: str, alpha: float) -> dict[str, float]:
    lo, hi = fit.conf_int(alpha=alpha).loc[name]
    return {
        "estimate": float(fit.params[name]),
        "ci_low": float(lo),
        "ci_high": float(hi),
        "p_value": float(fit.pvalues[name]),
    }


def _h1(frame: pd.DataFrame) -> dict[str, Any]:
    sub = frame[frame["detector"] == "supervised"]
    det = sub[sub["detected"]]
    out: dict[str, Any] = {
        "n_runs": len(sub),
        "n_detected": len(det),
        "detection_rate": len(det) / len(sub) if len(sub) else math.nan,
    }
    if len(det) < 10:  # noqa: PLR2004
        return {**out, "decision": "insufficient data"}
    fit = _ols(det, "tau_det")
    b_d, b_b = _coef(fit, "delay", 0.05), _coef(fit, "inv_rho_b", 0.05)
    err = _rel_err(det["tau_det"], det["pred_tau_det"])
    c1 = (
        b_d["ci_low"] <= 1.0 <= b_d["ci_high"]
        and b_b["estimate"] > 0
        and b_b["p_value"] < _ALPHA
    )
    out.update(
        beta_D=b_d,
        beta_B=b_b,
        median_rel_error=float(err.median()),
        criterion_1=bool(c1),
        criterion_2=bool(err.median() <= _TOL_REL),
        decision="supported (E0 part)" if c1 else "not supported",
    )
    return out


def _h2(
    frame: pd.DataFrame, controls: pd.DataFrame, w_test: int, rate: float
) -> dict[str, Any]:
    sub = frame[frame["detector"] == "unsupervised"]
    det = sub[sub["detected"]]
    out: dict[str, Any] = {"n_runs": len(sub), "n_detected": len(det)}
    margin_d, margin_b = 0.05, 0.05 * w_test / rate
    if len(det) >= 10:  # noqa: PLR2004
        fit = _ols(det, "tau_det")
        # TOST at 5 % == the 90 % CI lies inside the equivalence margins.
        b_d, b_b = _coef(fit, "delay", 0.10), _coef(fit, "inv_rho_b", 0.10)
        c1 = (
            -margin_d < b_d["ci_low"]
            and b_d["ci_high"] < margin_d
            and -margin_b < b_b["ci_low"]
            and b_b["ci_high"] < margin_b
        )
        err = _rel_err(det["tau_det"], det["pred_tau_det"])
        out.update(
            beta_D_90ci=b_d,
            beta_B_90ci=b_b,
            margins={"delay": margin_d, "inv_rho_b": margin_b},
            od3_half_widths={
                "delay": (b_d["ci_high"] - b_d["ci_low"]) / 2,
                "inv_rho_b": (b_b["ci_high"] - b_b["ci_low"]) / 2,
            },
            median_rel_error=float(err.median()),
            criterion_1=bool(c1),
        )
    if controls.empty:
        controls = pd.DataFrame(columns=["detector", "dataset", "detected"])
    ks = controls[controls["detector"] == "unsupervised"]
    sea = ks[ks["dataset"] == "synth_sea"]
    stat = ks[ks["dataset"] == "synth_gaussian"]
    if len(sea) and len(stat):
        sea_rate = float(sea["detected"].mean())
        fa_rate = float(stat["detected"].mean())
        out["control"] = {
            "sea_detection_rate": sea_rate,
            "stationary_alarm_rate": fa_rate,
            "stationary_false_alarms_per_day": float(
                stat["false_alarms_per_day"].mean()
            ),
            "criterion_2": bool(sea_rate <= fa_rate + 0.05),
        }
    if "criterion_1" in out:
        out["decision"] = (
            "supported (E0 part)" if out["criterion_1"] else "not supported"
        )
    return out


def _h3(frame: pd.DataFrame) -> dict[str, Any]:
    ok = frame["rec_censored"] | (
        frame["tau_rec"] >= frame["floor"] - frame["tol"]
    )
    unc = frame[~frame["rec_censored"]]
    err = _rel_err(unc["tau_rec"], unc["pred_tau_rec"])
    by_policy = {
        str(p): float(_rel_err(g["tau_rec"], g["pred_tau_rec"]).median())
        for p, g in unc.groupby("policy")
    }
    frac = float(ok.mean())
    return {
        "n_runs": len(frame),
        "n_censored": int(frame["rec_censored"].sum()),
        "fraction_above_floor": frac,
        "violations": frame.loc[~ok, ["run_dir", "tau_rec", "floor"]].to_dict(
            "records"
        ),
        "median_rel_error": float(err.median()) if len(err) else math.nan,
        "median_rel_error_by_policy": by_policy,
        "criterion_1": bool(frac >= 0.95),  # noqa: PLR2004
        "criterion_2": bool(len(err) and err.median() <= _TOL_REL),
        "decision": "supported (E0 part)" if frac >= 0.95 else "refuted",  # noqa: PLR2004
    }


def _h4(frame: pd.DataFrame) -> dict[str, Any]:
    import statsmodels.formula.api as smf  # noqa: PLC0415

    data = frame.assign(
        cell=frame["detector"].astype(str)
        + "|"
        + frame["budget"].astype(str)
        + "|"
        + frame["rho"].astype(str)
        + "|"
        + frame["delta_eps"].astype(str)
    )
    # Cluster-robust by configuration, as every OLS of the plan (§2).
    fit = smf.ols("regret_1000 ~ delay + C(cell)", data=data).fit(
        cov_type="cluster",
        cov_kwds={"groups": pd.factorize(data["config_hash"])[0]},
    )
    b = _coef(fit, "delay", 0.05)
    err = _rel_err(data["regret_1000"], data["pred_regret_1000"])
    c1 = fit.rsquared >= 0.80 and b["estimate"] > 0 and b["p_value"] < 0.05  # noqa: PLR2004
    return {
        "n_runs": len(data),
        "r_squared": float(fit.rsquared),
        "beta_D": b,
        "median_rel_error_regret": float(err.median())
        if len(err)
        else math.nan,
        "criterion_1": bool(c1),
        "decision": "supported (E0 part)" if c1 else "not supported",
    }


def e0_report(
    frame: pd.DataFrame, controls: pd.DataFrame, *, w_test: int = 1000
) -> dict[str, Any]:
    """Apply the E0 parts of the pre-registered decision rules.

    Args:
        frame: Output of :func:`e0_frame`.
        controls: :func:`load_runs` of ``e0_controls``.
        w_test: KS test window of the main runs (H2 margin).

    Returns:
        A JSON-friendly report: H1, H2 (incl. SEA control), H3, H4(a) and
        the budget check.
    """
    rate = float(frame["rate"].iloc[0])
    return {
        "n_main_runs": len(frame),
        "budget_respected": bool(frame["budget_respected"].all()),
        "H1": _h1(frame),
        "H2": _h2(frame, controls, w_test, rate),
        "H3": _h3(frame),
        "H4a": _h4(frame),
    }
