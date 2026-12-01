# src/driftstream/deploy/wiring.py
"""Config → stream services, reusing the simulator's composition root.

:func:`build_topology` calls :func:`driftstream.simulate.builder.build`
once, so every component (learner warm-up, selector and oracle
generators, detectors, policy) is the one the simulator would use for the
same config and seed, then distributes the components over the services
of ARCHITECTURE.md §13.2. The engine itself never runs.

Storage lookups replace the simulator's in-memory flow: the oracle gets
``flow_id`` → :class:`Flow` (ground truth, read under its guard), the
drift monitor and the updater get ``flow_id`` → features only.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from driftstream.core.errors import ConfigError
from driftstream.core.types import Features, Flow
from driftstream.deploy.champion import (
    ChampionStore,
    FileChampionStore,
    MemoryChampionStore,
)
from driftstream.deploy.drift_monitor_service import DriftMonitorService
from driftstream.deploy.metrics_sink import MetricsSink
from driftstream.deploy.oracle_service import OracleService
from driftstream.deploy.policy_service import PolicyService
from driftstream.deploy.scoring import PythonScorerService, ScoringCore
from driftstream.deploy.selector_service import SelectorService
from driftstream.deploy.updater_service import UpdaterService
from driftstream.oracle.label_oracle import LabelOracle
from driftstream.simulate.builder import Built, build
from driftstream.simulate.lifecycle import ModelLifecycle

__all__ = ["Topology", "build_topology", "make_store"]


def make_store(
    kind: str, root: Path, *, mlflow_uri: str = "", model_name: str = ""
) -> ChampionStore:
    """Champion store of a run (``memory``, ``file`` or ``mlflow``).

    Raises:
        ConfigError: For an unknown kind.
    """
    if kind == "memory":
        return MemoryChampionStore()
    if kind == "file":
        return FileChampionStore(root / "registry")
    if kind == "mlflow":
        from driftstream.deploy.registry_mlflow import (  # noqa: PLC0415
            MlflowChampionStore,
        )

        return MlflowChampionStore(mlflow_uri, model_name, writer=True)
    raise ConfigError(f"unknown stream.registry {kind!r}")


@dataclass
class Topology:
    """Every service of one stream run, plus the replayed flows.

    Attributes:
        built: The simulator's components (engine never run).
        flows: Streaming-phase flows, in event-time order.
        store: Champion store shared by updater and scorer.
        services: Services by name (``scorer`` is the Python scorer).
    """

    built: Built
    flows: list[Flow]
    store: ChampionStore
    services: dict[str, Any] = field(default_factory=dict)

    @property
    def updater(self) -> UpdaterService:
        """The updater service."""
        svc: UpdaterService = self.services["updater"]
        return svc

    @property
    def sink(self) -> MetricsSink:
        """The metrics sink."""
        svc: MetricsSink = self.services["metrics-sink"]
        return svc


def build_topology(
    cfg: Mapping[str, Any],
    seed: int,
    out_dir: Path,
    *,
    store: ChampionStore | None = None,
    model_name: str | None = None,
) -> Topology:
    """Build every service of a stream run.

    Args:
        cfg: Resolved config (with a ``stream`` node).
        seed: Run seed.
        out_dir: Run output directory (sink, registry).
        store: Champion store (default: from ``stream.registry``).
        model_name: Registered model name (default: from the learner).

    Raises:
        ConfigError: If the (sliced) stream holds no flow.
    """
    st = cfg.get("stream") or {}
    built = build(cfg, seed)
    flows = list(built.stream.flows)
    if not flows:
        raise ConfigError("the stream (slice) holds no flow")
    by_id: dict[int, Flow] = {f.flow_id: f for f in flows}
    features: dict[int, Features] = {f.flow_id: f.x for f in flows}
    eng = built.engine
    name = model_name or f"driftstream-{eng.learner.name}"
    if store is None:
        store = make_store(
            str(st.get("registry", "memory")),
            out_dir,
            mlflow_uri=os.environ.get(
                "DRIFTSTREAM_MLFLOW_URI", str(st.get("mlflow_uri", ""))
            ),
            model_name=name,
        )
    if not isinstance(eng.oracle, LabelOracle):
        raise ConfigError("stream mode needs the heap label oracle")
    life = ModelLifecycle(
        learner=eng.learner,
        learner_factory=eng.learner_factory,
        threshold=eng.threshold,
        buffer_size=eng.buffer.maxlen,
    )
    updater = UpdaterService(
        life,
        features,
        store,
        model_name=name,
        publish_seconds=float(st.get("publish_seconds", 0.0)),
    )
    services: dict[str, Any] = {
        "scorer": PythonScorerService(ScoringCore(store, eng.threshold)),
        "selector": SelectorService(eng.selector),
        "label-oracle": OracleService(eng.oracle, by_id),
        "drift-monitor": DriftMonitorService(eng.detectors, features),
        "policy-controller": PolicyService(
            eng.policy,
            online=eng.learner.online,
            tick_seconds=eng.tick_seconds,
            buffer_size=eng.buffer.maxlen,
        ),
        "updater": updater,
        "metrics-sink": MetricsSink(out_dir),
    }
    return Topology(built, flows, store, services)
