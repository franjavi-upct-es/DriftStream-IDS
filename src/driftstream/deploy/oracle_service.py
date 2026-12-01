# src/driftstream/deploy/oracle_service.py
"""Label-oracle service: delayed release of ground truth (ADR-010).

The only stream service that holds ground truth. It looks labels up by
``flow_id`` in the processed Parquet data (never in Kafka: ``flows.raw``
has no labels) through the simulator's
:class:`~driftstream.oracle.label_oracle.LabelOracle`, which reads
``flow.y`` under its label guard.

Inputs: ``labels.requests`` and the replayer's ``sim.clock``. A label is
released once the clock reaches its release time (or immediately, if a
request arrives after that time). After every clock tick ``T`` the
service publishes a :class:`~driftstream.deploy.schemas.Watermark` ``T``
on ``labels.delayed``, after the labels it released: downstream services
run policy ticks off these watermarks, so they see every release
``<= T`` first (the simulator's event order; ADR-014).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from driftstream.core.types import Flow
from driftstream.deploy.schemas import (
    ClockTick,
    LabelRequestMsg,
    Watermark,
    label_to_msg,
    request_from_msg,
)
from driftstream.deploy.service import BaseService, Output
from driftstream.deploy.topics import CLOCK, LABELS_DELAYED, LABELS_REQUESTS
from driftstream.oracle.label_oracle import LabelOracle

__all__ = ["OracleService"]


class OracleService(BaseService):
    """Release queried labels after their delay.

    Args:
        oracle: The label oracle (delay model + seeded generator).
        flows: Ground-truth store: ``flow_id`` → flow (from Parquet).
    """

    name = "label-oracle"
    inputs = (LABELS_REQUESTS, CLOCK)
    static_attrs = ("flows",)

    def __init__(self, oracle: LabelOracle, flows: Mapping[int, Flow]) -> None:
        self.oracle = oracle
        self.flows = flows
        self.now = float("-inf")
        self.unknown = 0

    def stats(self) -> dict[str, Any]:
        """Requests, releases and unknown flow ids."""
        return {
            "labels_requested": self.oracle.requested,
            "labels_released": self.oracle.released,
            "labels_pending": self.oracle.pending,
            "unknown_requests": self.unknown,
        }

    def _release(self) -> list[Output]:
        return [
            (LABELS_DELAYED, label_to_msg(lab))
            for lab in self.oracle.release_until(self.now)
        ]

    def handle(self, topic: str, msg: Any) -> list[Output]:
        """Register a request or advance the clock."""
        if topic == LABELS_REQUESTS:
            assert isinstance(msg, LabelRequestMsg)
            flow = self.flows.get(msg.flow_id)
            if flow is None:
                self.unknown += 1
                return []
            self.oracle.request(request_from_msg(msg), flow)
            return self._release()
        assert isinstance(msg, ClockTick)
        self.now = max(self.now, msg.event_time)
        out = self._release()
        mark = Watermark(
            event_time=self.now, final=msg.final, n_flows=msg.n_flows
        )
        out.append((LABELS_DELAYED, mark))
        return out
