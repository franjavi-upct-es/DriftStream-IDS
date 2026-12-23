# tests/unit/test_core_and_selection.py
"""Label guard, registry, seeds, token bucket and selectors (T3.1-T3.3)."""

from __future__ import annotations

import numpy as np
import pytest

from driftstream.core.errors import LabelLeakError
from driftstream.core.guards import allow_labels, labels_allowed
from driftstream.core.registry import InMemoryRegistry, ModelRecord
from driftstream.core.types import Flow, Prediction
from driftstream.seeds import COMPONENTS, child_seeds, generators
from driftstream.selection.budget import BurstState, TokenBucket
from driftstream.selection.hybrid import HybridSelector
from driftstream.selection.random_selector import RandomSelector
from driftstream.selection.uncertainty import UncertaintySelector

pytestmark = pytest.mark.unit


def _pred(i: int, score: float, t: float | None = None) -> Prediction:
    return Prediction(
        i, float(i) if t is None else t, score, int(score >= 0.5), 1
    )


# ------------------------------------------------------------------ guards
def test_label_guard_blocks_outside_allow_labels() -> None:
    flow = Flow(1, 0.0, {"a": 1.0}, 1, "ATTACK")
    assert not labels_allowed()
    with pytest.raises(LabelLeakError):
        _ = flow.y
    with pytest.raises(LabelLeakError):
        _ = flow.family
    with allow_labels("evaluator"):
        assert labels_allowed()
        assert flow.y == 1
        assert flow.family == "ATTACK"
    assert not labels_allowed()


def test_label_guard_resets_after_exception() -> None:
    with pytest.raises(RuntimeError), allow_labels("oracle"):
        raise RuntimeError
    assert not labels_allowed()


def test_nested_label_scope_restores_the_outer_reader() -> None:
    flow = Flow(1, 0.0, {}, 1, "ATTACK")
    with allow_labels("evaluator"):
        with (
            pytest.raises(RuntimeError, match="nested"),
            allow_labels("oracle"),
        ):
            assert flow.y == 1
            raise RuntimeError("nested")
        assert flow.family == "ATTACK"
    with pytest.raises(LabelLeakError):
        _ = flow.family


# ---------------------------------------------------------------- registry
def test_registry_requires_increasing_versions() -> None:
    reg = InMemoryRegistry()
    assert reg.champion is None
    reg.register(ModelRecord(1, 0.0, None, 10))
    reg.register(ModelRecord(2, 5.0, 1, 20))
    assert reg.champion is not None
    assert reg.champion.version == 2
    with pytest.raises(ValueError, match="version"):
        reg.register(ModelRecord(2, 6.0, 1, 20))


# ------------------------------------------------------------------- seeds
def test_child_seeds_are_stable_and_distinct() -> None:
    a, b = child_seeds(7), child_seeds(7)
    assert a == b
    assert set(a) == set(COMPONENTS)
    assert len(set(a.values())) == len(a)
    assert child_seeds(8) != a
    g1, g2 = generators(7)["selector"], generators(7)["selector"]
    assert g1.random() == g2.random()


# ------------------------------------------------------------ token bucket
def test_token_bucket_caps_and_spends() -> None:
    bucket = TokenBucket(budget=0.5, capacity=2.0)
    assert bucket.tokens == pytest.approx(2.0)
    assert bucket.try_spend()
    assert bucket.try_spend()
    assert not bucket.try_spend()
    for _ in range(10):
        bucket.accrue()
    assert bucket.tokens == pytest.approx(2.0)  # capped at C
    assert bucket.spent == 2


def test_token_bucket_rejects_bad_parameters() -> None:
    with pytest.raises(ValueError):
        TokenBucket(budget=1.5, capacity=10.0)
    with pytest.raises(ValueError):
        TokenBucket(budget=0.1, capacity=-1.0)
    with pytest.raises(ValueError):
        TokenBucket(budget=0.1, capacity=2.0, initial=3.0)


def test_burst_state_expires() -> None:
    burst = BurstState()
    assert burst.multiplier(0.0) == 1.0
    burst.set(5.0, until=10.0)
    assert burst.multiplier(9.0) == 5.0
    assert burst.multiplier(10.0) == 1.0


# --------------------------------------------------------------- selectors
@pytest.mark.parametrize("budget", [0.01, 0.05, 0.2])
def test_random_selector_spends_close_to_budget(budget: float) -> None:
    sel = RandomSelector(budget, 50.0, np.random.default_rng(0))
    n = 20_000
    picked = [sel.decide(_pred(i, 0.9), float(i)) for i in range(n)]
    spent = sum(p is not None for p in picked)
    assert spent == sel.labels_spent
    assert spent <= budget * n + 50
    assert spent == pytest.approx(budget * n, rel=0.15)
    assert all(p.reason == "random" for p in picked if p is not None)


def test_uncertainty_selector_prefers_low_margin() -> None:
    sel = UncertaintySelector(
        0.05, 50.0, np.random.default_rng(0), threshold=0.5
    )
    rng = np.random.default_rng(1)
    scores = rng.uniform(0, 1, 20_000)
    picked = [
        s for i, s in enumerate(scores) if sel.decide(_pred(i, s), float(i))
    ]
    assert picked
    # Randomised variable uncertainty (eta ~ N(1, delta)) concentrates
    # queries near the threshold only moderately (Zliobaite et al. 2014).
    margin = np.abs(np.asarray(picked) - 0.5)
    assert margin.mean() < 0.9 * np.abs(scores - 0.5).mean()
    assert sel.labels_spent <= 0.05 * len(scores) + 50


def test_hybrid_selector_splits_reasons_and_respects_budget() -> None:
    sel = HybridSelector(0.05, 50.0, np.random.default_rng(0), rho=0.5)
    rng = np.random.default_rng(2)
    reasons: dict[str, int] = {}
    n = 40_000
    for i, s in enumerate(rng.uniform(0, 1, n)):
        req = sel.decide(_pred(i, float(s)), float(i))
        if req is not None:
            reasons[req.reason] = reasons.get(req.reason, 0) + 1
    assert set(reasons) == {"random", "uncertainty"}
    assert reasons["random"] == pytest.approx(0.025 * n, rel=0.2)
    assert sel.labels_spent == sum(reasons.values())
    assert sel.labels_spent <= 0.05 * n + 50


def test_burst_raises_random_query_rate_temporarily() -> None:
    sel = RandomSelector(0.01, 1000.0, np.random.default_rng(0))
    sel.set_burst(5.0, until=5_000.0)
    during = sum(
        sel.decide(_pred(i, 0.9), float(i)) is not None for i in range(5_000)
    )
    after = sum(
        sel.decide(_pred(i, 0.9), float(i)) is not None
        for i in range(5_000, 10_000)
    )
    assert during > 2 * after
