# tests/unit/test_engine_runner.py
"""Simulation engine, builder, runner and synthetic streams (T3.8, T3.10)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from driftstream.core.actions import Action, Buffer, GateSpec, Retrain
from driftstream.core.interfaces import PolicyContext
from driftstream.core.types import DelayedLabel, DriftAlarm, Features, Flow
from driftstream.data.synthetic import (
    gaussian_shift_parameters,
    gaussian_shift_stream,
)
from driftstream.evaluation.prequential import PrequentialEvaluator
from driftstream.learners.arf import ARFLearner
from driftstream.learners.batch import BatchLearner
from driftstream.oracle.delay_models import ConstantDelay
from driftstream.oracle.label_oracle import LabelOracle
from driftstream.policies.continuous import ContinuousPolicy
from driftstream.policies.refit import RefitEveryPolicy
from driftstream.selection.random_selector import RandomSelector
from driftstream.simulate.builder import _policy, pairing_error
from driftstream.simulate.engine import Engine, LabelBuffer
from driftstream.simulate.runner import config_hash, expand_sweep, run_hash

pytestmark = pytest.mark.unit


class ConstLearner:
    """Learner stub: fixed score, counts fits."""

    name = "const"

    def __init__(self, score: float = 0.9, online: bool = False) -> None:
        self.score, self.online, self.fits = score, online, 0

    def predict_proba_one(self, x: Features) -> float:
        return self.score

    def learn_one(self, x: Features, y: int) -> None:
        pass

    def fit_batch(self, xs: Sequence[Features], ys: Sequence[int]) -> None:
        self.fits += 1

    def snapshot(self) -> bytes:
        return b""


class Recorder:
    """Policy stub recording the order of callbacks."""

    name = "recorder"

    def __init__(self) -> None:
        self.log: list[tuple[str, float]] = []

    def on_tick(self, now: float, ctx: PolicyContext) -> list[Action]:
        self.log.append(("tick", now))
        return []

    def on_alarm(self, alarm: DriftAlarm, ctx: PolicyContext) -> list[Action]:
        return []

    def on_label(self, lab: DelayedLabel, ctx: PolicyContext) -> list[Action]:
        self.log.append(("label", lab.release_time))
        return [Buffer(lab)]


class ResettableDetector:
    """Detector stub counting resets."""

    name = "stub"
    kind = "supervised"

    def __init__(self) -> None:
        self.resets = 0

    def update_prediction(self, pred: Any) -> None:
        return None

    def update_label(self, lab: DelayedLabel) -> None:
        return None

    def reset(self, now: float) -> None:
        self.resets += 1


def _flows(times: Sequence[float]) -> list[Flow]:
    return [
        Flow(i, t, {"a": float(i)}, i % 2, "F") for i, t in enumerate(times)
    ]


def _engine(
    policy: Any, delay: float, *, detectors: Sequence[Any] = (), **kw: Any
) -> Engine:
    return Engine(
        learner=ConstLearner(),
        learner_factory=ConstLearner,
        selector=RandomSelector(1.0, 10.0, np.random.default_rng(0)),
        oracle=LabelOracle(ConstantDelay(delay), np.random.default_rng(0)),
        detectors=list(detectors),
        policy=policy,
        evaluator=PrequentialEvaluator(window=10, sample_every=5),
        tick_seconds=10.0,
        **kw,
    )


# ------------------------------------------------------------ label buffer
def test_label_buffer_counts_and_evicts() -> None:
    buf = LabelBuffer(maxlen=3)
    for i, t in enumerate([5.0, 1.0, 3.0, 4.0]):
        buf.append(DelayedLabel(i, t, t, {}, 0, 0, 0.0, "random"))
    assert len(buf) == 3
    assert buf.count_since(3.0) == 2
    assert [lab.event_time for lab in buf.since(0.0)] == [1.0, 3.0, 4.0]


# ----------------------------------------------------------------- engine
def test_engine_releases_labels_before_flows_and_ticks_in_order() -> None:
    pol = Recorder()
    eng = _engine(pol, delay=5.0)
    res = eng.run(_flows([0.0, 5.0, 12.0, 30.0]))
    assert res.n_flows == 4
    # Label of flow 0 (released at 5.0) precedes flow 1 at 5.0; the tick at
    # 10.0 follows the label released at 10.0 (labels first at equal time).
    assert pol.log[:4] == [
        ("label", 5.0),
        ("label", 10.0),
        ("tick", 10.0),
        ("label", 17.0),
    ]
    assert [e for e in pol.log if e[0] == "tick"] == [
        ("tick", 10.0),
        ("tick", 20.0),
        ("tick", 30.0),
    ]
    assert res.labels_released == 3


class RetrainOnTick(Recorder):
    """Policy stub: retrain on the first tick with enough labels."""

    def __init__(self, gate: GateSpec | None = None) -> None:
        super().__init__()
        self.gate, self.done = gate, False

    def on_tick(self, now: float, ctx: PolicyContext) -> list[Action]:
        if self.done or ctx.labels_since(0.0) < 4:
            return []
        self.done = True
        return [Retrain(0.0, "test", self.gate)]


def test_engine_promotes_and_resets_detectors() -> None:
    det = ResettableDetector()
    eng = _engine(RetrainOnTick(), delay=0.0, detectors=[det])
    res = eng.run(_flows([float(i) for i in range(40)]))
    assert res.promotions == 1
    assert eng.version == 2
    assert det.resets == 1  # reset on promotion
    assert eng.registry.champion is not None
    assert eng.registry.champion.version == 2
    kinds = list(res.evaluator.events_frame()["kind"])
    assert kinds == ["promotion"]


def test_promotion_replaces_cached_scores_mid_chunk() -> None:
    class FrozenLearner(ConstLearner):
        def predict_proba_many(self, xs: Sequence[Features]) -> list[float]:
            return [self.score] * len(xs)

    evaluator = PrequentialEvaluator(
        window=10, sample_every=5, save_predictions=True
    )
    engine = Engine(
        learner=FrozenLearner(0.1),
        learner_factory=lambda: FrozenLearner(0.9),
        selector=RandomSelector(1.0, 10.0, np.random.default_rng(0)),
        oracle=LabelOracle(ConstantDelay(1.0), np.random.default_rng(0)),
        detectors=[],
        policy=RetrainOnTick(),
        evaluator=evaluator,
        tick_seconds=4.0,
        lookahead=10,
    )
    result = engine.run(_flows(list(range(10))))
    assert result.promotions == 1
    assert [row[2:] for row in evaluator.predictions] == [(0.1, 0, 1)] * 4 + [
        (0.9, 1, 2)
    ] * 6


def test_engine_gate_defers_without_enough_holdout() -> None:
    gate = GateSpec(holdout_fraction=0.2, min_holdout=1_000)
    eng = _engine(RetrainOnTick(gate), delay=0.0)
    res = eng.run(_flows([float(i) for i in range(40)]))
    assert res.promotions == 0
    assert res.gate_decisions["defer"] >= 1


def test_engine_is_deterministic() -> None:
    def once() -> tuple[int, list[float]]:
        stream = gaussian_shift_stream(
            n_samples=3_000,
            n_warm=500,
            t0_index=1_500,
            rate=10.0,
            target_delta_eps=0.2,
            rng=np.random.default_rng(3),
        )
        eng = _engine(Recorder(), delay=3.0)
        res = eng.run(stream.flows)
        frame = res.evaluator.metrics_frame()
        return res.labels_spent, frame["macro_f1"].tolist()

    assert once() == once()


# ----------------------------------------------------------------- builder
CONTINUOUS = "driftstream.policies.continuous.ContinuousPolicy"


def _cfg(**over: Any) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "learner": {"_target_": "driftstream.learners.arf.ARFLearner"},
        "detector": {"kind": "supervised"},
        "policy": {
            "_target_": "driftstream.policies.on_detect.OnDetectSupervised"
        },
        "run": {"policy_pairing": "explicit"},
    }
    for key, value in over.items():
        cfg[key] = {**cfg[key], **value}
    return cfg


def test_pairing_error_accepts_valid_cells_and_rejects_others() -> None:
    assert pairing_error(_cfg()) is None
    assert pairing_error(_cfg(detector={"kind": "unsupervised"})) is not None
    assert (
        pairing_error(
            _cfg(
                learner={
                    "_target_": "driftstream.learners.batch.BatchLearner"
                },
                policy={"_target_": CONTINUOUS},
                detector={"kind": "none"},
            )
        )
        == "continuous policy needs an online learner"
    )
    assert pairing_error(_cfg(learner={"reference": "oracle"})) is not None
    assert (
        pairing_error(
            _cfg(learner={"reference": "oracle"}, detector={"kind": "none"})
        )
        is None
    )
    auto = _cfg(
        run={"policy_pairing": "auto"}, detector={"kind": "unsupervised"}
    )
    assert pairing_error(auto) is None


# ------------------------------------------------------------------ runner
def test_config_hash_ignores_seed_and_output() -> None:
    a = {"x": 1, "seed": 0, "output_root": "a", "hydra": {"y": 1}}
    b = {"x": 1, "seed": 9, "output_root": "b"}
    assert config_hash(a) == config_hash(b)
    assert config_hash({"x": 2, "seed": 0}) != config_hash(a)
    assert len(config_hash(a)) == 8


def test_run_hash_ignores_stream_node_and_null_slice() -> None:
    # Editing configs/stream must not rename (and re-run) simulator runs.
    base = {"x": 1, "seed": 0}
    h = run_hash(base)
    assert run_hash({**base, "stream": {"trigger_seconds": 5}}) == h
    assert run_hash({**base, "slice": None, "stream": {}}) == h
    assert run_hash({**base, "slice": {"days": 30}}) != h
    assert run_hash({"x": 2, "seed": 0}) != h


def test_expand_sweep_cartesian_product_and_range() -> None:
    combos = expand_sweep({"a": "1,2", "seed": "range(0,3)"})
    assert len(combos) == 6
    assert combos[0] == ["a=1", "seed=0"]
    assert combos[-1] == ["a=2", "seed=2"]
    assert expand_sweep({}) == [[]]


# --------------------------------------------------------------- synthetic
@pytest.mark.parametrize("delta", [0.1, 0.2, 0.3])
def test_gaussian_shift_hits_target_error_jump(delta: float) -> None:
    from scipy.stats import norm  # noqa: PLC0415

    a, s = gaussian_shift_parameters(0.05, delta)
    # Pre-drift per-class error of the threshold rule is eps0; after the
    # attack mean moves by s, the attack-class error is eps0 + 2*delta, so
    # the balanced error rises by exactly delta.
    assert norm.sf(a) == pytest.approx(0.05)
    assert norm.cdf(s - a) == pytest.approx(0.05 + 2 * delta)
    with pytest.raises(ValueError):
        gaussian_shift_parameters(0.05, -0.1)


def test_gaussian_stream_shape_and_meta(tmp_path: Path) -> None:
    stream = gaussian_shift_stream(
        n_samples=2_000,
        n_warm=200,
        t0_index=1_000,
        rate=5.0,
        target_delta_eps=0.2,
        rng=np.random.default_rng(0),
    )
    flows = list(stream.flows)
    assert len(flows) == 1_800
    assert len(stream.warm_x) == 200
    times = [f.event_time for f in flows]
    assert times == sorted(times)
    assert stream.meta["n_pre_flows"] == 800
    assert stream.onsets[0][1] == stream.meta["t0"]


def test_sea_stream_is_a_pure_label_drift() -> None:
    """SEA: same P(x), new threshold (H2 control); Δε measured, > 0."""
    from driftstream.data.synthetic import sea_stream  # noqa: PLC0415

    stream = sea_stream(
        n_samples=20_000,
        n_warm=2_000,
        t0_index=10_000,
        rate=10.0,
        rng=np.random.default_rng(0),
    )
    assert stream.meta["eps0"] == 0.0  # the pre-drift rule is exact
    assert 0.03 < stream.meta["delta_eps"] < 0.15
    flows = list(stream.flows)
    assert len(flows) == 18_000
    pre = np.array([f.x["f_0"] for f in flows[:8_000]])
    post = np.array([f.x["f_0"] for f in flows[8_000:]])
    assert abs(pre.mean() - post.mean()) < 0.2


def test_gaussian_drift_keeps_bayes_error() -> None:
    """The f_1 offset keeps the class separation (whole Δε recoverable)."""
    from driftstream.data.synthetic import recoverable_offset  # noqa: PLC0415

    a, s = gaussian_shift_parameters(0.05, 0.2)
    b = recoverable_offset(a, s)
    assert np.hypot(a - s + a, b) == pytest.approx(2 * a)
    assert recoverable_offset(a, 0.0) == 0.0  # Δε = 0: stationary


def test_oracle_reference_policy_follows_the_learner_class() -> None:
    # oracle (ARF): continuous learning; batch_oracle: refit every m_min.
    cfg = _cfg(learner={"reference": "oracle"}, detector={"kind": "none"})
    cfg["dataset"] = {"m_min": 250}
    assert isinstance(_policy(cfg, ARFLearner(2), True), ContinuousPolicy)
    pol = _policy(cfg, BatchLearner(["a"]), True)
    assert isinstance(pol, RefitEveryPolicy)
    assert pol.n_labels == 250
