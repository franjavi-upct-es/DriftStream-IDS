# tests/property/test_simulator_invariants.py
"""Simulator invariants under random inputs (ROADMAP T3.11).

* Budget: across every interval of ``n`` flows a selector spends at most
  ``B n + C`` labels, whatever the scores, bursts and rho.
* Causality: a label is never released before ``event_time + delay`` and
  is released once the clock passes that time.
* Ordering: the engine hands labels and ticks to the policy in
  non-decreasing time, and never a label released after the flow being
  processed.
"""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from driftstream.core.actions import Action
from driftstream.core.interfaces import PolicyContext
from driftstream.core.types import (
    DelayedLabel,
    DriftAlarm,
    Flow,
    LabelRequest,
    Prediction,
)
from driftstream.evaluation.prequential import PrequentialEvaluator
from driftstream.oracle.delay_models import ConstantDelay, LogNormalDelay
from driftstream.oracle.label_oracle import LabelOracle
from driftstream.selection.hybrid import HybridSelector
from driftstream.selection.random_selector import RandomSelector
from driftstream.selection.uncertainty import UncertaintySelector
from driftstream.simulate.engine import Engine

pytestmark = pytest.mark.property

scores = st.lists(
    st.floats(0.0, 1.0, allow_nan=False), min_size=1, max_size=1500
)


@settings(max_examples=60, deadline=None)
@given(
    scores=scores,
    budget=st.floats(0.0, 1.0),
    capacity=st.floats(0.0, 100.0),
    rho=st.floats(0.0, 1.0),
    kind=st.sampled_from(["random", "uncertainty", "hybrid"]),
    burst=st.floats(1.0, 10.0),
    seed=st.integers(0, 2**16),
)
def test_budget_holds_for_every_interval(
    scores: list[float],
    budget: float,
    capacity: float,
    rho: float,
    kind: str,
    burst: float,
    seed: int,
) -> None:
    rng = np.random.default_rng(seed)
    if kind == "random":
        sel = RandomSelector(budget, capacity, rng)
    elif kind == "uncertainty":
        sel = UncertaintySelector(budget, capacity, rng, threshold=0.5)
    else:
        sel = HybridSelector(budget, capacity, rng, rho=rho)
    sel.set_burst(burst, until=len(scores) / 2)
    requested = 0
    lowest_excess = 0.0
    for n, score in enumerate(scores, start=1):
        prediction = Prediction(n, float(n), score, int(score >= 0.5), 1)
        request = sel.decide(prediction, prediction.event_time)
        if request is not None:
            requested += 1
            assert request.flow_id == n
            assert request.score == score
            assert request.pred == prediction.pred
        assert sel.labels_spent == requested
        excess = requested - budget * n
        # Subtract the smallest preceding prefix excess to test the
        # tightest interval ending at this flow.
        assert excess - lowest_excess <= capacity + 1e-9
        lowest_excess = min(lowest_excess, excess)


@settings(max_examples=60, deadline=None)
@given(
    times=st.lists(st.floats(0.0, 1e5), min_size=1, max_size=200).map(sorted),
    mean=st.floats(0.0, 5_000.0),
    lognormal=st.booleans(),
    clocks=st.lists(st.floats(0.0, 2e5), min_size=1, max_size=20).map(sorted),
    seed=st.integers(0, 2**16),
)
def test_delay_causality(
    times: list[float],
    mean: float,
    lognormal: bool,
    clocks: list[float],
    seed: int,
) -> None:
    delay = LogNormalDelay(mean) if lognormal else ConstantDelay(mean)
    oracle = LabelOracle(delay, np.random.default_rng(seed))
    reference_rng = np.random.default_rng(seed)
    expected: list[DelayedLabel] = []
    for i, t in enumerate(times):
        features = {"index": float(i)}
        oracle.request(
            LabelRequest(i, t, 0.5, 1, "random"),
            Flow(i, t, features, i % 2, "F"),
        )
        expected.append(
            DelayedLabel(
                i,
                t,
                t + delay.sample(reference_rng),
                features,
                i % 2,
                1,
                0.5,
                "random",
            )
        )
    expected.sort(key=lambda label: label.release_time)
    assert oracle.requested == oracle.pending == len(times)
    released: list[DelayedLabel] = []
    for now in sorted([*clocks, expected[-1].release_time]):
        released.extend(oracle.release_until(now))
        due = [label for label in expected if label.release_time <= now]
        assert released == due
        assert oracle.released == len(due)
        assert oracle.pending == len(expected) - len(due)
        next_time = expected[len(due)].release_time if oracle.pending else None
        assert oracle.next_release_time() == next_time
    assert released == expected
    assert all(lab.release_time >= lab.event_time for lab in released)


class _Const:
    name, online = "c", True

    def predict_proba_one(self, x: object) -> float:
        return 0.7

    def learn_one(self, x: object, y: int) -> None:
        pass

    def fit_batch(self, xs: object, ys: object) -> None:
        pass

    def snapshot(self) -> bytes:
        return b""


class _Spy:
    name = "spy"

    def __init__(self) -> None:
        self.times: list[float] = []
        self.labels: list[int] = []

    def on_tick(self, now: float, ctx: PolicyContext) -> list[Action]:
        self.times.append(now)
        assert ctx.now == now
        return []

    def on_alarm(self, alarm: DriftAlarm, ctx: PolicyContext) -> list[Action]:
        return []

    def on_label(self, lab: DelayedLabel, ctx: PolicyContext) -> list[Action]:
        self.times.append(lab.release_time)
        self.labels.append(lab.flow_id)
        assert ctx.now == lab.release_time
        return []


@settings(max_examples=40, deadline=None)
@given(
    gaps=st.lists(st.floats(0.0, 50.0), min_size=1, max_size=300),
    delay=st.floats(0.0, 500.0),
    tick=st.floats(1.0, 100.0),
)
def test_engine_event_ordering(
    gaps: list[float], delay: float, tick: float
) -> None:
    times = np.cumsum(gaps).tolist()
    spy = _Spy()
    eng = Engine(
        learner=_Const(),
        learner_factory=_Const,
        selector=RandomSelector(1.0, 5.0, np.random.default_rng(0)),
        oracle=LabelOracle(ConstantDelay(delay), np.random.default_rng(0)),
        detectors=[],
        policy=spy,
        evaluator=PrequentialEvaluator(window=10, sample_every=10),
        tick_seconds=tick,
    )
    result = eng.run(Flow(i, t, {}, i % 2, "F") for i, t in enumerate(times))
    # Even at zero delay, the final flow's own label has no later arrival
    # to advance the engine after its prediction.
    due = [i for i, t in enumerate(times[:-1]) if t + delay <= times[-1]]
    assert result.n_flows == result.labels_spent == len(times)
    assert result.labels_released == len(spy.labels) == len(due)
    assert spy.labels == due
    assert spy.times == sorted(spy.times)
    assert all(t <= times[-1] for t in spy.times)
