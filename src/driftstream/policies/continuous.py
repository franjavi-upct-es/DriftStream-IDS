# src/driftstream/policies/continuous.py
"""Continuous learning: every delayed label updates the online learner."""

from __future__ import annotations

from driftstream.core.actions import Action, LearnOne
from driftstream.core.interfaces import PolicyContext
from driftstream.core.types import DelayedLabel
from driftstream.policies.base import BasePolicy

__all__ = ["ContinuousPolicy"]


class ContinuousPolicy(BasePolicy):
    """``LearnOne`` on every released label (online learners only)."""

    name = "continuous"

    def on_label(self, lab: DelayedLabel, ctx: PolicyContext) -> list[Action]:
        """Learn the label.

        Raises:
            ValueError: If the production learner is not online.
        """
        if not ctx.online:
            raise ValueError("continuous policy needs an online learner")
        return [LearnOne(lab)]
