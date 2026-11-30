# src/driftstream/oracle/delay_models.py
"""Verification-delay models (ARCHITECTURE.md §3.4).

A delay model draws the time between a flow and the release of its
verified label. ``mean_seconds`` is ``D`` in every case.
"""

from __future__ import annotations

import math
from typing import Protocol

import numpy as np

__all__ = ["ConstantDelay", "DelayModel", "LogNormalDelay"]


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
            math.log(mean_seconds) - sigma**2 / 2.0 if mean_seconds > 0 else 0.0
        )

    def sample(self, rng: np.random.Generator) -> float:
        """Draw one delay."""
        if self.mean_seconds == 0.0:
            return 0.0
        return float(rng.lognormal(self.mu, self.sigma))
