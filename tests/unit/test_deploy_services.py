# tests/unit/test_deploy_services.py
"""Every stream service on a fake broker (T5.5 acceptance criterion).

Each service is driven by messages and its outputs are checked against
the simulator's semantics: query decisions and bursts (selector), delayed
release plus watermarks (oracle), detector routing and resets (drift
monitor), tick/label ordering and the buffer mirror (policy), retrain,
promotion and online revisions (updater), champion reloads (scorer) and
Parquet output (sink).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from driftstream.core.actions import Buffer, Retrain
from driftstream.core.types import DelayedLabel, DriftAlarm, Flow
from driftstream.deploy.bus import InMemoryBroker
from driftstream.deploy.champion import MemoryChampionStore
from driftstream.deploy.drift_monitor_service import DriftMonitorService
from driftstream.deploy.metrics_sink import MetricsSink, read_topic
from driftstream.deploy.oracle_service import OracleService
from driftstream.deploy.policy_service import PolicyService
from driftstream.deploy.runtime import _batches
from driftstream.deploy.schemas import (
    BurstCmd,
    ClockTick,
    ControlCommand,
    DriftEvent,
    FlowRaw,
    FlowScored,
    LabelMsg,
    LabelRequestMsg,
    ModelUpdate,
    ResetCmd,
    Watermark,
    action_to_msg,
    label_to_msg,
)
from driftstream.deploy.scoring import ScoringCore
from driftstream.deploy.selector_service import SelectorService
from driftstream.deploy.service import BaseService, ServiceLoop
from driftstream.deploy.topics import (
    CLOCK,
    COMMANDS,
    DRIFT,
    FLOWS_RAW,
    FLOWS_SCORED,
    LABELS_DELAYED,
    LABELS_REQUESTS,
    MODEL_UPDATES,
    encode,
    message_key,
)
from driftstream.deploy.updater_service import UpdaterService
from driftstream.learners.batch import BatchLearner
from driftstream.learners.serialization import snapshot
from driftstream.oracle.delay_models import ConstantDelay
from driftstream.oracle.label_oracle import LabelOracle
from driftstream.policies.base import BasePolicy
from driftstream.policies.on_detect import OnDetectSupervised
from driftstream.selection.random_selector import RandomSelector
from driftstream.simulate.lifecycle import ModelLifecycle

pytestmark = pytest.mark.unit


def _run(svc: BaseService, msgs: list[tuple[str, Any]]) -> list[Any]:
    """Feed messages through a fake broker; return (topic, msg) outputs."""
    broker = InMemoryBroker()
    prod = broker.producer()
    for topic, msg in msgs:
        prod.produce(topic, message_key(topic, msg), encode(msg))
    ServiceLoop(svc, broker.consumer(svc.inputs), prod).drain()
    from driftstream.deploy.topics import decode  # noqa: PLC0415

    sent = {t for t, _ in msgs}
    return [
        (t, decode(t, r.value))
        for t, log in broker.by_topic.items()
        if t not in sent
        for _, r in log
    ]


def _scored(i: int, t: float, score: float = 0.5, v: int = 1) -> FlowScored:
    return FlowScored(
        flow_id=i,
        event_time=t,
        score=score,
        pred=int(score >= 0.5),
        model_version=v,
    )


def _label(i: int, t: float, r: float, y: int = 1, pred: int = 0) -> LabelMsg:
    return LabelMsg(
        flow_id=i,
        event_time=t,
        release_time=r,
        y=y,
        pred=pred,
        score=0.4,
        reason="random",
    )


# ----------------------------------------------------------------- selector
def test_selector_queries_within_budget_and_applies_bursts() -> None:
    sel = RandomSelector(0.1, 50.0, np.random.default_rng(0))
    svc = SelectorService(sel)
    msgs = [(FLOWS_SCORED, _scored(i, float(i))) for i in range(200)]
    out = _run(svc, msgs)
    assert all(t == LABELS_REQUESTS for t, _ in out)
    assert 0 < len(out) == svc.labels_spent <= 0.1 * 200 + 50
    burst = ControlCommand(
        seq=1,
        now=0.0,
        source="alarm",
        actions=[BurstCmd(factor=5.0, until=1e9)],
    )
    svc2 = SelectorService(RandomSelector(0.1, 50.0, np.random.default_rng(0)))
    accelerated = _run(svc2, [(COMMANDS, burst), *msgs])
    assert svc2.bursts == 1
    assert svc.labels_spent < len(accelerated) == svc2.labels_spent <= 70


# ------------------------------------------------------------------- oracle
def _flows(n: int) -> dict[int, Flow]:
    return {
        i: Flow(
            i, float(i), {"f_a": float(i)}, i % 2, "A" if i % 2 else "BENIGN"
        )
        for i in range(n)
    }


def _req(i: int) -> LabelRequestMsg:
    return LabelRequestMsg(
        flow_id=i, event_time=float(i), score=0.4, pred=0, reason="random"
    )


def test_oracle_releases_after_delay_then_watermarks() -> None:
    oracle = LabelOracle(ConstantDelay(10.0), np.random.default_rng(0))
    svc = OracleService(oracle, _flows(5))
    out = _run(
        svc,
        [
            (LABELS_REQUESTS, _req(1)),
            (LABELS_REQUESTS, _req(3)),
            (CLOCK, ClockTick(seq=1, event_time=11.0)),
            (LABELS_REQUESTS, _req(0)),  # late: released at once
            (CLOCK, ClockTick(seq=2, event_time=20.0, final=True, n_flows=5)),
        ],
    )
    kinds = [
        (m.type, m.flow_id if m.type == "label" else m.event_time)
        for _, m in out
    ]
    assert kinds == [
        ("label", 1),
        ("watermark", 11.0),
        ("label", 0),
        ("label", 3),
        ("watermark", 20.0),
    ]
    first = out[0][1]
    assert first.y == 1  # ground truth from storage
    assert first.release_time == 11.0
    assert out[-1][1].final
    assert svc.stats() == {
        "labels_requested": 3,
        "labels_released": 3,
        "labels_pending": 0,
        "unknown_requests": 0,
    }


def test_oracle_ignores_unknown_flows() -> None:
    oracle = LabelOracle(ConstantDelay(0.0), np.random.default_rng(0))
    svc = OracleService(oracle, _flows(1))
    assert _run(svc, [(LABELS_REQUESTS, _req(99))]) == []
    assert svc.unknown == 1


# ------------------------------------------------------------ drift monitor
class _Det:
    """Records calls; alarms on the 3rd prediction."""

    def __init__(self, kind: str) -> None:
        self.name, self.kind = "fake", kind
        self.preds = 0
        self.labels = 0
        self.resets: list[float] = []

    def update_prediction(self, pred: Any) -> DriftAlarm | None:
        self.preds += 1
        if self.preds == 3:
            return DriftAlarm(
                "fake", "unsupervised", pred.event_time, 1.0, 0.5
            )
        return None

    def update_label(self, lab: DelayedLabel) -> DriftAlarm | None:
        self.labels += 1
        return None

    def reset(self, now: float) -> None:
        self.resets.append(now)


def test_drift_monitor_routes_and_resets_when_new_version_scores() -> None:
    unsup, sup = _Det("unsupervised"), _Det("supervised")
    svc = DriftMonitorService(
        [unsup, sup], {i: {"f_a": 0.0} for i in range(9)}
    )
    promo = ModelUpdate(
        seq=1, model_name="m", kind="promotion", version=2, registered_at=2.5
    )
    reset = ControlCommand(
        seq=1, now=7.0, source="alarm", actions=[ResetCmd()]
    )
    out = _run(
        svc,
        [
            (FLOWS_SCORED, _scored(0, 0.0)),
            (FLOWS_SCORED, _scored(1, 1.0)),
            (FLOWS_SCORED, _scored(2, 2.0)),
            (LABELS_DELAYED, _label(0, 0.0, 2.0)),
            (LABELS_DELAYED, Watermark(event_time=2.0)),
            (MODEL_UPDATES, promo),
            (FLOWS_SCORED, _scored(3, 3.0, v=1)),  # still the old model
            (FLOWS_SCORED, _scored(4, 4.0, v=2)),  # new model goes live
            (COMMANDS, reset),
        ],
    )
    assert [t for t, _ in out] == [DRIFT]
    assert out[0][1].detected_at == 2.0
    assert unsup.preds == 5
    assert sup.labels == 1
    assert unsup.resets == [4.0, 7.0]


# ------------------------------------------------------------------- policy
class _TickRecorder(BasePolicy):
    def __init__(self) -> None:
        self.log: list[tuple[str, float, int]] = []

    def on_tick(self, now: float, ctx: Any) -> list[Any]:
        self.log.append(("tick", now, ctx.labels_since(0.0)))
        return []

    def on_label(self, lab: DelayedLabel, ctx: Any) -> list[Any]:
        self.log.append(("label", lab.release_time, ctx.labels_since(0.0)))
        return [Buffer(lab)]


def test_policy_orders_labels_before_ticks_and_mirrors_the_buffer() -> None:
    pol = _TickRecorder()
    svc = PolicyService(pol, online=False, tick_seconds=10.0, buffer_size=100)
    out = _run(
        svc,
        [
            (LABELS_DELAYED, Watermark(event_time=0.0)),  # first tick at 10
            (LABELS_DELAYED, _label(1, 1.0, 10.0)),  # release == tick
            (LABELS_DELAYED, _label(2, 2.0, 25.0)),  # after the tick at 20
            (LABELS_DELAYED, Watermark(event_time=30.0, final=True)),
        ],
    )
    assert pol.log == [
        ("label", 10.0, 0),
        ("tick", 10.0, 1),
        ("tick", 20.0, 1),
        ("label", 25.0, 1),
        ("tick", 30.0, 2),
    ]
    cmds = [m for _, m in out]
    assert [c.source for c in cmds] == ["label", "label", "final"]
    assert cmds[0].actions[0].cmd == "buffer"
    assert cmds[-1].final


def test_policy_turns_alarms_into_retrain_commands() -> None:
    svc = PolicyService(
        OnDetectSupervised(m_min=2),
        online=False,
        tick_seconds=60,
        buffer_size=10,
    )
    alarm = DriftEvent(
        seq=1,
        detector="adwin",
        kind="supervised",
        detected_at=6.0,
        estimated_change_time=1.0,
        statistic=0.3,
    )
    out = _run(
        svc,
        [
            (LABELS_DELAYED, _label(1, 1.0, 5.0)),
            (LABELS_DELAYED, _label(2, 2.0, 5.5)),
            (DRIFT, alarm),
        ],
    )
    last = out[-1][1]
    assert last.source == "alarm"
    assert last.actions[0].cmd == "retrain"
    assert last.actions[0].since == 1.0


# ------------------------------------------------------------------ updater
def _learner(rng: np.random.Generator, n: int = 200) -> BatchLearner:
    xs = [{"f_a": float(v)} for v in rng.normal(size=n)]
    ys = [int(x["f_a"] > 0) for x in xs]
    lrn = BatchLearner(("f_a",), max_iter=10)
    lrn.fit_batch(xs, ys)
    return lrn


def test_updater_retrains_promotes_and_publishes_the_champion() -> None:
    rng = np.random.default_rng(0)
    lrn = _learner(rng)
    feats = {i: {"f_a": float(v)} for i, v in enumerate(rng.normal(size=50))}
    life = ModelLifecycle(learner=lrn, learner_factory=lrn.spawn)
    store = MemoryChampionStore()
    svc = UpdaterService(life, feats, store)
    svc.publish_initial()
    assert store.pointer() == (1, 0)
    labels = [
        DelayedLabel(
            i, float(i), float(i) + 1, x, int(x["f_a"] < 0), 0, 0.5, "random"
        )
        for i, x in feats.items()
    ]
    cmd = ControlCommand(
        seq=1,
        now=60.0,
        source="label",
        actions=[action_to_msg(Buffer(lab)) for lab in labels]
        + [action_to_msg(Retrain(0.0, "alarm"))],
    )
    out = _run(svc, [(COMMANDS, cmd)])
    assert [m.kind for _, m in out] == ["promotion"]
    assert out[0][1].version == 2
    assert out[0][1].n_train == 50
    assert store.pointer() == (2, 0)
    assert life.promotions == 1


def test_updater_publishes_online_revisions_after_learn_one() -> None:
    class Online:
        name, online = "online", True

        def __init__(self) -> None:
            self.n = 0

        def learn_one(self, x: Any, y: int) -> None:
            self.n += 1

        def snapshot(self) -> bytes:
            return snapshot(self)

    lrn = Online()
    life = ModelLifecycle(learner=lrn, learner_factory=Online)  # type: ignore[arg-type]
    store = MemoryChampionStore()
    clock = [0.0]
    svc = UpdaterService(
        life,
        {1: {"f_a": 0.0}},
        store,
        publish_seconds=1.0,
        clock=lambda: clock[0],
    )
    svc.publish_initial()
    lab = DelayedLabel(1, 0.0, 1.0, {"f_a": 0.0}, 1, 0, 0.5, "random")
    from driftstream.core.actions import LearnOne  # noqa: PLC0415

    cmd = ControlCommand(
        seq=1, now=1.0, source="label", actions=[action_to_msg(LearnOne(lab))]
    )
    assert _run(svc, [(COMMANDS, cmd)]) == []  # too soon after publishing
    clock[0] = 2.0
    out = svc.on_idle()
    assert [m.kind for _, m in out] == ["revision"]
    assert store.pointer() == (1, 1)


# ------------------------------------------------------------------- scorer
def test_scoring_core_reloads_only_when_the_pointer_moves() -> None:
    rng = np.random.default_rng(1)
    store = MemoryChampionStore()
    store.publish(1, 0, _learner(rng).snapshot(), {})
    core = ScoringCore(store)
    flows = [
        FlowRaw(
            flow_id=i, event_time=float(i), dataset="d", features={"f_a": v}
        )
        for i, v in enumerate([-2.0, 2.0])
    ]
    a = core.score(flows)
    core.score(flows)
    assert core.reloads == 1
    assert [m.pred for m in a] == [0, 1]
    assert {(m.model_version, m.model_revision) for m in a} == {(1, 0)}
    store.publish(2, 0, _learner(rng).snapshot(), {})
    b = core.score(flows)
    assert core.reloads == 2
    assert b[0].model_version == 2


def test_scoring_core_needs_a_champion() -> None:
    with pytest.raises(RuntimeError, match="no champion"):
        ScoringCore(MemoryChampionStore()).refresh()


# --------------------------------------------------------------------- sink
def test_metrics_sink_writes_every_topic_as_parquet(tmp_path: Path) -> None:
    sink = MetricsSink(tmp_path)
    cmd = ControlCommand(
        seq=1,
        now=1.0,
        source="final",
        actions=[action_to_msg(Retrain(0.0))],
        final=True,
    )
    _run(
        sink,
        [
            (FLOWS_SCORED, _scored(1, 1.0)),
            (
                LABELS_DELAYED,
                label_to_msg(
                    DelayedLabel(1, 1.0, 2.0, {}, 1, 1, 0.9, "random")
                ),
            ),
            (COMMANDS, cmd),
        ],
    )
    sink.flush()
    scored = read_topic(tmp_path, FLOWS_SCORED)
    assert scored["flow_id"].tolist() == [1]
    assert scored["score"].tolist() == [0.5]
    labels = read_topic(tmp_path, LABELS_DELAYED)
    assert labels["flow_id"].tolist() == [1]
    assert labels["release_time"].tolist() == [2.0]
    cmds = read_topic(tmp_path, COMMANDS)
    assert cmds.loc[0, "cmds"] == "retrain"
    assert "sink_wall_ms" in cmds.columns
    assert sink.final
    assert json.loads((tmp_path / "progress.json").read_text()) == {
        "scored": 1,
        "final": True,
    }
    assert read_topic(tmp_path, "missing.topic").empty


# ------------------------------------------------------------------ batches
def test_micro_batches_group_flows_by_event_time_window() -> None:
    from driftstream.deploy.replayer import Replayer  # noqa: PLC0415

    flows = [
        Flow(i, t, {"f_a": 0.0}, 0, "BENIGN")
        for i, t in enumerate([0.0, 1.0, 2.5, 3.0, 7.0])
    ]
    msgs = Replayer(flows, dataset="d", clock_seconds=0).messages()
    batches = list(_batches(msgs, window=3.0))
    sizes = [len(f) for _, f, _ in batches]
    assert sizes == [3, 1, 1, 0]
    lead, _, inner = batches[0]
    assert [m.event_time for _, m in lead] == [0.0]
    assert [m.event_time for _, m in inner] == [1.0, 2.5]
    assert batches[-1][2][0][1].final
    assert FLOWS_RAW in {t for _, f, _ in batches for t, _ in f}
