# src/driftstream/detectors/mmd_features.py
"""MMD on standardised features with random Fourier features (P2).

Approximates the Gaussian-kernel maximum mean discrepancy between a
reference and a test window of feature vectors with ``n_features`` random
Fourier features (Rahimi & Recht 2007): ``MMD² ≈ ||mean φ(ref) - mean
φ(test)||²``. A permutation test (``n_permutations``) gives the p-value;
``persistence`` consecutive rejections raise an alarm. Features are
standardised with the reference statistics, and the kernel bandwidth is
``sqrt(d)`` on standardised data. Unlike KS on scores, this detector
sees ``P(x)`` directly and does not depend on the production model.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence

import numpy as np

from driftstream.core.types import DriftAlarm, Features, Prediction
from driftstream.detectors.base import PredictionDetector

__all__ = ["MMDFeatureDetector"]


class MMDFeatureDetector(PredictionDetector):
    """Unsupervised detector on numeric features.

    Args:
        features: Numeric feature names to monitor.
        rng: Random generator (``detector_perm`` child seed).
        n_features: Random Fourier features.
        n_permutations: Permutations of the test.
        subsample: Window size (reference and test).
        check_every: Arrivals between tests.
        alpha: Significance level.
        persistence: Consecutive rejections needed.
    """

    name = "mmd_features"
    uses_features = True

    def __init__(
        self,
        features: Sequence[str],
        rng: np.random.Generator,
        *,
        n_features: int = 256,
        n_permutations: int = 200,
        subsample: int = 500,
        check_every: int = 500,
        alpha: float = 0.01,
        persistence: int = 2,
    ) -> None:
        if alpha < 1.0 / (n_permutations + 1):
            # The smallest attainable permutation p-value is 1/(n_perm + 1):
            # a smaller alpha could never reject (the detector would be mute).
            raise ValueError(
                f"alpha={alpha} is below 1/(n_permutations+1); "
                f"use n_permutations >= {int(1 / alpha)}"
            )
        self.features = tuple(features)
        self.rng = rng
        self.n_rff, self.n_perm = n_features, n_permutations
        self.window, self.check_every = subsample, check_every
        self.alpha, self.persistence = alpha, persistence
        d = len(self.features)
        self._w = rng.normal(0.0, 1.0 / np.sqrt(max(d, 1)), (d, n_features))
        self._b = rng.uniform(0.0, 2 * np.pi, n_features)
        self.reset(float("-inf"))

    def reset(self, now: float) -> None:
        """Re-capture the reference from the next ``subsample`` flows."""
        self._ref: list[np.ndarray] = []
        self._phi_ref: np.ndarray | None = None
        self._test: deque[tuple[float, np.ndarray]] = deque(maxlen=self.window)
        self._since = 0
        self._streak = 0
        self._streak_start = 0.0

    def _phi(self, x: np.ndarray) -> np.ndarray:
        z = (x - self._mu) / self._sd
        out: np.ndarray = np.sqrt(2.0 / self.n_rff) * np.cos(
            z @ self._w + self._b
        )
        return out

    def update_prediction(self, pred: Prediction) -> DriftAlarm | None:
        """Predictions carry no features: see :meth:`update_features`."""
        return None

    def update_features(
        self, x: Features, event_time: float
    ) -> DriftAlarm | None:
        """Observe the features of one flow."""
        row = np.fromiter((float(x[f]) for f in self.features), float)
        if self._phi_ref is None:
            self._ref.append(row)
            if len(self._ref) == self.window:
                ref = np.vstack(self._ref)
                self._mu = ref.mean(axis=0)
                self._sd = np.where(ref.std(axis=0) > 0, ref.std(axis=0), 1.0)
                self._phi_ref = self._phi(ref)
            return None
        self._test.append((event_time, row))
        self._since += 1
        if len(self._test) < self.window or self._since < self.check_every:
            return None
        self._since = 0
        phi_test = self._phi(np.vstack([r for _, r in self._test]))
        stat, p = self._permutation_test(self._phi_ref, phi_test)
        if p >= self.alpha:
            self._streak = 0
            return None
        if self._streak == 0:
            self._streak_start = self._test[0][0]
        self._streak += 1
        if self._streak < self.persistence:
            return None
        alarm = DriftAlarm(
            self.name, "unsupervised", event_time, self._streak_start, stat, p
        )
        self.reset(event_time)
        return alarm

    def _permutation_test(
        self, a: np.ndarray, b: np.ndarray
    ) -> tuple[float, float]:
        def mmd2(u: np.ndarray, v: np.ndarray) -> float:
            diff = u.mean(axis=0) - v.mean(axis=0)
            return float(diff @ diff)

        observed = mmd2(a, b)
        pooled = np.vstack([a, b])
        n = len(a)
        hits = 0
        for _ in range(self.n_perm):
            idx = self.rng.permutation(len(pooled))
            hits += mmd2(pooled[idx[:n]], pooled[idx[n:]]) >= observed
        return observed, (1 + hits) / (1 + self.n_perm)
