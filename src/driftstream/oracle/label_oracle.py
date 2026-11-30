# src/driftstream/oracle/label_oracle.py
"""Heap-based delayed label release (the analyst model).

One of the only two places allowed to read ground truth (the other is
the evaluator): it reads ``flow.y`` under ``allow_labels("oracle")`` when
a query is registered and releases a :class:`DelayedLabel` once the event
time reaches ``event_time + delay``. Labels with equal release times are
released in query order (FIFO), so releases are deterministic.
"""

from __future__ import annotations

import heapq

import numpy as np

from driftstream.core.guards import allow_labels
from driftstream.core.types import DelayedLabel, Flow, LabelRequest
from driftstream.oracle.delay_models import DelayModel

__all__ = ["LabelOracle"]


class LabelOracle:
    """Holds queried labels until their release time.

    Args:
        delay: Delay model.
        rng: Random generator (``oracle_delay`` child seed).
    """

    def __init__(self, delay: DelayModel, rng: np.random.Generator) -> None:
        self.delay = delay
        self.rng = rng
        self._heap: list[tuple[float, int, DelayedLabel]] = []
        self._seq = 0
        self.requested = 0
        self.released = 0

    def request(self, req: LabelRequest, flow: Flow) -> None:
        """Register a query; its label is released after the delay."""
        if req.flow_id != flow.flow_id:
            raise ValueError("request and flow do not match")
        with allow_labels("oracle"):
            y = flow.y
        release = flow.event_time + self.delay.sample(self.rng)
        lab = DelayedLabel(
            flow.flow_id,
            flow.event_time,
            release,
            flow.x,
            int(y),
            req.pred,
            req.score,
            req.reason,
        )
        heapq.heappush(self._heap, (release, self._seq, lab))
        self._seq += 1
        self.requested += 1

    def next_release_time(self) -> float | None:
        """Event time of the next release, or ``None``."""
        return self._heap[0][0] if self._heap else None

    def release_until(self, now: float) -> list[DelayedLabel]:
        """Pop every label with ``release_time <= now``, in release order."""
        out = []
        while self._heap and self._heap[0][0] <= now:
            out.append(heapq.heappop(self._heap)[2])
        self.released += len(out)
        return out

    @property
    def pending(self) -> int:
        """Labels queried but not yet released."""
        return len(self._heap)
