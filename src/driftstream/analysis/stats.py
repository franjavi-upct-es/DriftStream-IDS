# src/driftstream/analysis/stats.py
"""Statistical procedures of the pre-registered analysis plan (§6).

* OLS with cluster-robust standard errors (clusters = configurations) and
  coefficient summaries; one-sided tests; TOST equivalence on a slope;
* Friedman omnibus test and pairwise Wilcoxon signed-rank tests with Holm
  correction (Demšar 2006; Benavoli et al. 2016), with Cliff's δ;
* bootstrap confidence intervals over seeds (BCa when n ≥ 10, percentile
  otherwise; 10,000 resamples);
* Kaplan-Meier medians for censored durations (``τ_det``, ``τ_rec``).

All functions are pure: they take frames or arrays and return plain
dictionaries, so ``hypotheses.json`` is a direct dump of their outputs.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike

__all__ = [
    "bootstrap_ci",
    "cliffs_delta",
    "coef",
    "friedman_wilcoxon",
    "holm",
    "km_median",
    "ols",
    "rel_err",
    "tost_slope",
]


def ols(
    frame: pd.DataFrame, formula: str, *, cluster: str | None = None
) -> Any:
    """Fit OLS, with cluster-robust covariance if ``cluster`` is given.

    Args:
        frame: Data.
        formula: Patsy formula (``"y ~ x + C(cell)"``).
        cluster: Column holding the cluster labels (configurations).

    Returns:
        A fitted statsmodels results object.
    """
    import statsmodels.formula.api as smf  # noqa: PLC0415

    model = smf.ols(formula, data=frame)
    if cluster is None:
        return model.fit()
    groups = pd.factorize(frame.loc[model.data.row_labels, cluster])[0]
    return model.fit(cov_type="cluster", cov_kwds={"groups": groups})


def coef(fit: Any, name: str, *, alpha: float = 0.05) -> dict[str, float]:
    """Estimate, ``1 - alpha`` CI and two-sided p-value of one coefficient."""
    lo, hi = fit.conf_int(alpha=alpha).loc[name]
    return {
        "estimate": float(fit.params[name]),
        "ci_low": float(lo),
        "ci_high": float(hi),
        "p_value": float(fit.pvalues[name]),
    }


def one_sided_p(
    estimate: float, p_two_sided: float, *, positive: bool
) -> float:
    """One-sided p-value from a two-sided one (symmetric test)."""
    half = p_two_sided / 2.0
    agrees = estimate > 0 if positive else estimate < 0
    return half if agrees else 1.0 - half


def tost_slope(
    fit: Any, name: str, margin: float, *, alpha: float = 0.05
) -> dict[str, Any]:
    """Two one-sided tests: is the slope inside ``(-margin, margin)``?

    At level ``alpha`` TOST is equivalent to the ``1 - 2·alpha`` CI lying
    inside the margins.
    """
    c = coef(fit, name, alpha=2 * alpha)
    inside = -margin < c["ci_low"] and c["ci_high"] < margin
    return {
        **c,
        "margin": margin,
        "ci_level": 1 - 2 * alpha,
        "equivalent": inside,
    }


def rel_err(observed: ArrayLike, predicted: ArrayLike) -> np.ndarray:
    """``|obs - pred| / pred`` where both are finite and ``pred > 0``."""
    obs = np.asarray(observed, dtype=float)
    pred = np.asarray(predicted, dtype=float)
    ok = np.isfinite(obs) & np.isfinite(pred) & (pred > 0)
    out: np.ndarray = np.abs(obs[ok] - pred[ok]) / pred[ok]
    return out


def cliffs_delta(a: ArrayLike, b: ArrayLike) -> float:
    """Cliff's δ = P(a > b) - P(a < b), in [-1, 1]."""
    x = np.asarray(a, dtype=float)[:, None]
    y = np.asarray(b, dtype=float)[None, :]
    if x.size == 0 or y.size == 0:
        return math.nan
    return float(np.mean(x > y) - np.mean(x < y))


def holm(p_values: Sequence[float]) -> list[float]:
    """Holm step-down adjusted p-values (same order as the input)."""
    p = np.asarray(p_values, dtype=float)
    order = np.argsort(p)
    m = len(p)
    adj = np.empty(m)
    running = 0.0
    for rank, idx in enumerate(order):
        running = max(running, min(1.0, (m - rank) * p[idx]))
        adj[idx] = running
    return adj.tolist()


def friedman_wilcoxon(
    frame: pd.DataFrame,
    *,
    block: Sequence[str],
    treatment: str,
    value: str,
) -> dict[str, Any]:
    """Friedman omnibus test, then pairwise Wilcoxon-Holm with Cliff's δ.

    Args:
        frame: One row per (block, treatment).
        block: Columns identifying a block (e.g. seed and shared factors).
        treatment: Column of the compared arms.
        value: Outcome column (e.g. regret per 1,000 flows).

    Returns:
        ``friedman`` (statistic, p, n_blocks, arms) and ``pairs``: one entry
        per pair with the median difference, Wilcoxon p, Holm-adjusted p
        and Cliff's δ. Blocks missing an arm are dropped.
    """
    from scipy import stats  # noqa: PLC0415

    wide = frame.pivot_table(
        index=list(block), columns=treatment, values=value, aggfunc="mean"
    ).dropna()
    arms = [str(c) for c in wide.columns]
    out: dict[str, Any] = {"arms": arms, "n_blocks": len(wide)}
    if len(arms) < 2 or len(wide) < 2:  # noqa: PLR2004
        return {**out, "friedman": None, "pairs": []}
    if len(arms) >= 3:  # noqa: PLR2004
        stat, p = stats.friedmanchisquare(*(wide[c] for c in wide.columns))
        out["friedman"] = {"statistic": float(stat), "p_value": float(p)}
    else:
        out["friedman"] = None
    pairs: list[dict[str, Any]] = []
    cols = list(wide.columns)
    for i, a in enumerate(cols):
        for b in cols[i + 1 :]:
            diff = wide[a] - wide[b]
            if np.allclose(diff, 0):
                p = 1.0
            else:
                p = float(stats.wilcoxon(wide[a], wide[b]).pvalue)
            pairs.append(
                {
                    "a": str(a),
                    "b": str(b),
                    "median_diff": float(diff.median()),
                    "p_value": p,
                    "cliffs_delta": cliffs_delta(wide[a], wide[b]),
                }
            )
    for pair, adj in zip(
        pairs, holm([q["p_value"] for q in pairs]), strict=True
    ):
        pair["p_holm"] = adj
    out["pairs"] = pairs
    return out


def bootstrap_ci(
    values: ArrayLike,
    statistic: Callable[[np.ndarray], float] = np.median,
    *,
    n_resamples: int = 10_000,
    level: float = 0.95,
    seed: int = 0,
) -> dict[str, float]:
    """Bootstrap CI of ``statistic`` over independent units (seeds).

    BCa when there are at least 10 units, percentile otherwise
    (pre-registration §6.4).
    """
    from scipy import stats  # noqa: PLC0415

    x = np.asarray(values, dtype=float)
    x = x[np.isfinite(x)]
    out = {"n": int(x.size), "estimate": math.nan, "ci_low": math.nan}
    out["ci_high"] = math.nan
    if x.size == 0:
        return out
    out["estimate"] = float(statistic(x))
    if x.size < 2 or np.allclose(x, x[0]):  # noqa: PLR2004
        out["ci_low"] = out["ci_high"] = out["estimate"]
        return out
    method = "BCa" if x.size >= 10 else "percentile"  # noqa: PLR2004
    res = stats.bootstrap(
        (x,),
        lambda s, axis=-1: np.apply_along_axis(statistic, axis, s),
        n_resamples=n_resamples,
        confidence_level=level,
        method=method,
        random_state=np.random.default_rng(seed),
    )
    out["ci_low"] = float(res.confidence_interval.low)
    out["ci_high"] = float(res.confidence_interval.high)
    return out


def km_median(
    durations: ArrayLike, observed: ArrayLike
) -> dict[str, float | int]:
    """Kaplan-Meier median of right-censored durations.

    Args:
        durations: Times (event time or censoring time), seconds.
        observed: ``True`` where the event happened (not censored).

    Returns:
        Median (``inf`` if fewer than half the units had the event), n and
        the number censored.
    """
    from lifelines import KaplanMeierFitter  # noqa: PLC0415

    t = np.asarray(durations, dtype=float)
    e = np.asarray(observed, dtype=bool)
    ok = np.isfinite(t)
    t, e = t[ok], e[ok]
    out: dict[str, float | int] = {
        "n": int(t.size),
        "n_censored": int((~e).sum()),
        "median": math.nan,
    }
    if t.size == 0:
        return out
    km = KaplanMeierFitter().fit(t, event_observed=e)
    out["median"] = float(km.median_survival_time_)
    return out
