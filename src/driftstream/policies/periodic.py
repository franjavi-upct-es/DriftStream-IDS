# src/driftstream/policies/periodic.py
"""Periodic retraining every ``period_seconds`` of event time.

The first retrain happens one period after the first tick, so the retrain
phase is independent of any drift onset (docs/theory.md §5.4). Each
retrain uses the buffered labels of the last ``window_seconds`` (default:
one period).
"""

from __future__ import annotations

from driftstream.core.actions import Action, Retrain
from driftstream.core.interfaces import PolicyContext
from driftstream.policies.base import BasePolicy

__all__ = ["PeriodicPolicy"]


class PeriodicPolicy(BasePolicy):
    """Retrain on a fixed schedule.

    Args:
        period_seconds: Time between retrains, seconds.
        window_seconds: Training window, seconds (default: the period).
        min_labels: Minimum labels in the window to retrain.
    """

    name = "periodic"

    def __init__(
        self,
        period_seconds: float = 3600.0,
        window_seconds: float | None = None,
        min_labels: int = 50,
    ) -> None:
        if period_seconds <= 0:
            raise ValueError("period_seconds must be > 0")
        self.period = float(period_seconds)
        self.window = float(window_seconds or period_seconds)
        self.min_labels = min_labels
        self._next: float | None = None

    def on_tick(self, now: float, ctx: PolicyContext) -> list[Action]:
        """Retrain when the period has elapsed."""
        if self._next is None:
            self._next = now + self.period
            return []
        if now < self._next:
            return []
        while self._next <= now:
            self._next += self.period
        since = now - self.window
        if ctx.labels_since(since) < self.min_labels:
            return []
        return [Retrain(since=since, reason="periodic")]
