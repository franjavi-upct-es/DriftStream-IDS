# src/driftstream/data/synthetic.py
"""Synthetic streams with a known drift (E0, ROADMAP T3.10).

**Gaussian mean shift** (changes ``P(x)`` and ``P(y|x)``). Two balanced
classes differ in the first feature: benign ``x0 ~ N(-a, 1)``, attack
``x0 ~ N(+a, 1)``; the other ``dim - 1`` features are ``N(0, 1)`` noise.
With ``a = Φ⁻¹(1 - eps0)`` the threshold rule ``x0 > 0`` has error
``eps0``. At ``t0`` the attack mean moves to ``a - s`` with

    s = a + Φ⁻¹(eps0 + 2 Δε)

so the pre-drift rule's error becomes exactly ``eps0 + Δε`` (each class
contributes half of the error). The jump ``Δε`` is therefore known in
closed form. At the same time the attack mean moves by
``b = sqrt((2a)² - (2a - s)²)`` along ``f_1``, which keeps the class
separation at ``2a``: the post-drift Bayes error stays ``eps0`` and the
whole jump is recoverable by retraining (assumption A6). Without that
offset the classes would overlap after the drift (Bayes error ≈ 0.19 for
``Δε = 0.2``), leaving only a small, noise-level gap to recover (E0
pilot, lab notebook 2026-11-25).

**SEA control** (changes ``P(y|x)`` only). River's ``synth.SEA`` with an
abrupt switch between two variants at ``t0`` (what ``ConceptDriftStream``
with ``width = 1`` would do, built directly because that class overflows
in River 0.27): the
features keep their distribution, only the labelling threshold moves, so
the scores of a fixed model do not change (H2's negative control). Its
``Δε`` is measured on the generated stream, not targeted.

Arrivals are a Poisson process with rate ``rate`` (flows per second).
"""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np
from scipy.stats import norm

from driftstream.core.types import Features, Flow
from driftstream.data.loaders import StreamData

__all__ = ["gaussian_shift_parameters", "gaussian_shift_stream", "sea_stream"]

_ROUNDING = 1e-9  # tolerance on the separation identity
_HALF = 0.5  # balanced classes; also the upper bound of eps0
T_START = 1_000_000_000.0  # arbitrary epoch origin of synthetic streams
_SEA_THRESHOLDS = (8.0, 9.0, 7.0, 9.5)  # River's SEA variants


def gaussian_shift_parameters(
    eps0: float, delta_eps: float
) -> tuple[float, float]:
    """Return ``(a, s)``: class separation and post-drift mean shift.

    Args:
        eps0: Pre-drift error of the threshold rule, in (0, 0.5).
        delta_eps: Target error jump, with ``eps0 + 2 Δε < 1``.

    Raises:
        ValueError: If the targets are not achievable.
    """
    if not 0.0 < eps0 < _HALF:
        raise ValueError("eps0 must be in (0, 0.5)")
    if delta_eps < 0.0 or eps0 + 2 * delta_eps >= 1.0:
        raise ValueError("need eps0 + 2*delta_eps < 1")
    a = float(norm.ppf(1.0 - eps0))
    s = a + float(norm.ppf(eps0 + 2.0 * delta_eps))
    return a, s


def recoverable_offset(a: float, s: float) -> float:
    """Shift of the attack mean along ``f_1`` that keeps the drift recoverable.

    After the drift the attack mean moves from ``(a, 0)`` to
    ``(a - s, b)``. With ``b = sqrt((2a)^2 - (2a - s)^2)`` the distance
    between the class means stays ``2a``, so the post-drift Bayes error is
    still ``eps0``. The pre-drift rule ``x_0 >= 0`` only looks at ``f_0``,
    so its error still rises by exactly ``Δε``: the whole jump can be
    recovered by retraining (assumption A6, theory.md §2).

    Args:
        a: Pre-drift half-separation of the class means.
        s: Shift of the attack mean along ``f_0``.

    Returns:
        The offset ``b`` (>= 0).
    """
    gap = (2.0 * a) ** 2 - (2.0 * a - s) ** 2
    if gap < -_ROUNDING:  # Δε = 0 gives s ≈ 0 up to rounding
        raise ValueError("shift too large to keep the separation")
    return float(np.sqrt(max(gap, 0.0)))


def _times(n: int, rate: float, rng: np.random.Generator) -> np.ndarray:
    if rate <= 0:
        raise ValueError("rate must be > 0")
    return T_START + np.cumsum(rng.exponential(1.0 / rate, n))


def gaussian_shift_stream(
    *,
    n_samples: int,
    n_warm: int,
    t0_index: int,
    rate: float,
    target_delta_eps: float,
    rng: np.random.Generator,
    dim: int = 10,
    eps0: float = 0.05,
) -> StreamData:
    """Build the Gaussian mean-shift stream.

    Args:
        n_samples: Total samples (warm-up included).
        n_warm: Leading samples used as the labelled warm-up slice.
        t0_index: Index of the first post-drift sample (> ``n_warm``).
        rate: Arrival rate, flows per second.
        target_delta_eps: Error jump ``Δε`` of the pre-drift rule.
        rng: Random generator (``synthetic`` child seed).
        dim: Number of features.
        eps0: Pre-drift error of the threshold rule.

    Returns:
        The stream, with the onset and the true ``eps0``/``eps1`` in
        ``meta``.
    """
    if not 0 < n_warm < t0_index < n_samples:
        raise ValueError("need 0 < n_warm < t0_index < n_samples")
    a, s = gaussian_shift_parameters(eps0, target_delta_eps)
    b = recoverable_offset(a, s)
    y = (rng.random(n_samples) < _HALF).astype(int)
    mean = np.where(y == 1, a, -a)
    post = np.arange(n_samples) >= t0_index
    moved = post & (y == 1)
    mean = np.where(moved, a - s, mean)
    x = rng.normal(0.0, 1.0, (n_samples, dim))
    x[:, 0] += mean
    x[:, 1] += np.where(moved, b, 0.0)
    t = _times(n_samples, rate, rng)
    names = tuple(f"f_{j}" for j in range(dim))
    rows: list[Features] = [
        dict(zip(names, map(float, r), strict=True)) for r in x
    ]
    families = np.where(y == 1, "ATTACK", "BENIGN")

    def flows() -> Iterator[Flow]:
        for i in range(n_warm, n_samples):
            yield Flow(i, float(t[i]), rows[i], int(y[i]), str(families[i]))

    return StreamData(
        name="synth_gaussian",
        warm_x=rows[:n_warm],
        warm_y=[int(v) for v in y[:n_warm]],
        flows=flows(),
        numeric=names,
        onsets=[("ATTACK-shift", float(t[t0_index]))],
        meta={
            "rate": rate,
            "eps0": eps0,
            "eps1": eps0 + target_delta_eps,
            "delta_eps": target_delta_eps,
            "a": a,
            "shift": s,
            "offset_f1": b,
            "bayes_eps1": eps0,
            "t0": float(t[t0_index]),
            "n_warm": n_warm,
            "n_pre_flows": t0_index - n_warm,
            "n_stream": n_samples - n_warm,
            "stream_start": float(t[n_warm]),
            "stream_end": float(t[-1]),
        },
    )


def sea_stream(
    *,
    n_samples: int,
    n_warm: int,
    t0_index: int,
    rate: float,
    rng: np.random.Generator,
    variant_before: int = 0,
    variant_after: int = 2,
    noise: float = 0.0,
) -> StreamData:
    """Build the SEA stream with an abrupt ``P(y|x)`` drift at ``t0``.

    Args:
        n_samples: Total samples (warm-up included).
        n_warm: Leading samples used as the labelled warm-up slice.
        t0_index: Index of the first post-drift sample.
        rate: Arrival rate, flows per second.
        rng: Random generator (``synthetic`` child seed).
        variant_before: SEA variant before the drift.
        variant_after: SEA variant after the drift.
        noise: SEA label noise.

    Returns:
        The stream; ``meta["delta_eps"]`` is the measured error jump of the
        pre-drift labelling rule.
    """
    from river.datasets import synth  # noqa: PLC0415 (heavy import)

    if not 0 < n_warm < t0_index < n_samples:
        raise ValueError("need 0 < n_warm < t0_index < n_samples")
    seed = int(rng.integers(0, 2**31 - 1))
    # An abrupt switch between two SEA generators. River's
    # ``ConceptDriftStream(width=1)`` would be equivalent, but in River 0.27
    # its sigmoid overflows (``math.exp``) far from the drift position.
    before = synth.SEA(variant=variant_before, noise=noise, seed=seed)
    after = synth.SEA(variant=variant_after, noise=noise, seed=seed + 1)
    rows: list[Features] = []
    ys: list[int] = []
    for gen, n in ((before, t0_index), (after, n_samples - t0_index)):
        for x, label in gen.take(n):
            rows.append({f"f_{k}": float(v) for k, v in x.items()})
            ys.append(int(label))
    y = np.asarray(ys)
    t = _times(n_samples, rate, rng)
    thr = _SEA_THRESHOLDS[variant_before]
    rule = np.array(
        [int(float(r["f_0"]) + float(r["f_1"]) > thr) for r in rows]
    )
    err = rule != y
    eps0 = float(err[:t0_index].mean())
    eps1 = float(err[t0_index:].mean())
    families = np.where(y == 1, "ATTACK", "BENIGN")

    def flows() -> Iterator[Flow]:
        for i in range(n_warm, n_samples):
            yield Flow(i, float(t[i]), rows[i], int(y[i]), str(families[i]))

    return StreamData(
        name="synth_sea",
        warm_x=rows[:n_warm],
        warm_y=ys[:n_warm],
        flows=flows(),
        numeric=("f_0", "f_1", "f_2"),
        onsets=[("SEA-variant", float(t[t0_index]))],
        meta={
            "rate": rate,
            "eps0": eps0,
            "eps1": eps1,
            "delta_eps": eps1 - eps0,
            "t0": float(t[t0_index]),
            "n_warm": n_warm,
            "n_pre_flows": t0_index - n_warm,
            "n_stream": n_samples - n_warm,
            "stream_start": float(t[n_warm]),
            "stream_end": float(t[-1]),
        },
    )
