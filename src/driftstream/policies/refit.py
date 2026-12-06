# src/driftstream/policies/refit.py
"""Refit a batch learner every ``n_labels`` released labels.

The schedule of the ``batch_oracle`` reference (``D = 0``, ``B = 1``):
the batch counterpart of the ARF oracle's continuous learning. Each refit
uses the whole label buffer (the latest ``buffer_size`` labels). With
``n_labels = m_min`` no budgeted run can retrain on post-change labels
sooner than the reference does, since an on-detect policy also waits for
``m_min`` labels after the change point.
"""

from __future__ import annotations

import math

from driftstream.core.actions import Action, Retrain
from driftstream.core.interfaces import PolicyContext
from driftstream.core.types import DelayedLabel
from driftstream.policies.base import BasePolicy, label_actions

__all__ = ["RefitEveryPolicy"]


class RefitEveryPolicy(BasePolicy):
    """Buffer every label and refit on the buffer every ``n_labels``.

    Args:
        n_labels: Released labels between refits.
    """

    name = "refit"

    def __init__(self, n_labels: int) -> None:
        if n_labels < 1:
            raise ValueError("n_labels must be >= 1")
        self.n_labels = n_labels
        self._count = 0

    def on_label(self, lab: DelayedLabel, ctx: PolicyContext) -> list[Action]:
        """Buffer the label; refit once ``n_labels`` have arrived."""
        acts = label_actions(lab, ctx)
        self._count += 1
        if self._count >= self.n_labels:
            self._count = 0
            acts.append(Retrain(since=-math.inf, reason="refit"))
        return acts
