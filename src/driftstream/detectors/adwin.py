# src/driftstream/detectors/adwin.py
"""ADWIN on the error bits of random-substream labels (supervised).

Uses River's ``drift.ADWIN`` unchanged, so ``theory.adwin_replay``
predicts its behaviour exactly (same cut rule, buckets and clock). The
change-time estimate is the event time of the oldest label left in the
window after the cut, i.e. the start of the post-change sub-window.
"""

from __future__ import annotations

from river import drift

from driftstream.core.types import DelayedLabel, DriftAlarm
from driftstream.detectors.base import LabelDetector

__all__ = ["ADWINDetector"]


class ADWINDetector(LabelDetector):
    """Supervised drift detector.

    Args:
        delta: ADWIN confidence parameter.
        clock: Updates between change checks.
        max_buckets: Buckets per size before merging.
        min_window_length: Minimum sub-window length.
        grace_period: Minimum width before any check.
    """

    name = "adwin"

    def __init__(
        self,
        delta: float = 0.002,
        clock: int = 32,
        max_buckets: int = 5,
        min_window_length: int = 5,
        grace_period: int = 10,
    ) -> None:
        self.params = {
            "delta": delta,
            "clock": clock,
            "max_buckets": max_buckets,
            "min_window_length": min_window_length,
            "grace_period": grace_period,
        }
        self.reset(float("-inf"))

    def reset(self, now: float) -> None:
        """Start a fresh window."""
        p = self.params
        self._adwin = drift.ADWIN(
            delta=p["delta"],
            clock=int(p["clock"]),
            max_buckets=int(p["max_buckets"]),
            min_window_length=int(p["min_window_length"]),
            grace_period=int(p["grace_period"]),
        )
        self._times: list[float] = []
        self.n_updates = 0

    def update_label(self, lab: DelayedLabel) -> DriftAlarm | None:
        """Feed one random-substream error bit."""
        if not self.usable(lab):
            return None
        if self._adwin.drift_detected:
            self._times = []  # River resets its window on this update
        self._adwin.update(lab.error)
        self._times.append(lab.event_time)
        self.n_updates += 1
        if not self._adwin.drift_detected:
            return None
        width = max(1, int(self._adwin.width))
        start = (
            self._times[-width] if width <= len(self._times) else self._times[0]
        )
        return DriftAlarm(
            self.name,
            "supervised",
            detected_at=lab.release_time,
            estimated_change_time=start,
            statistic=float(self._adwin.estimation),
        )
