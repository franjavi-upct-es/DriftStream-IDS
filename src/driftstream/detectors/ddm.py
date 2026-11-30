# src/driftstream/detectors/ddm.py
"""DDM on the error bits of random-substream labels (Gama et al. 2004).

DDM has no change-point estimate of its own. As for ADWIN, the change
time is the maximum-likelihood split of the error bits seen since the last
alarm or reset (:func:`~driftstream.detectors.base.best_split_index`); the
alarm decision itself is River's (``drift.binary.DDM`` defaults).
"""

from __future__ import annotations

from river.drift.binary import DDM

from driftstream.core.types import DelayedLabel, DriftAlarm
from driftstream.detectors.base import LabelDetector, best_split_index

__all__ = ["DDMDetector"]


class DDMDetector(LabelDetector):
    """Supervised drift detector (River ``drift.binary.DDM`` defaults)."""

    name = "ddm"

    def __init__(self) -> None:
        self.reset(float("-inf"))

    def reset(self, now: float) -> None:
        """Start fresh."""
        self._ddm = DDM()
        self._times: list[float] = []
        self._bits: list[int] = []

    def update_label(self, lab: DelayedLabel) -> DriftAlarm | None:
        """Feed one random-substream error bit."""
        if not self.usable(lab):
            return None
        self._ddm.update(bool(lab.error))
        self._times.append(lab.event_time)
        self._bits.append(int(lab.error))
        if not self._ddm.drift_detected:
            return None
        k = best_split_index(self._bits)
        start = self._times[k]
        # River's DDM restarts its statistics after a drift.
        self._times, self._bits = [], []
        return DriftAlarm(
            self.name,
            "supervised",
            detected_at=lab.release_time,
            estimated_change_time=start,
            statistic=1.0,
        )
