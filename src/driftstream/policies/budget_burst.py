# src/driftstream/policies/budget_burst.py
"""ODU + budget burst: query faster after an unsupervised alarm (P1).

On an unsupervised alarm the policy also asks the selector to multiply its
query rate by ``factor`` for ``horizon_seconds``. The burst is financed by
saved tokens only: the long-run budget stays ``B`` and, by the token
bucket, the gain is bounded by ``C / (B * lambda)`` seconds of collection
(docs/theory.md §5.3).
"""

from __future__ import annotations

from driftstream.core.actions import Action, Burst
from driftstream.core.interfaces import PolicyContext
from driftstream.core.types import DriftAlarm
from driftstream.policies.on_detect import OnDetectUnsupervised

__all__ = ["BudgetBurstPolicy"]


class BudgetBurstPolicy(OnDetectUnsupervised):
    """ODU with a query-rate burst after each alarm.

    Args:
        m_min: Post-change labels needed to retrain.
        factor: Query-rate multiplier ``k`` (>= 1).
        horizon_seconds: Burst duration ``H``, seconds.
    """

    name = "budget_burst"

    def __init__(
        self,
        m_min: int = 500,
        factor: float = 5.0,
        horizon_seconds: float = 3600.0,
    ) -> None:
        super().__init__(m_min)
        if factor < 1.0 or horizon_seconds < 0:
            raise ValueError("need factor >= 1 and horizon_seconds >= 0")
        self.factor = factor
        self.horizon = horizon_seconds

    def on_alarm(self, alarm: DriftAlarm, ctx: PolicyContext) -> list[Action]:
        """Start a burst, then behave like ODU."""
        acts = super().on_alarm(alarm, ctx)
        if alarm.kind != "unsupervised":
            return acts
        burst = Burst(self.factor, alarm.detected_at + self.horizon)
        return [burst, *acts]
