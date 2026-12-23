# src/driftstream/deploy/bus.py
"""Transport abstraction: producer/consumer protocols and an in-memory bus.

Services never talk to Kafka directly. They receive decoded messages and
return messages to publish; :mod:`driftstream.deploy.service` moves bytes
between a :class:`Consumer`, the service and a :class:`Producer`. Two
transports implement the protocols:

* :class:`InMemoryBroker` here: one global, append-only log. Consumers
  read their topics in **global publish order**, which makes the memory
  runtime deterministic (unit tests, the deterministic E5 decomposition);
* :mod:`driftstream.deploy.kafka_io`: Apache Kafka through
  ``confluent-kafka``.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Hashable, Iterable
from dataclasses import dataclass, field
from typing import Protocol

__all__ = [
    "Consumer",
    "DedupLRU",
    "InMemoryBroker",
    "InMemoryConsumer",
    "InMemoryProducer",
    "Producer",
    "Record",
]


@dataclass(frozen=True, slots=True)
class Record:
    """One consumed message.

    Attributes:
        topic: Full (possibly run-scoped) topic name.
        key: Message key.
        value: Encoded message.
        partition: Partition number.
        offset: Offset within the partition.
    """

    topic: str
    key: str | None
    value: bytes
    partition: int = 0
    offset: int = 0


class Producer(Protocol):
    """Publishes encoded messages."""

    def produce(self, topic: str, key: str | None, value: bytes) -> None:
        """Queue one message for ``topic``."""
        ...

    def flush(self, timeout: float = 10.0) -> None:
        """Block until every queued message is acknowledged."""
        ...


class Consumer(Protocol):
    """Reads encoded messages from a fixed set of topics."""

    def poll(self, max_records: int, timeout: float) -> list[Record]:
        """Return up to ``max_records`` records (may be empty)."""
        ...

    def commit(self) -> None:
        """Commit the offsets of every record returned so far."""
        ...

    def close(self) -> None:
        """Release the consumer."""
        ...


@dataclass
class InMemoryBroker:
    """A single-process broker with one global log.

    Every topic has one partition. Each record gets a global sequence
    number, so a consumer of several topics reads them merged in publish
    order.
    """

    by_topic: dict[str, list[tuple[int, Record]]] = field(default_factory=dict)
    seq: int = 0

    def append(self, topic: str, key: str | None, value: bytes) -> None:
        """Append one message (used by :class:`InMemoryProducer`)."""
        log = self.by_topic.setdefault(topic, [])
        log.append((self.seq, Record(topic, key, value, 0, len(log))))
        self.seq += 1

    def producer(self) -> InMemoryProducer:
        """A producer writing to this broker."""
        return InMemoryProducer(self)

    def consumer(self, topics: Iterable[str]) -> InMemoryConsumer:
        """A consumer of ``topics``, starting at the beginning of the log."""
        return InMemoryConsumer(self, tuple(dict.fromkeys(topics)))

    def topic(self, name: str) -> list[Record]:
        """Every record of one topic, in order (tests and the sink)."""
        return [r for _, r in self.by_topic.get(name, [])]


class InMemoryProducer:
    """Producer of an :class:`InMemoryBroker` (synchronous)."""

    def __init__(self, broker: InMemoryBroker) -> None:
        self.broker = broker

    def produce(self, topic: str, key: str | None, value: bytes) -> None:
        """Append to the broker's log."""
        self.broker.append(topic, key, value)

    def flush(self, timeout: float = 10.0) -> None:
        """Nothing is buffered."""


class InMemoryConsumer:
    """Consumer of an :class:`InMemoryBroker` (global publish order)."""

    def __init__(
        self, broker: InMemoryBroker, topics: tuple[str, ...]
    ) -> None:
        self.broker = broker
        self.topics = topics
        self.cursor = dict.fromkeys(topics, 0)
        self.committed = dict(self.cursor)

    def pending(self) -> bool:
        """Whether an unread record of a subscribed topic exists."""
        logs = self.broker.by_topic
        return any(self.cursor[t] < len(logs.get(t, ())) for t in self.topics)

    def poll(self, max_records: int, timeout: float = 0.0) -> list[Record]:
        """Return the next records of the subscribed topics, merged."""
        logs = self.broker.by_topic
        out: list[Record] = []
        while len(out) < max_records:
            best: str | None = None
            best_seq = -1
            for t in self.topics:
                log = logs.get(t)
                i = self.cursor[t]
                if log is not None and i < len(log):
                    seq = log[i][0]
                    if best is None or seq < best_seq:
                        best, best_seq = t, seq
            if best is None:
                break
            out.append(logs[best][self.cursor[best]][1])
            self.cursor[best] += 1
        return out

    def commit(self) -> None:
        """Remember the cursors (restart tests rewind to them)."""
        self.committed = dict(self.cursor)

    def rewind(self) -> None:
        """Go back to the last commit (simulates a consumer restart)."""
        self.cursor = dict(self.committed)

    def close(self) -> None:
        """Nothing to release."""


class DedupLRU:
    """Bounded set of recently processed message ids (§13.6).

    Consumers are at-least-once: after a restart, records after the last
    committed offset are delivered again. A service remembers the ids of
    the last ``capacity`` messages it processed and skips repeats, which
    makes its processing idempotent.

    Args:
        capacity: Ids remembered.
    """

    def __init__(self, capacity: int = 100_000) -> None:
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        self.capacity = capacity
        self._seen: OrderedDict[Hashable, None] = OrderedDict()
        self.duplicates = 0

    def seen(self, key: Hashable) -> bool:
        """Return whether ``key`` was seen, and remember it."""
        if key in self._seen:
            self._seen.move_to_end(key)
            self.duplicates += 1
            return True
        self._seen[key] = None
        if len(self._seen) > self.capacity:
            self._seen.popitem(last=False)
        return False

    def __len__(self) -> int:
        return len(self._seen)
