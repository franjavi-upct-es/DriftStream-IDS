# tests/unit/test_deploy_core.py
"""Stream-mode building blocks (T5.2): schemas, topics, bus, stores, clock.

Schema round trips (the T5.2 acceptance criterion), the label-free
``flows.raw`` schema, the in-memory broker's global order, idempotency
keys, the service loop's dedup and snapshot/restore, the champion stores,
pacing and the replayer's ordering.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest

from driftstream.core.actions import (
    Buffer,
    Burst,
    GateSpec,
    LearnOne,
    ResetDetector,
    Retrain,
)
from driftstream.core.types import DelayedLabel, Flow
from driftstream.deploy.bus import DedupLRU, InMemoryBroker
from driftstream.deploy.champion import FileChampionStore, MemoryChampionStore
from driftstream.deploy.clock import Pacer, parse_speed
from driftstream.deploy.replayer import Replayer
from driftstream.deploy.schemas import (
    ClockTick,
    ControlCommand,
    DriftEvent,
    FlowRaw,
    FlowScored,
    LabelMsg,
    LabelRequestMsg,
    ModelUpdate,
    Watermark,
    action_from_msg,
    action_to_msg,
)
from driftstream.deploy.service import BaseService, Output, ServiceLoop
from driftstream.deploy.topics import (
    CLOCK,
    COMMANDS,
    FLOWS_RAW,
    FLOWS_SCORED,
    LABELS_DELAYED,
    TOPICS,
    decode,
    encode,
    message_id,
    message_key,
    scoped,
)

pytestmark = pytest.mark.unit

LAB = DelayedLabel(7, 10.0, 40.0, {"f_a": 1.0}, 1, 0, 0.3, "random")

SAMPLES: list[tuple[str, Any]] = [
    (
        FLOWS_RAW,
        FlowRaw(
            flow_id=1,
            event_time=1.5,
            dataset="d",
            features={"f_a": 1.0, "f_nan": math.nan, "proto": "tcp"},
        ),
    ),
    (
        FLOWS_SCORED,
        FlowScored(
            flow_id=1, event_time=1.5, score=0.7, pred=1, model_version=3
        ),
    ),
    (
        "labels.requests",
        LabelRequestMsg(
            flow_id=1, event_time=1.5, score=0.5, pred=1, reason="uncertainty"
        ),
    ),
    (
        LABELS_DELAYED,
        LabelMsg(
            flow_id=1,
            event_time=1.5,
            release_time=9.0,
            y=1,
            pred=0,
            score=0.2,
            reason="random",
        ),
    ),
    (LABELS_DELAYED, Watermark(event_time=9.0, final=True, n_flows=4)),
    (
        "drift.events",
        DriftEvent(
            seq=1,
            detector="adwin",
            kind="supervised",
            detected_at=5.0,
            estimated_change_time=3.0,
            statistic=0.4,
        ),
    ),
    (
        COMMANDS,
        ControlCommand(
            seq=2,
            now=9.0,
            source="label",
            actions=[
                action_to_msg(Buffer(LAB)),
                action_to_msg(Retrain(1.0, "alarm", GateSpec())),
            ],
        ),
    ),
    (
        "model.updates",
        ModelUpdate(
            seq=1,
            model_name="m",
            kind="promotion",
            version=2,
            registered_at=9.0,
            gate={"candidate_f1": 0.9},
        ),
    ),
    (CLOCK, ClockTick(seq=1, event_time=9.0)),
]


# ------------------------------------------------------------------ schemas
@pytest.mark.parametrize(("topic", "msg"), SAMPLES, ids=lambda v: str(v)[:20])
def test_every_message_round_trips(topic: str, msg: Any) -> None:
    back = decode(topic, encode(msg))
    assert type(back) is type(msg)
    a, b = back.model_dump(), msg.model_dump()
    if isinstance(msg, FlowRaw):
        assert math.isnan(a["features"].pop("f_nan"))
        b["features"].pop("f_nan")
    assert a == b
    assert back.schema_version == 1


@pytest.mark.parametrize(
    ("field", "value"), [("y", 1), ("family", "A"), ("label", 1)]
)
def test_flows_raw_carries_no_ground_truth(
    field: str, value: int | str
) -> None:
    # ADR-010: labels never travel in flows.raw.
    assert not {"y", "family", "label"} & set(FlowRaw.model_fields)
    with pytest.raises(ValueError, match="Extra inputs"):
        FlowRaw.model_validate(
            {
                "flow_id": 1,
                "event_time": 0.0,
                "dataset": "d",
                "features": {},
                field: value,
            }
        )


def test_labels_delayed_discriminates_labels_and_watermarks() -> None:
    lab = decode(LABELS_DELAYED, encode(SAMPLES[3][1]))
    mark = decode(LABELS_DELAYED, encode(SAMPLES[4][1]))
    assert isinstance(lab, LabelMsg)
    assert isinstance(mark, Watermark)
    assert mark.final


@pytest.mark.parametrize(
    "act",
    [
        LearnOne(LAB),
        Buffer(LAB),
        Retrain(3.0, "periodic", None),
        Retrain(3.0, "alarm", GateSpec(0.3, 0.02, 0.03, 50)),
        ResetDetector(),
        Burst(5.0, 99.0),
    ],
)
def test_actions_round_trip_through_commands(act: Any) -> None:
    back = action_from_msg(action_to_msg(act), {LAB.flow_id: LAB.x})
    assert back == act


def test_message_ids_and_keys() -> None:
    topic, msg = SAMPLES[1]
    assert message_id(topic, msg) == message_id(topic, msg.model_copy())
    assert message_key(topic, msg) == "1"
    # Watermarks have no flow_id: keyed by time.
    assert message_key(LABELS_DELAYED, SAMPLES[4][1]) == "9.0"
    assert scoped("flows.raw", "run1") == "run1.flows.raw"
    assert scoped("flows.raw", "") == "flows.raw"


def test_only_the_scoring_path_is_partitioned() -> None:
    scalable = {n for n, s in TOPICS.items() if s.scalable}
    assert scalable == {FLOWS_RAW, FLOWS_SCORED}
    assert TOPICS[COMMANDS].partitions(6) == 1
    assert TOPICS[FLOWS_RAW].partitions(6) == 6


# ---------------------------------------------------------------------- bus
def test_in_memory_consumer_merges_topics_in_publish_order() -> None:
    broker = InMemoryBroker()
    prod = broker.producer()
    for i, t in enumerate(["a", "b", "a", "c", "b"]):
        prod.produce(t, None, str(i).encode())
    cons = broker.consumer(["a", "b"])
    got = [r.value.decode() for r in cons.poll(10)]
    assert got == ["0", "1", "2", "4"]
    assert not cons.pending()
    cons.rewind()
    assert len(cons.poll(10)) == 4


def test_dedup_lru_evicts_oldest() -> None:
    lru = DedupLRU(2)
    assert not lru.seen("a")
    assert not lru.seen("b")
    assert lru.seen("a")
    assert not lru.seen("c")  # evicts b (a was refreshed)
    assert not lru.seen("b")
    assert lru.duplicates == 1


class _Counter(BaseService):
    name = "counter"
    inputs = (FLOWS_SCORED,)

    def __init__(self) -> None:
        self.total = 0.0

    def handle(self, topic: str, msg: Any) -> list[Output]:
        self.total += msg.score
        return []


def _scored(i: int) -> FlowScored:
    return FlowScored(
        flow_id=i, event_time=float(i), score=1.0, pred=1, model_version=1
    )


def test_service_loop_skips_redelivered_messages() -> None:
    broker = InMemoryBroker()
    prod = broker.producer()
    for i in (1, 2, 2, 3, 1):  # at-least-once: repeats
        prod.produce(FLOWS_SCORED, str(i), encode(_scored(i)))
    svc = _Counter()
    loop = ServiceLoop(svc, broker.consumer(svc.inputs), prod)
    loop.drain()
    assert svc.total == 3.0
    assert loop.dedup.duplicates == 2


def test_service_loop_restart_from_snapshot_is_exactly_once(
    tmp_path: Path,
) -> None:
    broker = InMemoryBroker()
    prod = broker.producer()
    for i in range(10):
        prod.produce(FLOWS_SCORED, str(i), encode(_scored(i)))
    svc = _Counter()
    cons = broker.consumer(svc.inputs)
    loop = ServiceLoop(
        svc, cons, prod, max_records=3, state_dir=tmp_path, snapshot_every=4
    )
    loop.step()  # 3 records: no snapshot yet
    loop.step()  # 6 records → snapshot + commit
    loop.step()  # 9 records, the last 3 not committed
    assert svc.total == 9.0
    # Crash: a new instance restores the snapshot and re-reads from the
    # last commit; the records after it are processed exactly once.
    cons.rewind()
    # A duplicate from the committed prefix arrives after the restart.
    prod.produce(FLOWS_SCORED, "0", encode(_scored(0)))
    svc2 = _Counter()
    loop2 = ServiceLoop(svc2, cons, prod, state_dir=tmp_path)
    assert svc2.total == 6.0
    assert loop2.drain() == 5
    assert loop2.processed == 4
    assert loop2.dedup.duplicates == 1
    assert svc2.total == 10.0


def test_batch_window_accumulates_until_it_elapses() -> None:
    broker = InMemoryBroker()
    prod = broker.producer()
    prod.produce(FLOWS_SCORED, "1", encode(_scored(1)))
    now = [0.0]

    class Consumer:
        def __init__(self) -> None:
            self.inner = broker.consumer([FLOWS_SCORED])

        def poll(self, n: int, timeout: float) -> list[Any]:
            now[0] += 0.4
            if now[0] < 1.0:
                prod.produce(
                    FLOWS_SCORED, "x", encode(_scored(int(now[0] * 10)))
                )
            return self.inner.poll(n)

        def commit(self) -> None:
            pass

        def close(self) -> None:
            pass

    svc = _Counter()
    loop = ServiceLoop(
        svc, Consumer(), prod, batch_window=1.0, clock=lambda: now[0]
    )
    assert loop.step() == 3


# ------------------------------------------------------------------- stores
def test_file_champion_store_points_atomically_and_prunes(
    tmp_path: Path,
) -> None:
    store = FileChampionStore(tmp_path, keep_revisions=2)
    assert store.pointer() is None
    store.publish(1, 0, b"v1", {})
    for rev in range(1, 6):
        store.publish(1, rev, f"r{rev}".encode(), {"online_updates": rev})
    assert store.pointer() == (1, 5)
    assert store.load((1, 5)) == b"r5"
    assert store.load((1, 0)) == b"v1"  # promotions are kept
    names = sorted(p.name for p in tmp_path.glob("*.pkl"))
    assert names == [
        "v0001r000000.pkl",
        "v0001r000004.pkl",
        "v0001r000005.pkl",
    ]
    store.publish(2, 0, b"v2", {})
    assert FileChampionStore(tmp_path).pointer() == (2, 0)


def test_memory_champion_store() -> None:
    store = MemoryChampionStore()
    store.publish(1, 0, b"a", {"n_train": 0})
    store.publish(1, 1, b"b", {})
    assert store.pointer() == (1, 1)
    assert store.load((1, 0)) == b"a"


# -------------------------------------------------------------------- clock
def test_parse_speed() -> None:
    assert parse_speed("max") is None
    assert parse_speed(60) == 60.0
    with pytest.raises(ValueError, match="> 0"):
        parse_speed(0)


def test_pacer_maps_event_time_to_wall_time() -> None:
    wall = [100.0]
    slept: list[float] = []

    def sleep(s: float) -> None:
        slept.append(s)
        wall[0] += s

    pacer = Pacer(10.0, sleep=sleep, now=lambda: wall[0])
    pacer.wait(1000.0)  # origin
    pacer.wait(1050.0)  # 50 event s at x10 → 5 wall s
    assert slept == [pytest.approx(5.0)]
    assert Pacer(None).wait(1e9) == 0.0


# ----------------------------------------------------------------- replayer
def _flows(times: list[float]) -> list[Flow]:
    return [
        Flow(i, t, {"f_a": float(i)}, i % 2, "X" if i % 2 else "BENIGN")
        for i, t in enumerate(times)
    ]


def test_replayer_orders_clock_before_flow_and_strips_labels() -> None:
    rep = Replayer(
        _flows([0.0, 0.5, 1.2, 1.2, 3.0]), dataset="d", clock_seconds=1.0
    )
    out = list(rep.messages())
    kinds = [(t, getattr(m, "event_time", None)) for t, m in out]
    assert kinds == [
        (CLOCK, 0.0),
        (FLOWS_RAW, 0.0),
        (FLOWS_RAW, 0.5),
        (CLOCK, 1.2),
        (FLOWS_RAW, 1.2),
        (FLOWS_RAW, 1.2),
        (CLOCK, 3.0),
        (FLOWS_RAW, 3.0),
        (CLOCK, 3.0),
    ]
    final = out[-1][1]
    assert final.final
    assert final.n_flows == 5
    assert "y" not in out[1][1].model_dump()
    per_flow = list(
        Replayer(_flows([0.0, 0.5]), dataset="d", clock_seconds=0).messages()
    )
    assert [t for t, _ in per_flow] == [
        CLOCK,
        FLOWS_RAW,
        CLOCK,
        FLOWS_RAW,
        CLOCK,
    ]


def test_replayer_rejects_unordered_flows() -> None:
    rep = Replayer(_flows([2.0, 1.0]), dataset="d")
    with pytest.raises(ValueError, match="event-time order"):
        list(rep.messages())
