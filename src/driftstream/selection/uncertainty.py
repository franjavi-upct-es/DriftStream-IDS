# src/driftstream/selection/uncertainty.py
"""Variable-uncertainty selection with randomisation (Žliobaitė et al. 2014).

A flow is queried when its margin ``|score - threshold|`` is below an
adaptive bound ``u`` multiplied by a random factor ``eta ~ N(1, delta)``
(the randomisation keeps some queries away from the boundary, so the
learner still sees changes far from it). After a query ``u`` shrinks by
the step ``s``; after a refusal it grows. As in the original algorithm,
``u`` is only updated when the budget allows a query, so the bound does
not drift upwards while the bucket is empty.

Uncertainty labels are biased towards the decision boundary: they never
feed supervised detectors (ADR-007, hypothesis H5).
"""

from __future__ import annotations

import numpy as np

from driftstream.core.types import LabelRequest, Prediction
from driftstream.selection.budget import BurstState, TokenBucket

__all__ = ["UncertaintyRule", "UncertaintySelector"]


class UncertaintyRule:
    """Variable-uncertainty rule on its own bucket.

    Args:
        bucket: Budget share of this rule.
        rng: Random generator.
        threshold: Decision threshold of the scores.
        step: Adaptation step ``s`` of the bound.
        delta: Standard deviation of the randomisation factor.
        initial_bound: Starting bound ``u`` on the margin.
    """

    def __init__(
        self,
        bucket: TokenBucket,
        rng: np.random.Generator,
        *,
        threshold: float = 0.5,
        step: float = 0.01,
        delta: float = 1.0,
        initial_bound: float = 0.1,
    ) -> None:
        if not 0.0 < step < 1.0:
            raise ValueError("step must be in (0, 1)")
        self.bucket = bucket
        self.rng = rng
        self.threshold = threshold
        self.step = step
        self.delta = delta
        self.bound = initial_bound

    def decide(
        self, pred: Prediction, multiplier: float
    ) -> LabelRequest | None:
        """Accrue tokens and query if the flow is uncertain enough."""
        self.bucket.accrue()
        if not self.bucket.can_spend():
            return None
        margin = abs(pred.score - self.threshold)
        eta = self.rng.normal(1.0, self.delta)
        if margin < self.bound * eta * multiplier:
            self.bound = max(1e-6, self.bound * (1.0 - self.step))
            self.bucket.try_spend()
            return LabelRequest(
                pred.flow_id,
                pred.event_time,
                pred.score,
                pred.pred,
                "uncertainty",
                burst=multiplier > 1.0,
            )
        self.bound = min(0.5, self.bound * (1.0 + self.step))
        return None


class UncertaintySelector:
    """Budgeted variable-uncertainty selection.

    Args:
        budget: Labelling budget ``B``.
        bucket_capacity: Token-bucket capacity ``C``.
        rng: Random generator (``selector`` child seed).
        threshold: Decision threshold of the scores.
    """

    def __init__(
        self,
        budget: float,
        bucket_capacity: float,
        rng: np.random.Generator,
        threshold: float = 0.5,
    ) -> None:
        self.rule = UncertaintyRule(
            TokenBucket(budget, bucket_capacity), rng, threshold=threshold
        )
        self.burst = BurstState()

    def decide(self, pred: Prediction, now: float) -> LabelRequest | None:
        """Return a query for this flow, or ``None``."""
        return self.rule.decide(pred, self.burst.multiplier(now))

    def set_burst(self, factor: float, until: float) -> None:
        """Multiply the selection bound by ``factor`` until ``until``."""
        self.burst.set(factor, until)

    @property
    def labels_spent(self) -> int:
        """Queries made so far."""
        return self.rule.bucket.spent
