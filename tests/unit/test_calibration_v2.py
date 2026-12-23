# tests/unit/test_calibration_v2.py
"""Calibration procedure v2 (ROADMAP T6.2, pre-freeze change).

On real data the v1 procedure trained candidates on the first ``m``
consecutive post-onset labels and scored them on one consecutive block;
with bursty attack families both can hold a single class. v2 draws the
training labels at random from the first half of the segment, scores on
a random sample of the second half, requires both classes in it and uses
the stable rule for ``m_a``.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from driftstream.cli import _compose
from driftstream.core.types import DelayedLabel, Flow
from driftstream.simulate import calibration
from driftstream.simulate.calibration import _stable_m_a, calibrate

pytestmark = pytest.mark.unit

CONFIGS = Path(__file__).resolve().parents[2] / "configs"


def _cfg() -> dict[str, object]:
    return _compose(
        CONFIGS,
        "config",
        [
            "dataset=synth_gaussian",
            "dataset.n_samples=7000",
            "dataset.n_warm=1500",
            "dataset.t0_index=3000",
            "learner=batch",
        ],
    )


def test_stable_rule_ignores_sizes_that_pass_by_chance() -> None:
    curve = {1000: 0.96, 100: 0.95, 200: 0.70, 5000: 0.97, 500: 0.94}
    assert _stable_m_a(curve, 0.9) == 500
    assert _stable_m_a({100: 0.5, 5000: 0.97}, 0.9) == 5000
    assert _stable_m_a({100: 0.95, 5000: 0.96}, 0.9) == 100
    assert _stable_m_a({100: 0.95, 5000: 0.89}, 0.9) is None


def test_v2_scores_on_a_random_sample_of_the_second_half(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runs = []
    real_curve = calibration._retrain_curve

    def record_curve(
        factory: Any,
        labs: Sequence[DelayedLabel],
        eval_flows: Sequence[Flow],
        grid: Sequence[int],
        m_ref: int,
        threshold: float,
    ) -> dict[int, float]:
        train_ids = [label.flow_id for label in labs]
        eval_ids = [flow.flow_id for flow in eval_flows]
        runs.append((train_ids, eval_ids))
        return real_curve(factory, labs, eval_flows, grid, m_ref, threshold)

    monkeypatch.setattr(calibration, "_retrain_curve", record_curve)
    (rec,) = calibrate(
        _cfg(), 100, m_grid=(50, 100, 200), m_ref=500, n_eval=800, min_eval=200
    )
    assert rec.m_a is not None
    assert rec.m_a_note is None
    assert rec.n_eval == 800
    assert rec.eval_attack_share is not None
    assert 0.2 < rec.eval_attack_share < 0.8
    assert set(rec.f1_by_m) == {"50", "100", "200", "500"}
    assert rec.m_ref == 500
    train, evaluation = runs[0]
    assert len(set(train)) == 500
    assert len(set(evaluation)) == 800
    assert 3000 <= min(train) <= max(train) < 5000
    assert 5000 <= min(evaluation) <= max(evaluation) < 7000
    assert train != sorted(train)
    assert max(evaluation) - min(evaluation) + 1 > len(evaluation)
    # Deterministic for a seed.
    (again,) = calibrate(
        _cfg(), 100, m_grid=(50, 100, 200), m_ref=500, n_eval=800, min_eval=200
    )
    assert again.to_dict() == rec.to_dict()
    assert runs == [(train, evaluation), (train, evaluation)]


def test_v2_refuses_a_single_class_evaluation_sample() -> None:
    (rec,) = calibrate(
        _cfg(),
        100,
        m_grid=(50, 100),
        m_ref=200,
        n_eval=300,
        min_eval=200,
        min_class=1000,
    )
    assert rec.m_a is None
    assert rec.m_a_note is not None
    assert "one class" in rec.m_a_note
    assert rec.f1_by_m == {}
