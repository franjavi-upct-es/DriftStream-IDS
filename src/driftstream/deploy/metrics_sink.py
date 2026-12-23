# src/driftstream/deploy/metrics_sink.py
"""Metrics sink: every topic → Parquet for offline evaluation (T5.6).

The sink only persists; evaluation is done afterwards by
:mod:`driftstream.deploy.parity` with the **same** evaluation module as
the simulator. Each record gets ``sink_wall_ms`` (end-to-end latency for
E6). Nested fields (command actions, gate metrics) are stored as JSON
strings so every topic has a flat Parquet schema.

Output: ``<out_dir>/topics/<topic>.parquet``, rewritten on every
:meth:`MetricsSink.flush`; ``progress.json`` holds the number of scored
flows seen so the runtime can tell when the replay has been scored.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pandas as pd

from driftstream.deploy.clock import wall_ms
from driftstream.deploy.schemas import ControlCommand, ModelUpdate
from driftstream.deploy.service import BaseService, Output
from driftstream.deploy.topics import (
    COMMANDS,
    DRIFT,
    FLOWS_SCORED,
    LABELS_DELAYED,
    LABELS_REQUESTS,
    MODEL_UPDATES,
)

__all__ = ["SINK_TOPICS", "MetricsSink", "read_topic"]

#: Topics the sink persists.
SINK_TOPICS = (
    FLOWS_SCORED,
    LABELS_REQUESTS,
    LABELS_DELAYED,
    DRIFT,
    COMMANDS,
    MODEL_UPDATES,
)


def _row(msg: Any) -> dict[str, Any]:
    row: dict[str, Any] = msg.model_dump(mode="json")
    if isinstance(msg, ControlCommand):
        row["actions"] = json.dumps(row["actions"])
        row["n_actions"] = len(msg.actions)
        row["cmds"] = ",".join(a.cmd for a in msg.actions)
    elif isinstance(msg, ModelUpdate):
        row["gate"] = json.dumps(row["gate"])
    row.pop("schema_version", None)
    return row


def read_topic(run_dir: Path, topic: str) -> pd.DataFrame:
    """One persisted topic of a stream run (empty frame if absent)."""
    path = Path(run_dir) / "topics" / f"{topic}.parquet"
    return pd.read_parquet(path) if path.is_file() else pd.DataFrame()


class MetricsSink(BaseService):
    """Collect rows of every topic and write them as Parquet.

    Args:
        out_dir: Run output directory.
        flush_every: Rows between automatic flushes (0: only on demand).
        progress_seconds: Minimum wall time between progress writes.
    """

    name = "metrics-sink"
    inputs = SINK_TOPICS
    static_attrs = ("out_dir",)

    def __init__(
        self,
        out_dir: Path,
        flush_every: int = 0,
        progress_seconds: float = 0.5,
    ) -> None:
        self.out_dir = Path(out_dir)
        self.flush_every = flush_every
        self.progress_seconds = progress_seconds
        self._last_progress = float("-inf")
        self.rows: dict[str, list[dict[str, Any]]] = {
            t: [] for t in SINK_TOPICS
        }
        self.scored = 0
        self.final = False
        self._unflushed = 0

    def handle(self, topic: str, msg: Any) -> list[Output]:
        """Store one record."""
        row = _row(msg)
        row["sink_wall_ms"] = wall_ms()
        self.rows[topic].append(row)
        if topic == FLOWS_SCORED:
            self.scored += 1
        if isinstance(msg, ControlCommand) and msg.final:
            self.final = True
        self._unflushed += 1
        if self.flush_every and self._unflushed >= self.flush_every:
            self.flush()
        return []

    def stats(self) -> dict[str, Any]:
        """Rows persisted per topic."""
        return {
            "scored": self.scored,
            **{f"rows_{t}": len(r) for t, r in self.rows.items()},
        }

    def on_idle(self) -> list[Output]:
        """Refresh the progress file (at most every ``progress_seconds``)."""
        now = time.monotonic()
        if now - self._last_progress >= self.progress_seconds:
            self.write_progress()
        return []

    def write_progress(self) -> None:
        """Atomically write ``progress.json``."""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.out_dir / f".progress.{os.getpid()}.tmp"
        tmp.write_text(
            json.dumps({"scored": self.scored, "final": self.final})
        )
        os.replace(tmp, self.out_dir / "progress.json")
        self._last_progress = time.monotonic()

    def flush(self) -> None:
        """Write every topic collected so far."""
        root = self.out_dir / "topics"
        root.mkdir(parents=True, exist_ok=True)
        for topic, rows in self.rows.items():
            frame = pd.DataFrame(rows)
            tmp = root / f".{topic}.parquet.tmp"
            frame.to_parquet(tmp, index=False)
            os.replace(tmp, root / f"{topic}.parquet")
        self._unflushed = 0
        self.write_progress()
