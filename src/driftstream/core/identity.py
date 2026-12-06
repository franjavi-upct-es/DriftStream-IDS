# src/driftstream/core/identity.py
"""Identity hashes of runs.

A run is identified by the hash of its resolved config (without the keys
that do not change its result) plus its seed. The simulator writes to
``<output_root>/<experiment>/<run_hash>/seed=<seed>/`` and the analysis
uses the same function to detect duplicate copies, so the rule lives here
(``analysis`` may not import ``simulate``).
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

import yaml

__all__ = ["IDENTITY_EXCLUDED", "config_hash", "run_hash"]

IDENTITY_EXCLUDED = (
    "seed",
    "output_root",
    "track_mlflow",
    "hydra",
    "skip_if_done",
)


def config_hash(cfg: Mapping[str, Any]) -> str:
    """First 8 hex digits of the SHA-256 of the canonical config."""
    ident = {k: v for k, v in cfg.items() if k not in IDENTITY_EXCLUDED}
    text = yaml.safe_dump(ident, sort_keys=True, default_flow_style=False)
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def run_hash(cfg: Mapping[str, Any]) -> str:
    """Identity hash of a simulator run.

    :func:`config_hash` without the ``stream`` node, which only the Kafka
    testbed reads, and without a null ``slice`` (the same as no slice).
    Otherwise every edit of ``configs/stream`` renames every simulator run,
    ``skip_if_done`` misses them and the whole suite runs again, leaving
    duplicate copies that the analysis would count as independent runs.
    """
    ident = {k: v for k, v in cfg.items() if k != "stream"}
    if ident.get("slice") is None:
        ident.pop("slice", None)
    return config_hash(ident)
