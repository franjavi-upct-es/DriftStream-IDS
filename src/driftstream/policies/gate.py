# src/driftstream/policies/gate.py
"""Promotion-gate wrapper around a retraining policy (P1, §14.3).

The wrapper forwards every call to the inner policy and attaches a
:class:`GateSpec` to each ``Retrain``: the engine then holds out the most
recent labels, compares candidate and champion on them, and promotes only
if the candidate is not worse (or defers when the hold-out is too small).
"""

from __future__ import annotations

from dataclasses import replace

from driftstream.core.actions import Action, GateSpec, Retrain
from driftstream.core.interfaces import AdaptationPolicy, PolicyContext
from driftstream.core.types import DelayedLabel, DriftAlarm

__all__ = ["GatePolicy"]


class GatePolicy:
    """Gate every retrain of ``inner``.

    Args:
        inner: Retraining policy to wrap.
        holdout_fraction: Share of the most recent labels held out.
        epsilon_gate: Allowed macro-F1 loss.
        fpr_slack: Allowed FPR increase.
        min_holdout: Minimum hold-out size (smaller → defer).
    """

    def __init__(
        self,
        inner: AdaptationPolicy,
        holdout_fraction: float = 0.2,
        epsilon_gate: float = 0.01,
        fpr_slack: float = 0.01,
        min_holdout: int = 100,
    ) -> None:
        self.inner = inner
        self.spec = GateSpec(
            holdout_fraction, epsilon_gate, fpr_slack, min_holdout
        )
        self.name = f"{getattr(inner, 'name', 'policy')}+gate"

    def _gated(self, actions: list[Action]) -> list[Action]:
        return [
            replace(a, gate=self.spec) if isinstance(a, Retrain) else a
            for a in actions
        ]

    def on_tick(self, now: float, ctx: PolicyContext) -> list[Action]:
        """Forward and gate."""
        return self._gated(self.inner.on_tick(now, ctx))

    def on_alarm(self, alarm: DriftAlarm, ctx: PolicyContext) -> list[Action]:
        """Forward and gate."""
        return self._gated(self.inner.on_alarm(alarm, ctx))

    def on_label(self, lab: DelayedLabel, ctx: PolicyContext) -> list[Action]:
        """Forward and gate."""
        return self._gated(self.inner.on_label(lab, ctx))
