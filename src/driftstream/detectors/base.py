# src/driftstream/detectors/base.py
"""Shared behaviour of drift detectors.

Supervised detectors consume only labels of the **random** substream
(ADR-007): uncertainty labels sit near the decision boundary and would
bias the error estimate. Unsupervised detectors ignore labels.

Change-time estimates (OD-2 of the pre-registration, decided in T3.6,
refined in T4.2): retraining policies use labels of flows from the
estimated change time on, so the estimate must sit close to the onset.

* **Supervised** detectors (ADWIN, DDM) estimate it as the
  maximum-likelihood split of the error bits in their window
  (:func:`best_split_index`). ADWIN's own post-cut sub-window is *not* a
  usable estimate: River trims it bucket by bucket, and in the E0 pilot it
  still started 1,500-6,600 s before the onset (lab notebook 2026-11-25).
* **Unsupervised** detectors (KS, MMD) report the oldest observation of
  the test window at the first rejection of the alarm's run (about half a
  test window before the onset).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import numpy as np

from driftstream.core.types import DelayedLabel, DriftAlarm, Prediction

__all__ = ["LabelDetector", "PredictionDetector", "best_split_index"]


def best_split_index(bits: Sequence[float], min_len: int = 5) -> int:
    """Index of the most likely change point in a 0/1 sequence.

    Maximises the standardised mean difference of the two segments,
    ``|mean(new) - mean(old)| * sqrt(n_old * n_new / n)`` (the binary
    CUSUM / likelihood-ratio split), over splits leaving at least
    ``min_len`` observations on each side.

    Args:
        bits: Error bits in arrival order.
        min_len: Minimum segment length.

    Returns:
        The first index of the new segment (0 if the sequence is too
        short to split).
    """
    x = np.asarray(bits, dtype=float)
    n = x.size
    if n < 2 * min_len:
        return 0
    k = np.arange(min_len, n - min_len + 1)
    csum = np.concatenate([[0.0], np.cumsum(x)])
    old = csum[k] / k
    new = (csum[n] - csum[k]) / (n - k)
    stat = np.abs(new - old) * np.sqrt(k * (n - k) / n)
    return int(k[int(np.argmax(stat))])


class LabelDetector:
    """Base for supervised detectors (no-ops on predictions)."""

    kind: Literal["supervised", "unsupervised"] = "supervised"

    def update_prediction(self, pred: Prediction) -> DriftAlarm | None:
        """Supervised detectors ignore predictions."""
        return None

    @staticmethod
    def usable(lab: DelayedLabel) -> bool:
        """Only random-substream labels feed supervised detectors."""
        return lab.reason == "random"


class PredictionDetector:
    """Base for unsupervised detectors (no-ops on labels)."""

    kind: Literal["supervised", "unsupervised"] = "unsupervised"

    def update_label(self, lab: DelayedLabel) -> DriftAlarm | None:
        """Unsupervised detectors ignore labels."""
        return None
