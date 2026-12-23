# src/driftstream/learners/batch.py
"""scikit-learn HistGradientBoosting wrappers: batch and static learners.

``BatchLearner`` is refitted from scratch on a window of buffered labels
when a policy asks for a retrain; ``StaticLearner`` is fitted once on the
warm-up slice and never updated (the lower reference). Both encode
features with the encoder fitted at the first fit (the warm-up slice) and
use class-balanced sample weights. A training set with a single class
gives a constant model (its prior), so a retrain never crashes a run; so
does one above ``_EARLY_STOP_MIN`` labels with a class of a single label,
which HGB's stratified early-stopping split cannot hold out.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray
from sklearn.ensemble import HistGradientBoostingClassifier

from driftstream.core.types import Features
from driftstream.learners.base import FeatureEncoder, balanced_weights
from driftstream.learners.serialization import snapshot

__all__ = ["BatchLearner", "StaticLearner"]

#: HGB's ``early_stopping="auto"`` holds out a stratified validation split
#: above this many samples (scikit-learn 1.9), which needs two labels per
#: class. Smaller fits are unaffected and keep their exact behaviour.
_EARLY_STOP_MIN = 10_000


class BatchLearner:
    """Sliding-window batch learner (HGB).

    Args:
        numeric: Numeric feature names.
        categorical: Categorical feature names.
        buffer_size: Maximum training labels per refit (most recent).
        max_iter: Boosting iterations.
        class_weight: ``"balanced"`` or ``None``.
        seed: Integer seed (``learner`` child seed).
        encoder: Encoder to reuse (candidates share the champion's).
    """

    name = "batch"
    online = False

    def __init__(
        self,
        numeric: Sequence[str],
        categorical: Sequence[str] = (),
        *,
        buffer_size: int = 20_000,
        max_iter: int = 200,
        class_weight: str | None = "balanced",
        seed: int = 0,
        encoder: FeatureEncoder | None = None,
    ) -> None:
        self.encoder = encoder or FeatureEncoder(numeric, categorical)
        self.buffer_size = buffer_size
        self.max_iter = max_iter
        self.class_weight = class_weight
        self.seed = seed
        self.model: HistGradientBoostingClassifier | None = None
        self.prior = 0.0

    def spawn(self) -> BatchLearner:
        """Unfitted learner sharing this learner's (warm-up) encoder."""
        return type(self)(
            self.encoder.numeric,
            self.encoder.categorical,
            buffer_size=self.buffer_size,
            max_iter=self.max_iter,
            class_weight=self.class_weight,
            seed=self.seed,
            encoder=self.encoder,
        )

    def fit_batch(self, xs: Sequence[Features], ys: Sequence[int]) -> None:
        """Fit on the most recent ``buffer_size`` labels."""
        xs, ys = list(xs)[-self.buffer_size :], list(ys)[-self.buffer_size :]
        if not xs:
            raise ValueError("cannot fit on an empty batch")
        if not self.encoder.fitted:
            self.encoder.fit(xs)
        y = np.asarray(ys, dtype=np.int64)
        self.prior = float(y.mean())
        counts = np.bincount(y, minlength=2)
        too_few = y.size > _EARLY_STOP_MIN and counts.min() < 2  # noqa: PLR2004
        if np.unique(y).size < 2 or too_few:  # noqa: PLR2004
            self.model = None
            return
        weights = (
            balanced_weights(y) if self.class_weight == "balanced" else None
        )
        mask = self.encoder.categorical_mask
        model = HistGradientBoostingClassifier(
            max_iter=self.max_iter,
            random_state=self.seed,
            categorical_features=mask if any(mask) else None,
        )
        model.fit(self.encoder.transform(xs), y, sample_weight=weights)
        self.model = model

    def predict_proba_one(self, x: Features) -> float:
        """Attack score (the prior for a constant model)."""
        if self.model is None:
            return self.prior
        row = self.encoder.transform_one(x).reshape(1, -1)
        return float(self.model.predict_proba(row)[0, 1])

    def predict_proba_many(
        self, xs: Sequence[Features]
    ) -> NDArray[np.float64]:
        """Attack scores of many flows (the engine's frozen-model fast path).

        Row-wise identical to :meth:`predict_proba_one`: the model is fixed
        and every row is scored independently.
        """
        if self.model is None:
            return np.full(len(xs), self.prior, dtype=np.float64)
        proba = self.model.predict_proba(self.encoder.transform(xs))
        return np.asarray(proba[:, 1], dtype=np.float64)

    def learn_one(self, x: Features, y: int) -> None:
        """No-op: batch learners change only through refits."""

    def snapshot(self) -> bytes:
        """Serialise the learner."""
        return snapshot(self)


class StaticLearner(BatchLearner):
    """Fitted once on the warm-up slice, never updated (lower bound)."""

    name = "static"

    def __init__(
        self,
        numeric: Sequence[str],
        categorical: Sequence[str] = (),
        *,
        max_iter: int = 300,
        class_weight: str | None = "balanced",
        seed: int = 0,
        encoder: FeatureEncoder | None = None,
        buffer_size: int = 10**9,
    ) -> None:
        super().__init__(
            numeric,
            categorical,
            buffer_size=buffer_size,
            max_iter=max_iter,
            class_weight=class_weight,
            seed=seed,
            encoder=encoder,
        )
