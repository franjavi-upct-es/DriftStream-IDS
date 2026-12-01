# src/driftstream/deploy/schemas.py
"""Message schemas of the stream mode (ARCHITECTURE.md §13.4).

Every message is JSON, validated with a pydantic model and versioned with
``schema_version``. Two topics carry more than one record type and use a
``type`` discriminator:

* ``labels.delayed`` carries labels **and** oracle watermarks. A watermark
  ``T`` promises that every label with ``release_time <= T`` has already
  been published on the same single partition, so a consumer can process
  policy ticks at ``T`` after those labels, which is the simulator's
  ``LABEL_RELEASE`` before ``POLICY_TICK`` order (ADR-014).
* ``control.commands`` carries one message per policy decision; its
  ``actions`` list keeps the order in which the policy returned them.

Non-finite floats are written as the JSON constants ``NaN`` and
``Infinity`` (feature vectors may hold them), which Python's ``json`` and
pydantic both read back.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from driftstream.core.actions import (
    Action,
    Buffer,
    Burst,
    GateSpec,
    LearnOne,
    ResetDetector,
    Retrain,
)
from driftstream.core.types import (
    DelayedLabel,
    DriftAlarm,
    Features,
    LabelRequest,
    Prediction,
)

__all__ = [
    "SCHEMA_VERSION",
    "ActionMsg",
    "BufferCmd",
    "BurstCmd",
    "ClockTick",
    "ControlCommand",
    "DriftEvent",
    "FlowRaw",
    "FlowScored",
    "GateSpecMsg",
    "LabelMsg",
    "LabelRequestMsg",
    "LabelsDelayedMsg",
    "LearnOneCmd",
    "Message",
    "ModelUpdate",
    "ResetCmd",
    "RetrainCmd",
    "Watermark",
    "action_from_msg",
    "action_to_msg",
    "alarm_from_msg",
    "alarm_to_msg",
    "label_from_msg",
    "label_to_msg",
    "prediction_from_msg",
    "request_from_msg",
]

#: Version written into every message.
SCHEMA_VERSION: Final = 1


class Message(BaseModel):
    """Base of every message: strict fields, versioned, frozen."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, ser_json_inf_nan="constants"
    )

    schema_version: Literal[1] = SCHEMA_VERSION


# ------------------------------------------------------------- data plane
class FlowRaw(Message):
    """``flows.raw``: one flow, labels stripped (ADR-010)."""

    flow_id: int
    event_time: float
    dataset: str
    features: dict[str, float | str]
    emitted_wall_ms: int = 0


class FlowScored(Message):
    """``flows.scored``: the production model's output for one flow."""

    flow_id: int
    event_time: float
    score: float
    pred: int
    model_version: int
    model_revision: int = 0
    emitted_wall_ms: int = 0
    scored_wall_ms: int = 0


class LabelRequestMsg(Message):
    """``labels.requests``: a query sent to the analyst."""

    flow_id: int
    event_time: float
    score: float
    pred: int
    reason: Literal["random", "uncertainty"]
    burst: bool = False
    model_version: int = 1
    requested_wall_ms: int = 0


class LabelMsg(Message):
    """``labels.delayed`` record: a verified label (no features)."""

    type: Literal["label"] = "label"
    flow_id: int
    event_time: float
    release_time: float
    y: int
    pred: int
    score: float
    reason: Literal["random", "uncertainty"]


class Watermark(Message):
    """``labels.delayed`` record: every release ``<= event_time`` is out.

    Attributes:
        final: The replay has ended (``n_flows`` flows were streamed).
    """

    type: Literal["watermark"] = "watermark"
    event_time: float
    final: bool = False
    n_flows: int | None = None


LabelsDelayedMsg = Annotated[LabelMsg | Watermark, Field(discriminator="type")]


class DriftEvent(Message):
    """``drift.events``: one detector alarm."""

    seq: int
    detector: str
    kind: Literal["supervised", "unsupervised"]
    detected_at: float
    estimated_change_time: float
    statistic: float
    p_value: float | None = None


# ---------------------------------------------------------- control plane
class GateSpecMsg(Message):
    """Promotion-gate parameters inside a retrain command."""

    holdout_fraction: float
    epsilon_gate: float
    fpr_slack: float
    min_holdout: int


class LearnOneCmd(Message):
    """Incremental update with one label."""

    cmd: Literal["learn_one"] = "learn_one"
    label: LabelMsg


class BufferCmd(Message):
    """Append one label to the retraining buffer."""

    cmd: Literal["buffer"] = "buffer"
    label: LabelMsg


class RetrainCmd(Message):
    """Fit a candidate on buffered labels with ``event_time >= since``."""

    cmd: Literal["retrain"] = "retrain"
    since: float
    reason: str = "alarm"
    gate: GateSpecMsg | None = None


class ResetCmd(Message):
    """Reset every drift detector."""

    cmd: Literal["reset"] = "reset"


class BurstCmd(Message):
    """Multiply the query rate by ``factor`` until ``until``."""

    cmd: Literal["burst"] = "burst"
    factor: float
    until: float


ActionMsg = Annotated[
    LearnOneCmd | BufferCmd | RetrainCmd | ResetCmd | BurstCmd,
    Field(discriminator="cmd"),
]


class ControlCommand(Message):
    """``control.commands``: the actions of one policy decision.

    Attributes:
        seq: Producer sequence number (idempotency key).
        now: Event time of the decision, seconds.
        source: What the policy reacted to (``label`` decisions make the
            updater retry a deferred retrain afterwards, as the
            simulator does).
        actions: Actions in the order the policy returned them.
        final: Last command of the run.
    """

    seq: int
    now: float
    source: Literal["label", "alarm", "tick", "final"]
    actions: list[ActionMsg] = Field(default_factory=list)
    final: bool = False


class ModelUpdate(Message):
    """``model.updates``: lifecycle events of the production model.

    ``kind`` is ``promotion`` (new champion version), ``revision`` (new
    snapshot of an online learner within a version) or ``gate`` (a gate
    decision that did not promote).
    """

    seq: int
    model_name: str
    kind: Literal["promotion", "revision", "gate"]
    version: int
    revision: int = 0
    registered_at: float
    n_train: int = 0
    since: float | None = None
    decision: str | None = None
    gate: dict[str, float] = Field(default_factory=dict)


class ClockTick(Message):
    """``sim.clock``: the replayer's event-time progress."""

    seq: int
    event_time: float
    wall_ms: int = 0
    final: bool = False
    n_flows: int | None = None


# ------------------------------------------------- domain <-> message maps
def prediction_from_msg(msg: FlowScored) -> Prediction:
    """``flows.scored`` message → :class:`Prediction`."""
    return Prediction(
        msg.flow_id, msg.event_time, msg.score, msg.pred, msg.model_version
    )


def request_from_msg(msg: LabelRequestMsg) -> LabelRequest:
    """``labels.requests`` message → :class:`LabelRequest`."""
    return LabelRequest(
        msg.flow_id, msg.event_time, msg.score, msg.pred, msg.reason, msg.burst
    )


def label_to_msg(lab: DelayedLabel) -> LabelMsg:
    """:class:`DelayedLabel` → message (features dropped, §13.4)."""
    return LabelMsg(
        flow_id=lab.flow_id,
        event_time=lab.event_time,
        release_time=lab.release_time,
        y=lab.y,
        pred=lab.pred,
        score=lab.score,
        reason=lab.reason,
    )


def label_from_msg(msg: LabelMsg, x: Features) -> DelayedLabel:
    """Message + features from storage → :class:`DelayedLabel`."""
    return DelayedLabel(
        msg.flow_id,
        msg.event_time,
        msg.release_time,
        x,
        msg.y,
        msg.pred,
        msg.score,
        msg.reason,
    )


def alarm_to_msg(alarm: DriftAlarm, seq: int) -> DriftEvent:
    """:class:`DriftAlarm` → ``drift.events`` message."""
    return DriftEvent(
        seq=seq,
        detector=alarm.detector,
        kind=alarm.kind,
        detected_at=alarm.detected_at,
        estimated_change_time=alarm.estimated_change_time,
        statistic=alarm.statistic,
        p_value=alarm.p_value,
    )


def alarm_from_msg(msg: DriftEvent) -> DriftAlarm:
    """``drift.events`` message → :class:`DriftAlarm`."""
    return DriftAlarm(
        msg.detector,
        msg.kind,
        msg.detected_at,
        msg.estimated_change_time,
        msg.statistic,
        msg.p_value,
    )


def action_to_msg(act: Action) -> Any:
    """Policy :data:`Action` → command message."""
    if isinstance(act, LearnOne):
        return LearnOneCmd(label=label_to_msg(act.label))
    if isinstance(act, Buffer):
        return BufferCmd(label=label_to_msg(act.label))
    if isinstance(act, Retrain):
        gate = None
        if act.gate is not None:
            gate = GateSpecMsg(
                holdout_fraction=act.gate.holdout_fraction,
                epsilon_gate=act.gate.epsilon_gate,
                fpr_slack=act.gate.fpr_slack,
                min_holdout=act.gate.min_holdout,
            )
        return RetrainCmd(since=act.since, reason=act.reason, gate=gate)
    if isinstance(act, ResetDetector):
        return ResetCmd()
    if isinstance(act, Burst):
        return BurstCmd(factor=act.factor, until=act.until)
    raise TypeError(f"unknown action {act!r}")  # pragma: no cover


def action_from_msg(msg: Any, features: Mapping[int, Features]) -> Action:
    """Command message → policy :data:`Action` (features from storage)."""
    if isinstance(msg, LearnOneCmd):
        return LearnOne(label_from_msg(msg.label, features[msg.label.flow_id]))
    if isinstance(msg, BufferCmd):
        return Buffer(label_from_msg(msg.label, features[msg.label.flow_id]))
    if isinstance(msg, RetrainCmd):
        gate = None
        if msg.gate is not None:
            gate = GateSpec(
                msg.gate.holdout_fraction,
                msg.gate.epsilon_gate,
                msg.gate.fpr_slack,
                msg.gate.min_holdout,
            )
        return Retrain(since=msg.since, reason=msg.reason, gate=gate)
    if isinstance(msg, ResetCmd):
        return ResetDetector()
    if isinstance(msg, BurstCmd):
        return Burst(msg.factor, msg.until)
    raise TypeError(f"unknown command {msg!r}")  # pragma: no cover


#: Adapter for the two-record ``labels.delayed`` topic.
LABELS_DELAYED_ADAPTER: TypeAdapter[LabelMsg | Watermark] = TypeAdapter(
    LabelsDelayedMsg
)
