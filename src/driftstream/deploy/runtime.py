# src/driftstream/deploy/runtime.py
"""Deterministic in-memory runtime of the stream topology.

Every service runs in this process on an
:class:`~driftstream.deploy.bus.InMemoryBroker`, through the same
:class:`~driftstream.deploy.service.ServiceLoop` as with Kafka. The only
difference from a Kafka run is time: instead of wall-clock asynchrony,
the runtime emulates a micro-batch trigger exactly. With trigger ``T``
wall seconds and replay speed ``S``, a micro-batch holds the flows of
``W = T * S`` seconds of event time. A micro-batch system processes a
batch when its trigger fires, at the **end** of the interval, so for each
batch:

1. the clock ticks up to the batch's last flow are published and every
   service except the scorer runs until idle: labels released during the
   interval (queried by *earlier* batches) reach the model first;
2. the batch's flows are published and scored **together** by the model
   the scorer finds at that moment; the selector then queries them, so a
   batch's queries are issued only once it has been scored;
3. every service runs until idle again.

This is the deployment gap of a micro-batch system with zero processing
latency: queries (hence labels and retrains) lag by up to one batch, and
every flow of a batch is scored by the same model. With ``W = 0`` every
flow is its own batch and the run reproduces the simulator up to message
ordering inside one flow (tested).
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from driftstream.deploy.bus import InMemoryBroker
from driftstream.deploy.champion import MemoryChampionStore
from driftstream.deploy.clock import parse_speed
from driftstream.deploy.replayer import Replayer
from driftstream.deploy.service import Output, ServiceLoop
from driftstream.deploy.topics import CLOCK, encode, message_key
from driftstream.deploy.wiring import Topology, build_topology

__all__ = ["MemoryRuntime", "StreamOutcome", "batch_window", "run_memory"]

#: Service order when draining (any order converges; this one is fixed so
#: that runs are bit-reproducible).
_ORDER = (
    "selector",
    "drift-monitor",
    "label-oracle",
    "policy-controller",
    "updater",
    "metrics-sink",
)


@dataclass(frozen=True, slots=True)
class StreamOutcome:
    """Result of one stream run.

    Attributes:
        run_dir: Output directory.
        n_flows: Flows replayed.
        scored: Flows scored.
        wall_seconds: Wall-clock duration of the replay.
        stats: Per-service counters.
    """

    run_dir: Path
    n_flows: int
    scored: int
    wall_seconds: float
    stats: dict[str, Any]


def batch_window(trigger_seconds: float, replay_speed: object) -> float:
    """Event-time length of one micro-batch (``0``: one flow per batch)."""
    speed = parse_speed(replay_speed)
    if speed is None or trigger_seconds <= 0:
        return 0.0
    return float(trigger_seconds) * speed


def _batches(
    messages: Iterator[Output], window: float
) -> Iterator[tuple[list[Output], list[Output], list[Output]]]:
    """Group replayer output into ``(lead clocks, flows, inner clocks)``.

    A batch starts at a flow at ``t0`` and holds the following flows with
    ``t < t0 + window`` (``window == 0``: one flow). Clock ticks before the
    first flow lead the batch; ticks between its flows are inner. The
    final tick forms a last, flow-less batch.
    """
    clocks: list[Output] = []
    cur: tuple[list[Output], list[Output], list[Output]] | None = None
    start = 0.0
    for topic, msg in messages:
        if topic == CLOCK:
            clocks.append((topic, msg))
            continue
        t = float(msg.event_time)  # type: ignore[attr-defined]
        if cur is None or window == 0 or t >= start + window:
            if cur is not None:
                yield cur
            cur, start = (clocks, [(topic, msg)], []), t
        else:
            cur[2].extend(clocks)
            cur[1].append((topic, msg))
        clocks = []
    if cur is not None:
        yield cur
    if clocks:
        yield [], [], clocks


class MemoryRuntime:
    """Drive a :class:`Topology` on the in-memory bus.

    Args:
        topo: Services and flows of the run.
        window: Micro-batch length, seconds of event time.
    """

    def __init__(self, topo: Topology, window: float) -> None:
        self.topo = topo
        self.window = window
        self.broker = InMemoryBroker()
        self.producer = self.broker.producer()
        self.loops = {
            name: ServiceLoop(
                svc,
                self.broker.consumer(svc.inputs),
                self.producer,
                max_records=1_000_000,
            )
            for name, svc in topo.services.items()
        }

    def _publish(self, outputs: list[Output]) -> None:
        for topic, msg in outputs:
            self.producer.produce(topic, message_key(topic, msg), encode(msg))

    def _drain(self) -> None:
        while True:
            moved = 0
            for name in _ORDER:
                moved += self.loops[name].drain()
            if not moved:
                return

    def run(self) -> None:
        """Replay every flow, batch by batch, then the final tick."""
        ds = str(self.topo.built.stream.name)
        replayer = Replayer(self.topo.flows, dataset=ds, clock_seconds=0.0)
        for lead, flows, inner in _batches(replayer.messages(), self.window):
            self._publish(lead + inner)
            self._drain()
            if flows:
                self._publish(flows)
                self.loops["scorer"].step()
                self.loops["selector"].drain()
                self._drain()


def run_memory(
    cfg: Mapping[str, Any], seed: int, out_dir: Path, *, window: float
) -> StreamOutcome:
    """Run one config on the in-memory bus and write the sink outputs.

    Args:
        cfg: Resolved config.
        seed: Run seed.
        out_dir: Output directory of the stream run.
        window: Micro-batch length in event seconds (:func:`batch_window`).

    Returns:
        The outcome; topics are in ``out_dir/topics/``.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    topo = build_topology(cfg, seed, out_dir, store=MemoryChampionStore())
    # Without wall-clock asynchrony a new online revision is published
    # after every drain, i.e. before the next micro-batch.
    topo.updater.publish_seconds = 0.0
    topo.updater.publish_initial()
    rt = MemoryRuntime(topo, window)
    start = time.perf_counter()
    rt.run()
    wall = time.perf_counter() - start
    topo.sink.flush()
    stats = _stats(topo)
    (out_dir / "stream_stats.json").write_text(
        json.dumps(
            {"transport": "memory", "window_seconds": window, **stats},
            indent=2,
            sort_keys=True,
        )
    )
    return StreamOutcome(
        out_dir, len(topo.flows), topo.sink.scored, wall, stats
    )


def _stats(topo: Topology) -> dict[str, Any]:
    out: dict[str, Any] = {"n_flows": len(topo.flows)}
    for svc in topo.services.values():
        out.update(svc.stats())
    return out
