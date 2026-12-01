# src/driftstream/deploy/selector_service.py
"""Selector service: token bucket + query rule (``QuerySelector``).

Consumes ``flows.scored`` (every flow accrues budget, as in the
simulator) and the ``burst`` actions of ``control.commands``; publishes
``labels.requests``.
"""

from __future__ import annotations

from typing import Any

from driftstream.core.interfaces import QuerySelector
from driftstream.deploy.clock import wall_ms
from driftstream.deploy.schemas import (
    BurstCmd,
    ControlCommand,
    FlowScored,
    LabelRequestMsg,
    prediction_from_msg,
)
from driftstream.deploy.service import BaseService, Output
from driftstream.deploy.topics import COMMANDS, FLOWS_SCORED, LABELS_REQUESTS

__all__ = ["SelectorService"]


class SelectorService(BaseService):
    """Decide which scored flows go to the analyst.

    Args:
        selector: The query selector (same class as in the simulator).
    """

    name = "selector"
    inputs = (FLOWS_SCORED, COMMANDS)

    def __init__(self, selector: QuerySelector) -> None:
        self.selector = selector
        self.bursts = 0

    def handle(self, topic: str, msg: Any) -> list[Output]:
        """Score → maybe a request; burst command → raise the rate."""
        if topic == FLOWS_SCORED:
            assert isinstance(msg, FlowScored)
            pred = prediction_from_msg(msg)
            req = self.selector.decide(pred, msg.event_time)
            if req is None:
                return []
            out = LabelRequestMsg(
                flow_id=req.flow_id,
                event_time=req.event_time,
                score=req.score,
                pred=req.pred,
                reason=req.reason,
                burst=req.burst,
                model_version=msg.model_version,
                requested_wall_ms=wall_ms(),
            )
            return [(LABELS_REQUESTS, out)]
        assert isinstance(msg, ControlCommand)
        for act in msg.actions:
            if isinstance(act, BurstCmd):
                self.selector.set_burst(act.factor, act.until)
                self.bursts += 1
        return []

    def stats(self) -> dict[str, Any]:
        """Queries and bursts."""
        return {"labels_spent": self.labels_spent, "bursts": self.bursts}

    @property
    def labels_spent(self) -> int:
        """Queries made so far."""
        return self.selector.labels_spent
