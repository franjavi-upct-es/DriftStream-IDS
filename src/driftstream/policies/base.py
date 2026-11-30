# src/driftstream/policies/base.py
"""Shared pieces of adaptation policies.

Policies keep only their own small state (e.g. a pending change time) and
**return actions**; the engine applies them. Every policy buffers released
labels for retraining; policies driving an online learner also pass each
label to it (``LearnOne``), so an ARF keeps adapting between alarms.
"""

from __future__ import annotations

from driftstream.core.actions import Action, Buffer, LearnOne
from driftstream.core.interfaces import PolicyContext
from driftstream.core.types import DelayedLabel, DriftAlarm

__all__ = ["BasePolicy", "NullPolicy", "label_actions"]


def label_actions(lab: DelayedLabel, ctx: PolicyContext) -> list[Action]:
    """Buffer the label, and learn it if the learner is online."""
    acts: list[Action] = [Buffer(lab)]
    if ctx.online:
        acts.append(LearnOne(lab))
    return acts


class BasePolicy:
    """Default: buffer (and learn) labels, ignore ticks and alarms."""

    name = "base"

    def on_tick(self, now: float, ctx: PolicyContext) -> list[Action]:
        """No periodic behaviour."""
        return []

    def on_alarm(self, alarm: DriftAlarm, ctx: PolicyContext) -> list[Action]:
        """Ignore alarms."""
        return []

    def on_label(self, lab: DelayedLabel, ctx: PolicyContext) -> list[Action]:
        """Buffer, and learn if online."""
        return label_actions(lab, ctx)


class NullPolicy(BasePolicy):
    """No adaptation at all (the ``static`` reference learner)."""

    name = "none"

    def on_label(self, lab: DelayedLabel, ctx: PolicyContext) -> list[Action]:
        """Labels are ignored."""
        return []
