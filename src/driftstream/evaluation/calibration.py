# src/driftstream/evaluation/calibration.py
"""Label-reading measurements used to calibrate the theory (ROADMAP T4.1).

The calibration step (``driftstream calibrate``) measures, per drift, the
quantities the analytic model needs: the pre-drift model's error before
and after the onset (``eps0``, ``eps1``), the KS distance between its
pre- and post-drift scores, and the labels ``m_a`` a retrain needs. Those
measurements need the ground truth, so they live here, in one of the two
packages allowed to open :func:`~driftstream.core.guards.allow_labels`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.stats import ks_2samp

from driftstream.core.guards import allow_labels
from driftstream.core.types import Flow
from driftstream.evaluation.metrics import confusion

__all__ = [
    "DriftQuantities",
    "cell_key",
    "drift_quantities",
    "labels_of",
    "macro_f1_of",
    "rolling_macro_f1",
]


def cell_key(cfg: Mapping[str, Any]) -> dict[str, Any]:
    """The part of a config that the calibration depends on.

    Delay, budget, selector, detector and policy do not change what the
    frozen model sees or how many labels a retrain needs, so one
    calibration serves every cell that shares dataset, features and
    learner. An injected family and its prevalence (E3) change the stream,
    so they join the key when present; other experiments keep a
    four-field key. The attack duration of E7 (``duration_seconds``) does
    not: ``m_a`` is a property of the family, its prevalence and the
    learner (preregistration_v2.md), calibrated once on the longest window.
    """
    ds = cfg["dataset"]
    key: dict[str, Any] = {
        "dataset": ds["name"],
        "target_delta_eps": ds.get("target_delta_eps"),
        "features": cfg.get("features", {}).get("profile"),
        "learner": str(cfg["learner"].get("_target_", "")).rsplit(".", 1)[-1],
    }
    inj = cfg.get("injection") or {}
    if inj.get("family"):
        key["injection"] = {
            "family": str(inj["family"]),
            "prevalence": float(inj["prevalence"]),
            "t0_fraction": float(inj.get("t0_fraction", 1.0 / 3.0)),
        }
    return key


def labels_of(flows: Sequence[Flow]) -> NDArray[np.int8]:
    """Ground-truth labels of ``flows`` (evaluator scope)."""
    with allow_labels("evaluator"):
        return np.fromiter((f.y for f in flows), np.int8, len(flows))


def macro_f1_of(flows: Sequence[Flow], preds: NDArray[np.int8]) -> float:
    """Macro-F1 of the decisions ``preds`` on ``flows``."""
    if len(flows) != len(preds):
        raise ValueError("flows and preds must be aligned")
    return confusion(labels_of(flows), np.asarray(preds, np.int8)).macro_f1


def rolling_macro_f1(
    flows: Sequence[Flow],
    preds: NDArray[np.int8],
    *,
    window: int,
    step: int,
) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    """Macro-F1 over a sliding window of prequential decisions.

    Args:
        flows: Flows in stream order.
        preds: Decisions aligned with ``flows``.
        window: Window length, flows.
        step: Sampling period, flows.

    Returns:
        ``(ends, f1)``: the exclusive end index of each window and its
        macro-F1.
    """
    y = labels_of(flows)
    p = np.asarray(preds, np.int8)
    ends = np.arange(window, len(y) + 1, step, dtype=np.int64)
    f1 = np.array(
        [
            confusion(y[e - window : e], p[e - window : e]).macro_f1
            for e in ends
        ]
    )
    return ends, f1


@dataclass(frozen=True, slots=True)
class DriftQuantities:
    """What the pre-drift model looks like around one onset.

    Attributes:
        eps0: Error rate before the onset, fraction.
        eps1: Error rate after the onset, fraction.
        ks_distance: Two-sample KS statistic between pre- and post-onset
            scores, in [0, 1].
        n_pre: Flows before the onset.
        n_post: Flows after the onset.
    """

    eps0: float
    eps1: float
    ks_distance: float
    n_pre: int
    n_post: int


def drift_quantities(
    pre: Sequence[Flow],
    post: Sequence[Flow],
    scores_pre: NDArray[np.float64],
    scores_post: NDArray[np.float64],
    threshold: float,
) -> DriftQuantities:
    """Measure ``eps0``, ``eps1`` and the KS distance of a frozen model.

    Args:
        pre: Flows before the onset (stream phase only).
        post: Flows after the onset.
        scores_pre: The frozen model's scores on ``pre``.
        scores_post: Its scores on ``post``.
        threshold: Decision threshold.

    Returns:
        The measured quantities.
    """
    if not pre or not post:
        raise ValueError("need flows on both sides of the onset")
    y0, y1 = labels_of(pre), labels_of(post)
    e0 = float(np.mean((scores_pre >= threshold).astype(np.int8) != y0))
    e1 = float(np.mean((scores_post >= threshold).astype(np.int8) != y1))
    ks = float(ks_2samp(scores_pre, scores_post, method="asymp").statistic)
    return DriftQuantities(e0, e1, ks, len(pre), len(post))
