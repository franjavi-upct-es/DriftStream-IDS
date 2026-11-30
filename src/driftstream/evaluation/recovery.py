# src/driftstream/evaluation/recovery.py
"""Recovery time with censoring (ARCHITECTURE.md §10.2).

``tau_rec`` is the first sample time ``t > t0`` from which the run's
windowed macro-F1 stays at least ``(1 - kappa)`` times the oracle's for
``w_stab`` consecutive samples. Run and oracle series are aligned by
sample index (same seed, same flows). If the condition is never met
before ``t_end`` the recovery is right-censored at ``t_end - t0``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

__all__ = ["Recovery", "recovery_time"]


@dataclass(frozen=True, slots=True)
class Recovery:
    """Outcome of :func:`recovery_time`.

    Attributes:
        tau: Recovery time, or the censoring time, seconds after ``t0``.
        censored: Whether recovery was not observed.
    """

    tau: float
    censored: bool


def recovery_time(
    t: NDArray[np.float64],
    f1_run: NDArray[np.float64],
    f1_oracle: NDArray[np.float64],
    *,
    t0: float,
    t_end: float,
    kappa: float = 0.05,
    w_stab: int = 5,
) -> Recovery:
    """Compute the recovery time after one onset.

    Args:
        t: Sample times, seconds (increasing).
        f1_run: Windowed macro-F1 of the run at each sample.
        f1_oracle: Windowed macro-F1 of the oracle at the same samples.
        t0: Onset time, seconds.
        t_end: End of the observation window (next onset or stream end).
        kappa: Relative tolerance to the oracle.
        w_stab: Consecutive samples that must satisfy the condition.

    Returns:
        The (possibly censored) recovery time.
    """
    t, a, b = (np.asarray(v, dtype=float) for v in (t, f1_run, f1_oracle))
    if not (t.shape == a.shape == b.shape):
        raise ValueError("series must be aligned")
    if w_stab < 1:
        raise ValueError("w_stab must be >= 1")
    sel = np.flatnonzero((t > t0) & (t <= t_end))
    ok = a[sel] >= (1.0 - kappa) * b[sel]
    run = 0
    for j, flag in enumerate(ok):
        run = run + 1 if flag else 0
        if run == w_stab:
            first = sel[j - w_stab + 1]
            return Recovery(float(t[first] - t0), False)
    return Recovery(float(t_end - t0), True)
