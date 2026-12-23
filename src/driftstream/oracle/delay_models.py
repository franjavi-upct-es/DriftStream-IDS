# src/driftstream/oracle/delay_models.py
"""Verification-delay models (ARCHITECTURE.md §3.4).

A delay model draws the time between a flow and the release of its
verified label. ``mean_seconds`` is ``D`` in every case; for the two-tier
model (E8) it is ``D`` of the regular (slow) lane, the factor the
experiment varies, and the fast lane is described by its own fields.
"""

from __future__ import annotations

import math
from typing import Protocol

import numpy as np

__all__ = ["ConstantDelay", "DelayModel", "LogNormalDelay", "TwoTierDelay"]


class DelayModel(Protocol):
    """Draws verification delays, in seconds of event time."""

    mean_seconds: float

    def sample(self, rng: np.random.Generator) -> float:
        """Draw one delay (>= 0)."""
        ...


class ConstantDelay:
    """Every label is released exactly ``D`` seconds after its flow.

    Args:
        mean_seconds: The delay ``D`` (>= 0).
    """

    def __init__(self, mean_seconds: float) -> None:
        if mean_seconds < 0:
            raise ValueError(f"mean_seconds must be >= 0, got {mean_seconds}")
        self.mean_seconds = float(mean_seconds)

    def sample(self, rng: np.random.Generator) -> float:
        """Return ``D`` (the generator is not used)."""
        return self.mean_seconds


class LogNormalDelay:
    """Heavy-tailed delays: ``LogNormal(mu, sigma)`` with mean ``D``.

    ``mu = ln D - sigma**2 / 2`` so that ``E[delta] = D``; the median is
    ``D * exp(-sigma**2 / 2)`` (≈ 0.61 D for sigma = 1).

    Args:
        mean_seconds: Mean delay ``D`` (> 0; 0 means "no delay").
        sigma: Shape parameter (> 0).
    """

    def __init__(self, mean_seconds: float, sigma: float = 1.0) -> None:
        if mean_seconds < 0 or sigma <= 0:
            raise ValueError("need mean_seconds >= 0 and sigma > 0")
        self.mean_seconds = float(mean_seconds)
        self.sigma = float(sigma)
        self.mu = (
            math.log(mean_seconds) - sigma**2 / 2.0
            if mean_seconds > 0
            else 0.0
        )

    def sample(self, rng: np.random.Generator) -> float:
        """Draw one delay."""
        if self.mean_seconds == 0.0:
            return 0.0
        return float(rng.lognormal(self.mu, self.sigma))


class TwoTierDelay:
    """A fast verification lane for a share of the labels (E8, H7).

    Each label independently takes the fast lane with probability
    ``fast_share`` (delay ``fast_seconds``) and the regular lane otherwise
    (delay ``mean_seconds``). The budget is unchanged: the lanes split the
    same queried labels.

    Args:
        mean_seconds: Delay ``D_s`` of the regular lane (>= fast_seconds).
        fast_seconds: Delay ``D_f`` of the fast lane (>= 0).
        fast_share: Share ``phi`` of the labels in the fast lane, in [0, 1].
    """

    def __init__(
        self, mean_seconds: float, fast_seconds: float, fast_share: float
    ) -> None:
        if fast_seconds < 0 or mean_seconds < fast_seconds:
            raise ValueError("need 0 <= fast_seconds <= mean_seconds")
        if not 0.0 <= fast_share <= 1.0:
            raise ValueError(f"fast_share must be in [0, 1], got {fast_share}")
        self.mean_seconds = float(mean_seconds)
        self.fast_seconds = float(fast_seconds)
        self.fast_share = float(fast_share)

    def sample(self, rng: np.random.Generator) -> float:
        """Draw the lane, then return its delay."""
        if rng.random() < self.fast_share:
            return self.fast_seconds
        return self.mean_seconds
