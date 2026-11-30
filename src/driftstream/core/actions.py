# src/driftstream/core/actions.py
"""Actions returned by adaptation policies (ARCHITECTURE.md §6.3).

Policies never mutate the system: they return these values and the engine
(or a stream service) applies them, so a policy behaves identically in
both execution modes and can be tested as a pure function.
"""

from __future__ import annotations

from dataclasses import dataclass

from driftstream.core.types import DelayedLabel

__all__ = [
    "Action",
    "Buffer",
    "Burst",
    "GateSpec",
    "LearnOne",
    "ResetDetector",
    "Retrain",
]


@dataclass(frozen=True, slots=True)
class LearnOne:
    """Incremental update of the online learner with one label."""

    label: DelayedLabel


@dataclass(frozen=True, slots=True)
class Buffer:
    """Append one label to the labelled buffer (batch retraining)."""

    label: DelayedLabel


@dataclass(frozen=True, slots=True)
class GateSpec:
    """Promotion-gate parameters (ARCHITECTURE.md §14.3).

    Attributes:
        holdout_fraction: Most recent share of the training labels held
            out for the comparison.
        epsilon_gate: Allowed macro-F1 loss of the candidate.
        fpr_slack: Allowed FPR increase of the candidate.
        min_holdout: Minimum hold-out size; smaller means "defer".
    """

    holdout_fraction: float = 0.2
    epsilon_gate: float = 0.01
    fpr_slack: float = 0.01
    min_holdout: int = 100


@dataclass(frozen=True, slots=True)
class Retrain:
    """Fit a candidate on buffered labels with ``event_time >= since``.

    Attributes:
        since: Event-time origin of the training labels, seconds.
        reason: Why (``"alarm"``, ``"periodic"``).
        gate: Promotion gate; ``None`` promotes the candidate directly.
    """

    since: float
    reason: str = "alarm"
    gate: GateSpec | None = None


@dataclass(frozen=True, slots=True)
class ResetDetector:
    """Reset every drift detector (state and reference windows)."""


@dataclass(frozen=True, slots=True)
class Burst:
    """Raise the query rate by ``factor`` until ``until`` (event time)."""

    factor: float
    until: float


Action = LearnOne | Buffer | Retrain | ResetDetector | Burst
