# src/driftstream/data/slicing.py
"""Event-time slices of the streaming phase (E5, ARCHITECTURE.md §11.7).

A slice keeps the warm-up as configured and streams only the flows whose
event time falls in ``[start, end)``. It is given either as absolute UTC
times (``{start: "2017-07-05T09:00:00Z", end: "..."}``) or as a length
from the start of the streaming phase (``{days: 30}``; ``start`` may be
combined with ``days`` or ``hours``). The simulator and the stream mode
apply the same slice, so their predictions can be paired flow by flow.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import pandas as pd

from driftstream.core.errors import ConfigError
from driftstream.core.types import Flow

__all__ = ["SliceSpec", "slice_flows"]

_DAY = 86_400.0
_HOUR = 3_600.0


def _epoch(value: Any) -> float:
    ts = pd.Timestamp(value)
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    return float(ts.timestamp())


@dataclass(frozen=True, slots=True)
class SliceSpec:
    """A slice of the streaming phase.

    Attributes:
        start: Absolute start, epoch seconds (``None``: stream start).
        end: Absolute end, exclusive (``None``: from ``length``).
        length: Seconds after the start (``None``: until ``end``).
    """

    start: float | None
    end: float | None
    length: float | None

    @classmethod
    def from_config(cls, node: Mapping[str, Any] | None) -> SliceSpec | None:
        """Parse the ``slice`` node (``None`` or empty: no slice).

        Raises:
            ConfigError: If the slice has no end and no length, or both.
        """
        if not node:
            return None
        start = _epoch(node["start"]) if node.get("start") else None
        end = _epoch(node["end"]) if node.get("end") else None
        length = None
        if node.get("days") is not None:
            length = float(node["days"]) * _DAY
        elif node.get("hours") is not None:
            length = float(node["hours"]) * _HOUR
        if (end is None) == (length is None):
            raise ConfigError("slice needs exactly one of end or days/hours")
        if end is not None and start is not None and end <= start:
            raise ConfigError("slice end must be after its start")
        return cls(start, end, length)

    def window(self, stream_start: float) -> tuple[float, float]:
        """``[lo, hi)`` in epoch seconds for a stream starting there."""
        lo = self.start if self.start is not None else stream_start
        hi = self.end if self.end is not None else lo + float(self.length or 0)
        return lo, hi


def slice_flows(flows: Iterable[Flow], lo: float, hi: float) -> Iterator[Flow]:
    """Flows with ``lo <= event_time < hi`` (input in event-time order)."""
    for flow in flows:
        if flow.event_time >= hi:
            return
        if flow.event_time >= lo:
            yield flow
