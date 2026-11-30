# src/driftstream/detectors/base.py
"""Shared behaviour of drift detectors.

Supervised detectors consume only labels of the **random** substream
(ADR-007): uncertainty labels sit near the decision boundary and would
bias the error estimate. Unsupervised detectors ignore labels.

Change-time estimates (OD-2 of the pre-registration, decided in T3.6):
every detector reports the event time of the **oldest observation in the
window that triggered the alarm** (ADWIN: the post-cut window; KS/MMD:
the test window at the first rejection of the alarm's run). Retraining
policies use labels of flows from that time on.
"""

from __future__ import annotations

from typing import Literal

from driftstream.core.types import DelayedLabel, DriftAlarm, Prediction

__all__ = ["LabelDetector", "PredictionDetector"]


class LabelDetector:
    """Base for supervised detectors (no-ops on predictions)."""

    kind: Literal["supervised", "unsupervised"] = "supervised"

    def update_prediction(self, pred: Prediction) -> DriftAlarm | None:
        """Supervised detectors ignore predictions."""
        return None

    @staticmethod
    def usable(lab: DelayedLabel) -> bool:
        """Only random-substream labels feed supervised detectors."""
        return lab.reason == "random"


class PredictionDetector:
    """Base for unsupervised detectors (no-ops on labels)."""

    kind: Literal["supervised", "unsupervised"] = "unsupervised"

    def update_label(self, lab: DelayedLabel) -> DriftAlarm | None:
        """Unsupervised detectors ignore labels."""
        return None
