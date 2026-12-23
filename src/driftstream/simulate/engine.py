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

**Model lifecycle.** Buffering, retraining, the promotion gate and
promotion are delegated to :class:`~driftstream.simulate.lifecycle.
ModelLifecycle`, the same class the stream ``updater`` service uses.
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from driftstream.core.actions import (
    Action,
    Buffer,
    Burst,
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
from driftstream.core.registry import InMemoryRegistry
from driftstream.core.types import DelayedLabel, DriftAlarm, Flow, Prediction
from driftstream.evaluation.prequential import PrequentialEvaluator
from driftstream.simulate.lifecycle import LabelBuffer, ModelLifecycle

__all__ = ["Engine", "EngineResult", "LabelBuffer"]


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
        label_stats: Released labels per query reason: ``n`` and how many
            had a wrong prediction (H5: the uncertainty share is biased).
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
    label_stats: dict[str, dict[str, int]] = field(default_factory=dict)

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
        self.life = ModelLifecycle(
            learner=learner,
            learner_factory=learner_factory,
            threshold=threshold,
            buffer_size=buffer_size,
            keep_snapshots=keep_snapshots,
            on_event=evaluator.record_event,
        )
        self.selector = selector
        self.oracle = oracle
        self.detectors = list(detectors)
        self.policy = policy
        self.evaluator = evaluator
        self.threshold = threshold
        self.tick_seconds = tick_seconds
        self.alarms: list[DriftAlarm] = []
        self.label_stats: dict[str, dict[str, int]] = {}
        self._next_tick: float | None = None
        self._now = float("-inf")
        self.evaluator.extra = self._extras

    # ------------------------------------------------------- lifecycle view
    @property
    def learner(self) -> Learner:
        """Production model."""
        return self.life.learner

    @property
    def learner_factory(self) -> Callable[[], Learner]:
        """Factory of fresh candidate learners."""
        return self.life.learner_factory

    @property
    def version(self) -> int:
        """Version of the production model."""
        return self.life.version

    @property
    def buffer(self) -> LabelBuffer:
        """Released labels kept for retraining."""
        return self.life.buffer

    @property
    def registry(self) -> InMemoryRegistry:
        """Model versions."""
        return self.life.registry

    @property
    def promotions(self) -> int:
        """Promotions performed."""
        return self.life.promotions

    @property
    def gate_decisions(self) -> dict[str, int]:
        """Gate outcomes so far."""
        return self.life.gate_decisions

    # ------------------------------------------------------------------ loop
    def run(self, flows: Any) -> EngineResult:
        """Stream ``flows`` (an iterable of :class:`Flow`) through the system.

        Returns:
            The run outcome.
        """
        unsup = [d for d in self.detectors if d.kind == "unsupervised"]
        feat_dets = [d for d in unsup if getattr(d, "uses_features", False)]
        pred_dets = [
            d for d in unsup if not getattr(d, "uses_features", False)
        ]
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
            label_stats={k: dict(v) for k, v in self.label_stats.items()},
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
        stats = self.label_stats.setdefault(lab.reason, {"n": 0, "errors": 0})
        stats["n"] += 1
        stats["errors"] += int(lab.pred != lab.y)
        for det in self.detectors:
            if det.kind == "supervised":
                self._handle_alarm(det.update_label(lab))
        self._apply(self.policy.on_label(lab, self._ctx()))
        if self.life.retry_deferred(self._now) is not None:
            self._reset_detectors()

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
                self.life.learn_one(act.label)
            elif isinstance(act, Buffer):
                self.life.add_to_buffer(act.label)
            elif isinstance(act, Retrain):
                if self.life.retrain(act, self._now) is not None:
                    self._reset_detectors()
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
