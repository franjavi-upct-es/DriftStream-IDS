# src/driftstream/detectors/ddm.py
"""DDM on the error bits of random-substream labels (Gama et al. 2004).

DDM has no change-point estimate; the detector uses the event time of the
label that raised the first warning of the current warning period, or the
alarm label itself when no warning preceded it.
"""

from __future__ import annotations

from river.drift.binary import DDM

from driftstream.core.types import DelayedLabel, DriftAlarm
from driftstream.detectors.base import LabelDetector

__all__ = ["DDMDetector"]


class DDMDetector(LabelDetector):
    """Supervised drift detector (River ``drift.binary.DDM`` defaults)."""

    name = "ddm"

    def __init__(self) -> None:
        self.reset(float("-inf"))

    def reset(self, now: float) -> None:
        """Start fresh."""
        self._ddm = DDM()
        self._warning_start: float | None = None

    def update_label(self, lab: DelayedLabel) -> DriftAlarm | None:
        """Feed one random-substream error bit."""
        if not self.usable(lab):
            return None
        self._ddm.update(bool(lab.error))
        if self._ddm.warning_detected and self._warning_start is None:
            self._warning_start = lab.event_time
        elif not self._ddm.warning_detected and not self._ddm.drift_detected:
            self._warning_start = None
        if not self._ddm.drift_detected:
            return None
        start = self._warning_start or lab.event_time
        self._warning_start = None
        return DriftAlarm(
            self.name,
            "supervised",
            detected_at=lab.release_time,
            estimated_change_time=start,
            statistic=1.0,
        )
