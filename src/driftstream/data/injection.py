# src/driftstream/data/injection.py
"""Injected-drift streams on real features (E3, ROADMAP T4.5).

E3 bridges E0 (synthetic, exact onset) and E1 (real data, natural onsets):
the stream keeps the **benign** flows of the CIC streaming phase and
splices in **one held-out attack family** from a controlled onset ``t0``
at a controlled prevalence ``pi`` (ARCHITECTURE.md §11.5):

* every other attack family is removed, so ``t0`` is the only onset;
* the held-out family is removed from the warm-up slice too (it is new at
  ``t0`` by construction);
* after ``t0`` a share ``pi`` of the flows are drawn, without replacement
  and in their original order, from the family's flows; their event times
  are redrawn uniformly in ``[t0, t_end]``, so they mix with the benign
  traffic while keeping their own features;
* with a finite attack duration ``A`` (E7), the attack window is
  ``[t0, t0 + A]`` instead: ``pi`` is the share inside the window and the
  traffic after it is benign again;
* when the family has too few flows for ``pi``, benign flows inside the
  attack window are thinned instead, so the prevalence is exact.

The transform is applied after the load-time subsample, with the run's
``synthetic`` child seed.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd

__all__ = ["Transform", "make_injection"]

#: (warm-up rows, stream rows) → (warm-up, stream, onsets, extra meta).
Transform = Callable[
    [pd.DataFrame, pd.DataFrame],
    tuple[pd.DataFrame, pd.DataFrame, list[tuple[str, float]], dict[str, Any]],
]


def make_injection(
    family: str,
    prevalence: float,
    *,
    t0_fraction: float = 1.0 / 3.0,
    duration_seconds: float | None = None,
    seed: int = 0,
) -> Transform:
    """Build the E3 stream transform.

    Args:
        family: Canonical name of the held-out family (e.g. ``DoS Hulk``).
        prevalence: Share ``pi`` of attack flows after ``t0``, in (0, 1).
        t0_fraction: Position of ``t0`` in the streaming phase, in (0, 1).
        duration_seconds: Attack duration ``A`` in seconds of event time
            (E7); ``None`` keeps the attack until the end of the stream
            (E3). A window past the end of the stream is cut there.
        seed: Random seed (``synthetic`` child seed of the run).

    Returns:
        A function applied by :func:`driftstream.data.loaders.load_stream`.
    """
    if not 0.0 < prevalence < 1.0:
        raise ValueError("prevalence must be in (0, 1)")
    if not 0.0 < t0_fraction < 1.0:
        raise ValueError("t0_fraction must be in (0, 1)")
    if duration_seconds is not None and not duration_seconds > 0.0:
        raise ValueError("duration_seconds must be > 0 (or None)")

    def transform(
        warm: pd.DataFrame, stream: pd.DataFrame
    ) -> tuple[
        pd.DataFrame, pd.DataFrame, list[tuple[str, float]], dict[str, Any]
    ]:
        rng = np.random.default_rng(seed)
        attack = stream[stream["family"] == family]
        if attack.empty:
            raise ValueError(f"family {family!r} not in the streaming phase")
        benign = stream[stream["y"] == 0]
        t = benign["event_time"].to_numpy(float)
        t_start, t_end = float(t[0]), float(t[-1])
        t0 = t_start + t0_fraction * (t_end - t_start)
        t_stop = t_end
        if duration_seconds is not None:
            t_stop = min(t0 + float(duration_seconds), t_end)
        post = (t >= t0) & (t <= t_stop)
        n_benign_post = int(post.sum())
        if n_benign_post == 0:
            raise ValueError(
                f"no benign flow in the attack window [{t0}, {t_stop}]: "
                "move t0_fraction into the traffic hours"
            )
        n_needed = round(prevalence / (1.0 - prevalence) * n_benign_post)
        if n_needed > len(attack):
            # Thin benign traffic in the window so that pi stays exact.
            keep_post = int(len(attack) * (1.0 - prevalence) / prevalence)
            idx_post = np.flatnonzero(post)
            drop = rng.choice(
                idx_post, idx_post.size - keep_post, replace=False
            )
            benign = benign.drop(benign.index[np.sort(drop)])
            n_benign_post, n_needed = keep_post, len(attack)
        pick = np.sort(rng.choice(len(attack), n_needed, replace=False))
        injected = attack.iloc[pick].copy()
        injected["event_time"] = np.sort(rng.uniform(t0, t_stop, n_needed))
        out = (
            pd.concat([benign, injected])
            .sort_values("event_time", kind="stable")
            .reset_index(drop=True)
        )
        warm_out = warm[warm["family"] != family]
        meta = {
            "t0": t0,
            "t_attack_end": t_stop,
            "injected_family": family,
            "prevalence": n_needed / (n_needed + n_benign_post),
            "n_injected": int(n_needed),
            "n_benign_post": n_benign_post,
        }
        return warm_out, out, [(f"inject:{family}", t0)], meta

    return transform
