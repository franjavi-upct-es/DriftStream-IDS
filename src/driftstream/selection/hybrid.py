# src/driftstream/selection/hybrid.py
"""Hybrid selection: share ``rho`` random, ``1 - rho`` uncertainty.

The budget is split into two token buckets, ``rho * B`` (capacity
``rho * C``) and ``(1 - rho) * B`` (capacity ``(1 - rho) * C``). The
random substream therefore arrives at exactly ``rho * B * lambda`` labels
per second, as the theory assumes for supervised detection (A4), and the
total still satisfies ``queries <= B * i + C`` for every prefix.
"""

from __future__ import annotations

import numpy as np

from driftstream.core.types import LabelRequest, Prediction
from driftstream.selection.budget import BurstState, TokenBucket
from driftstream.selection.random_selector import RandomRule
from driftstream.selection.uncertainty import UncertaintyRule

__all__ = ["HybridSelector"]


class HybridSelector:
    """Random + variable-uncertainty selection on split budgets.

    Args:
        budget: Total labelling budget ``B``.
        bucket_capacity: Total token-bucket capacity ``C``.
        rng: Random generator (``selector`` child seed).
        rho: Random share of the budget, in [0, 1].
        threshold: Decision threshold of the scores.
    """

    def __init__(
        self,
        budget: float,
        bucket_capacity: float,
        rng: np.random.Generator,
        rho: float = 0.5,
        threshold: float = 0.5,
    ) -> None:
        if not 0.0 <= rho <= 1.0:
            raise ValueError(f"rho must be in [0, 1], got {rho}")
        self.rho = rho
        self.random = RandomRule(
            TokenBucket(rho * budget, rho * bucket_capacity), rng
        )
        self.uncertainty = UncertaintyRule(
            TokenBucket((1 - rho) * budget, (1 - rho) * bucket_capacity),
            rng,
            threshold=threshold,
        )
        self.burst = BurstState()

    def decide(self, pred: Prediction, now: float) -> LabelRequest | None:
        """Random rule first; the uncertainty rule if it did not query."""
        mult = self.burst.multiplier(now)
        req = self.random.decide(pred, mult)
        unc = self.uncertainty.decide(pred, mult) if req is None else None
        if req is not None:
            # The uncertainty bucket still earns its allowance.
            self.uncertainty.bucket.accrue()
        return req if req is not None else unc

    def set_burst(self, factor: float, until: float) -> None:
        """Raise both rules' query rate until ``until``."""
        self.burst.set(factor, until)

    @property
    def labels_spent(self) -> int:
        """Queries made so far (both rules)."""
        return self.random.bucket.spent + self.uncertainty.bucket.spent
