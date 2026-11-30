# src/driftstream/core/interfaces.py
"""Component protocols (ARCHITECTURE.md §6.2).

Every component of the simulator and of the stream services implements
one of these protocols. Implementations live in their own sub-packages,
which import only :mod:`driftstream.core` (import-linter contract
``components-independent``).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

from driftstream.core.actions import Action
from driftstream.core.types import (
    DelayedLabel,
    DriftAlarm,
    Features,
    Flow,
    LabelRequest,
    Prediction,
)

__all__ = [
    "AdaptationPolicy",
    "DriftDetector",
    "Evaluator",
    "LabelOracle",
    "Learner",
    "PolicyContext",
    "QuerySelector",
]


@runtime_checkable
class Learner(Protocol):
    """A model that scores flows and learns from labels."""

    name: str
    online: bool

    def predict_proba_one(self, x: Features) -> float:
        """Return the attack score of one flow, in [0, 1]."""
        ...

    def learn_one(self, x: Features, y: int) -> None:
        """Update with one labelled flow (no-op for batch learners)."""
        ...

    def fit_batch(self, xs: Sequence[Features], ys: Sequence[int]) -> None:
        """Fit from scratch on a batch of labelled flows."""
        ...

    def snapshot(self) -> bytes:
        """Serialise the model (for the registry)."""
        ...


@runtime_checkable
class QuerySelector(Protocol):
    """Decides which flows to send to the analyst, within the budget."""

    def decide(self, pred: Prediction, now: float) -> LabelRequest | None:
        """Return a query for this flow, or ``None``."""
        ...

    def set_burst(self, factor: float, until: float) -> None:
        """Multiply the query rate by ``factor`` until ``until``."""
        ...

    @property
    def labels_spent(self) -> int:
        """Queries made so far."""
        ...


@runtime_checkable
class LabelOracle(Protocol):
    """Holds queried labels and releases them after the delay."""

    def request(self, req: LabelRequest, flow: Flow) -> None:
        """Register a query for ``flow``."""
        ...

    def next_release_time(self) -> float | None:
        """Event time of the next release, or ``None``."""
        ...

    def release_until(self, now: float) -> list[DelayedLabel]:
        """Pop every label with ``release_time <= now``, in time order."""
        ...


@runtime_checkable
class DriftDetector(Protocol):
    """Supervised (labels) or unsupervised (predictions) drift detector."""

    name: str
    kind: Literal["supervised", "unsupervised"]

    def update_prediction(self, pred: Prediction) -> DriftAlarm | None:
        """Observe one prediction (unsupervised detectors)."""
        ...

    def update_label(self, lab: DelayedLabel) -> DriftAlarm | None:
        """Observe one delayed label (supervised detectors)."""
        ...

    def reset(self, now: float) -> None:
        """Forget state and re-capture references from ``now`` on."""
        ...


@dataclass(frozen=True, slots=True)
class PolicyContext:
    """Read-only view of the system a policy may base decisions on.

    Attributes:
        now: Current event time, seconds.
        online: Whether the production learner learns incrementally.
        model_version: Version of the production model.
        labels_since: Number of buffered labels with ``event_time >= t``.
    """

    now: float
    online: bool
    model_version: int
    labels_since: Callable[[float], int]


@runtime_checkable
class AdaptationPolicy(Protocol):
    """Turns ticks, alarms and labels into actions."""

    def on_tick(self, now: float, ctx: PolicyContext) -> list[Action]:
        """Called every ``tick_seconds`` of event time."""
        ...

    def on_alarm(self, alarm: DriftAlarm, ctx: PolicyContext) -> list[Action]:
        """Called for every detector alarm."""
        ...

    def on_label(self, lab: DelayedLabel, ctx: PolicyContext) -> list[Action]:
        """Called for every released label."""
        ...


@runtime_checkable
class Evaluator(Protocol):
    """Measures the system with immediate, complete ground truth."""

    def record(self, flow: Flow, pred: Prediction) -> None:
        """Record one scored flow (reads ``flow.y`` under the guard)."""
        ...

    def record_event(
        self, kind: str, t: float, payload: dict[str, Any]
    ) -> None:
        """Record a system event (alarm, promotion, burst, ...)."""
        ...
