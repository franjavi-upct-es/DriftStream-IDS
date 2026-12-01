# src/driftstream/deploy/drift_monitor_service.py
"""Drift-monitor service: the simulator's detectors on the stream.

* ``flows.scored`` → unsupervised detectors (scores, or features looked
  up in storage for the MMD detector);
* ``labels.delayed`` → supervised detectors (error bits of released
  labels);
* ``reset`` actions of ``control.commands`` → reset at the command's time;
* ``model.updates`` promotions → reset when the new version **starts
  scoring** (first score of that version), which is when the simulator
  resets: right after a promotion every later flow is scored by the new
  model.

Alarms go to ``drift.events``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from driftstream.core.interfaces import DriftDetector
from driftstream.core.types import DriftAlarm, Features
from driftstream.deploy.schemas import (
    ControlCommand,
    FlowScored,
    LabelMsg,
    ModelUpdate,
    ResetCmd,
    alarm_to_msg,
    label_from_msg,
    prediction_from_msg,
)
from driftstream.deploy.service import BaseService, Output
from driftstream.deploy.topics import (
    COMMANDS,
    DRIFT,
    FLOWS_SCORED,
    LABELS_DELAYED,
    MODEL_UPDATES,
)

__all__ = ["DriftMonitorService"]


class DriftMonitorService(BaseService):
    """Feed detectors and publish their alarms.

    Args:
        detectors: Detectors of the run (possibly none).
        features: ``flow_id`` → features (no labels), from storage.
    """

    name = "drift-monitor"
    inputs = (FLOWS_SCORED, LABELS_DELAYED, COMMANDS, MODEL_UPDATES)
    static_attrs = ("features",)

    def __init__(
        self,
        detectors: Sequence[DriftDetector],
        features: Mapping[int, Features],
    ) -> None:
        self.detectors = list(detectors)
        self.features = features
        unsup = [d for d in self.detectors if d.kind == "unsupervised"]
        self._feat = [d for d in unsup if getattr(d, "uses_features", False)]
        self._pred = [d for d in unsup if d not in self._feat]
        self._sup = [d for d in self.detectors if d.kind == "supervised"]
        self.seq = 0
        self.pending_reset: int | None = None
        self.resets = 0

    def stats(self) -> dict[str, Any]:
        """Alarms and resets."""
        return {"alarms": self.seq, "detector_resets": self.resets}

    def _emit(self, alarm: DriftAlarm | None) -> list[Output]:
        if alarm is None:
            return []
        self.seq += 1
        return [(DRIFT, alarm_to_msg(alarm, self.seq))]

    def _reset(self, now: float) -> None:
        for det in self.detectors:
            det.reset(now)
        self.resets += 1

    def handle(self, topic: str, msg: Any) -> list[Output]:
        """Route the message to the matching detectors."""
        if not self.detectors:
            return []
        if topic == FLOWS_SCORED:
            assert isinstance(msg, FlowScored)
            if (
                self.pending_reset is not None
                and msg.model_version >= self.pending_reset
            ):
                self._reset(msg.event_time)
                self.pending_reset = None
            out: list[Output] = []
            pred = prediction_from_msg(msg)
            for det in self._pred:
                out.extend(self._emit(det.update_prediction(pred)))
            if self._feat:
                x = self.features[msg.flow_id]
                for det in self._feat:
                    alarm = det.update_features(x, msg.event_time)  # type: ignore[attr-defined]
                    out.extend(self._emit(alarm))
            return out
        if topic == LABELS_DELAYED:
            if not isinstance(msg, LabelMsg) or not self._sup:
                return []
            lab = label_from_msg(msg, self.features[msg.flow_id])
            out = []
            for det in self._sup:
                out.extend(self._emit(det.update_label(lab)))
            return out
        if topic == COMMANDS:
            assert isinstance(msg, ControlCommand)
            if any(isinstance(a, ResetCmd) for a in msg.actions):
                self._reset(msg.now)
            return []
        assert isinstance(msg, ModelUpdate)
        if msg.kind == "promotion":
            self.pending_reset = max(self.pending_reset or 0, msg.version)
        return []
