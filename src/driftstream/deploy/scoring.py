# src/driftstream/deploy/scoring.py
"""Scoring core shared by the Spark job and the Python scorer (§13.7).

Once per micro-batch the scorer reads the champion pointer and reloads
the snapshot only if it changed; then it scores the whole batch with the
model of that pointer and records ``(model_version, model_revision)`` on
every score, so parity analysis can attribute differences to update
latency. Frozen models are scored with ``predict_proba_many`` in one call;
online models one flow at a time (same values either way).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from driftstream.core.interfaces import Learner
from driftstream.deploy.champion import ChampionStore, Pointer
from driftstream.deploy.clock import wall_ms
from driftstream.deploy.schemas import FlowRaw, FlowScored
from driftstream.deploy.service import BaseService, Output
from driftstream.deploy.topics import FLOWS_RAW, FLOWS_SCORED
from driftstream.learners.serialization import restore

__all__ = ["PythonScorerService", "ScoringCore"]


class ScoringCore:
    """Champion-aware batch scorer.

    Args:
        store: Champion store to poll.
        threshold: Decision threshold on the score.
    """

    def __init__(self, store: ChampionStore, threshold: float = 0.5) -> None:
        self.store = store
        self.threshold = threshold
        self.model: Learner | None = None
        self.pointer: Pointer | None = None
        self.reloads = 0

    def refresh(self) -> bool:
        """Reload the champion if its pointer moved; return whether it did.

        Raises:
            RuntimeError: If no model was ever published.
        """
        ptr = self.store.pointer()
        if ptr is None:
            raise RuntimeError("no champion published yet")
        if ptr == self.pointer:
            return False
        self.model = restore(self.store.load(ptr))
        self.pointer = ptr
        self.reloads += 1
        return True

    def scores(self, xs: Sequence[dict[str, Any]]) -> list[float]:
        """Attack scores of feature dicts with the loaded model."""
        assert self.model is not None
        many = getattr(self.model, "predict_proba_many", None)
        if xs and many is not None and not self.model.online:
            return [float(v) for v in many(list(xs))]
        return [float(self.model.predict_proba_one(x)) for x in xs]

    def score(self, flows: Sequence[FlowRaw]) -> list[FlowScored]:
        """Score one micro-batch (refreshes the champion first)."""
        self.refresh()
        assert self.pointer is not None
        version, revision = self.pointer
        values = self.scores([f.features for f in flows])
        now = wall_ms()
        return [
            FlowScored(
                flow_id=f.flow_id,
                event_time=f.event_time,
                score=s,
                pred=int(s >= self.threshold),
                model_version=version,
                model_revision=revision,
                emitted_wall_ms=f.emitted_wall_ms,
                scored_wall_ms=now,
            )
            for f, s in zip(flows, values, strict=True)
        ]


class PythonScorerService(BaseService):
    """Micro-batch scorer without Spark (memory runtime, E6 baseline).

    The service loop's ``batch_window`` plays the role of the Structured
    Streaming trigger.
    """

    name = "scorer"
    inputs = (FLOWS_RAW,)
    batched = True

    def __init__(self, core: ScoringCore) -> None:
        self.core = core
        self.batches = 0

    def stats(self) -> dict[str, Any]:
        """Micro-batches and model reloads."""
        return {
            "scorer_batches": self.batches,
            "scorer_reloads": self.core.reloads,
        }

    def handle_batch(self, items: list[tuple[str, Any]]) -> list[Output]:
        """Score the batch in arrival order."""
        flows = [msg for _, msg in items]
        self.batches += 1
        return [(FLOWS_SCORED, m) for m in self.core.score(flows)]
