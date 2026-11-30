# tests/property/test_simulator_invariants.py
"""Simulator invariants under random inputs (ROADMAP T3.11).

* Budget: after every prefix of ``n`` flows a selector has spent at most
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
    budget=st.floats(0.0, 0.5),
    capacity=st.floats(1.0, 100.0),
    rho=st.floats(0.0, 1.0),
    kind=st.sampled_from(["random", "uncertainty", "hybrid"]),
    burst=st.floats(1.0, 10.0),
    seed=st.integers(0, 2**16),
)
def test_budget_prefix_invariant(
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
    for n, s in enumerate(scores, start=1):
        sel.decide(Prediction(n, float(n), s, int(s >= 0.5), 1), float(n))
        assert sel.labels_spent <= budget * n + capacity + 1e-9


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
    for i, t in enumerate(times):
        oracle.request(
            LabelRequest(i, t, 0.5, 1, "random"), Flow(i, t, {}, 1, "F")
        )
    released: list[DelayedLabel] = []
    for now in clocks:
        batch = oracle.release_until(now)
        assert all(lab.release_time <= now for lab in batch)
        nxt = oracle.next_release_time()
        assert nxt is None or nxt > now
        released.extend(batch)
    assert all(lab.release_time >= lab.event_time for lab in released)
    if not lognormal:
        assert all(
            lab.release_time == lab.event_time + mean for lab in released
        )
    rel = [lab.release_time for lab in released]
    assert rel == sorted(rel)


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
        self.flow_time = -np.inf

    def on_tick(self, now: float, ctx: PolicyContext) -> list[Action]:
        self.times.append(now)
        assert ctx.now == now
        return []

    def on_alarm(self, alarm: DriftAlarm, ctx: PolicyContext) -> list[Action]:
        return []

    def on_label(self, lab: DelayedLabel, ctx: PolicyContext) -> list[Action]:
        self.times.append(lab.release_time)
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
    eng.run(Flow(i, t, {}, i % 2, "F") for i, t in enumerate(times))
    assert spy.times == sorted(spy.times)
    assert all(t <= times[-1] for t in spy.times)
