# tests/unit/test_injection.py
"""E3 injected-drift transform (ROADMAP T4.5)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from driftstream.data.injection import make_injection

pytestmark = pytest.mark.unit


def _frame(n: int, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    fam = rng.choice(["BENIGN", "BENIGN", "BENIGN", "DoS Hulk", "Portscan"], n)
    return pd.DataFrame(
        {
            "flow_id": np.arange(n),
            "event_time": np.sort(rng.uniform(0, 1000, n)),
            "y": (fam != "BENIGN").astype(np.int8),
            "family": fam,
            "f_a": rng.normal(size=n),
        }
    )


@pytest.mark.parametrize("pi", [0.01, 0.05, 0.2])
def test_injection_hits_prevalence_and_keeps_one_onset(pi: float) -> None:
    warm, stream = _frame(500, 0), _frame(20_000, 1)
    tr = make_injection("DoS Hulk", pi, t0_fraction=0.4, seed=3)
    w, s, onsets, meta = tr(warm, stream)
    t0 = meta["t0"]
    assert onsets == [("inject:DoS Hulk", t0)]
    assert set(s["family"]) == {"BENIGN", "DoS Hulk"}
    assert "DoS Hulk" not in set(w["family"])
    assert (s.loc[s["family"] == "DoS Hulk", "event_time"] >= t0).all()
    post = s[s["event_time"] >= t0]
    assert post["y"].mean() == pytest.approx(pi, abs=0.002)
    assert meta["prevalence"] == pytest.approx(pi, abs=0.002)
    assert s["event_time"].is_monotonic_increasing
    assert s["flow_id"].is_unique


def test_injection_thins_benign_when_the_family_is_small() -> None:
    stream = _frame(4_000, 2)
    _, s, _, meta = make_injection("Portscan", 0.5, seed=0)(stream, stream)
    post = s[s["event_time"] >= meta["t0"]]
    assert meta["n_injected"] == int((stream["family"] == "Portscan").sum())
    assert post["y"].mean() == pytest.approx(0.5, abs=0.01)


def test_injection_is_deterministic_and_validates() -> None:
    warm, stream = _frame(100, 0), _frame(5_000, 1)
    a = make_injection("DoS Hulk", 0.05, seed=7)(warm, stream)[1]
    b = make_injection("DoS Hulk", 0.05, seed=7)(warm, stream)[1]
    pd.testing.assert_frame_equal(a, b)
    with pytest.raises(ValueError):
        make_injection("DoS Hulk", 1.5)
    with pytest.raises(ValueError, match="not in the streaming"):
        make_injection("Heartbleed", 0.05)(warm, stream)
