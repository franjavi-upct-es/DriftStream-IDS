# src/driftstream/learners/arf.py
"""River Adaptive Random Forest wrapper (Gomes et al. 2017).

ARF adapts on its own through internal ADWIN warning/drift detectors on
its trees' errors, i.e. it is also label-driven: with ``detector=none``
the run measures ARF's own adaptation, which is subject to ``D`` too.

**Categorical features.** River 0.27's native Hoeffding trees accept only
numeric values, and treat an absent key as missing (so sparse one-hot
never splits). String features are therefore one-hot encoded *densely*
over a vocabulary learned at the first fit (the warm-up slice): the
``max_categories`` most frequent values per column, ties broken by value;
other values map to all zeros. Spawned candidates share the vocabulary,
like the batch learner shares its encoder.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from river import forest

from driftstream.core.types import Features
from driftstream.learners.serialization import snapshot

__all__ = ["ARFLearner"]


class ARFLearner:
    """Online learner: River ``forest.ARFClassifier``.

    Args:
        n_models: Number of trees.
        seed: Integer seed (``learner`` child seed).
        max_categories: Vocabulary size per string column.
        vocab: Shared vocabulary (``None``: learn it at the first fit).
    """

    name = "arf"
    online = True

    def __init__(
        self,
        n_models: int = 10,
        seed: int = 0,
        max_categories: int = 32,
        vocab: dict[str, tuple[str, ...]] | None = None,
    ) -> None:
        self.n_models = n_models
        self.seed = seed
        self.max_categories = max_categories
        self.vocab = vocab
        self.model = self._new()

    def _new(self) -> forest.ARFClassifier:
        return forest.ARFClassifier(n_models=self.n_models, seed=self.seed)

    def spawn(self) -> ARFLearner:
        """Return a fresh, unfitted learner sharing the vocabulary."""
        return ARFLearner(
            self.n_models, self.seed, self.max_categories, self.vocab
        )

    def _fit_vocab(self, xs: Sequence[Features]) -> None:
        counts: dict[str, Counter[str]] = {}
        for x in xs:
            for k, v in x.items():
                if isinstance(v, str):
                    counts.setdefault(k, Counter())[v] += 1
        self.vocab = {
            k: tuple(
                v
                for v, _ in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[
                    : self.max_categories
                ]
            )
            for k, c in sorted(counts.items())
        }

    def _encode(self, x: Features) -> dict[str, float]:
        vocab = self.vocab or {}
        out: dict[str, float] = {}
        for k, v in x.items():
            if isinstance(v, str):
                for cat in vocab.get(k, ()):
                    out[f"{k}={cat}"] = float(v == cat)
            else:
                out[k] = float(v)
        return out

    def predict_proba_one(self, x: Features) -> float:
        """Attack score; 0 before the first label."""
        proba = self.model.predict_proba_one(self._encode(x))
        return float(proba.get(1, 0.0)) if proba else 0.0

    def learn_one(self, x: Features, y: int) -> None:
        """Incremental update."""
        self.model.learn_one(self._encode(x), int(y))

    def fit_batch(self, xs: Sequence[Features], ys: Sequence[int]) -> None:
        """Reset and learn the batch in order (learns the vocabulary once)."""
        if self.vocab is None:
            self._fit_vocab(xs)
        self.model = self._new()
        for x, y in zip(xs, ys, strict=True):
            self.model.learn_one(self._encode(x), int(y))

    def snapshot(self) -> bytes:
        """Serialise the learner."""
        return snapshot(self)
