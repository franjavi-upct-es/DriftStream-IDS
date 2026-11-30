# src/driftstream/selection/random_selector.py
"""Random query selection: query with probability ``B`` (unbiased).

The random substream is the only one supervised detectors consume
(ADR-007), because its error rate is an unbiased estimate of the
production error rate (assumption A4 of docs/theory.md).
"""

from __future__ import annotations

import numpy as np

from driftstream.core.types import LabelRequest, Prediction
from driftstream.selection.budget import BurstState, TokenBucket

__all__ = ["RandomRule", "RandomSelector"]


class RandomRule:
    """Random rule on its own bucket (also used inside the hybrid).

    Args:
        bucket: Budget share of this rule.
        rng: Random generator.
    """

    def __init__(self, bucket: TokenBucket, rng: np.random.Generator) -> None:
        self.bucket = bucket
        self.rng = rng

    def decide(
        self, pred: Prediction, multiplier: float
    ) -> LabelRequest | None:
        """Accrue tokens and query with probability ``B * multiplier``."""
        self.bucket.accrue()
        if not self.bucket.can_spend():
            return None
        p = min(1.0, self.bucket.budget * multiplier)
        if p >= 1.0 or self.rng.random() < p:
            self.bucket.try_spend()
            return LabelRequest(
                pred.flow_id,
                pred.event_time,
                pred.score,
                pred.pred,
                "random",
                burst=multiplier >= 1.0,
            )
        return None


class RandomSelector:
    """Budgeted random selection.

    Args:
        budget: Labelling budget ``B``.
        bucket_capacity: Token-bucket capacity ``C``.
        rng: Random generator (``selector`` child seed).
    """

    def __init__(
        self, budget: float, bucket_capacity: float, rng: np.random.Generator
    ) -> None:
        self.rule = RandomRule(TokenBucket(budget, bucket_capacity), rng)
        self.burst = BurstState()

    def decide(self, pred: Prediction, now: float) -> LabelRequest | None:
        """Return a query for this flow, or ``None``."""
        return self.rule.decide(pred, self.burst.multiplier(now))

    def set_burst(self, factor: float, until: float) -> None:
        """Multiply the query rate by ``factor`` until ``until``."""
        self.burst.set(factor, until)

    @property
    def labels_spent(self) -> int:
        """Queries made so far."""
        return self.rule.bucket.spent
