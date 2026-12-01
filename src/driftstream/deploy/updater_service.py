# src/driftstream/deploy/updater_service.py
"""Updater service: applies the policy's commands to the model (§14).

It delegates to the simulator's
:class:`~driftstream.simulate.lifecycle.ModelLifecycle` (buffer,
incremental updates, retrain, promotion gate), so a retrain decision is
the same code in both modes. Features of labelled flows come from
storage (``labels.delayed`` carries no features, §13.4).

Publishing:

* a **promotion** stores the new champion (revision 0) and announces it on
  ``model.updates``; gate decisions that did not promote are announced
  too, for the metrics sink;
* ``learn_one`` updates of an online learner change the model within a
  version. After a poll batch with such updates the service publishes a
  new **revision**, at most once every ``publish_seconds`` of wall time
  (0: after every batch). This publication delay is part of the
  deployment gap measured by E5.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any

from driftstream.core.actions import Buffer, LearnOne, Retrain
from driftstream.core.types import Features
from driftstream.deploy.champion import ChampionStore
from driftstream.deploy.schemas import (
    ControlCommand,
    ModelUpdate,
    action_from_msg,
)
from driftstream.deploy.service import BaseService, Output
from driftstream.deploy.topics import COMMANDS, MODEL_UPDATES
from driftstream.simulate.lifecycle import ModelLifecycle, Promotion

__all__ = ["UpdaterService"]


class UpdaterService(BaseService):
    """Execute buffer / learn / retrain commands and publish models.

    Args:
        life: Model lifecycle holding the production learner.
        features: ``flow_id`` → features (no labels), from storage.
        store: Champion store shared with the scorer.
        model_name: Name used in ``model.updates`` and the registry.
        publish_seconds: Minimum wall time between two revisions.
        clock: Monotonic clock (tests inject a fake).
    """

    name = "updater"
    inputs = (COMMANDS,)
    static_attrs = ("features", "store", "_clock")

    def __init__(
        self,
        life: ModelLifecycle,
        features: Mapping[int, Features],
        store: ChampionStore,
        *,
        model_name: str = "driftstream",
        publish_seconds: float = 0.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.life = life
        self.features = features
        self.store = store
        self.model_name = model_name
        self.publish_seconds = publish_seconds
        self._clock = clock
        self.revision = 0
        self.dirty = False
        self.seq = 0
        self.now = float("-inf")
        self._last_publish = float("-inf")
        self._events: list[tuple[str, float, dict[str, Any]]] = []
        self.life.on_event = self._record
        self.finished = False

    def stats(self) -> dict[str, Any]:
        """Promotions, gate outcomes and published models."""
        return {
            "promotions": self.life.promotions,
            "gate_decisions": dict(self.life.gate_decisions),
            "model_updates": self.seq,
            "last_revision": self.revision,
        }

    def _record(self, kind: str, t: float, payload: dict[str, Any]) -> None:
        self._events.append((kind, t, payload))

    def publish_initial(self) -> None:
        """Publish the warm-up model as champion ``(1, 0)``."""
        self.store.publish(
            self.life.version, 0, self.life.learner.snapshot(), {"n_train": 0}
        )
        self._last_publish = self._clock()

    # ---------------------------------------------------------- outputs
    def _update(self, kind: str, **fields: Any) -> Output:
        self.seq += 1
        msg = ModelUpdate(
            seq=self.seq,
            model_name=self.model_name,
            kind=kind,  # type: ignore[arg-type]
            version=self.life.version,
            revision=self.revision,
            registered_at=self.now,
            **fields,
        )
        return (MODEL_UPDATES, msg)

    def _promoted(self, promo: Promotion) -> list[Output]:
        rec = promo.record
        self.revision = 0
        self.dirty = False
        gate = {
            k: float(v)
            for k, v in rec.info.items()
            if isinstance(v, int | float)
        }
        self.store.publish(
            promo.version,
            0,
            self.life.learner.snapshot(),
            {"n_train": rec.n_train, **gate},
        )
        self._last_publish = self._clock()
        return [
            self._update(
                "promotion",
                n_train=rec.n_train,
                since=rec.since,
                decision="promote" if gate else None,
                gate=gate,
            )
        ]

    def _drain_events(self) -> list[Output]:
        out: list[Output] = []
        for kind, _t, payload in self._events:
            if kind == "gate" and payload.get("decision") != "promote":
                gate = {
                    k: float(v)
                    for k, v in payload.items()
                    if isinstance(v, int | float)
                }
                out.append(
                    self._update(
                        "gate", decision=str(payload["decision"]), gate=gate
                    )
                )
        self._events.clear()
        return out

    # --------------------------------------------------------- handling
    def handle(self, topic: str, msg: Any) -> list[Output]:
        """Apply the actions of one command, in order."""
        assert isinstance(msg, ControlCommand)
        self.now = max(self.now, msg.now)
        out: list[Output] = []
        for cmd in msg.actions:
            act = action_from_msg(cmd, self.features)
            if isinstance(act, LearnOne):
                self.life.learn_one(act.label)
                self.dirty = True
            elif isinstance(act, Buffer):
                self.life.add_to_buffer(act.label)
            elif isinstance(act, Retrain):
                promo = self.life.retrain(act, self.now)
                out.extend(self._drain_events())
                if promo is not None:
                    out.extend(self._promoted(promo))
        if msg.source == "label":
            promo = self.life.retry_deferred(self.now)
            out.extend(self._drain_events())
            if promo is not None:
                out.extend(self._promoted(promo))
        if msg.final:
            self.finished = True
            out.extend(self._publish_revision(force=True))
        return out

    def _publish_revision(self, *, force: bool = False) -> list[Output]:
        if not self.dirty:
            return []
        if (
            not force
            and self._clock() - self._last_publish < self.publish_seconds
        ):
            return []
        self.revision += 1
        self.dirty = False
        self.store.publish(
            self.life.version,
            self.revision,
            self.life.learner.snapshot(),
            {"online_updates": self.life.online_updates},
        )
        self._last_publish = self._clock()
        return [self._update("revision")]

    def on_idle(self) -> list[Output]:
        """Publish a revision of an online learner when one is due."""
        return self._publish_revision()
