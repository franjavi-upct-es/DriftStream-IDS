# src/driftstream/core/registry.py
"""Model registry: interface and in-memory implementation (§14.2).

Simulate mode uses :class:`InMemoryRegistry`; stream mode uses the MLflow
implementation in ``driftstream.deploy`` with the same interface, so the
lifecycle logic is identical in both modes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

__all__ = ["InMemoryRegistry", "ModelRecord", "ModelRegistry"]


@dataclass(frozen=True, slots=True)
class ModelRecord:
    """Metadata of one registered model version.

    Attributes:
        version: Version number (1 = warm-up model).
        registered_at: Event time of registration, seconds.
        parent: Version this one replaced (``None`` for the first).
        n_train: Labels used for fitting.
        since: Event-time origin of the training labels.
        info: Gate metrics and other free-form metadata.
        blob: Serialised model, if snapshots are kept.
    """

    version: int
    registered_at: float
    parent: int | None
    n_train: int
    since: float | None = None
    info: dict[str, Any] = field(default_factory=dict)
    blob: bytes | None = None


class ModelRegistry(Protocol):
    """Where promoted models are recorded."""

    def register(self, record: ModelRecord) -> None:
        """Store a new version and make it the champion."""
        ...

    @property
    def champion(self) -> ModelRecord | None:
        """The model in production."""
        ...


class InMemoryRegistry:
    """Registry kept in memory for the duration of one simulation."""

    def __init__(self) -> None:
        self.records: list[ModelRecord] = []

    def register(self, record: ModelRecord) -> None:
        """Store a new version and make it the champion.

        Raises:
            ValueError: If versions do not increase.
        """
        if self.records and record.version <= self.records[-1].version:
            raise ValueError("model versions must increase")
        self.records.append(record)

    @property
    def champion(self) -> ModelRecord | None:
        """The last registered version."""
        return self.records[-1] if self.records else None
