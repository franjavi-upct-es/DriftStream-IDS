# src/driftstream/learners/base.py
"""Shared helpers for learner wrappers.

scikit-learn models need arrays: :class:`FeatureEncoder` turns River-style
feature dicts into rows, with categorical values ordinal-encoded from the
first fit (the warm-up slice) and unknown categories mapped to a reserved
code, so nothing seen after warm-up changes the encoding.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

from driftstream.core.types import Features

__all__ = ["UNKNOWN_CODE", "FeatureEncoder", "balanced_weights"]

#: Code of categories unseen during the encoder's fit.
UNKNOWN_CODE = -1.0


class FeatureEncoder:
    """Dict → row encoder with fixed column order.

    Args:
        numeric: Numeric feature names.
        categorical: Categorical feature names.
    """

    def __init__(
        self, numeric: Sequence[str], categorical: Sequence[str] = ()
    ) -> None:
        self.numeric = tuple(numeric)
        self.categorical = tuple(categorical)
        self.codes: dict[str, dict[str, float]] = {}
        self.fitted = False

    @property
    def n_features(self) -> int:
        """Width of an encoded row."""
        return len(self.numeric) + len(self.categorical)

    @property
    def categorical_mask(self) -> list[bool]:
        """Which encoded columns are categorical (for HGB)."""
        return [False] * len(self.numeric) + [True] * len(self.categorical)

    def fit(self, xs: Sequence[Features]) -> FeatureEncoder:
        """Learn the category codes (sorted, so the fit is deterministic)."""
        for col in self.categorical:
            seen = sorted({str(x[col]) for x in xs})
            self.codes[col] = {v: float(i) for i, v in enumerate(seen)}
        self.fitted = True
        return self

    def transform_one(self, x: Features) -> NDArray[np.float64]:
        """Encode one flow."""
        row = np.empty(self.n_features)
        for i, col in enumerate(self.numeric):
            row[i] = float(x[col])
        off = len(self.numeric)
        for j, col in enumerate(self.categorical):
            row[off + j] = self.codes[col].get(str(x[col]), UNKNOWN_CODE)
        return row

    def transform(self, xs: Sequence[Features]) -> NDArray[np.float64]:
        """Encode many flows."""
        out = np.empty((len(xs), self.n_features))
        for i, x in enumerate(xs):
            out[i] = self.transform_one(x)
        return out


def balanced_weights(ys: NDArray[np.int64]) -> NDArray[np.float64]:
    """Class-balanced sample weights ``n / (n_classes * n_c)``."""
    classes, counts = np.unique(ys, return_counts=True)
    per_class = {
        c: len(ys) / (len(classes) * n)
        for c, n in zip(classes, counts, strict=True)
    }
    return np.array([per_class[y] for y in ys], dtype=np.float64)
