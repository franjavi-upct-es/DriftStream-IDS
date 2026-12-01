# src/driftstream/deploy/service.py
"""Service base class and the consume → handle → produce loop (§13.6).

A service is transport-agnostic: it receives decoded messages of its
input topics and returns ``(topic, message)`` pairs to publish. The
:class:`ServiceLoop` does the rest, identically for the in-memory bus and
for Kafka:

1. poll a batch of records (for a micro-batch service, keep polling until
   the batch window has elapsed, like a Structured Streaming trigger);
2. decode each record, skip it if its id was processed recently
   (:class:`~driftstream.deploy.bus.DedupLRU`), hand it to the service;
3. publish the outputs, flush (acks), then commit the offsets.

With ``state_dir`` set, the loop snapshots the service every
``snapshot_every`` records and commits offsets **only** right after a
snapshot. A restarted service restores the snapshot and re-reads the
records after it; its outputs are regenerated deterministically (same
sequence numbers) and the consumers downstream drop the repeats, so the
effect is exactly-once per message (enough for a restart test; no HA).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import cloudpickle
from pydantic import BaseModel

from driftstream.deploy.bus import Consumer, DedupLRU, Producer
from driftstream.deploy.topics import decode, encode, message_id, message_key

__all__ = ["BaseService", "Output", "ServiceLoop"]

#: A message to publish on a base topic.
Output = tuple[str, BaseModel]


class BaseService:
    """Defaults shared by every service.

    Subclasses set :attr:`name` and :attr:`inputs` and implement
    :meth:`handle` (or :meth:`handle_batch`). Attributes listed in
    :attr:`static_attrs` (large read-only stores) are excluded from state
    snapshots and re-attached on restore.
    """

    name = "service"
    inputs: tuple[str, ...] = ()
    #: Process a whole poll batch at once (micro-batch scorers).
    batched = False
    static_attrs: tuple[str, ...] = ()

    def handle(self, topic: str, msg: Any) -> list[Output]:
        """React to one message."""
        raise NotImplementedError

    def handle_batch(self, items: list[tuple[str, Any]]) -> list[Output]:
        """React to a batch (default: one :meth:`handle` call per item)."""
        out: list[Output] = []
        for topic, msg in items:
            out.extend(self.handle(topic, msg))
        return out

    def on_idle(self) -> list[Output]:
        """Called after every poll batch (time-based publishing)."""
        return []

    def stats(self) -> dict[str, Any]:
        """Counters reported at the end of a run."""
        return {}

    # ------------------------------------------------------------ state
    def state(self) -> dict[str, Any]:
        """Mutable state for a snapshot (everything but static stores)."""
        return {
            k: v for k, v in vars(self).items() if k not in self.static_attrs
        }

    def load_state(self, state: dict[str, Any]) -> None:
        """Restore :meth:`state` (static stores stay as constructed)."""
        for key, value in state.items():
            setattr(self, key, value)


class ServiceLoop:
    """Moves records between a transport and a service.

    Args:
        service: The service.
        consumer: Consumer of the service's (scoped) input topics.
        producer: Producer for its outputs.
        prefix: Run prefix of the topic names.
        max_records: Records per poll.
        batch_window: Seconds to accumulate a micro-batch (0: one poll).
        dedup_capacity: Message ids remembered for idempotency.
        state_dir: Where to snapshot the service (``None``: never).
        snapshot_every: Records between snapshots.
        clock: Monotonic clock (tests inject a fake).
    """

    def __init__(
        self,
        service: BaseService,
        consumer: Consumer,
        producer: Producer,
        *,
        prefix: str = "",
        max_records: int = 10_000,
        batch_window: float = 0.0,
        dedup_capacity: int = 100_000,
        state_dir: Path | None = None,
        snapshot_every: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.service = service
        self.consumer = consumer
        self.producer = producer
        self.prefix = prefix
        self.max_records = max_records
        self.batch_window = batch_window
        self.dedup = DedupLRU(dedup_capacity)
        self.state_dir = Path(state_dir) if state_dir is not None else None
        self.snapshot_every = max(1, snapshot_every)
        self._clock = clock
        self._since_snapshot = 0
        self.processed = 0
        self.produced = 0
        if self.state_dir is not None:
            self._restore()

    # --------------------------------------------------------- topics
    def _base(self, topic: str) -> str:
        if self.prefix and topic.startswith(self.prefix + "."):
            return topic[len(self.prefix) + 1 :]
        return topic

    def _full(self, topic: str) -> str:
        return f"{self.prefix}.{topic}" if self.prefix else topic

    # ---------------------------------------------------------- state
    @property
    def _state_file(self) -> Path:
        assert self.state_dir is not None
        return self.state_dir / f"{self.service.name}.pkl"

    def _restore(self) -> None:
        path = self._state_file
        if path.is_file():
            payload = cloudpickle.loads(path.read_bytes())
            self.service.load_state(payload["service"])
            self.dedup = payload["dedup"]

    def snapshot(self) -> None:
        """Write the service state and the dedup set atomically."""
        if self.state_dir is None:
            return
        self.state_dir.mkdir(parents=True, exist_ok=True)
        payload = {"service": self.service.state(), "dedup": self.dedup}
        tmp = self._state_file.with_suffix(".tmp")
        tmp.write_bytes(cloudpickle.dumps(payload))
        tmp.replace(self._state_file)

    # ----------------------------------------------------------- loop
    def _poll(self, timeout: float) -> list[Any]:
        records = self.consumer.poll(self.max_records, timeout)
        if self.batch_window > 0 and records:
            deadline = self._clock() + self.batch_window
            while len(records) < self.max_records:
                left = deadline - self._clock()
                if left <= 0:
                    break
                records.extend(
                    self.consumer.poll(self.max_records - len(records), left)
                )
        return records

    def _publish(self, outputs: list[Output]) -> None:
        for topic, msg in outputs:
            self.producer.produce(
                self._full(topic), message_key(topic, msg), encode(msg)
            )
        self.produced += len(outputs)

    def step(self, timeout: float = 0.0) -> int:
        """Process one poll batch.

        Args:
            timeout: Seconds to wait for the first record.

        Returns:
            Records received (including skipped duplicates).
        """
        records = self._poll(timeout)
        items: list[tuple[str, Any]] = []
        for rec in records:
            topic = self._base(rec.topic)
            msg = decode(topic, rec.value)
            if self.dedup.seen(message_id(topic, msg)):
                continue
            items.append((topic, msg))
        outputs: list[Output] = []
        if items:
            if self.service.batched:
                outputs.extend(self.service.handle_batch(items))
            else:
                for topic, msg in items:
                    outputs.extend(self.service.handle(topic, msg))
        outputs.extend(self.service.on_idle())
        self._publish(outputs)
        self.processed += len(items)
        if records or outputs:
            self.producer.flush()
        if records:
            self._since_snapshot += len(records)
            if self.state_dir is None:
                self.consumer.commit()
            elif self._since_snapshot >= self.snapshot_every:
                self.snapshot()
                self.consumer.commit()
                self._since_snapshot = 0
        return len(records)

    def drain(self) -> int:
        """Step until no record is left (in-memory transport only)."""
        total = 0
        while n := self.step():
            total += n
        return total
