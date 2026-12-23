# tests/unit/test_injection.py
"""Persistent and finite-duration synthetic drift for E3 and E7."""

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
    pd.testing.assert_frame_equal(w, warm.loc[warm["family"] != "DoS Hulk"])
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


def test_injection_is_seeded_and_preserves_input_frames() -> None:
    warm, stream = _frame(100, 0), _frame(5_000, 1)
    original = warm.copy(deep=True), stream.copy(deep=True)
    transform = make_injection("DoS Hulk", 0.05, seed=7)
    _, a, onsets_a, meta_a = transform(warm, stream)
    _, b, onsets_b, meta_b = transform(warm, stream)
    pd.testing.assert_frame_equal(a, b)
    assert onsets_a == onsets_b
    assert meta_a == meta_b
    _, changed, _, _ = make_injection("DoS Hulk", 0.05, seed=8)(warm, stream)
    assert not a.equals(changed)
    pd.testing.assert_frame_equal(warm, original[0])
    pd.testing.assert_frame_equal(stream, original[1])


def test_injection_rejects_an_invalid_prevalence_and_an_absent_family() -> (
    None
):
    with pytest.raises(ValueError, match="prevalence"):
        make_injection("DoS Hulk", 1.5)
    with pytest.raises(ValueError, match="not in the streaming"):
        make_injection("Heartbleed", 0.05)(_frame(100, 0), _frame(500, 1))


@pytest.mark.parametrize("a", [50.0, 200.0])
def test_finite_duration_confines_the_attack_to_its_window(a: float) -> None:
    warm, stream = _frame(500, 0), _frame(20_000, 1)
    tr = make_injection(
        "DoS Hulk", 0.5, t0_fraction=0.4, duration_seconds=a, seed=3
    )
    _, s, onsets, meta = tr(warm, stream)
    t0, t_stop = meta["t0"], meta["t_attack_end"]
    assert t_stop == pytest.approx(t0 + a)
    assert onsets == [("inject:DoS Hulk", t0)]
    att = s.loc[s["family"] == "DoS Hulk", "event_time"]
    assert len(att) == meta["n_injected"] > 0
    assert att.between(t0, t_stop).all()
    window = s[s["event_time"].between(t0, t_stop)]
    assert window["y"].mean() == pytest.approx(0.5, abs=0.01)
    assert (s.loc[s["event_time"] > t_stop, "y"] == 0).all()
    before = s.loc[s["event_time"] < t0, "f_a"]
    after = s.loc[s["event_time"] > t_stop, "f_a"]
    benign = stream[stream["family"] == "BENIGN"]
    assert (
        before.tolist()
        == benign.loc[benign["event_time"] < t0, "f_a"].tolist()
    )
    assert (
        after.tolist()
        == benign.loc[benign["event_time"] > t_stop, "f_a"].tolist()
    )


def test_no_duration_keeps_the_e3_stream_identical() -> None:
    warm, stream = _frame(500, 0), _frame(20_000, 1)
    base = make_injection("DoS Hulk", 0.05, seed=7)(warm, stream)
    same = make_injection("DoS Hulk", 0.05, duration_seconds=None, seed=7)(
        warm, stream
    )
    pd.testing.assert_frame_equal(base[1], same[1])
    long = make_injection("DoS Hulk", 0.05, duration_seconds=1e9, seed=7)(
        warm, stream
    )
    pd.testing.assert_frame_equal(base[1], long[1])
    assert long[3]["t_attack_end"] == base[3]["t_attack_end"]


def test_duration_must_be_positive() -> None:
    with pytest.raises(ValueError, match="duration_seconds"):
        make_injection("DoS Hulk", 0.05, duration_seconds=0.0)


def test_window_without_benign_traffic_is_refused() -> None:
    stream = _frame(2_000, 1)
    gap = stream[(stream["event_time"] < 400) | (stream["event_time"] > 600)]
    tr = make_injection(
        "DoS Hulk", 0.3, t0_fraction=0.45, duration_seconds=50.0, seed=0
    )
    with pytest.raises(ValueError, match="no benign flow"):
        tr(gap, gap)
