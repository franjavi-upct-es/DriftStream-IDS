# src/driftstream/learners/serialization.py
"""Snapshot / restore of learners (cloudpickle).

Snapshots are trusted artefacts produced by this project (pickle is an
execution vector: never restore a snapshot from an untrusted source;
ARCHITECTURE.md §17).
"""

from __future__ import annotations

from typing import Any

import cloudpickle

__all__ = ["restore", "snapshot"]


def snapshot(obj: Any) -> bytes:
    """Serialise a learner."""
    blob: bytes = cloudpickle.dumps(obj)
    return blob


def restore(blob: bytes) -> Any:
    """Restore a learner serialised by :func:`snapshot` (trusted only)."""
    return cloudpickle.loads(blob)
