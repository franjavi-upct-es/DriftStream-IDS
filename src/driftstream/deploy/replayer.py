# src/driftstream/deploy/replayer.py
"""Replayer: processed Parquet → ``flows.raw`` + ``sim.clock`` (T5.3).

Flows are emitted in event-time order with their labels stripped
(``FlowRaw`` has no ``y``/``family`` field, ADR-010). Before a flow at
``t`` the replayer emits a clock tick at ``t`` whenever the clock has
fallen ``clock_seconds`` behind (``0``: before every flow), so the oracle
can release labels up to ``t`` before that flow is scored, as the
simulator does. After the last flow it emits a final tick carrying the
number of flows.

Pacing (``Pacer``) maps event time to wall time with the replay speed.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from driftstream.core.types import Flow
from driftstream.deploy.clock import Pacer, wall_ms
from driftstream.deploy.schemas import ClockTick, FlowRaw
from driftstream.deploy.service import Output
from driftstream.deploy.topics import CLOCK, FLOWS_RAW

__all__ = ["Replayer"]


class Replayer:
    """Turn a flow iterator into ordered stream messages.

    Args:
        flows: Flows in event-time order.
        dataset: Dataset name written into every message.
        clock_seconds: Maximum event-time gap between clock ticks.
        pacer: Wall-time pacing (``None``: no pacing).
    """

    def __init__(
        self,
        flows: Iterable[Flow],
        *,
        dataset: str,
        clock_seconds: float = 1.0,
        pacer: Pacer | None = None,
    ) -> None:
        if clock_seconds < 0:
            raise ValueError("clock_seconds must be >= 0")
        self.flows = flows
        self.dataset = dataset
        self.clock_seconds = clock_seconds
        self.pacer = pacer
        self.n_flows = 0
        self.seq = 0
        self.last_time = float("-inf")

    def _tick(self, t: float, *, final: bool = False) -> Output:
        self.seq += 1
        msg = ClockTick(
            seq=self.seq,
            event_time=t,
            wall_ms=wall_ms(),
            final=final,
            n_flows=self.n_flows if final else None,
        )
        return (CLOCK, msg)

    def messages(self) -> Iterator[Output]:
        """Yield clock ticks and flows in event-time order, then the end.

        Raises:
            ValueError: If the flows are not in event-time order.
        """
        clock = float("-inf")
        for flow in self.flows:
            t = flow.event_time
            if t < self.last_time:
                raise ValueError("flows must be in event-time order")
            if self.pacer is not None:
                self.pacer.wait(t)
            if t > clock and (
                self.clock_seconds == 0
                or clock == float("-inf")
                or t - clock >= self.clock_seconds
            ):
                clock = t
                yield self._tick(t)
            self.last_time = t
            self.n_flows += 1
            yield (
                FLOWS_RAW,
                FlowRaw(
                    flow_id=flow.flow_id,
                    event_time=t,
                    dataset=self.dataset,
                    features=dict(flow.x),
                    emitted_wall_ms=wall_ms(),
                ),
            )
        end = self.last_time if self.n_flows else 0.0
        yield self._tick(end, final=True)
