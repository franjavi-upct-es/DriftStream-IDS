# src/driftstream/seeds.py
"""Per-component random streams from one run seed (ARCHITECTURE §15.2).

One integer ``seed`` per run is expanded with
:class:`numpy.random.SeedSequence` into independent children, one per
component. A child depends only on ``(seed, component index)``, so two
configurations with the same seed share e.g. the same subsample and the
same delay draws, which makes paired comparisons possible.
"""

from __future__ import annotations

import numpy as np

__all__ = ["COMPONENTS", "child_seeds", "generators"]

#: Component order is part of the reproducibility contract: append only.
COMPONENTS: tuple[str, ...] = (
    "subsample",
    "oracle_delay",
    "selector",
    "learner",
    "detector_perm",
    "synthetic",
)


def _sequence(seed: int, component: str) -> np.random.SeedSequence:
    if seed < 0:
        raise ValueError(f"seed must be >= 0, got {seed}")
    idx = COMPONENTS.index(component)
    return np.random.SeedSequence(seed, spawn_key=(idx,))


def child_seeds(seed: int) -> dict[str, int]:
    """Return one 32-bit integer per component (for manifests and libraries).

    Args:
        seed: Run seed.

    Returns:
        Component name → integer seed.
    """
    return {
        c: int(_sequence(seed, c).generate_state(1, dtype=np.uint32)[0])
        for c in COMPONENTS
    }


def generators(seed: int) -> dict[str, np.random.Generator]:
    """Return one independent NumPy generator per component.

    Args:
        seed: Run seed.

    Returns:
        Component name → generator.
    """
    return {c: np.random.default_rng(_sequence(seed, c)) for c in COMPONENTS}
