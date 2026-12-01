# src/driftstream/simulate/lifecycle.py
"""Model lifecycle shared by the simulator and the stream updater (§14).

The lifecycle owns the production learner and everything that changes
it: the labelled buffer, incremental updates, retraining, the promotion
gate and promotion itself. The simulator's :class:`~driftstream.simulate.
engine.Engine` and the stream mode's ``updater`` service both delegate to
this class, so a retrain decision is computed by the same code in both
execution modes (ADR-002).

**Promotion gate.** The candidate is scored on the held-out most recent
labels; the champion is judged by its *prequential* predictions on the
same flows (``DelayedLabel.pred``, made before it saw those labels). An
online champion has already learned the held-out labels, so re-scoring it
would favour it unfairly.
"""

from __future__ import annotations

import bisect
from collections import deque
from collections.abc import Callable
from typing import Any

import numpy as np

from driftstream.core.actions import GateSpec, Retrain
from driftstream.core.interfaces import Learner
from driftstream.core.registry import InMemoryRegistry, ModelRecord
from driftstream.core.types import DelayedLabel
from driftstream.evaluation.metrics import confusion

__all__ = ["EventSink", "LabelBuffer", "ModelLifecycle", "Promotion"]

#: ``(kind, event_time, payload)`` callback used to record lifecycle events.
EventSink = Callable[[str, float, dict[str, Any]], None]


class LabelBuffer:
    """Released labels for retraining, bounded, with fast time queries.

    Labels are kept in release order (a deque); a sorted list of their
    event times answers "how many labels have ``event_time >= t``" in
    ``O(log n)``.

    Args:
        maxlen: Maximum labels kept (oldest released evicted first).
    """

    def __init__(self, maxlen: int) -> None:
        if maxlen < 1:
            raise ValueError("maxlen must be >= 1")
        self.maxlen = maxlen
        self._labels: deque[DelayedLabel] = deque()
        self._times: list[float] = []

    def append(self, lab: DelayedLabel) -> None:
        """Add a label, evicting the oldest released one when full."""
        if len(self._labels) == self.maxlen:
            old = self._labels.popleft()
            del self._times[bisect.bisect_left(self._times, old.event_time)]
        self._labels.append(lab)
        bisect.insort(self._times, lab.event_time)

    def count_since(self, t: float) -> int:
        """Labels with ``event_time >= t``."""
        return len(self._times) - bisect.bisect_left(self._times, t)

    def since(self, t: float) -> list[DelayedLabel]:
        """Labels with ``event_time >= t``, sorted by event time."""
        sel = [lab for lab in self._labels if lab.event_time >= t]
        return sorted(sel, key=lambda lab: (lab.event_time, lab.flow_id))

    def __len__(self) -> int:
        return len(self._labels)


class Promotion:
    """Outcome of a promotion (returned to the caller for side effects).

    Attributes:
        version: New champion version.
        record: Registry record of the new champion.
    """

    __slots__ = ("record", "version")

    def __init__(self, version: int, record: ModelRecord) -> None:
        self.version = version
        self.record = record


def _no_events(kind: str, t: float, payload: dict[str, Any]) -> None:
    """Default event sink: discard."""


class ModelLifecycle:
    """Buffer, retrain, gate and promote the production model.

    Args:
        learner: Production model, already fitted on the warm-up slice.
        learner_factory: Returns a fresh, unfitted candidate learner.
        threshold: Decision threshold on the score.
        buffer_size: Released labels kept for retraining.
        keep_snapshots: Store a snapshot of every promoted model.
        on_event: Callback for ``gate`` and ``promotion`` events.
    """

    def __init__(
        self,
        *,
        learner: Learner,
        learner_factory: Callable[[], Learner],
        threshold: float = 0.5,
        buffer_size: int = 20_000,
        keep_snapshots: bool = False,
        on_event: EventSink = _no_events,
    ) -> None:
        self.learner = learner
        self.learner_factory = learner_factory
        self.threshold = threshold
        self.buffer = LabelBuffer(buffer_size)
        self.keep_snapshots = keep_snapshots
        self.on_event = on_event
        self.version = 1
        self.registry = InMemoryRegistry()
        self.registry.register(ModelRecord(1, float("-inf"), None, 0))
        self.promotions = 0
        self.gate_decisions = {"promote": 0, "reject": 0, "defer": 0}
        self.deferred: Retrain | None = None
        #: Incremental updates applied since the last promotion.
        self.online_updates = 0

    # ------------------------------------------------------------ labels
    def learn_one(self, lab: DelayedLabel) -> None:
        """Update the production learner with one label (``LearnOne``)."""
        self.learner.learn_one(lab.x, lab.y)
        self.online_updates += 1

    def add_to_buffer(self, lab: DelayedLabel) -> None:
        """Append one label to the retraining buffer (``Buffer``)."""
        self.buffer.append(lab)

    def retry_deferred(self, now: float) -> Promotion | None:
        """Retry a deferred retrain (call after each released label)."""
        if self.deferred is None:
            return None
        pending, self.deferred = self.deferred, None
        return self.retrain(pending, now)

    # ----------------------------------------------------------- retrain
    def retrain(self, act: Retrain, now: float) -> Promotion | None:
        """Fit a candidate on the buffer and promote it if allowed.

        Args:
            act: The retrain action.
            now: Current event time, seconds.

        Returns:
            The promotion, or ``None`` if nothing was promoted.
        """
        labels = self.buffer.since(act.since)
        if not labels:
            return None
        if act.gate is None:
            candidate = self._fit(labels)
            return self._promote(candidate, len(labels), act, {}, now)
        decision, info, gated = self._gate(labels, act.gate)
        self.gate_decisions[decision] += 1
        self.on_event("gate", now, {"decision": decision, **info})
        if decision == "promote":
            assert gated is not None
            return self._promote(gated, len(labels), act, info, now)
        if decision == "defer":
            self.deferred = act
        return None

    def _fit(self, labels: list[DelayedLabel]) -> Learner:
        candidate = self.learner_factory()
        candidate.fit_batch(
            [lab.x for lab in labels], [lab.y for lab in labels]
        )
        return candidate

    def _gate(
        self, labels: list[DelayedLabel], spec: GateSpec
    ) -> tuple[str, dict[str, Any], Learner | None]:
        n_hold = round(spec.holdout_fraction * len(labels))
        hold, train = (
            labels[len(labels) - n_hold :],
            labels[: len(labels) - n_hold],
        )
        ys = np.array([lab.y for lab in hold], dtype=np.int8)
        if n_hold < spec.min_holdout or np.unique(ys).size < 2 or not train:  # noqa: PLR2004
            return "defer", {"holdout": n_hold}, None
        candidate = self._fit(train)

        def scores(model: Learner) -> tuple[float, float]:
            p = np.array(
                [
                    model.predict_proba_one(lab.x) >= self.threshold
                    for lab in hold
                ],
                dtype=np.int8,
            )
            cm = confusion(ys, p)
            return cm.macro_f1, 0.0 if np.isnan(cm.fpr) else cm.fpr

        cf1, cfpr = scores(candidate)
        champ = confusion(
            ys, np.array([lab.pred for lab in hold], dtype=np.int8)
        )
        hf1 = champ.macro_f1
        hfpr = 0.0 if np.isnan(champ.fpr) else champ.fpr
        info = {
            "holdout": n_hold,
            "candidate_f1": cf1,
            "champion_f1": hf1,
            "candidate_fpr": cfpr,
            "champion_fpr": hfpr,
        }
        ok = cf1 >= hf1 - spec.epsilon_gate and cfpr <= hfpr + spec.fpr_slack
        return ("promote" if ok else "reject"), info, candidate

    def _promote(
        self,
        candidate: Learner,
        n_train: int,
        act: Retrain,
        info: dict[str, Any],
        now: float,
    ) -> Promotion:
        self.version += 1
        self.learner = candidate
        self.promotions += 1
        self.online_updates = 0
        blob = candidate.snapshot() if self.keep_snapshots else None
        record = ModelRecord(
            self.version,
            now,
            self.version - 1,
            n_train,
            act.since,
            info,
            blob,
        )
        self.registry.register(record)
        self.on_event(
            "promotion",
            now,
            {
                "version": self.version,
                "n_train": n_train,
                "since": act.since,
                "reason": act.reason,
            },
        )
        return Promotion(self.version, record)
