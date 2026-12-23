# tests/unit/test_policies_evaluation.py
"""Adaptation policies and evaluation metrics (ROADMAP T3.7, T3.9)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from driftstream.core.actions import Buffer, Burst, LearnOne, Retrain
from driftstream.core.errors import LabelLeakError
from driftstream.core.interfaces import PolicyContext
from driftstream.core.types import DelayedLabel, DriftAlarm, Flow, Prediction
from driftstream.evaluation.metrics import confusion, fpr_at_tpr, macro_f1
from driftstream.evaluation.onsets import OnsetDetection, match_alarms
from driftstream.evaluation.prequential import PrequentialEvaluator
from driftstream.evaluation.recovery import Recovery, recovery_time
from driftstream.evaluation.regret import Regret, paired_regret
from driftstream.evaluation.writer import (
    DONE,
    clear_partial,
    is_done,
    write_run,
)
from driftstream.policies.base import NullPolicy
from driftstream.policies.budget_burst import BudgetBurstPolicy
from driftstream.policies.continuous import ContinuousPolicy
from driftstream.policies.gate import GatePolicy
from driftstream.policies.on_detect import (
    OnDetectSupervised,
    OnDetectUnsupervised,
)
from driftstream.policies.periodic import PeriodicPolicy
from driftstream.policies.refit import RefitEveryPolicy

pytestmark = pytest.mark.unit


def _ctx(
    now: float = 0.0, online: bool = True, count: int = 0
) -> PolicyContext:
    return PolicyContext(now, online, 1, lambda _t: count)


def _lab(t: float = 0.0) -> DelayedLabel:
    return DelayedLabel(0, t, t, {"a": 0.0}, 1, 1, 0.9, "random")


def _alarm(kind: str, change: float, at: float = 100.0) -> DriftAlarm:
    return DriftAlarm("d", kind, at, change, 1.0)  # type: ignore[arg-type]


# ----------------------------------------------------------------- policies
def test_continuous_only_learns() -> None:
    lab = _lab()
    assert ContinuousPolicy().on_label(lab, _ctx()) == [LearnOne(lab)]
    with pytest.raises(ValueError, match="online learner"):
        ContinuousPolicy().on_label(_lab(), _ctx(online=False))


def test_on_detect_buffers_and_learns_online() -> None:
    acts = OnDetectSupervised(5).on_label(_lab(), _ctx(online=True))
    assert {type(a) for a in acts} == {LearnOne, Buffer}
    acts = OnDetectSupervised(5).on_label(_lab(), _ctx(online=False))
    assert [type(a) for a in acts] == [Buffer]


def test_null_policy_does_nothing() -> None:
    pol = NullPolicy()
    assert pol.on_label(_lab(), _ctx()) == []
    assert pol.on_tick(5.0, _ctx()) == []


def test_periodic_retrains_on_schedule() -> None:
    pol = PeriodicPolicy(period_seconds=100.0, min_labels=1)
    assert pol.on_tick(0.0, _ctx(count=10)) == []  # first tick arms the clock
    assert pol.on_tick(50.0, _ctx(count=10)) == []
    acts = pol.on_tick(100.0, _ctx(count=10))
    assert len(acts) == 1
    assert isinstance(acts[0], Retrain)
    assert acts[0].reason == "periodic"
    assert pol.on_tick(150.0, _ctx(count=10)) == []
    assert pol.on_tick(200.0, _ctx(count=0)) == []  # too few labels


def test_refit_every_buffers_and_refits_on_the_whole_buffer() -> None:
    # batch_oracle schedule: every label buffered, a refit every n labels.
    pol = RefitEveryPolicy(3)
    ctx = _ctx(online=False)
    kinds = [[type(a) for a in pol.on_label(_lab(t), ctx)] for t in range(7)]
    assert kinds == [[Buffer], [Buffer], [Buffer, Retrain]] * 2 + [[Buffer]]
    act = RefitEveryPolicy(1).on_label(_lab(), ctx)[-1]
    assert isinstance(act, Retrain)
    assert act.since == -math.inf and act.reason == "refit"
    with pytest.raises(ValueError, match="n_labels"):
        RefitEveryPolicy(0)


def test_on_detect_waits_for_m_min_labels_after_change_point() -> None:
    pol = OnDetectSupervised(m_min=5)
    assert pol.on_alarm(_alarm("supervised", 40.0), _ctx(count=2)) == []
    assert pol.pending_since == 40.0
    acts = pol.on_tick(120.0, _ctx(count=5))
    assert len(acts) == 1
    assert isinstance(acts[0], Retrain)
    assert acts[0].since == 40.0
    assert pol.pending_since is None


def test_on_detect_filters_alarm_kind_and_keeps_latest_change() -> None:
    ods, odu = OnDetectSupervised(1), OnDetectUnsupervised(1)
    assert ods.on_alarm(_alarm("unsupervised", 1.0), _ctx(count=0)) == []
    assert ods.pending_since is None
    odu.on_alarm(_alarm("unsupervised", 10.0), _ctx(count=0))
    odu.on_alarm(_alarm("unsupervised", 5.0), _ctx(count=0))
    assert odu.pending_since == 10.0


def test_budget_burst_emits_burst_until_horizon() -> None:
    pol = BudgetBurstPolicy(m_min=10, factor=4.0, horizon_seconds=60.0)
    acts = pol.on_alarm(_alarm("unsupervised", 90.0, at=100.0), _ctx(count=0))
    bursts = [a for a in acts if isinstance(a, Burst)]
    assert bursts == [Burst(4.0, 160.0)]


def test_gate_wraps_every_retrain() -> None:
    pol = GatePolicy(OnDetectSupervised(1), holdout_fraction=0.3)
    acts = pol.on_alarm(_alarm("supervised", 1.0), _ctx(count=5))
    (rt,) = [a for a in acts if isinstance(a, Retrain)]
    assert rt.gate is not None
    assert rt.gate.holdout_fraction == 0.3


# ------------------------------------------------------------------ metrics
def test_confusion_and_f1_edge_cases() -> None:
    y = np.array([1, 1, 0, 0], dtype=np.int8)
    p = np.array([1, 0, 0, 1], dtype=np.int8)
    cm = confusion(y, p)
    assert (cm.tp, cm.fp, cm.tn, cm.fn) == (1, 1, 1, 1)
    assert cm.macro_f1 == pytest.approx(0.5)
    assert cm.tpr == pytest.approx(0.5)
    assert cm.fpr == pytest.approx(0.5)
    # No attacks and none predicted: attack F1 is 1 by convention.
    zeros = np.zeros(4, dtype=np.int8)
    assert macro_f1(zeros, zeros) == 1.0


def test_fpr_at_tpr_on_separable_scores() -> None:
    y = np.array([0, 0, 0, 1, 1], dtype=np.int8)
    s = np.array([0.1, 0.2, 0.3, 0.8, 0.9])
    assert fpr_at_tpr(y, s, 0.9) == 0.0


def test_prequential_samples_and_reads_labels_safely() -> None:
    ev = PrequentialEvaluator(window=100, sample_every=10)
    for i in range(50):
        y = i % 2
        flow = Flow(i, float(i), {"a": 0.0}, y, "ATTACK" if y else "BENIGN")
        ev.record(flow, Prediction(i, float(i), 0.9, 1, 1))
    frame = ev.metrics_frame()
    assert list(frame["n"]) == [10, 20, 30, 40, 50]
    assert frame["last_flow_id"].iloc[-1] == 49
    assert frame["cum_errors"].iloc[-1] == 25
    assert frame["tpr"].iloc[-1] == 1.0
    assert ev.family_recall()["ATTACK"] == 1.0
    ev.record_event("alarm", 3.0, {"x": 1})
    assert list(ev.events_frame()["kind"]) == ["alarm"]
    with pytest.raises(LabelLeakError):
        _ = flow.y  # the evaluator closed its label scope


def test_match_alarms_windows_and_false_alarms() -> None:
    res = match_alarms(
        [50.0, 150.0, 500.0],
        [("A", 100.0), ("B", 400.0)],
        stream_start=0.0,
        stream_end=86_400.0,
        h_cap=200.0,
    )
    a, b = res.onsets
    assert a.detected
    assert a.delay == pytest.approx(50.0)
    assert b.detected
    assert b.delay == pytest.approx(100.0)
    assert res.false_alarms == 1
    assert res.detection_rate == 1.0


def test_match_alarms_censors_at_next_onset_cap_and_end() -> None:
    result = match_alarms(
        [300.0, 120.0, 121.0, 240.0],
        [
            ("stream-end", 290.0),
            ("next", 120.0),
            ("cap", 200.0),
            ("first", 100.0),
        ],
        stream_start=0.0,
        stream_end=300.0,
        h_cap=40.0,
    )
    assert result.onsets == (
        OnsetDetection("first", 100.0, False, 20.0),
        OnsetDetection("next", 120.0, True, 0.0),
        OnsetDetection("cap", 200.0, False, 40.0),
        OnsetDetection("stream-end", 290.0, False, 10.0),
    )
    assert result.false_alarms == 2
    assert result.false_alarms_per_day == 576.0
    assert result.detection_rate == 0.25


def test_recovery_time_and_censoring() -> None:
    t = np.arange(0.0, 100.0, 10.0)
    oracle = np.full_like(t, 0.9)
    run = np.where(t < 40, 0.5, 0.9)
    rec = recovery_time(t, run, oracle, t0=0.0, t_end=100.0, w_stab=3)
    assert not rec.censored
    assert rec.tau == pytest.approx(40.0)
    never = recovery_time(t, np.full_like(t, 0.1), oracle, t0=0.0, t_end=100.0)
    assert never.censored


@pytest.mark.parametrize(
    ("scores", "end", "expected"),
    [
        pytest.param([1, 1, 1, 1, 1, 1], 60, Recovery(0, False), id="stable"),
        pytest.param(
            [1, 1, 0, 1, 0, 1], 60, Recovery(60, True), id="interrupted"
        ),
        pytest.param(
            [1, 1, 0, 0, 1, 1], 50, Recovery(50, True), id="beyond-end"
        ),
        pytest.param([1, 1, 0, 0, 1, 1], 60, Recovery(50, False), id="at-end"),
    ],
)
def test_recovery_requires_stability_after_first_violation(
    scores: list[int], end: int, expected: Recovery
) -> None:
    times = np.arange(10.0, 70.0, 10.0)
    assert (
        recovery_time(
            times, np.asarray(scores), np.ones(6), t0=0, t_end=end, w_stab=2
        )
        == expected
    )


def test_paired_regret_requires_alignment() -> None:
    oracle = pd.DataFrame(
        {
            "t": [1.0, 2.0],
            "n": [10, 20],
            "cum_errors": [1, 2],
            "last_flow_id": [9, 19],
        }
    )
    run = oracle.assign(cum_errors=[3, 7])
    reg = paired_regret(run, oracle)
    assert reg.excess_errors == 5
    assert reg.per_1000 == pytest.approx(250.0)
    assert paired_regret(oracle, oracle) == Regret(0, 20, 0)
    assert paired_regret(run, oracle, t_start=2, t_end=2) == Regret(3, 10, 300)
    with pytest.raises(ValueError, match="different flows"):
        paired_regret(run.assign(last_flow_id=[8, 19]), oracle)


def test_write_run_round_trips_artifacts(tmp_path: Path) -> None:
    rd = tmp_path / "run"
    metrics = pd.DataFrame({"n": [1]})
    events = pd.DataFrame({"kind": ["alarm"], "t": [1.0]})
    write_run(
        rd,
        config_yaml="a: 1\n",
        metrics=metrics,
        events=events,
        summary={"x": [math.nan, math.inf, -math.inf, 2]},
        manifest={"seed": 0},
        theory={"prediction": 5.0},
    )
    assert is_done(rd)
    assert (rd / DONE).is_file()
    assert json.loads((rd / "summary.json").read_text()) == {
        "x": [None, None, None, 2]
    }
    assert json.loads((rd / "manifest.json").read_text()) == {"seed": 0}
    assert json.loads((rd / "theory.json").read_text()) == {"prediction": 5.0}
    pd.testing.assert_frame_equal(
        pd.read_parquet(rd / "metrics.parquet"), metrics
    )
    pd.testing.assert_frame_equal(
        pd.read_parquet(rd / "events.parquet"), events
    )
    clear_partial(rd)
    assert is_done(rd)


def test_failed_write_leaves_run_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rd = tmp_path / "run"
    original = Path.write_text

    def fail_manifest(path: Path, *args: object, **kwargs: object) -> int:
        if path.name == "manifest.json":
            raise OSError("manifest write failed")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_manifest)
    with pytest.raises(OSError, match="manifest write failed"):
        write_run(
            rd,
            config_yaml="a: 1\n",
            metrics=pd.DataFrame({"n": [1]}),
            events=pd.DataFrame({"kind": ["alarm"]}),
            summary={},
            manifest={},
        )
    assert (rd / "metrics.parquet").is_file()
    assert not is_done(rd)
    clear_partial(rd)
    assert not rd.exists()
