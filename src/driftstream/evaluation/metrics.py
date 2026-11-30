# src/driftstream/evaluation/metrics.py
"""Binary classification metrics (ARCHITECTURE.md §10.2).

Conventions: class 1 = attack. The F1 of a class with no true and no
predicted instances is 1 (nothing to find, nothing wrongly found), so a
benign-only window does not count as a failure of the attack class.
Macro-F1 is the mean of the two per-class F1 scores.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

__all__ = ["Confusion", "confusion", "fpr_at_tpr", "macro_f1"]


@dataclass(frozen=True, slots=True)
class Confusion:
    """Confusion counts (floats, so faded counts fit too)."""

    tp: float
    fp: float
    tn: float
    fn: float

    @staticmethod
    def _f1(tp: float, fp: float, fn: float) -> float:
        den = 2 * tp + fp + fn
        return 1.0 if den == 0 else 2 * tp / den

    @property
    def f1_attack(self) -> float:
        """F1 of the attack class."""
        return self._f1(self.tp, self.fp, self.fn)

    @property
    def f1_benign(self) -> float:
        """F1 of the benign class."""
        return self._f1(self.tn, self.fn, self.fp)

    @property
    def macro_f1(self) -> float:
        """Mean of the two per-class F1 scores."""
        return 0.5 * (self.f1_attack + self.f1_benign)

    @property
    def tpr(self) -> float:
        """Recall of the attack class (NaN without attacks)."""
        pos = self.tp + self.fn
        return self.tp / pos if pos else float("nan")

    @property
    def fpr(self) -> float:
        """False-positive rate (NaN without benign flows)."""
        neg = self.fp + self.tn
        return self.fp / neg if neg else float("nan")


def confusion(y: NDArray[np.int8], pred: NDArray[np.int8]) -> Confusion:
    """Confusion counts of two binary arrays."""
    y, pred = np.asarray(y, bool), np.asarray(pred, bool)
    return Confusion(
        float(np.sum(y & pred)),
        float(np.sum(~y & pred)),
        float(np.sum(~y & ~pred)),
        float(np.sum(y & ~pred)),
    )


def macro_f1(y: NDArray[np.int8], pred: NDArray[np.int8]) -> float:
    """Macro-F1 of two binary arrays."""
    return confusion(y, pred).macro_f1


def fpr_at_tpr(
    y: NDArray[np.int8], score: NDArray[np.float64], target_tpr: float = 0.9
) -> float:
    """Lowest FPR at which the attack recall reaches ``target_tpr``.

    The threshold is the score of the ``ceil(target * P)``-th highest
    attack score; every benign flow at or above it is a false positive.

    Returns:
        The FPR, or NaN if the window has no attacks or no benign flows.
    """
    y = np.asarray(y, bool)
    pos, neg = score[y], score[~y]
    if pos.size == 0 or neg.size == 0:
        return float("nan")
    k = int(np.ceil(target_tpr * pos.size))
    thr = np.sort(pos)[::-1][k - 1]
    return float(np.mean(neg >= thr))
