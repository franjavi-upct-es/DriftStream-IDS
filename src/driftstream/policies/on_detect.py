# src/driftstream/policies/on_detect.py
"""Retrain on alarm: supervised (ODS) and unsupervised (ODU) variants.

After an alarm the policy marks ``t_hat`` = the detector's change-time
estimate and asks for a retrain as soon as ``m_min`` buffered labels with
``event_time >= t_hat`` exist (checked on every label and tick). A later
alarm moves ``t_hat`` forward. In the model of docs/theory.md §5.1 this is
the ``CHANGE_POINT`` label origin.
"""

from __future__ import annotations

from driftstream.core.actions import Action, Retrain
from driftstream.core.interfaces import PolicyContext
from driftstream.core.types import DelayedLabel, DriftAlarm
from driftstream.policies.base import BasePolicy, label_actions

__all__ = ["OnDetectPolicy", "OnDetectSupervised", "OnDetectUnsupervised"]


class OnDetectPolicy(BasePolicy):
    """Retrain once enough post-change labels exist.

    Args:
        m_min: Labels with ``event_time >= t_hat`` needed to retrain.
        kind: Which alarms to react to (``None``: all).
    """

    name = "on_detect"
    kind: str | None = None

    def __init__(self, m_min: int = 500) -> None:
        if m_min < 1:
            raise ValueError("m_min must be >= 1")
        self.m_min = m_min
        self.pending_since: float | None = None

    def _ready(self, ctx: PolicyContext) -> list[Action]:
        if self.pending_since is None:
            return []
        if ctx.labels_since(self.pending_since) < self.m_min:
            return []
        since, self.pending_since = self.pending_since, None
        return [self._retrain(since)]

    def _retrain(self, since: float) -> Retrain:
        return Retrain(since=since, reason="alarm")

    def on_alarm(self, alarm: DriftAlarm, ctx: PolicyContext) -> list[Action]:
        """Mark the change time (react only to alarms of ``kind``)."""
        if self.kind is not None and alarm.kind != self.kind:
            return []
        t = alarm.estimated_change_time
        self.pending_since = (
            t if self.pending_since is None else max(self.pending_since, t)
        )
        return self._ready(ctx)

    def on_label(self, lab: DelayedLabel, ctx: PolicyContext) -> list[Action]:
        """Buffer/learn the label, then retrain if ready."""
        return label_actions(lab, ctx) + self._ready(ctx)

    def on_tick(self, now: float, ctx: PolicyContext) -> list[Action]:
        """Retrain if ready."""
        return self._ready(ctx)


class OnDetectSupervised(OnDetectPolicy):
    """ODS: react to supervised (label-driven) alarms."""

    name = "on_detect_sup"
    kind = "supervised"


class OnDetectUnsupervised(OnDetectPolicy):
    """ODU: react to unsupervised (label-free) alarms."""

    name = "on_detect_unsup"
    kind = "unsupervised"
