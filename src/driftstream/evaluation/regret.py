# src/driftstream/evaluation/regret.py
"""Label-latency regret, paired with the oracle run (§4.5, §10.2).

Both metric series carry cumulative error counts at the same sample
indices. Pairing checks that the two runs saw the same flows
(``last_flow_id`` equal at every sample), then

    R = cum_errors_run - cum_errors_oracle

over the whole run or between two sample times, reported per 1,000 flows.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

__all__ = ["Regret", "paired_regret"]


@dataclass(frozen=True, slots=True)
class Regret:
    """Regret of a run against its oracle.

    Attributes:
        excess_errors: Extra errors of the run.
        n_flows: Flows in the compared interval.
        per_1000: Extra errors per 1,000 flows.
    """

    excess_errors: float
    n_flows: float
    per_1000: float


def _aligned(run: pd.DataFrame, oracle: pd.DataFrame) -> int:
    n = min(len(run), len(oracle))
    if n == 0:
        raise ValueError("empty metric series")
    a = run["last_flow_id"].to_numpy()[:n]
    b = oracle["last_flow_id"].to_numpy()[:n]
    if not np.array_equal(a, b):
        raise ValueError("runs saw different flows: cannot pair them")
    return n


def paired_regret(
    run: pd.DataFrame,
    oracle: pd.DataFrame,
    *,
    t_start: float | None = None,
    t_end: float | None = None,
) -> Regret:
    """Regret of ``run`` against ``oracle``, optionally in a time interval.

    Args:
        run: Metrics frame of the run (``t``, ``n``, ``cum_errors``,
            ``last_flow_id``).
        oracle: Metrics frame of the oracle run with the same seed.
        t_start: Interval start (sample time), seconds; default: start.
        t_end: Interval end (sample time), seconds; default: end.

    Returns:
        Excess errors and their rate per 1,000 flows.
    """
    n = _aligned(run, oracle)
    t = run["t"].to_numpy()[:n]
    idx = np.flatnonzero(
        (t >= (t_start if t_start is not None else -np.inf))
        & (t <= (t_end if t_end is not None else np.inf))
    )
    if idx.size == 0:
        return Regret(0.0, 0.0, 0.0)
    cr, co = run["cum_errors"].to_numpy(), oracle["cum_errors"].to_numpy()
    nn = run["n"].to_numpy()
    lo, hi = idx[0], idx[-1]
    base_r = cr[lo - 1] if lo > 0 else 0.0
    base_o = co[lo - 1] if lo > 0 else 0.0
    base_n = nn[lo - 1] if lo > 0 else 0.0
    excess = float((cr[hi] - base_r) - (co[hi] - base_o))
    flows = float(nn[hi] - base_n)
    return Regret(excess, flows, 1000.0 * excess / flows if flows else 0.0)
