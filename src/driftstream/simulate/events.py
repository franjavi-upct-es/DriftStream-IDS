# src/driftstream/simulate/events.py
"""Event kinds and their ordering (ARCHITECTURE.md §7.1).

At equal event time the engine processes label releases first, then
policy ticks, then the flow arrival. Labels released at ``t`` are
therefore available before a flow arriving at ``t`` is scored, exactly
like River's delayed evaluation (``tests/integration`` checks parity).
"""

from __future__ import annotations

from enum import IntEnum

__all__ = ["EventKind", "event_key"]


class EventKind(IntEnum):
    """Event kinds; the value is the priority at equal time."""

    LABEL_RELEASE = 0
    POLICY_TICK = 1
    FLOW_ARRIVAL = 2


def event_key(
    time: float, kind: EventKind, seq: int
) -> tuple[float, int, int]:
    """Total order of events: time, then priority, then sequence number."""
    return (time, int(kind), seq)
