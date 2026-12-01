# src/driftstream/deploy/policy_service.py
"""Policy-controller service: the single owner of the adaptation policy.

Inputs: ``labels.delayed`` (labels and oracle watermarks), ``drift.events``
and ``model.updates``. The policy object is the simulator's; its context
is rebuilt from what the service has seen:

* ``labels_since`` counts a mirror of the updater's buffer, maintained
  by applying the same ``Buffer`` actions the service sends;
* policy ticks run every ``tick_seconds`` of event time from the first
  watermark, and in the simulator's order: before a label released at
  ``r`` the ticks ``< r`` run, and a watermark ``T`` runs the ticks
  ``<= T`` (labels before ticks at equal times).

Every decision is published as **one** ``control.commands`` message whose
``actions`` keep the policy's order; label actions (``buffer``,
``learn_one``) travel there too, so the updater applies exactly the label
sequence that the mirror counted.
"""

from __future__ import annotations

from typing import Any

from driftstream.core.actions import Action, Buffer
from driftstream.core.interfaces import AdaptationPolicy, PolicyContext
from driftstream.deploy.schemas import (
    ControlCommand,
    DriftEvent,
    LabelMsg,
    ModelUpdate,
    Watermark,
    action_to_msg,
    alarm_from_msg,
    label_from_msg,
)
from driftstream.deploy.service import BaseService, Output
from driftstream.deploy.topics import (
    COMMANDS,
    DRIFT,
    LABELS_DELAYED,
    MODEL_UPDATES,
)
from driftstream.simulate.lifecycle import LabelBuffer

__all__ = ["PolicyService"]


class PolicyService(BaseService):
    """Turn labels, alarms and ticks into commands.

    Args:
        policy: The adaptation policy.
        online: Whether the production learner learns incrementally.
        tick_seconds: Policy tick period, seconds of event time.
        buffer_size: Size of the updater's label buffer (mirrored).
    """

    name = "policy-controller"
    inputs = (LABELS_DELAYED, DRIFT, MODEL_UPDATES)

    def __init__(
        self,
        policy: AdaptationPolicy,
        *,
        online: bool,
        tick_seconds: float,
        buffer_size: int,
    ) -> None:
        if tick_seconds <= 0:
            raise ValueError("tick_seconds must be > 0")
        self.policy = policy
        self.online = online
        self.tick_seconds = tick_seconds
        self.mirror = LabelBuffer(buffer_size)
        self.version = 1
        self.now = float("-inf")
        self.next_tick: float | None = None
        self.seq = 0
        self.decisions = 0

    def stats(self) -> dict[str, Any]:
        """Decisions sent to the updater."""
        return {"decisions": self.decisions}

    def _ctx(self) -> PolicyContext:
        return PolicyContext(
            now=self.now,
            online=self.online,
            model_version=self.version,
            labels_since=self.mirror.count_since,
        )

    def _command(
        self, source: str, actions: list[Action], *, final: bool = False
    ) -> list[Output]:
        for act in actions:
            if isinstance(act, Buffer):
                self.mirror.append(act.label)
        if not actions and not final:
            return []
        self.seq += 1
        self.decisions += 1
        msg = ControlCommand(
            seq=self.seq,
            now=self.now,
            source=source,  # type: ignore[arg-type]
            actions=[action_to_msg(a) for a in actions],
            final=final,
        )
        return [(COMMANDS, msg)]

    def _ticks(self, until: float, *, inclusive: bool) -> list[Output]:
        out: list[Output] = []
        while self.next_tick is not None and (
            self.next_tick <= until if inclusive else self.next_tick < until
        ):
            tick = self.next_tick
            self.now = max(self.now, tick)
            out.extend(
                self._command("tick", self.policy.on_tick(tick, self._ctx()))
            )
            self.next_tick = tick + self.tick_seconds
        return out

    def handle(self, topic: str, msg: Any) -> list[Output]:
        """Dispatch one input message to the policy."""
        if topic == MODEL_UPDATES:
            assert isinstance(msg, ModelUpdate)
            if msg.kind == "promotion":
                self.version = max(self.version, msg.version)
            return []
        if topic == DRIFT:
            assert isinstance(msg, DriftEvent)
            alarm = alarm_from_msg(msg)
            out = self._ticks(alarm.detected_at, inclusive=True)
            self.now = max(self.now, alarm.detected_at)
            acts = self.policy.on_alarm(alarm, self._ctx())
            return out + self._command("alarm", acts)
        if isinstance(msg, Watermark):
            if self.next_tick is None:
                self.next_tick = msg.event_time + self.tick_seconds
            out = self._ticks(msg.event_time, inclusive=True)
            self.now = max(self.now, msg.event_time)
            if msg.final:
                out.extend(self._command("final", [], final=True))
            return out
        assert isinstance(msg, LabelMsg)
        out = self._ticks(msg.release_time, inclusive=False)
        self.now = max(self.now, msg.release_time)
        lab = label_from_msg(msg, {})
        return out + self._command(
            "label", self.policy.on_label(lab, self._ctx())
        )
