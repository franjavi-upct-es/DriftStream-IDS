# src/driftstream/deploy/kafka_io.py
"""Apache Kafka transport through ``confluent-kafka`` (§13.6).

* Producers are idempotent with ``acks=all``: a retried send is written
  once, in order.
* Consumers are at-least-once: auto-commit is off and the service loop
  commits only after the outputs of a batch are acknowledged; repeats
  after a restart are skipped by :class:`~driftstream.deploy.bus.DedupLRU`.
* Every run uses its own topic prefix and consumer groups, created and
  deleted here with the admin client, so runs never see each other.

``confluent_kafka`` is imported lazily: the core library and the memory
runtime do not need it (``uv sync --extra stream``).
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Iterable, Mapping
from typing import Any

from driftstream.deploy.bus import Record
from driftstream.deploy.topics import TOPICS, scoped

__all__ = [
    "KafkaConsumer",
    "KafkaProducer",
    "consumer_lag",
    "delete_topics",
    "end_offsets",
    "ensure_topics",
    "wait_for_broker",
]


def _ck() -> Any:
    try:
        import confluent_kafka  # noqa: PLC0415
        import confluent_kafka.admin  # noqa: PLC0415
    except ImportError as err:  # pragma: no cover - env-dependent
        raise RuntimeError(
            "stream mode needs confluent-kafka: uv sync --extra stream"
        ) from err
    return confluent_kafka


class KafkaProducer:
    """Idempotent producer (``enable.idempotence``, ``acks=all``).

    Args:
        bootstrap: ``host:port`` list.
        client_id: Client id (service name).
        linger_ms: Batching delay; small values favour latency.
        extra: Additional librdkafka settings.
    """

    def __init__(
        self,
        bootstrap: str,
        client_id: str,
        *,
        linger_ms: int = 5,
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        conf: dict[str, Any] = {
            "bootstrap.servers": bootstrap,
            "client.id": client_id,
            "enable.idempotence": True,
            "acks": "all",
            "linger.ms": linger_ms,
            "compression.type": "lz4",
            "queue.buffering.max.messages": 1_000_000,
        }
        conf.update(extra or {})
        self._p = _ck().Producer(conf)
        self.errors: list[str] = []

    def _report(self, err: Any, _msg: Any) -> None:
        if err is not None:
            self.errors.append(str(err))

    def produce(self, topic: str, key: str | None, value: bytes) -> None:
        """Queue a message; block briefly if the local queue is full."""
        while True:
            try:
                self._p.produce(
                    topic, value=value, key=key, on_delivery=self._report
                )
                break
            except BufferError:
                self._p.poll(0.05)
        self._p.poll(0)

    def flush(self, timeout: float = 30.0) -> None:
        """Wait for every queued message to be acknowledged.

        Raises:
            RuntimeError: If messages are still queued or failed.
        """
        left = self._p.flush(timeout)
        if left or self.errors:
            raise RuntimeError(
                f"kafka produce failed ({left} unsent): {self.errors[:3]}"
            )


class KafkaConsumer:
    """At-least-once consumer of a fixed set of topics.

    Args:
        bootstrap: ``host:port`` list.
        group: Consumer group id (one per service and run).
        topics: Full topic names.
        extra: Additional librdkafka settings.
    """

    def __init__(
        self,
        bootstrap: str,
        group: str,
        topics: Iterable[str],
        *,
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        conf: dict[str, Any] = {
            "bootstrap.servers": bootstrap,
            "group.id": group,
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
            "enable.partition.eof": False,
            "fetch.wait.max.ms": 50,
        }
        conf.update(extra or {})
        self._c = _ck().Consumer(conf)
        self._c.subscribe(list(topics))
        self._dirty = False

    def poll(self, max_records: int, timeout: float) -> list[Record]:
        """Fetch up to ``max_records`` records within ``timeout`` seconds."""
        msgs = self._c.consume(num_messages=max_records, timeout=timeout)
        out: list[Record] = []
        for m in msgs:
            if m.error() is not None:
                continue  # transient broker errors are retried by librdkafka
            key = m.key()
            out.append(
                Record(
                    m.topic(),
                    key.decode() if key is not None else None,
                    m.value(),
                    m.partition(),
                    m.offset(),
                )
            )
        self._dirty = self._dirty or bool(out)
        return out

    def commit(self) -> None:
        """Synchronously commit the consumed offsets."""
        if self._dirty:
            self._c.commit(asynchronous=False)
            self._dirty = False

    def close(self) -> None:
        """Leave the group."""
        self._c.close()


def wait_for_broker(bootstrap: str, timeout: float = 60.0) -> None:
    """Block until the broker answers metadata requests.

    Raises:
        RuntimeError: If it does not within ``timeout`` seconds.
    """
    admin = _ck().admin.AdminClient({"bootstrap.servers": bootstrap})
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            admin.list_topics(timeout=5)
            return
        except Exception as err:
            last = err
            time.sleep(1)
    raise RuntimeError(f"kafka at {bootstrap} not reachable: {last}")


def ensure_topics(bootstrap: str, prefix: str, partitions: int) -> list[str]:
    """Create the run-scoped topics of :data:`TOPICS` (idempotent).

    Args:
        bootstrap: ``host:port`` list.
        prefix: Run prefix.
        partitions: Partitions of the scalable topics.

    Returns:
        The full topic names.
    """
    ck = _ck()
    admin = ck.admin.AdminClient({"bootstrap.servers": bootstrap})
    existing = set(admin.list_topics(timeout=10).topics)
    new = [
        ck.admin.NewTopic(
            scoped(spec.name, prefix),
            num_partitions=spec.partitions(partitions),
            replication_factor=1,
            config={"retention.ms": str(spec.retention_ms)},
        )
        for spec in TOPICS.values()
        if scoped(spec.name, prefix) not in existing
    ]
    if new:
        for fut in admin.create_topics(new).values():
            try:
                fut.result()
            except ck.KafkaException as err:  # created concurrently
                if "TOPIC_ALREADY_EXISTS" not in str(err):
                    raise
    names = [scoped(name, prefix) for name in TOPICS]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if set(names) <= set(admin.list_topics(timeout=10).topics):
            break
        time.sleep(0.2)
    return names


def delete_topics(bootstrap: str, prefix: str) -> None:
    """Delete the run-scoped topics (best effort)."""
    ck = _ck()
    admin = ck.admin.AdminClient({"bootstrap.servers": bootstrap})
    names = [scoped(name, prefix) for name in TOPICS]
    existing = set(admin.list_topics(timeout=10).topics)
    todo = [n for n in names if n in existing]
    if todo:
        for fut in admin.delete_topics(todo).values():
            with contextlib.suppress(ck.KafkaException):
                fut.result()


def end_offsets(bootstrap: str, topics: Iterable[str]) -> int:
    """Sum of the end offsets of ``topics`` (messages ever written)."""
    ck = _ck()
    consumer = ck.Consumer(
        {"bootstrap.servers": bootstrap, "group.id": "driftstream-probe"}
    )
    try:
        meta = consumer.list_topics(timeout=10)
        total = 0
        for t in topics:
            if t not in meta.topics:
                continue
            for p in meta.topics[t].partitions:
                _lo, hi = consumer.get_watermark_offsets(
                    ck.TopicPartition(t, p), timeout=10
                )
                total += hi
        return total
    finally:
        consumer.close()


def consumer_lag(bootstrap: str, group: str, topics: Iterable[str]) -> int:
    """Messages not yet committed by ``group`` on ``topics`` (E6 metric)."""
    ck = _ck()
    consumer = ck.Consumer({"bootstrap.servers": bootstrap, "group.id": group})
    try:
        meta = consumer.list_topics(timeout=10)
        parts = [
            ck.TopicPartition(t, p)
            for t in topics
            if t in meta.topics
            for p in meta.topics[t].partitions
        ]
        committed = consumer.committed(parts, timeout=10)
        lag = 0
        for tp in committed:
            _lo, hi = consumer.get_watermark_offsets(tp, timeout=10)
            lag += hi - max(tp.offset, 0)
        return lag
    finally:
        consumer.close()
