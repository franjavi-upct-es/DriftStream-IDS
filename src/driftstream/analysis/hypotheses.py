# src/driftstream/analysis/hypotheses.py
"""Pre-registered decisions for H1-H4 and the exploratory H5 (T6.2).

Inputs are stored analysis outputs only:

* ``results/aggregated/e0_report.json`` (``driftstream analyze e0``): the
  E0 parts of H1-H4, decided in Phase 4 with the frozen rules;
* ``results/aggregated/<family>/{runs,onsets}.parquet``
  (``driftstream analyze aggregate``): the E1-E4 evidence.

The output (``hypotheses.json``) has one block per hypothesis with every
criterion of pre-registration §2, the evidence behind it and a
``decision``. Missing evidence never counts as support: a hypothesis
whose criteria cannot all be evaluated is ``pending``.

Decision vocabulary (the pre-registration's own words where it has them):

* H1: ``supported`` (all criteria hold), ``not supported`` (criterion 1
  fails), ``inconclusive`` (criterion 1 holds, a secondary one fails);
* H2: decided on criterion 1 only; the SEA control is reported as a
  finding about the control;
* H3: ``supported``, ``refuted`` (criterion 1 fails), ``inconclusive``
  (criterion 2 fails);
* H4: ``supported`` (all hold), ``not supported`` otherwise.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from driftstream.analysis import stats

__all__ = ["decide", "load_family"]

ALPHA = 0.05
_SUP, _UNSUP = "supervised", "unsupervised"
_RETRAIN = ("on_detect_sup", "on_detect_unsup", "periodic")
CELL = ("dataset", "learner", "detector", "selector", "budget")


def load_family(agg_dir: Path, name: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """``(runs, onsets)`` of an aggregated family (empty if absent)."""
    base = Path(agg_dir) / name
    out = []
    for f in ("runs.parquet", "onsets.parquet"):
        p = base / f
        out.append(pd.read_parquet(p) if p.is_file() else pd.DataFrame())
    return out[0], out[1]


def _cell_id(frame: pd.DataFrame, cols: Sequence[str]) -> pd.Series:
    have = [c for c in cols if c in frame]
    return frame[have].astype(str).agg("|".join, axis=1)


def _e0_pending(e0: Mapping[str, Any], block: Mapping[str, Any]) -> str:
    """Why an E0 criterion is missing: no report, or too little data."""
    if not e0:
        return "pending (E0 report missing)"
    return f"pending (E0: {block.get('decision', 'criterion not evaluated')})"


def _with_inv(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.assign(inv_rho_b=1.0 / (frame["rho"] * frame["budget"]))


# --------------------------------------------------------------------- H1/H2
def _det_model(
    onsets: pd.DataFrame, detector: str, *, one_sided: bool
) -> dict[str, Any]:
    """OLS ``tau_det ~ D + 1/(rho B)`` on detected onsets of one arm kind."""
    if onsets.empty:
        return {"n_onsets": 0, "available": False}
    sub = onsets[
        (onsets["detector"] == detector) & ~onsets["oracle_reference"]
    ]
    det = sub[sub["detected"]]
    out: dict[str, Any] = {
        "available": True,
        "n_onsets": len(sub),
        "n_detected": len(det),
        "detection_rate": len(det) / len(sub) if len(sub) else math.nan,
        "km_by_delay": {
            str(d): stats.km_median(
                np.where(g["detected"], g["tau_det"], g["det_horizon"]),
                g["detected"].to_numpy(bool),
            )
            for d, g in sub.groupby("delay")
        },
    }
    if len(det) < 10 or det["delay"].nunique() < 2:  # noqa: PLR2004
        return {**out, "fit": None}
    data = _with_inv(det).assign(
        cluster=_cell_id(det, ("delay", *CELL, "rho", "prevalence"))
    )
    terms = "delay + inv_rho_b" if data["inv_rho_b"].nunique() > 1 else "delay"
    fit = stats.ols(data, f"tau_det ~ {terms}", cluster="cluster")
    b_d = stats.coef(fit, "delay")
    out["beta_D"] = b_d
    if "inv_rho_b" in terms:
        out["beta_B"] = stats.coef(fit, "inv_rho_b")
    if one_sided:
        b_d["p_one_sided"] = stats.one_sided_p(
            b_d["estimate"], b_d["p_value"], positive=True
        )
    return out


def _h1(
    e0: Mapping[str, Any], e1: pd.DataFrame, e3: pd.DataFrame
) -> dict[str, Any]:
    base = dict(e0.get("H1") or {})
    c1 = base.get("criterion_1")
    c2 = base.get("criterion_2")
    e1m = _det_model(e1, _SUP, one_sided=True)
    e3m = _det_model(e3, _SUP, one_sided=False)
    c3 = None
    if "beta_D" in e1m:
        b = e1m["beta_D"]
        c3 = bool(b["estimate"] > 0 and b["p_one_sided"] < ALPHA)
    if c1 is None:
        decision = _e0_pending(e0, base)
    elif not c1:
        decision = "not supported"
    elif c3 is None:
        decision = "pending (E1 evidence missing)"
    elif c2 and c3:
        decision = "supported"
    else:
        decision = "inconclusive"
    return {
        "E0": base,
        "E1_direction": e1m,
        "E3_secondary": e3m,
        "criteria": {"1_E0_slopes": c1, "2_E0_error": c2, "3_E1_sign": c3},
        "decision": decision,
    }


def _h2(
    e0: Mapping[str, Any], e1: pd.DataFrame, e3: pd.DataFrame
) -> dict[str, Any]:
    base = dict(e0.get("H2") or {})
    c1 = base.get("criterion_1")
    control = base.get("control") or {}
    note = None
    beta = base.get("beta_D_90ci") or {}
    if beta and abs(beta.get("ci_high", 1.0) - beta.get("ci_low", 0.0)) < 1e-9:  # noqa: PLR2004
        note = (
            "degenerate CI: tau_det of the unsupervised arm is identical "
            "across D and B for a given seed (the KS detector never reads a "
            "label), so the equivalence holds by construction"
        )
    return {
        "E0": base,
        "E1_report": _det_model(e1, _UNSUP, one_sided=False),
        "E3_report": _det_model(e3, _UNSUP, one_sided=False),
        "criteria": {
            "1_E0_tost": c1,
            "2_SEA_control": control.get("criterion_2"),
        },
        "note": note,
        "decision": _e0_pending(e0, base)
        if c1 is None
        else ("supported" if c1 else "not supported"),
    }


# ------------------------------------------------------------------------ H3
def _h3_family(onsets: pd.DataFrame) -> dict[str, Any] | None:
    if onsets.empty:
        return None
    sub = onsets[onsets["label_dependent"] & onsets["has_oracle"]]
    if sub.empty:
        return None
    ok = sub["rec_censored"] | (sub["tau_rec"] >= sub["floor"] - sub["tol"])
    unc = sub[~sub["rec_censored"]]
    unc_ok = unc["tau_rec"] >= unc["floor"] - unc["tol"]
    viol = sub.loc[~ok, ["run_dir", "onset", "tau_rec", "floor", "policy"]]
    return {
        "n": len(sub),
        "n_pass": int(ok.sum()),
        "n_censored": int(sub["rec_censored"].sum()),
        "censored_share": float(sub["rec_censored"].mean()),
        "fraction_above_floor": float(ok.mean()),
        "fraction_above_floor_uncensored": float(unc_ok.mean())
        if len(unc)
        else math.nan,
        "m_a_known_share": float(sub["m_a_known"].mean()),
        "by_policy": {
            str(p): float(
                (
                    g["rec_censored"] | (g["tau_rec"] >= g["floor"] - g["tol"])
                ).mean()
            )
            for p, g in sub.groupby("policy")
        },
        "km_tau_rec_by_policy": {
            str(p): stats.km_median(g["tau_rec"], ~g["rec_censored"])
            for p, g in sub.groupby("policy")
        },
        "violations": viol.head(50).to_dict("records"),
        "n_violations": len(viol),
    }


def _h3(
    e0: Mapping[str, Any], fams: Mapping[str, pd.DataFrame]
) -> dict[str, Any]:
    base = dict(e0.get("H3") or {})
    parts = {k: _h3_family(v) for k, v in fams.items()}
    present = {k: v for k, v in parts.items() if v is not None}
    n = sum(v["n"] for v in present.values())
    n_pass = sum(v["n_pass"] for v in present.values())
    frac = n_pass / n if n else math.nan
    c1 = bool(frac >= 0.95) if n else None  # noqa: PLR2004
    c2 = base.get("criterion_2")
    missing = [k for k, v in parts.items() if v is None]
    if c1 is None:
        decision = "pending (no recovery evidence)"
    elif not c1:
        decision = "refuted"
    elif missing:
        decision = f"pending (missing: {', '.join(missing)})"
    elif c2 is None:
        decision = _e0_pending(e0, base)
    else:
        decision = "supported" if c2 else "inconclusive"
    return {
        "E0_report": base,
        "families": parts,
        "pooled": {"n": n, "n_pass": n_pass, "fraction_above_floor": frac},
        "criteria": {"1_floor_95pct": c1, "2_E0_error": c2},
        "decision": decision,
    }


# ------------------------------------------------------------------------ H4
def _regret_model(
    runs: pd.DataFrame, *, extra: Sequence[str] = ()
) -> dict[str, Any]:
    if runs.empty:
        return {"available": False}
    sub = runs[
        ~runs["oracle_reference"]
        & runs["has_oracle"]
        & (runs["learner"] != "static")
    ].copy()
    sub = sub[np.isfinite(sub["regret_1000"])]
    if len(sub) < 10 or sub["delay"].nunique() < 2:  # noqa: PLR2004
        return {"available": True, "n_runs": len(sub), "fit": None}
    sub["cell"] = _cell_id(sub, (*CELL, "rho", *extra))
    sub["cluster"] = _cell_id(sub, ("delay", *CELL, "rho", *extra))
    formula = "regret_1000 ~ delay"
    if sub["cell"].nunique() > 1:
        formula += " + C(cell)"
    fit = stats.ols(sub, formula, cluster="cluster")
    b = stats.coef(fit, "delay")
    b["p_one_sided"] = stats.one_sided_p(
        b["estimate"], b["p_value"], positive=True
    )
    return {
        "available": True,
        "n_runs": len(sub),
        "r_squared": float(fit.rsquared),
        "beta_D": b,
        "regret_by_delay": {
            str(d): stats.bootstrap_ci(g["regret_1000"], np.mean)
            for d, g in sub.groupby("delay")
        },
    }


def _burst(runs: pd.DataFrame) -> dict[str, Any]:
    """H4(b): burst gain ``G = R_ODU - R_burst`` paired by (C, D, seed)."""
    if runs.empty:
        return {"available": False}
    base = runs[runs["policy"] == "on_detect_unsup"]
    burst = runs[runs["policy"] == "budget_burst"]
    if base.empty or burst.empty:
        return {"available": False}
    key = ["bucket_capacity", "delay", "seed"]
    pair = burst.merge(
        base[[*key, "excess_errors_run", "regret_1000"]],
        on=key,
        suffixes=("", "_odu"),
    )
    pair = pair.assign(
        gain=pair["excess_errors_run_odu"] - pair["excess_errors_run"],
        gain_1000=pair["regret_1000_odu"] - pair["regret_1000"],
        n_bursts=pair["n_alarms"].clip(lower=1),
    )
    # theory.md §6: one burst saves at most Δε·C/B excess errors; summed
    # over the bursts of the run (pre-freeze clarification, decision log).
    pair["bound"] = (
        pair["delta_eps_cal"]
        * pair["bucket_capacity"]
        / pair["budget"]
        * pair["n_bursts"]
    )
    pair["ratio"] = pair["gain"] / pair["bound"]
    d_min, d_max = float(pair["delay"].min()), float(pair["delay"].max())
    g_min = float(pair.loc[pair["delay"] == d_min, "gain"].mean())
    margin = 0.05 * g_min / d_max
    out: dict[str, Any] = {
        "available": True,
        "n_pairs": len(pair),
        "gain_at_d_min": g_min,
        "margin": margin,
        "median_ratio_to_bound": float(pair["ratio"].median()),
        "gain_by_cell": {
            f"C={c}|k={k}|D={d}": stats.bootstrap_ci(g["gain"], np.mean)
            for (c, k, d), g in pair.groupby(
                ["bucket_capacity", "burst_factor", "delay"]
            )
        },
    }
    if margin <= 0 or pair["delay"].nunique() < 2:  # noqa: PLR2004
        out["tost"] = None
        out["note"] = "non-positive G(D_min): the TOST margin is undefined"
        c_slope = False
    else:
        data = pair.assign(
            cluster=_cell_id(
                pair, ("bucket_capacity", "burst_factor", "delay")
            )
        )
        fit = stats.ols(data, "gain ~ delay", cluster="cluster")
        out["tost"] = stats.tost_slope(fit, "delay", margin)
        c_slope = bool(out["tost"]["equivalent"])
    c_bound = bool(out["median_ratio_to_bound"] <= 1.10)  # noqa: PLR2004
    out["criterion_slope"] = c_slope
    out["criterion_bound"] = c_bound
    out["frame"] = pair[
        [
            "bucket_capacity",
            "burst_factor",
            "delay",
            "seed",
            "gain",
            "gain_1000",
            "bound",
            "ratio",
        ]
    ]
    return out


def _h4(
    e0: Mapping[str, Any],
    e1: pd.DataFrame,
    e2: pd.DataFrame,
    e3: pd.DataFrame,
    e4b: pd.DataFrame,
) -> tuple[dict[str, Any], pd.DataFrame]:
    base = dict(e0.get("H4a") or {})
    m3 = _regret_model(e3, extra=("prevalence",))
    m1, m2 = _regret_model(e1), _regret_model(e2)
    burst = _burst(e4b)
    frame = burst.pop("frame", pd.DataFrame())

    def sign(m: Mapping[str, Any]) -> bool | None:
        if "beta_D" not in m:
            return None
        b = m["beta_D"]
        return bool(b["estimate"] > 0 and b["p_one_sided"] < ALPHA)

    c1_e3 = None
    if "beta_D" in m3:
        b3 = m3["beta_D"]
        c1_e3 = bool(
            m3["r_squared"] >= 0.80  # noqa: PLR2004
            and b3["estimate"] > 0
            and b3["p_value"] < ALPHA
        )
    crit = {
        "1a_E0": base.get("criterion_1"),
        "1a_E3": c1_e3,
        "2_E1_sign": sign(m1),
        "2_E2_sign": sign(m2),
        "3_E4_slope": burst.get("criterion_slope"),
        "3_E4_bound": burst.get("criterion_bound"),
    }
    missing = [k for k, v in crit.items() if v is None]
    if any(v is False for v in crit.values()):
        decision = "not supported"
    elif missing:
        decision = f"pending (missing: {', '.join(missing)})"
    else:
        decision = "supported"
    out = {
        "E0a": base,
        "E3a": m3,
        "E1a": m1,
        "E2a": m2,
        "E4b": burst,
        "criteria": crit,
        "decision": decision,
    }
    return out, frame


# ------------------------------------------------------------------------ H5
def _h5(
    e1: pd.DataFrame, e1_runs: pd.DataFrame, e4: pd.DataFrame
) -> dict[str, Any]:
    out: dict[str, Any] = {"exploratory": True}
    if not e1.empty:
        sub = e1[
            e1["policy"].isin(_RETRAIN)
            & e1["has_oracle"]
            & ~e1["rec_censored"]
        ]
        # Implied labels at recovery: (tau_rec - D)^+ · Bλ + C (theory §5).
        implied = (sub["tau_rec"] - sub["delay"]).clip(lower=0) * sub[
            "budget"
        ] * sub["rate_k"] + sub["bucket_capacity"]
        sub = sub.assign(m_implied=implied)
        out["m_implied_by_selector"] = {
            str(s): stats.bootstrap_ci(g["m_implied"])
            for s, g in sub.groupby("selector")
        }
        out["m_implied_note"] = (
            "m_a does not depend on the selector in the calibration (it is "
            "measured under D = 0, B = 1), so H5 uses the labels implied by "
            "the observed recovery time, (tau_rec - D)^+ * B * lambda_k + C"
        )
    frames = [f for f in (e1_runs, e4) if not f.empty]
    if frames:
        runs = pd.concat(frames, ignore_index=True)
        ok = (runs["label_n_uncertainty"] > 0) & (runs["label_n_random"] > 0)
        r = runs[ok]
        if len(r):
            gap = (
                r["label_err_uncertainty"] / r["label_n_uncertainty"]
                - r["label_err_random"] / r["label_n_random"]
            )
            out["label_error_gap"] = {
                "definition": "error rate of uncertainty labels minus that "
                "of random labels, per run",
                **stats.bootstrap_ci(gap),
            }
    return out


# ---------------------------------------------------------------- exploratory
def _comparisons(fams: Mapping[str, pd.DataFrame]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in ("E1", "E2"):
        runs = fams.get(name, pd.DataFrame())
        if runs.empty:
            continue
        sub = runs[~runs["oracle_reference"] & runs["has_oracle"]]
        sub = sub[sub["learner"] != "static"]
        out[f"{name}_regret_by_delay"] = stats.friedman_wilcoxon(
            sub,
            block=["budget", "selector", "detector", "learner", "seed"],
            treatment="delay",
            value="regret_1000",
        )
        out[f"{name}_regret_by_detector"] = stats.friedman_wilcoxon(
            sub,
            block=["delay", "budget", "selector", "learner", "seed"],
            treatment="detector",
            value="regret_1000",
        )
    pol = fams.get("E4_policies", pd.DataFrame())
    if not pol.empty:
        sub = pol[~pol["oracle_reference"] & pol["has_oracle"]].assign(
            arm=lambda f: (
                f["policy"].astype(str) + "|" + f["learner"].astype(str)
            )
        )
        out["E4_policies_regret_by_arm"] = stats.friedman_wilcoxon(
            sub, block=["seed"], treatment="arm", value="regret_1000"
        )
    return out


def _json_default(obj: Any) -> Any:
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return float(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    return str(obj)


def decide(agg_dir: Path) -> dict[str, Any]:
    """Apply every decision rule to the aggregated results.

    Args:
        agg_dir: ``results/aggregated`` (needs ``e0_report.json`` and the
            family directories written by ``analyze aggregate``).

    Returns:
        The ``hypotheses.json`` payload. The burst-gain pairs are also
        written to ``<agg_dir>/E4_burst/gain.parquet`` for the figures.
    """
    agg_dir = Path(agg_dir)
    e0_path = agg_dir / "e0_report.json"
    e0 = json.loads(e0_path.read_text()) if e0_path.is_file() else {}
    loaded = {
        n: load_family(agg_dir, n)
        for n in (
            "E0",
            "E1",
            "E1_lognormal",
            "E2",
            "E2_lognormal",
            "E3",
            "E4_policies",
            "E4_burst",
        )
    }
    runs = {k: v[0] for k, v in loaded.items()}
    onsets = {k: v[1] for k, v in loaded.items()}
    h4, gain = _h4(e0, runs["E1"], runs["E2"], runs["E3"], runs["E4_burst"])
    if not gain.empty:
        gain.to_parquet(agg_dir / "E4_burst" / "gain.parquet", index=False)
    report = {
        "sources": {
            "e0_report": str(e0_path) if e0 else None,
            "families": {k: len(v) for k, v in runs.items()},
        },
        "H1": _h1(e0, onsets["E1"], onsets["E3"]),
        "H2": _h2(e0, onsets["E1"], onsets["E3"]),
        "H3": _h3(
            e0,
            {
                k: onsets[k]
                for k in (
                    "E0",
                    "E1",
                    "E1_lognormal",
                    "E2",
                    "E2_lognormal",
                    "E3",
                )
            },
        ),
        "H4": h4,
        "H5": _h5(onsets["E1"], runs["E1"], runs["E4_policies"]),
        "exploratory": _comparisons(runs),
    }
    report["summary"] = {
        h: report[h]["decision"] for h in ("H1", "H2", "H3", "H4")
    }
    out = json.loads(json.dumps(report, default=_json_default))
    assert isinstance(out, dict)
    return out
