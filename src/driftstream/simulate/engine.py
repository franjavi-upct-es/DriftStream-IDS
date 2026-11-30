# src/driftstream/simulate/engine.py
"""Deterministic discrete-event simulation engine (ARCHITECTURE.md §7).

Main loop, for every flow in event-time order:

1. process every due event, in the order of
   :class:`~driftstream.simulate.events.EventKind` (label releases before
   policy ticks at equal time);
2. score the flow with the production model;
3. record it in the evaluator (test-then-train);
4. feed unsupervised detectors;
5. let the selector decide whether to query it; register queries with the
   oracle.

Released labels feed supervised detectors and the policy; alarms go to
the policy; every action the policy returns is applied here. Given the
same components and seeds the run is bit-for-bit reproducible.

**Frozen-model fast path.** A non-online learner that offers
``predict_proba_many`` does not change between promotions, so the engine
scores the rest of the current look-ahead chunk in one call and caches the
scores per model version. Each score is the one ``predict_proba_one``
would give (the unit tests check it), so semantics are unchanged; only
sklearn's per-call overhead disappears.

**Promotion gate.** The candidate is scored on the held-out most recent
labels; the champion is judged by its *prequential* predictions on the
same flows (``DelayedLabel.pred``, made before it saw those labels). An
online champion has already learned the held-out labels, so re-scoring it
would favour it unfairly.
"""

from __future__ import annotations

import bisect
import itertools
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from driftstream.core.actions import (
    Action,
    Buffer,
    Burst,
    GateSpec,
    LearnOne,
    ResetDetector,
    Retrain,
)
from driftstream.core.interfaces import (
    AdaptationPolicy,
    DriftDetector,
    LabelOracle,
    Learner,
    PolicyContext,
    QuerySelector,
)
from driftstream.core.registry import InMemoryRegistry, ModelRecord
from driftstream.core.types import DelayedLabel, DriftAlarm, Flow, Prediction
from driftstream.evaluation.metrics import confusion
from driftstream.evaluation.prequential import PrequentialEvaluator

__all__ = ["Engine", "EngineResult", "LabelBuffer"]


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


@dataclass
class EngineResult:
    """Outcome of one simulation.

    Attributes:
        evaluator: The evaluator (metrics, events, family recall).
        n_flows: Flows streamed.
        labels_spent: Queries made.
        labels_released: Labels released before the end.
        alarms: Every alarm, in order.
        promotions: Promotions performed.
        gate_decisions: Gate outcomes (``promote``/``reject``/``defer``).
        wall_seconds: Wall-clock duration of the loop.
        registry: Model versions.
    """

    evaluator: PrequentialEvaluator
    n_flows: int
    labels_spent: int
    labels_released: int
    alarms: list[DriftAlarm]
    promotions: int
    gate_decisions: dict[str, int]
    wall_seconds: float
    registry: InMemoryRegistry = field(default_factory=InMemoryRegistry)

    @property
    def flows_per_second(self) -> float:
        """Simulator throughput."""
        return self.n_flows / self.wall_seconds if self.wall_seconds else 0.0


class Engine:
    """The simulation loop and the action interpreter.

    Args:
        learner: Production model, already fitted on the warm-up slice.
        learner_factory: Returns a fresh, unfitted candidate learner.
        selector: Query selector.
        oracle: Label oracle.
        detectors: Drift detectors.
        policy: Adaptation policy.
        evaluator: Prequential evaluator.
        threshold: Decision threshold on the score.
        tick_seconds: Policy tick period, seconds of event time.
        buffer_size: Released labels kept for retraining.
        keep_snapshots: Store a snapshot of every promoted model.
        lookahead: Flows per chunk of the frozen-model fast path.
    """

    def __init__(
        self,
        *,
        learner: Learner,
        learner_factory: Callable[[], Learner],
        selector: QuerySelector,
        oracle: LabelOracle,
        detectors: Sequence[DriftDetector],
        policy: AdaptationPolicy,
        evaluator: PrequentialEvaluator,
        threshold: float = 0.5,
        tick_seconds: float = 60.0,
        buffer_size: int = 20_000,
        keep_snapshots: bool = False,
        lookahead: int = 1024,
    ) -> None:
        if tick_seconds <= 0:
            raise ValueError("tick_seconds must be > 0")
        if lookahead < 1:
            raise ValueError("lookahead must be >= 1")
        self.lookahead = lookahead
        self._cache: dict[int, float] = {}
        self._cache_version = 0
        self.learner = learner
        self.learner_factory = learner_factory
        self.selector = selector
        self.oracle = oracle
        self.detectors = list(detectors)
        self.policy = policy
        self.evaluator = evaluator
        self.threshold = threshold
        self.tick_seconds = tick_seconds
        self.buffer = LabelBuffer(buffer_size)
        self.keep_snapshots = keep_snapshots
        self.version = 1
        self.registry = InMemoryRegistry()
        self.alarms: list[DriftAlarm] = []
        self.promotions = 0
        self.gate_decisions = {"promote": 0, "reject": 0, "defer": 0}
        self._deferred: Retrain | None = None
        self._next_tick: float | None = None
        self._now = float("-inf")
        self.evaluator.extra = self._extras

    # ------------------------------------------------------------------ loop
    def run(self, flows: Any) -> EngineResult:
        """Stream ``flows`` (an iterable of :class:`Flow`) through the system.

        Returns:
            The run outcome.
        """
        self.registry.register(ModelRecord(1, float("-inf"), None, 0))
        unsup = [d for d in self.detectors if d.kind == "unsupervised"]
        feat_dets = [d for d in unsup if getattr(d, "uses_features", False)]
        pred_dets = [d for d in unsup if not getattr(d, "uses_features", False)]
        n = 0
        start = time.perf_counter()
        it = iter(flows)
        while chunk := list(itertools.islice(it, self.lookahead)):
            for j, flow in enumerate(chunk):
                self._step(flow, chunk, j, pred_dets, feat_dets)
                n += 1
        wall = time.perf_counter() - start
        return EngineResult(
            evaluator=self.evaluator,
            n_flows=n,
            labels_spent=self.selector.labels_spent,
            labels_released=getattr(self.oracle, "released", 0),
            alarms=self.alarms,
            promotions=self.promotions,
            gate_decisions=dict(self.gate_decisions),
            wall_seconds=wall,
            registry=self.registry,
        )

    def _score(self, flow: Flow, chunk: list[Flow], j: int) -> float:
        """Score one flow, batching over the chunk for frozen models."""
        many = getattr(self.learner, "predict_proba_many", None)
        if self.learner.online or many is None:
            return float(self.learner.predict_proba_one(flow.x))
        if (
            self._cache_version != self.version
            or flow.flow_id not in self._cache
        ):
            rest = chunk[j:]
            scores = many([f.x for f in rest])
            self._cache = {
                f.flow_id: float(v) for f, v in zip(rest, scores, strict=True)
            }
            self._cache_version = self.version
        return self._cache[flow.flow_id]

    def _step(
        self,
        flow: Flow,
        chunk: list[Flow],
        j: int,
        pred_dets: list[DriftDetector],
        feat_dets: list[DriftDetector],
    ) -> None:
        """Process one flow arrival (steps 1-5 of the module docstring)."""
        t = flow.event_time
        if self._next_tick is None:
            self._next_tick = t + self.tick_seconds
        self._advance(t)
        self._now = t
        score = self._score(flow, chunk, j)
        pred = Prediction(
            flow.flow_id, t, score, int(score >= self.threshold), self.version
        )
        self.evaluator.record(flow, pred)
        for det in pred_dets:
            self._handle_alarm(det.update_prediction(pred))
        for det in feat_dets:
            self._handle_alarm(det.update_features(flow.x, t))  # type: ignore[attr-defined]
        req = self.selector.decide(pred, t)
        if req is not None:
            self.oracle.request(req, flow)

    def _advance(self, t: float) -> None:
        """Process every release and tick with time <= ``t``, in order."""
        assert self._next_tick is not None
        while True:
            release = self.oracle.next_release_time()
            tick = self._next_tick
            if release is not None and release <= t and release <= tick:
                self._now = release
                for lab in self.oracle.release_until(release):
                    self._on_label(lab)
            elif tick <= t:
                self._now = tick
                self._apply(self.policy.on_tick(tick, self._ctx()))
                self._next_tick = tick + self.tick_seconds
            else:
                return

    # -------------------------------------------------------------- handlers
    def _ctx(self) -> PolicyContext:
        return PolicyContext(
            now=self._now,
            online=self.learner.online,
            model_version=self.version,
            labels_since=self.buffer.count_since,
        )

    def _extras(self) -> dict[str, float]:
        return {
            "labels_spent": float(self.selector.labels_spent),
            "buffered": float(len(self.buffer)),
        }

    def _on_label(self, lab: DelayedLabel) -> None:
        for det in self.detectors:
            if det.kind == "supervised":
                self._handle_alarm(det.update_label(lab))
        self._apply(self.policy.on_label(lab, self._ctx()))
        if self._deferred is not None:
            pending, self._deferred = self._deferred, None
            self._retrain(pending)

    def _handle_alarm(self, alarm: DriftAlarm | None) -> None:
        if alarm is None:
            return
        self.alarms.append(alarm)
        self.evaluator.record_event(
            "alarm",
            alarm.detected_at,
            {
                "detector": alarm.detector,
                "kind": alarm.kind,
                "estimated_change_time": alarm.estimated_change_time,
                "statistic": alarm.statistic,
                "p_value": alarm.p_value,
            },
        )
        self._apply(self.policy.on_alarm(alarm, self._ctx()))

    def _apply(self, actions: list[Action]) -> None:
        for act in actions:
            if isinstance(act, LearnOne):
                self.learner.learn_one(act.label.x, act.label.y)
            elif isinstance(act, Buffer):
                self.buffer.append(act.label)
            elif isinstance(act, Retrain):
                self._retrain(act)
            elif isinstance(act, ResetDetector):
                self._reset_detectors()
            elif isinstance(act, Burst):
                self.selector.set_burst(act.factor, act.until)
                self.evaluator.record_event(
                    "burst",
                    self._now,
                    {"factor": act.factor, "until": act.until},
                )
            else:  # pragma: no cover - exhaustive over Action
                raise TypeError(f"unknown action {act!r}")

    def _reset_detectors(self) -> None:
        for det in self.detectors:
            det.reset(self._now)

    # --------------------------------------------------------------- retrain
    def _retrain(self, act: Retrain) -> None:
        labels = self.buffer.since(act.since)
        if not labels:
            return
        if act.gate is None:
            candidate = self._fit(labels)
            self._promote(candidate, len(labels), act, {})
            return
        decision, info, gated = self._gate(labels, act.gate)
        self.gate_decisions[decision] += 1
        self.evaluator.record_event(
            "gate", self._now, {"decision": decision, **info}
        )
        if decision == "promote":
            assert gated is not None
            self._promote(gated, len(labels), act, info)
        elif decision == "defer":
            self._deferred = act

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
    ) -> None:
        self.version += 1
        self.learner = candidate
        self.promotions += 1
        blob = candidate.snapshot() if self.keep_snapshots else None
        self.registry.register(
            ModelRecord(
                self.version,
                self._now,
                self.version - 1,
                n_train,
                act.since,
                info,
                blob,
            )
        )
        self.evaluator.record_event(
            "promotion",
            self._now,
            {
                "version": self.version,
                "n_train": n_train,
                "since": act.since,
                "reason": act.reason,
            },
        )
        self._reset_detectors()
