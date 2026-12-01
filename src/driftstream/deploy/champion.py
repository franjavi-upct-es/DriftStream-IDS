# src/driftstream/deploy/champion.py
"""Where the updater publishes the production model and the scorer finds it.

A *champion pointer* is ``(version, revision)``: ``version`` changes on a
promotion (the simulator's model version) and ``revision`` on a new
snapshot of an online learner within a version (``LearnOne`` updates of
an ARF). The scorer polls the pointer once per micro-batch and reloads the
snapshot only when it changed (ARCHITECTURE.md §13.7).

Three stores implement :class:`ChampionStore`: in memory (memory
runtime), a directory with atomic pointer updates (default for local
Kafka runs; also readable by a Spark driver on the same disk) and the
MLflow Model Registry (:mod:`driftstream.deploy.registry_mlflow`).

Snapshots are cloudpickle blobs produced by this project: trusted
artefacts only (ARCHITECTURE.md §17).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

__all__ = [
    "ChampionStore",
    "FileChampionStore",
    "MemoryChampionStore",
    "Pointer",
]

#: ``(version, revision)`` of a published model.
Pointer = tuple[int, int]


class ChampionStore(Protocol):
    """Publishes and serves the production model."""

    def publish(
        self, version: int, revision: int, blob: bytes, meta: dict[str, Any]
    ) -> None:
        """Store a snapshot and make it the champion."""
        ...

    def pointer(self) -> Pointer | None:
        """The current champion, or ``None`` before the first publish."""
        ...

    def load(self, pointer: Pointer) -> bytes:
        """Snapshot of a published model."""
        ...


@dataclass
class MemoryChampionStore:
    """Champion store kept in one process (memory runtime and tests)."""

    blobs: dict[Pointer, bytes] = field(default_factory=dict)
    meta: dict[Pointer, dict[str, Any]] = field(default_factory=dict)
    current: Pointer | None = None

    def publish(
        self, version: int, revision: int, blob: bytes, meta: dict[str, Any]
    ) -> None:
        """Store and point to the snapshot."""
        ptr = (version, revision)
        self.blobs[ptr] = blob
        self.meta[ptr] = dict(meta)
        self.current = ptr

    def pointer(self) -> Pointer | None:
        """The current champion."""
        return self.current

    def load(self, pointer: Pointer) -> bytes:
        """Snapshot of ``pointer``."""
        return self.blobs[pointer]


class FileChampionStore:
    """Champion store in a directory, safe for concurrent readers.

    Layout: ``v0001r000000.pkl`` snapshots plus ``champion.json``. Both are
    written to a temporary file and moved into place with
    :func:`os.replace`, so a reader never sees a partial file. Only the
    last ``keep_revisions`` revisions of a version are kept; promoted
    versions (revision 0) are always kept.

    Args:
        root: Directory of the store.
        keep_revisions: Revisions kept per version.
    """

    POINTER = "champion.json"

    def __init__(self, root: Path, keep_revisions: int = 3) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.keep_revisions = max(1, keep_revisions)

    @staticmethod
    def _name(pointer: Pointer) -> str:
        return f"v{pointer[0]:04d}r{pointer[1]:06d}.pkl"

    def _write(self, name: str, data: bytes) -> None:
        tmp = self.root / f".{name}.{os.getpid()}.tmp"
        tmp.write_bytes(data)
        os.replace(tmp, self.root / name)

    def publish(
        self, version: int, revision: int, blob: bytes, meta: dict[str, Any]
    ) -> None:
        """Write the snapshot, then move the pointer to it."""
        name = self._name((version, revision))
        self._write(name, blob)
        payload = {"version": version, "revision": revision, "file": name}
        payload["meta"] = meta
        self._write(self.POINTER, json.dumps(payload, default=str).encode())
        self._prune(version, revision)

    def _prune(self, version: int, revision: int) -> None:
        stale = revision - self.keep_revisions
        for path in self.root.glob(f"v{version:04d}r*.pkl"):
            rev = int(path.stem.split("r", 1)[1])
            if 0 < rev <= stale:
                path.unlink(missing_ok=True)

    def pointer(self) -> Pointer | None:
        """The current champion (``None`` before the first publish)."""
        try:
            data = json.loads((self.root / self.POINTER).read_text())
        except FileNotFoundError:
            return None
        return int(data["version"]), int(data["revision"])

    def load(self, pointer: Pointer) -> bytes:
        """Snapshot of ``pointer``."""
        return (self.root / self._name(pointer)).read_bytes()
