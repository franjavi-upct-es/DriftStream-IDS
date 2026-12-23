# tests/unit/test_stats.py
"""Unit tests for the statistical procedures of the analysis plan."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from driftstream.analysis import stats

pytestmark = pytest.mark.unit


def test_cluster_ols_recovers_slope() -> None:
    rng = np.random.default_rng(0)
    cfg = np.repeat(np.arange(20), 5)
    x = np.repeat(rng.uniform(0, 10, 20), 5)
    y = 2.0 + 1.0 * x + rng.normal(0, 0.1, x.size)
    frame = pd.DataFrame({"y": y, "x": x, "cfg": cfg})
    fit = stats.ols(frame, "y ~ x", cluster="cfg")
    c = stats.coef(fit, "x")
    assert fit.cov_type == "cluster"
    np.testing.assert_array_equal(fit.cov_kwds["groups"], cfg)
    assert c["ci_low"] < 1.0 < c["ci_high"]
    assert c["p_value"] < 1e-6


def test_tost_flat_slope_is_equivalent() -> None:
    rng = np.random.default_rng(1)
    frame = pd.DataFrame({"x": np.linspace(0, 1, 200)})
    frame["y"] = rng.normal(0, 0.01, 200)
    fit = stats.ols(frame, "y ~ x")
    wide = stats.tost_slope(fit, "x", 0.05)
    assert wide["equivalent"]
    assert wide["ci_level"] == pytest.approx(0.90)
    assert -0.05 < wide["ci_low"] < wide["ci_high"] < 0.05
    narrow = stats.tost_slope(fit, "x", 1e-6)
    assert not narrow["equivalent"]
    assert (narrow["ci_low"], narrow["ci_high"]) == (
        wide["ci_low"],
        wide["ci_high"],
    )


def test_one_sided_p() -> None:
    assert stats.one_sided_p(1.0, 0.04, positive=True) == pytest.approx(0.02)
    assert stats.one_sided_p(-1.0, 0.04, positive=True) == pytest.approx(0.98)


def test_cliffs_delta_extremes() -> None:
    assert stats.cliffs_delta([3, 4], [1, 2]) == 1.0
    assert stats.cliffs_delta([1, 2], [3, 4]) == -1.0
    assert stats.cliffs_delta([1, 2], [1, 2]) == 0.0
    assert math.isnan(stats.cliffs_delta([], [1]))


def test_holm_is_monotone_and_bounded() -> None:
    adj = stats.holm([0.01, 0.04, 0.03])
    assert adj == pytest.approx([0.03, 0.06, 0.06])
    assert all(0 <= a <= 1 for a in stats.holm([0.9, 0.8]))


def test_friedman_wilcoxon_detects_ordering() -> None:
    rng = np.random.default_rng(2)
    rows = [
        {"seed": s, "arm": arm, "v": base + rng.normal(0, 0.1)}
        for s in range(10)
        for arm, base in (("a", 0.0), ("b", 1.0), ("c", 2.0))
    ]
    rows.append({"seed": 10, "arm": "a", "v": 1e9})
    out = stats.friedman_wilcoxon(
        pd.DataFrame(rows), block=["seed"], treatment="arm", value="v"
    )
    assert out["n_blocks"] == 10
    assert out["arms"] == ["a", "b", "c"]
    assert len(out["pairs"]) == 3
    assert out["friedman"]["p_value"] < 0.01
    pair = next(p for p in out["pairs"] if (p["a"], p["b"]) == ("a", "c"))
    assert pair["cliffs_delta"] == -1.0
    assert pair["p_holm"] >= pair["p_value"]


def test_bootstrap_ci_contains_estimate() -> None:
    x = np.random.default_rng(3).normal(5, 1, 30)
    ci = stats.bootstrap_ci(x, n_resamples=2000)
    assert ci["ci_low"] <= ci["estimate"] <= ci["ci_high"]
    assert stats.bootstrap_ci([2.0, 2.0])["ci_low"] == 2.0
    assert stats.bootstrap_ci([])["n"] == 0


def test_km_median_with_censoring() -> None:
    out = stats.km_median([1, 2, 3, 4, 10], [True, True, True, True, False])
    assert out["median"] == 3.0
    assert out["n_censored"] == 1
    # Early censorship changes the risk set before the second event.
    early = stats.km_median([1, 2, 3, 4, 5], [False, True, False, True, True])
    assert early["median"] == 4.0
    assert early["n_censored"] == 2
    assert math.isinf(
        float(stats.km_median([5, 5, 5], [False, False, True])["median"])
    )


def test_rel_err_ignores_invalid() -> None:
    err = stats.rel_err([2.0, np.inf, 1.0], [1.0, 1.0, 0.0])
    assert err.tolist() == [1.0]
