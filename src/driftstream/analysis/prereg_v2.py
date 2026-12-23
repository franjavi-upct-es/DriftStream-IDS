# src/driftstream/analysis/prereg_v2.py
"""Decision code of ``docs/preregistration_v2.md`` (H6, H7, H8).

Frozen with the tag ``prereg-v2`` together with the document. Reads the
aggregated tables (``analyze aggregate``) of the families E7, E8, E1,
E1_lognormal and E3; never the raw runs. H1-H4 stay in ``hypotheses.py``.

* **H6** (E7): the gain share ``g = (E_static - E_run) / (E_static -
  E_oracle)`` inside the attack window is bounded by ``(A - floor)^+ / A``.
* **H7** (E8): a 10 % fast lane recovers more than half of the regret gap
  between all-slow and all-fast verification.
* **H8** (exploratory): H3's floor violations by recurrence of the family.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from driftstream.analysis import stats
from driftstream.theory.bounds import recovery_floor

__all__ = [
    "BOUND_TOL",
    "CROSS_MARGIN",
    "GROUPS",
    "MIN_GAP_ERRORS",
    "h6",
    "h6_table",
    "h7",
    "h8",
]

#: Tolerance on the gain share in H6 (1).
BOUND_TOL = 0.05
#: TOST margins on the mean gain share where ``floor >= A`` (H6 (2)).
CROSS_MARGIN = 0.10
#: Streams with a smaller static-to-oracle gap (errors) are excluded.
MIN_GAP_ERRORS = 10.0
#: Share of runs that must respect the bound (H6 (1)).
BOUND_SHARE = 0.95
#: Fast share whose recovery H7 tests, and the share of the gap required.
H7_PHI, H7_SHARE = 0.1, 0.5
ALPHA = 0.05

#: Attack groups for H8 (preregistration_v2.md §2).
GROUPS: dict[str, frozenset[str]] = {
    "dos": frozenset(
        {
            "DoS Slowloris",
            "DoS Slowhttptest",
            "DoS Hulk",
            "DoS GoldenEye",
            "DDoS",
        }
    ),
    "scan": frozenset({"Infiltration - Portscan", "Portscan"}),
}


# ------------------------------------------------------------------ H6
def _m_a_by_run(onsets: pd.DataFrame) -> dict[str, float]:
    """``m_a`` per run, 0 when unknown or censored (floor = D, §2 H6)."""
    out: dict[str, float] = {}
    if onsets.empty:
        return out
    for r in onsets.to_dict("records"):
        known = bool(r.get("m_a_known", False))
        cens = bool(r.get("m_a_censored", False))
        m = float(r.get("m_a", math.nan))
        out[str(r["run_dir"])] = m if known and not cens and m > 0 else 0.0
    return out


def h6_table(runs: pd.DataFrame, onsets: pd.DataFrame) -> pd.DataFrame:
    """One row per adaptive E7 run with ``g``, ``floor`` and ``g_max``.

    Args:
        runs: ``E7/runs.parquet`` (references included).
        onsets: ``E7/onsets.parquet`` (for the calibrated ``m_a``).

    Returns:
        The adaptive runs with their window errors, those of the static and
        oracle references of the same stream, ``gap``, ``g``, ``lam``,
        ``floor``, ``ratio = floor / A``, ``g_max`` and ``excluded``.
    """
    if runs.empty:
        return pd.DataFrame()
    ref = runs[runs["oracle_reference"].astype(bool)]
    static = runs[runs["learner"] == "static"]
    e_orc = ref.groupby("stream_signature")["win_errors"].first()
    e_sta = static.groupby("stream_signature")["win_errors"].first()
    ad = runs[
        ~runs["oracle_reference"].astype(bool) & (runs["learner"] != "static")
    ].copy()
    m_a = _m_a_by_run(onsets)
    ad["e_static"] = ad["stream_signature"].map(e_sta)
    ad["e_oracle"] = ad["stream_signature"].map(e_orc)
    ad["gap"] = ad["e_static"] - ad["e_oracle"]
    ad["excluded"] = ~(ad["gap"] > MIN_GAP_ERRORS)
    ad["g"] = (ad["e_static"] - ad["win_errors"]) / ad["gap"]
    ad.loc[ad["excluded"], "g"] = math.nan
    a = ad["win_seconds"].astype(float)
    ad["lam"] = ad["win_flows"].astype(float) / a
    ad["m_a_floor"] = [m_a.get(str(d), 0.0) for d in ad["run_dir"]]
    ad["floor"] = [
        recovery_floor(float(d), float(m), float(b), float(lam), float(c))
        if lam > 0
        else math.nan
        for d, m, b, lam, c in zip(
            ad["delay"],
            ad["m_a_floor"],
            ad["budget"],
            ad["lam"],
            ad["bucket_capacity"],
            strict=True,
        )
    ]
    ad["ratio"] = ad["floor"] / a
    ad["g_max"] = (a - ad["floor"]).clip(lower=0.0) / a
    return ad


def h6(runs: pd.DataFrame, onsets: pd.DataFrame) -> dict[str, Any]:
    """Decision for H6 (preregistration_v2.md §2)."""
    tab = h6_table(runs, onsets)
    if tab.empty:
        return {"available": False, "decision": "pending"}
    use = tab[
        ~tab["excluded"] & np.isfinite(tab["g"]) & np.isfinite(tab["floor"])
    ]
    within = use["g"] <= use["g_max"] + BOUND_TOL
    share = float(within.mean()) if len(use) else math.nan
    c1 = bool(share >= BOUND_SHARE) if len(use) else None

    cross = use[use["floor"] >= use["win_seconds"]]
    c2: bool | None = None
    tost: dict[str, Any] = {"n": len(cross)}
    if cross["stream_signature"].nunique() >= 2:  # noqa: PLR2004
        fit = stats.ols(cross, "g ~ 1", cluster="stream_signature")
        tost = {
            "n": len(cross),
            **stats.tost_slope(fit, "Intercept", CROSS_MARGIN),
        }
        c2 = bool(tost["equivalent"])

    keys = ["injected_family", "attack_duration", "delay", "budget", "policy"]
    cells = use.groupby(keys)[["ratio", "g"]].mean().reset_index()
    c3: bool | None = None
    shape: dict[str, Any] = {"n_cells": len(cells)}
    if len(cells) >= 3:  # noqa: PLR2004
        from scipy import stats as sps  # noqa: PLC0415

        rho, p = sps.spearmanr(cells["ratio"], cells["g"], alternative="less")
        shape.update(spearman_rho=float(rho), p_one_sided=float(p))
        c3 = bool(p < ALPHA)

    if c1 is None or c2 is None:
        decision = "pending"
    elif not (c1 and c2):
        decision = "refuted"
    elif c3:
        decision = "supported"
    else:
        decision = "inconclusive"
    bad = use[~within]
    return {
        "available": True,
        "n_runs": len(tab),
        "n_excluded_no_gap": int(tab["excluded"].sum()),
        "n_used": len(use),
        "bound": {
            "share_within": share,
            "tol": BOUND_TOL,
            "required": BOUND_SHARE,
            "n_violations": len(bad),
            "violations": bad[["run_dir", "g", "g_max", "floor"]]
            .head(20)
            .to_dict("records"),
        },
        "crossover": tost,
        "shape": shape,
        "g_by_cell": cells.to_dict("records"),
        "criteria": {"1_bound": c1, "2_crossover": c2, "3_shape": c3},
        "decision": decision,
    }


# ------------------------------------------------------------------ H7
def h7(runs: pd.DataFrame) -> dict[str, Any]:
    """Decision for H7 (preregistration_v2.md §2) from ``E8/runs.parquet``."""
    from scipy import stats as sps  # noqa: PLC0415

    if runs.empty:
        return {"available": False, "decision": "pending"}
    ad = runs[
        ~runs["oracle_reference"].astype(bool)
        & (runs["learner"] != "static")
        & runs["has_oracle"].astype(bool)
    ]
    wide = ad.pivot_table(
        index=["delay", "policy", "seed"],
        columns="fast_share",
        values="regret_1000",
        aggfunc="first",
    )
    need = [0.0, H7_PHI, 1.0]
    if not all(phi in wide.columns for phi in need):
        return {"available": False, "decision": "pending"}
    wide = wide.dropna(subset=need)
    gap = (wide[0.0] - wide[1.0]).to_numpy(float)
    rec = (wide[0.0] - wide[H7_PHI]).to_numpy(float)
    if gap.size < 2:  # noqa: PLR2004
        return {"available": False, "decision": "pending"}
    pre = sps.ttest_1samp(gap, 0.0, alternative="greater")
    main = sps.ttest_1samp(rec - H7_SHARE * gap, 0.0, alternative="greater")
    idx = np.arange(gap.size, dtype=float)

    def ratio(i: np.ndarray) -> float:
        j = i.astype(int)
        return float(rec[j].mean() / gap[j].mean())

    c1 = bool(pre.pvalue < ALPHA)
    c2 = bool(main.pvalue < ALPHA)
    if not c1:
        decision = "inconclusive"
    else:
        decision = "supported" if c2 else "not supported"
    curve = {
        f"D={d:g}|{pol}|phi={phi:g}": stats.bootstrap_ci(
            part["regret_1000"], np.mean
        )
        for (d, pol, phi), part in ad.groupby(
            ["delay", "policy", "fast_share"]
        )
    }
    return {
        "available": True,
        "n_pairs": int(gap.size),
        "gap": {"mean": float(gap.mean()), "p_one_sided": float(pre.pvalue)},
        "recovered": {
            "mean": float(rec.mean()),
            "test_stat_mean": float((rec - H7_SHARE * gap).mean()),
            "p_one_sided": float(main.pvalue),
        },
        "share_recovered": stats.bootstrap_ci(idx, ratio),
        "regret_by_cell": curve,
        "criteria": {"1_gap": c1, "2_half_recovered": c2},
        "decision": decision,
    }


# ------------------------------------------------------------------ H8
def _recurrent(onsets: pd.DataFrame) -> pd.Series:
    """Whether a family of the onset's group appeared earlier in the run."""
    first = onsets.groupby("onset")["onset_t0"].min()
    group_of = {f: g for g, fams in GROUPS.items() for f in fams}

    def rec(row: pd.Series) -> bool:
        g = group_of.get(str(row["onset"]))
        if g is None:
            return False
        return any(
            first.get(f, math.inf) < float(row["onset_t0"])
            for f in GROUPS[g]
            if f != row["onset"]
        )

    return onsets.apply(rec, axis=1)


def _wilson(k: int, n: int) -> dict[str, float]:
    if n == 0:
        return {"k": 0, "n": 0, "share": math.nan}
    z = 1.959963984540054
    p = k / n
    den = 1 + z**2 / n
    mid = (p + z**2 / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z**2 / (4 * n**2)) / den
    return {
        "k": k,
        "n": n,
        "share": p,
        "ci_low": mid - half,
        "ci_high": mid + half,
    }


def _h3_units(onsets: pd.DataFrame) -> pd.DataFrame:
    """H3's units and its violation rule (``hypotheses._h3_family``)."""
    if onsets.empty:
        return onsets
    sub = onsets[onsets["label_dependent"] & onsets["has_oracle"]].copy()
    ok = sub["rec_censored"] | (sub["tau_rec"] >= sub["floor"] - sub["tol"])
    return sub.assign(violates=~ok)


def h8(e1_onsets: pd.DataFrame, e3_onsets: pd.DataFrame) -> dict[str, Any]:
    """Exploratory H8 tables (no decision).

    Args:
        e1_onsets: E1 and E1_lognormal onsets, concatenated.
        e3_onsets: E3 onsets.
    """
    out: dict[str, Any] = {"decision": "exploratory"}
    on = _h3_units(e1_onsets)
    if on.empty:
        return out
    on["recurrent"] = _recurrent(on)
    by: dict[str, Any] = {}
    for flag, part in on.groupby("recurrent"):
        by["recurrent" if flag else "novel"] = _wilson(
            int(part["violates"].sum()), len(part)
        )
    out["violations_by_recurrence"] = by
    out["violations_by_family"] = {
        str(f): _wilson(int(p["violates"].sum()), len(p))
        for f, p in on.groupby("onset")
    }
    bad = on[on["violates"]]
    out["recover_before_any_label"] = _wilson(
        int((bad["tau_rec"] < bad["delay"]).sum()), len(bad)
    )
    e3 = _h3_units(e3_onsets)
    if not e3.empty:
        bad3 = e3[e3["violates"]]
        out["e3_violations_m_a_censored"] = _wilson(
            int(bad3["m_a_censored"].astype(bool).sum()), len(bad3)
        )
    return out
