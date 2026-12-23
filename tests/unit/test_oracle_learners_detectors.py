# tests/unit/test_oracle_learners_detectors.py
"""Oracle, learners and drift detectors (ROADMAP T3.4-T3.6)."""

from __future__ import annotations

import numpy as np
import pytest

from driftstream.core.types import (
    DelayedLabel,
    Flow,
    LabelRequest,
    Prediction,
    QueryReason,
)
from driftstream.detectors.adwin import ADWINDetector
from driftstream.detectors.ddm import DDMDetector
from driftstream.detectors.ks_scores import KSScoreDetector
from driftstream.detectors.mmd_features import MMDFeatureDetector
from driftstream.learners.arf import ARFLearner
from driftstream.learners.base import UNKNOWN_CODE, FeatureEncoder
from driftstream.learners.batch import BatchLearner, StaticLearner
from driftstream.learners.serialization import restore
from driftstream.oracle.delay_models import (
    ConstantDelay,
    LogNormalDelay,
    TwoTierDelay,
)
from driftstream.oracle.label_oracle import LabelOracle

pytestmark = pytest.mark.unit


def _req(i: int, t: float, reason: QueryReason = "random") -> LabelRequest:
    return LabelRequest(i, t, 0.7, 1, reason)


def _flow(i: int, t: float, y: int = 1) -> Flow:
    return Flow(i, t, {"a": float(i)}, y, "ATTACK" if y else "BENIGN")


def _lab(
    i: int, t: float, error: bool, reason: QueryReason = "random"
) -> DelayedLabel:
    return DelayedLabel(i, t, t, {"a": 0.0}, 1, 0 if error else 1, 0.5, reason)


# ------------------------------------------------------------------ oracle
def test_constant_delay_releases_in_order_and_on_time() -> None:
    oracle = LabelOracle(ConstantDelay(10.0), np.random.default_rng(0))
    for i, t in enumerate([0.0, 1.0, 1.0, 5.0]):
        oracle.request(_req(i, t), _flow(i, t))
    assert oracle.next_release_time() == 10.0
    assert oracle.release_until(9.99) == []
    got = oracle.release_until(11.0)
    assert [lab.flow_id for lab in got] == [0, 1, 2]
    assert all(lab.release_time == lab.event_time + 10.0 for lab in got)
    assert got[0].y == 1
    assert oracle.pending == 1


def test_zero_delay_is_immediate() -> None:
    oracle = LabelOracle(ConstantDelay(0.0), np.random.default_rng(0))
    oracle.request(_req(0, 3.0), _flow(0, 3.0))
    assert [lab.release_time for lab in oracle.release_until(3.0)] == [3.0]


def test_lognormal_delay_has_the_requested_mean() -> None:
    rng = np.random.default_rng(0)
    delay = LogNormalDelay(1800.0, sigma=1.0)
    draws = np.array([delay.sample(rng) for _ in range(40_000)])
    assert draws.min() > 0
    assert draws.mean() == pytest.approx(1800.0, rel=0.05)
    assert LogNormalDelay(0.0).sample(rng) == 0.0


def test_two_tier_delay_splits_labels_between_lanes() -> None:
    rng = np.random.default_rng(0)
    delay = TwoTierDelay(7200.0, fast_seconds=300.0, fast_share=0.1)
    draws = np.array([delay.sample(rng) for _ in range(40_000)])
    assert set(np.unique(draws)) == {300.0, 7200.0}
    assert (draws == 300.0).mean() == pytest.approx(0.1, abs=0.01)
    assert delay.mean_seconds == 7200.0
    for share, expected in ((0.0, 7200.0), (1.0, 300.0)):
        lane = TwoTierDelay(7200.0, fast_seconds=300.0, fast_share=share)
        assert {lane.sample(rng) for _ in range(100)} == {expected}
    with pytest.raises(ValueError, match="fast_seconds"):
        TwoTierDelay(100.0, fast_seconds=300.0, fast_share=0.1)
    with pytest.raises(ValueError, match="fast_share"):
        TwoTierDelay(7200.0, fast_seconds=300.0, fast_share=1.5)


# ----------------------------------------------------------------- learners
def _blobs(
    n: int, seed: int
) -> tuple[list[dict[str, float | str]], list[int]]:
    rng = np.random.default_rng(seed)
    y = rng.integers(0, 2, n)
    x = rng.normal(0, 1, (n, 3)) + y[:, None] * 2.0
    rows: list[dict[str, float | str]] = [
        {"f_0": a, "f_1": b, "f_2": c, "c_0": "tcp" if k else "udp"}
        for (a, b, c), k in zip(x.tolist(), y.tolist(), strict=True)
    ]
    return rows, [int(v) for v in y]


def test_feature_encoder_maps_unknown_categories() -> None:
    enc = FeatureEncoder(("f_0",), ("c_0",)).fit([{"f_0": 1.0, "c_0": "tcp"}])
    row = enc.transform_one({"f_0": 2.0, "c_0": "icmp"})
    assert row.tolist() == [2.0, float(UNKNOWN_CODE)]
    assert enc.categorical_mask == [False, True]


def test_batch_learner_fits_and_many_matches_one() -> None:
    xs, ys = _blobs(2_000, 0)
    model = BatchLearner(("f_0", "f_1", "f_2"), ("c_0",), seed=0, max_iter=30)
    model.fit_batch(xs, ys)
    test_x, test_y = _blobs(300, 1)
    one = np.array([model.predict_proba_one(x) for x in test_x])
    many = model.predict_proba_many(test_x)
    np.testing.assert_array_equal(one, many)  # engine fast path is exact
    recovered = restore(model.snapshot())
    assert isinstance(recovered, BatchLearner)
    np.testing.assert_array_equal(many, recovered.predict_proba_many(test_x))
    acc = ((one >= 0.5).astype(int) == np.array(test_y)).mean()
    assert acc > 0.9
    assert not model.online
    assert model.spawn().encoder is model.encoder


def test_batch_learner_single_class_gives_constant_prior() -> None:
    xs, _ = _blobs(50, 0)
    model = StaticLearner(("f_0", "f_1", "f_2"), ("c_0",), seed=0)
    model.fit_batch(xs, [1] * len(xs))
    assert model.predict_proba_one(xs[0]) == 1.0
    assert model.predict_proba_many(xs[:3]).tolist() == [1.0, 1.0, 1.0]


def test_batch_learner_lone_label_above_early_stop_size() -> None:
    # Above 10,000 labels HGB holds out a stratified split, which a class of
    # one label breaks (batch_oracle at an attack edge): constant prior.
    xs, _ = _blobs(10_001, 0)
    ys = [0] * 10_000 + [1]
    model = BatchLearner(("f_0", "f_1", "f_2"), ("c_0",), seed=0, max_iter=5)
    model.fit_batch(xs, ys)
    assert model.model is None
    assert model.predict_proba_one(xs[0]) == pytest.approx(1 / 10_001)
    # Below the threshold the lone label is still fitted, as before.
    model.fit_batch(xs[:5_000] + xs[-1:], ys[:5_000] + ys[-1:])
    assert model.model is not None


def test_arf_learns_online_and_spawns_fresh() -> None:
    xs, ys = _blobs(1_500, 0)
    model = ARFLearner(n_models=3, seed=0)
    model.fit_batch(xs[:1_000], ys[:1_000])
    preds = [int(model.predict_proba_one(x) >= 0.5) for x in xs[1_000:]]
    assert np.mean(np.array(preds) == np.array(ys[1_000:])) > 0.85
    assert model.online
    assert model.spawn().predict_proba_one(xs[0]) == 0.0
    assert model.vocab in ({"c_0": ("tcp", "udp")}, {"c_0": ("udp", "tcp")})
    assert model.spawn().vocab is model.vocab
    recovered = restore(model.snapshot())
    assert isinstance(recovered, ARFLearner)
    for features, label in zip(xs[1_000:], ys[1_000:], strict=True):
        assert recovered.predict_proba_one(
            features
        ) == model.predict_proba_one(features)
        recovered.learn_one(features, label)
        model.learn_one(features, label)


def test_arf_uses_string_categories() -> None:
    rng = np.random.default_rng(0)
    cats = ["tcp", "udp", "icmp"]
    xs: list[dict[str, float | str]] = []
    ys: list[int] = []
    for _ in range(2_000):
        c = cats[int(rng.integers(0, 3))]
        xs.append({"f_0": float(rng.random()), "c_0": c})
        ys.append(int(c == "tcp"))
    model = ARFLearner(n_models=3, seed=0)
    model.fit_batch(xs, ys)
    assert model.predict_proba_one({"f_0": 0.5, "c_0": "tcp"}) > 0.9
    assert model.predict_proba_one({"f_0": 0.5, "c_0": "udp"}) < 0.1
    # Unseen category: all-zero one-hot, never a crash.
    assert 0.0 <= model.predict_proba_one({"f_0": 0.5, "c_0": "sctp"}) <= 1.0


# ---------------------------------------------------------------- detectors
def _error_stream(
    n_pre: int, n_post: int, p0: float, p1: float, seed: int
) -> list[bool]:
    rng = np.random.default_rng(seed)
    return [
        bool(e) for e in np.r_[rng.random(n_pre) < p0, rng.random(n_post) < p1]
    ]


def test_adwin_fires_after_jump_and_estimates_change_time() -> None:
    det = ADWINDetector()
    errs = _error_stream(1_000, 1_000, 0.05, 0.4, 0)
    alarm = None
    for i, e in enumerate(errs):
        alarm = det.update_label(_lab(i, float(i), e)) or alarm
        if alarm:
            break
    assert alarm is not None
    assert alarm.kind == "supervised"
    assert 1_000 <= alarm.detected_at < 1_300
    assert 800 <= alarm.estimated_change_time <= alarm.detected_at


def test_adwin_ignores_uncertainty_labels() -> None:
    det = ADWINDetector()
    for i in range(500):
        assert det.update_label(_lab(i, float(i), True, "uncertainty")) is None
    assert det.n_updates == 0


@pytest.mark.parametrize("seed", range(5))
def test_ddm_matches_river_ddm(seed: int) -> None:
    """The wrapper fires on the same label as River's DDM (any stream).

    River's DDM with ``warm_start=30`` raises frequent early false alarms
    on stationary low-error streams (decision log, 2026-11-25), so the
    wrapper is tested for parity rather than for "no false alarm".
    """
    from river.drift.binary import DDM  # noqa: PLC0415

    errs = _error_stream(2_000, 1_000, 0.2, 0.6, seed)
    ref, ref_at = DDM(), None
    for i, e in enumerate(errs):
        ref.update(e)
        if ref.drift_detected:
            ref_at = float(i)
            break
    det, got = DDMDetector(), None
    for i, e in enumerate(errs):
        if (alarm := det.update_label(_lab(i, float(i), e))) is not None:
            got = alarm
            break
    assert (got.detected_at if got else None) == ref_at
    if got is not None:
        assert got.estimated_change_time <= got.detected_at


def _score_stream(
    n_pre: int, n_post: int, shift: float, seed: int
) -> list[Prediction]:
    rng = np.random.default_rng(seed)
    s = np.r_[
        rng.beta(2, 5, n_pre), np.clip(rng.beta(2, 5, n_post) + shift, 0, 1)
    ]
    return [
        Prediction(i, float(i), float(v), int(v >= 0.5), 1)
        for i, v in enumerate(s)
    ]


def test_ks_fires_on_score_shift_not_on_stationary() -> None:
    quiet = KSScoreDetector(w_ref=2_000, w_test=500, check_every=250)
    assert all(
        quiet.update_prediction(p) is None
        for p in _score_stream(8_000, 0, 0, 0)
    )
    det = KSScoreDetector(w_ref=2_000, w_test=500, check_every=250)
    alarms = [
        det.update_prediction(p) for p in _score_stream(4_000, 3_000, 0.2, 1)
    ]
    fired = [a for a in alarms if a is not None]
    assert fired
    first = fired[0]
    assert first.kind == "unsupervised"
    assert 4_000 <= first.detected_at < 5_500
    assert first.estimated_change_time <= first.detected_at


def test_mmd_fires_on_feature_mean_shift() -> None:
    rng = np.random.default_rng(0)
    det = MMDFeatureDetector(
        ("f_0", "f_1"),
        np.random.default_rng(1),
        n_features=64,
        n_permutations=100,
        subsample=200,
        check_every=200,
    )
    fired = None
    for i in range(6_000):
        mu = 0.0 if i < 3_000 else 1.5
        x = {"f_0": rng.normal(mu, 1), "f_1": rng.normal(0, 1)}
        fired = det.update_features(x, float(i)) or fired
        if fired:
            break
    assert fired is not None
    assert fired.detected_at >= 3_000


def test_mmd_rejects_unreachable_alpha() -> None:
    with pytest.raises(ValueError, match="n_permutations"):
        MMDFeatureDetector(("f_0",), np.random.default_rng(0), alpha=0.001)


def test_best_split_finds_the_change() -> None:
    from driftstream.detectors.base import best_split_index  # noqa: PLC0415

    bits = _error_stream(400, 400, 0.05, 0.5, 3)
    k = best_split_index(bits)
    assert 360 <= k <= 440
    assert best_split_index([1, 0, 1]) == 0  # too short to split


def test_adwin_change_estimate_is_near_the_onset() -> None:
    """Regression (E0 pilot): River's post-cut window started far too early."""
    det = ADWINDetector()
    errs = _error_stream(3_000, 1_000, 0.05, 0.25, 4)
    alarm = None
    for i, e in enumerate(errs):
        alarm = det.update_label(_lab(i, float(i), e)) or alarm
        if alarm:
            break
    assert alarm is not None
    assert abs(alarm.estimated_change_time - 3_000) < 150
