# src/driftstream/deploy/topics.py
"""Topic names, settings and the message codec (ARCHITECTURE.md §13.3).

The single source of truth for topics: ``deploy/docker/kafka/
create-topics.sh`` is checked against :data:`TOPICS` by a unit test, and
the runtime creates run-scoped copies (``<prefix>.<name>``) from it, so
two runs never read each other's messages.

Stateful consumers read single-partition topics (ADR-009): only the
stateless scoring path (``flows.raw`` → ``flows.scored``) is scaled with
partitions in E6.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, TypeAdapter

from driftstream.deploy.schemas import (
    LABELS_DELAYED_ADAPTER,
    ClockTick,
    ControlCommand,
    DriftEvent,
    FlowRaw,
    FlowScored,
    LabelMsg,
    LabelRequestMsg,
    ModelUpdate,
    Watermark,
)

__all__ = [
    "CLOCK",
    "COMMANDS",
    "DRIFT",
    "FLOWS_RAW",
    "FLOWS_SCORED",
    "LABELS_DELAYED",
    "LABELS_REQUESTS",
    "MODEL_UPDATES",
    "TOPICS",
    "TopicSpec",
    "decode",
    "encode",
    "message_id",
    "message_key",
    "scoped",
]

FLOWS_RAW = "flows.raw"
FLOWS_SCORED = "flows.scored"
LABELS_REQUESTS = "labels.requests"
LABELS_DELAYED = "labels.delayed"
DRIFT = "drift.events"
COMMANDS = "control.commands"
MODEL_UPDATES = "model.updates"
CLOCK = "sim.clock"

_HOUR_MS = 3_600_000
_DAY_MS = 24 * _HOUR_MS


@dataclass(frozen=True, slots=True)
class TopicSpec:
    """Settings of one topic.

    Attributes:
        name: Base topic name.
        scalable: Whether the partition count follows ``stream.partitions``
            (scoring path only); otherwise always one partition.
        retention_ms: Log retention.
        key: Message field used as the Kafka key.
        adapter: Validator of the topic's record type(s).
    """

    name: str
    scalable: bool
    retention_ms: int
    key: str
    adapter: TypeAdapter[Any]

    def partitions(self, requested: int) -> int:
        """Partition count for a run with ``requested`` partitions."""
        return max(1, requested) if self.scalable else 1


def _spec(
    name: str, model: Any, *, key: str, days: float, scalable: bool = False
) -> TopicSpec:
    adapter = model if isinstance(model, TypeAdapter) else TypeAdapter(model)
    return TopicSpec(name, scalable, int(days * _DAY_MS), key, adapter)


#: Every topic of the stream mode, in topology order.
TOPICS: dict[str, TopicSpec] = {
    s.name: s
    for s in (
        _spec(FLOWS_RAW, FlowRaw, key="flow_id", days=1, scalable=True),
        _spec(FLOWS_SCORED, FlowScored, key="flow_id", days=1, scalable=True),
        _spec(LABELS_REQUESTS, LabelRequestMsg, key="flow_id", days=7),
        _spec(LABELS_DELAYED, LABELS_DELAYED_ADAPTER, key="flow_id", days=7),
        _spec(DRIFT, DriftEvent, key="detector", days=30),
        _spec(COMMANDS, ControlCommand, key="source", days=30),
        _spec(MODEL_UPDATES, ModelUpdate, key="model_name", days=30),
        _spec(CLOCK, ClockTick, key="seq", days=1),
    )
}


def scoped(name: str, prefix: str) -> str:
    """Run-scoped topic name (``prefix`` empty: the base name)."""
    return f"{prefix}.{name}" if prefix else name


def encode(msg: BaseModel) -> bytes:
    """Serialise a message to JSON bytes."""
    return msg.model_dump_json().encode()


def decode(topic: str, raw: bytes) -> Any:
    """Validate JSON bytes of a base ``topic`` into its message model.

    Raises:
        KeyError: For an unknown topic.
        pydantic.ValidationError: For an invalid message.
    """
    return TOPICS[topic].adapter.validate_json(raw)


def message_key(topic: str, msg: BaseModel) -> str:
    """Kafka key of a message (``flow_id`` keys keep flows in order)."""
    spec = TOPICS[topic]
    value = getattr(msg, spec.key, None)
    if value is None:  # watermarks on labels.delayed have no flow_id
        value = getattr(msg, "event_time", "")
    return str(value)


_IDS: dict[type, Callable[[Any], tuple[object, ...]]] = {
    FlowRaw: lambda m: ("f", m.flow_id),
    FlowScored: lambda m: ("f", m.flow_id),
    LabelRequestMsg: lambda m: ("f", m.flow_id),
    LabelMsg: lambda m: ("l", m.flow_id),
    Watermark: lambda m: ("w", m.event_time, m.final),
    DriftEvent: lambda m: ("s", m.seq),
    ControlCommand: lambda m: ("s", m.seq),
    ModelUpdate: lambda m: ("s", m.seq),
    ClockTick: lambda m: ("s", m.seq),
}


def message_id(topic: str, msg: BaseModel) -> tuple[object, ...]:
    """Idempotency key of a message within its topic (§13.6).

    A redelivered message (at-least-once) has the same id, so a consumer
    that remembers recent ids processes it once.
    """
    return (topic, *_IDS[type(msg)](msg))
