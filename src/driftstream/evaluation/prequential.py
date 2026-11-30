# src/driftstream/evaluation/prequential.py
"""Prequential (test-then-train) evaluator (ARCHITECTURE.md §10.1).

Every scored flow is recorded with its true label, read under
``allow_labels("evaluator")``. The evaluator never feeds anything back to
the system. Every ``sample_every`` flows it emits one row of windowed
metrics over the last ``window`` flows, plus cumulative error counts:
regret against the oracle run is the difference of cumulative errors at
the same sample (runs with the same seed see the same flows in the same
order; ``last_flow_id`` lets the pairing verify it), so no per-flow
output has to be stored.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd

from driftstream.core.guards import allow_labels
from driftstream.core.types import Flow, Prediction
from driftstream.evaluation.metrics import Confusion, confusion, fpr_at_tpr

__all__ = ["PrequentialEvaluator"]


class PrequentialEvaluator:
    """Windowed, faded and cumulative metrics of one run.

    Args:
        window: Flows in the windowed metrics (``w_eval``).
        sample_every: Flows between two metric rows.
        fading_alpha: Fading factor of the faded macro-F1.
        save_predictions: Also keep every prediction (E5 parity).
    """

    def __init__(
        self,
        window: int = 10_000,
        sample_every: int = 1000,
        fading_alpha: float = 0.999,
        save_predictions: bool = False,
    ) -> None:
        if window < 1 or sample_every < 1 or not 0 < fading_alpha <= 1:
            raise ValueError("invalid evaluation parameters")
        self.window, self.sample_every = window, sample_every
        self.alpha = fading_alpha
        self._y = np.zeros(window, np.int8)
        self._p = np.zeros(window, np.int8)
        self._s = np.zeros(window, np.float64)
        self._fade = [0.0, 0.0, 0.0, 0.0]  # tp, fp, tn, fn
        self.n = 0
        self.errors = 0
        self.attacks = 0
        self.family_total: Counter[str] = Counter()
        self.family_hit: Counter[str] = Counter()
        self.rows: list[dict[str, float]] = []
        self.events: list[dict[str, Any]] = []
        self.extra: Callable[[], dict[str, float]] = dict
        self.save_predictions = save_predictions
        self.predictions: list[tuple[int, float, float, int, int]] = []

    def record(self, flow: Flow, pred: Prediction) -> None:
        """Record one scored flow (test-then-train)."""
        with allow_labels("evaluator"):
            y, family = flow.y, flow.family
        i = self.n % self.window
        self._y[i], self._p[i], self._s[i] = y, pred.pred, pred.score
        a = self.alpha
        f = self._fade
        f[0], f[1], f[2], f[3] = f[0] * a, f[1] * a, f[2] * a, f[3] * a
        f[(0 if y else 1) if pred.pred else (3 if y else 2)] += 1.0
        self.n += 1
        self.errors += int(y != pred.pred)
        self.attacks += y
        if y:
            self.family_total[family] += 1
            self.family_hit[family] += pred.pred
        if self.save_predictions:
            self.predictions.append(
                (
                    flow.flow_id,
                    flow.event_time,
                    pred.score,
                    pred.pred,
                    pred.model_version,
                )
            )
        if self.n % self.sample_every == 0:
            self._sample(flow, pred)

    def _sample(self, flow: Flow, pred: Prediction) -> None:
        k = min(self.n, self.window)
        y, p, s = self._y[:k], self._p[:k], self._s[:k]
        cm = confusion(y, p)
        row = {
            "n": float(self.n),
            "t": flow.event_time,
            "last_flow_id": float(flow.flow_id),
            "macro_f1": cm.macro_f1,
            "f1_attack": cm.f1_attack,
            "tpr": cm.tpr,
            "fpr": cm.fpr,
            "fpr_at_tpr90": fpr_at_tpr(y, s, 0.9),
            "faded_macro_f1": Confusion(*self._fade).macro_f1,
            "cum_errors": float(self.errors),
            "cum_attacks": float(self.attacks),
            "model_version": float(pred.model_version),
        }
        row.update(self.extra())
        self.rows.append(row)

    def record_event(
        self, kind: str, t: float, payload: dict[str, Any]
    ) -> None:
        """Record a system event (alarm, promotion, burst, ...).

        The payload is stored as a JSON string, so events of different
        kinds share one Parquet schema.
        """
        self.events.append(
            {
                "kind": kind,
                "t": float(t),
                "detail": json.dumps(payload, default=str),
            }
        )

    def metrics_frame(self) -> pd.DataFrame:
        """The windowed series, one row per sample."""
        return pd.DataFrame(self.rows)

    def events_frame(self) -> pd.DataFrame:
        """System events, in order."""
        return pd.DataFrame(self.events, columns=["kind", "t", "detail"])

    def family_recall(self) -> dict[str, float]:
        """Recall of each attack family over the whole streaming phase."""
        return {
            fam: self.family_hit[fam] / total
            for fam, total in sorted(self.family_total.items())
        }
