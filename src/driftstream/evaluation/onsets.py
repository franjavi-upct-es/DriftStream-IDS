# src/driftstream/evaluation/onsets.py
"""Detection delay, detection rate and false alarms (ARCHITECTURE §10.2).

An onset ``t0`` is detected by the first alarm in ``[t0, t0 + H)``, where
``H`` ends at the next onset or after ``h_cap`` seconds, whichever comes
first; without such an alarm the delay is right-censored at ``H``. Alarms
in no onset window are false alarms, reported per 24 h of event time.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

__all__ = ["DetectionResult", "OnsetDetection", "match_alarms"]

_DAY = 86_400.0


@dataclass(frozen=True, slots=True)
class OnsetDetection:
    """Outcome for one onset.

    Attributes:
        name: Onset name (family).
        t0: Onset time, seconds.
        detected: Whether an alarm fell in the window.
        delay: Delay, or the censoring time if not detected, seconds.
    """

    name: str
    t0: float
    detected: bool
    delay: float


@dataclass(frozen=True, slots=True)
class DetectionResult:
    """Detection summary of one run.

    Attributes:
        onsets: Per-onset outcomes.
        false_alarms: Alarms outside every onset window.
        false_alarms_per_day: False alarms per 24 h of event time.
    """

    onsets: tuple[OnsetDetection, ...]
    false_alarms: int
    false_alarms_per_day: float

    @property
    def detection_rate(self) -> float:
        """Share of onsets detected (NaN without onsets)."""
        if not self.onsets:
            return float("nan")
        return float(np.mean([o.detected for o in self.onsets]))


def match_alarms(
    alarms: Sequence[float],
    onsets: Sequence[tuple[str, float]],
    *,
    stream_start: float,
    stream_end: float,
    h_cap: float,
) -> DetectionResult:
    """Match alarm times to onsets.

    Args:
        alarms: Alarm event times, seconds.
        onsets: ``(name, t0)`` pairs.
        stream_start: First event time of the streaming phase.
        stream_end: Last event time of the streaming phase.
        h_cap: Maximum matching horizon after an onset, seconds.

    Returns:
        Per-onset delays and the false-alarm rate.
    """
    if h_cap <= 0:
        raise ValueError("h_cap must be > 0")
    times = np.sort(np.asarray(alarms, dtype=float))
    ordered = sorted(onsets, key=lambda o: o[1])
    used = np.zeros(times.size, dtype=bool)
    results = []
    for i, (name, t0) in enumerate(ordered):
        nxt = ordered[i + 1][1] if i + 1 < len(ordered) else np.inf
        end = min(t0 + h_cap, nxt, stream_end)
        inside = np.flatnonzero((times >= t0) & (times < end))
        used[inside] = True
        if inside.size:
            results.append(
                OnsetDetection(name, t0, True, float(times[inside[0]] - t0))
            )
        else:
            results.append(OnsetDetection(name, t0, False, float(end - t0)))
    false = int((~used).sum())
    span = max(stream_end - stream_start, 1e-9)
    return DetectionResult(tuple(results), false, false * _DAY / span)
