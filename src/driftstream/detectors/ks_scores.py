# src/driftstream/detectors/ks_scores.py
"""Two-sample Kolmogorov-Smirnov test on model scores (unsupervised).

After a reset, the first ``w_ref`` scores form the reference. Then every
``check_every`` arrivals the latest ``w_test`` scores are compared with
it; ``persistence`` consecutive rejections at level ``alpha`` raise an
alarm. After an alarm the reference is re-captured from the following
scores, so a persistent change does not alarm again and again; the
engine also resets the detector after every promotion, because the score
distribution depends on the model. Uses SciPy's asymptotic p-value, the
same approximation as ``theory.bounds.ks_critical_value``.
"""

from __future__ import annotations

from collections import deque

import numpy as np
from scipy.stats import ks_2samp

from driftstream.core.types import DriftAlarm, Prediction
from driftstream.detectors.base import PredictionDetector

__all__ = ["KSScoreDetector"]


class KSScoreDetector(PredictionDetector):
    """Unsupervised detector on the production model's scores.

    Args:
        w_ref: Reference-window size, scores.
        w_test: Test-window size, scores.
        check_every: Arrivals between tests.
        alpha: Significance level of one test.
        persistence: Consecutive rejections needed for an alarm.
    """

    name = "ks_scores"

    def __init__(
        self,
        w_ref: int = 5000,
        w_test: int = 1000,
        check_every: int = 500,
        alpha: float = 0.001,
        persistence: int = 2,
    ) -> None:
        if min(w_ref, w_test, check_every, persistence) < 1:
            raise ValueError(
                "window sizes, period and persistence must be >= 1"
            )
        self.w_ref, self.w_test = w_ref, w_test
        self.check_every, self.alpha = check_every, alpha
        self.persistence = persistence
        self.n_tests = 0
        self.reset(float("-inf"))

    def reset(self, now: float) -> None:
        """Re-capture the reference from the next ``w_ref`` scores."""
        self._ref: list[float] = []
        self._ref_arr: np.ndarray | None = None
        self._test: deque[tuple[float, float]] = deque(maxlen=self.w_test)
        self._since_check = 0
        self._streak = 0
        self._streak_start = 0.0

    def update_prediction(self, pred: Prediction) -> DriftAlarm | None:
        """Observe one score."""
        if self._ref_arr is None:
            self._ref.append(pred.score)
            if len(self._ref) == self.w_ref:
                self._ref_arr = np.asarray(self._ref)
            return None
        self._test.append((pred.event_time, pred.score))
        self._since_check += 1
        if (
            len(self._test) < self.w_test
            or self._since_check < self.check_every
        ):
            return None
        self._since_check = 0
        scores = np.fromiter((s for _, s in self._test), float, self.w_test)
        res = ks_2samp(self._ref_arr, scores, method="asymp")
        self.n_tests += 1
        if res.pvalue >= self.alpha:
            self._streak = 0
            return None
        if self._streak == 0:
            self._streak_start = self._test[0][0]
        self._streak += 1
        if self._streak < self.persistence:
            return None
        alarm = DriftAlarm(
            self.name,
            "unsupervised",
            detected_at=pred.event_time,
            estimated_change_time=self._streak_start,
            statistic=float(res.statistic),
            p_value=float(res.pvalue),
        )
        self.reset(pred.event_time)
        return alarm
