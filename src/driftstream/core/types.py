# src/driftstream/core/types.py
"""Domain types exchanged by every component (ARCHITECTURE.md §6.1).

All times are epoch seconds (UTC) of **event time**. ``Flow`` hides its
ground truth behind the runtime guard of :mod:`driftstream.core.guards`;
every other type is a frozen, slotted dataclass.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from driftstream.core.guards import check_label_access

__all__ = [
    "DelayedLabel",
    "DriftAlarm",
    "FeatureValue",
    "Features",
    "Flow",
    "LabelRequest",
    "Prediction",
    "QueryReason",
]

FeatureValue = float | str
Features = dict[str, FeatureValue]
QueryReason = Literal["random", "uncertainty"]


class Flow:
    """One flow of the stream.

    ``y`` and ``family`` are ground truth: reading them outside an
    ``allow_labels`` block raises
    :class:`~driftstream.core.errors.LabelLeakError`.

    Args:
        flow_id: Dataset-unique id (dense, time order).
        event_time: Epoch seconds, UTC.
        x: Feature mapping (River's input format).
        y: Ground truth, 0 benign / 1 attack.
        family: Attack family (``"BENIGN"`` for benign).
    """

    __slots__ = ("_family", "_y", "event_time", "flow_id", "x")

    def __init__(
        self, flow_id: int, event_time: float, x: Features, y: int, family: str
    ) -> None:
        self.flow_id = flow_id
        self.event_time = event_time
        self.x = x
        self._y = y
        self._family = family

    @property
    def y(self) -> int:
        """Ground truth (guarded)."""
        check_label_access("y")
        return self._y

    @property
    def family(self) -> str:
        """Attack family (guarded: it reveals the label)."""
        check_label_access("family")
        return self._family

    def __repr__(self) -> str:
        return f"Flow(flow_id={self.flow_id}, event_time={self.event_time})"


@dataclass(frozen=True, slots=True)
class Prediction:
    """The production model's output for one flow.

    Attributes:
        flow_id: Flow id.
        event_time: Event time of the flow, seconds.
        score: Attack score in [0, 1].
        pred: Decision ``score >= threshold``.
        model_version: Version of the model that scored the flow.
    """

    flow_id: int
    event_time: float
    score: float
    pred: int
    model_version: int


@dataclass(frozen=True, slots=True)
class LabelRequest:
    """A query sent to the analyst (the label oracle).

    Attributes:
        flow_id: Flow id.
        event_time: Event time of the flow, seconds.
        score: Score when the query was made.
        pred: Decision when the query was made.
        reason: Selection rule that asked (``random`` feeds supervised
            detectors, ADR-007).
        burst: Whether a budget burst was active.
    """

    flow_id: int
    event_time: float
    score: float
    pred: int
    reason: QueryReason
    burst: bool = False


@dataclass(frozen=True, slots=True)
class DelayedLabel:
    """A verified label, visible from ``release_time`` on.

    Attributes:
        flow_id: Flow id.
        event_time: Event time of the flow, seconds.
        release_time: When the label becomes visible, seconds.
        x: Features of the flow.
        y: Verified ground truth.
        pred: Decision made when the flow was scored.
        score: Score when the flow was scored.
        reason: Selection rule that asked for it.
    """

    flow_id: int
    event_time: float
    release_time: float
    x: Features
    y: int
    pred: int
    score: float
    reason: QueryReason

    @property
    def error(self) -> int:
        """1 if the production decision was wrong, else 0."""
        return int(self.pred != self.y)


@dataclass(frozen=True, slots=True)
class DriftAlarm:
    """A detector alarm.

    Attributes:
        detector: Detector name.
        kind: ``supervised`` or ``unsupervised``.
        detected_at: Event time of the alarm, seconds.
        estimated_change_time: Change-point estimate, seconds (the start
            of the window that triggered the alarm).
        statistic: Test statistic.
        p_value: p-value, if the test has one.
    """

    detector: str
    kind: Literal["supervised", "unsupervised"]
    detected_at: float
    estimated_change_time: float
    statistic: float
    p_value: float | None = None
