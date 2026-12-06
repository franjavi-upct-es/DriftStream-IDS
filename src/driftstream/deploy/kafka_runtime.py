# src/driftstream/deploy/kafka_runtime.py
"""Run the stream topology on Kafka, one OS process per service (§13).

The parent builds the topology once (:func:`~driftstream.deploy.wiring.
build_topology`), publishes the warm-up champion, creates run-scoped
topics and then starts one process per Python service with the
``spawn`` method: each child receives its (pickled) service, so every
service starts from exactly the components the simulator would use,
without reloading the data. ``fork`` is not used on purpose: the parent
has already run OpenMP (scikit-learn) and librdkafka threads, and a
forked child that touches either can deadlock. Kafka clients are created
in the children. The scorer is either the Spark job
(:mod:`driftstream.deploy.scorer_job`, a subprocess) or the Python
micro-batch scorer (one more process).

The replayer runs in its own process with event-time pacing. The parent
samples consumer lag and per-process CPU/RAM once per second (E6), waits
until every flow has been scored (``progress.json`` of the sink), waits
``drain_seconds`` for the tail, then stops everything and collects the
per-service counters.
"""

from __future__ import annotations

import contextlib
import json
import multiprocessing as mp
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from driftstream.core.types import Flow
from driftstream.deploy.clock import Pacer, parse_speed
from driftstream.deploy.kafka_io import (
    KafkaConsumer,
    KafkaProducer,
    consumer_lag,
    delete_topics,
    end_offsets,
    ensure_topics,
    wait_for_broker,
)
from driftstream.deploy.replayer import Replayer
from driftstream.deploy.runtime import StreamOutcome
from driftstream.deploy.service import BaseService, ServiceLoop
from driftstream.deploy.topics import (
    FLOWS_RAW,
    FLOWS_SCORED,
    encode,
    message_key,
    scoped,
)
from driftstream.deploy.wiring import Topology, build_topology

__all__ = ["KafkaSettings", "run_kafka"]

_PYTHON_SERVICES = (
    "metrics-sink",
    "updater",
    "policy-controller",
    "label-oracle",
    "drift-monitor",
    "selector",
)


@dataclass(frozen=True, slots=True)
class KafkaSettings:
    """Stream settings of one Kafka run (``stream`` config node).

    Attributes mirror ``configs/stream/local.yaml``; the environment
    variables ``DRIFTSTREAM_BOOTSTRAP``, ``DRIFTSTREAM_MLFLOW_URI`` and
    ``DRIFTSTREAM_SPARK_PACKAGES`` override them (containerised runner).
    """

    bootstrap: str
    partitions: int
    trigger_seconds: float
    replay_speed: float | None
    clock_seconds: float
    publish_seconds: float
    scorer: str
    scorer_variant: str
    spark_master: str
    spark_packages: str
    spark_driver_memory: str
    max_offsets_per_trigger: int
    registry: str
    mlflow_uri: str
    max_records: int
    drain_seconds: float
    timeout_seconds: float
    keep_topics: bool

    @classmethod
    def from_config(cls, st: Mapping[str, Any]) -> KafkaSettings:
        """Parse the ``stream`` node."""
        return cls(
            bootstrap=os.environ.get(
                "DRIFTSTREAM_BOOTSTRAP", str(st["bootstrap_servers"])
            ),
            partitions=int(st.get("partitions", 1)),
            trigger_seconds=float(st.get("trigger_seconds", 1.0)),
            replay_speed=parse_speed(st.get("replay_speed", 60)),
            clock_seconds=float(st.get("clock_seconds", 1.0)),
            publish_seconds=float(st.get("publish_seconds", 1.0)),
            scorer=str(st.get("scorer", "spark")),
            scorer_variant=str(st.get("scorer_variant", "foreach_batch")),
            spark_master=str(st.get("spark_master", "local[2]")),
            # The driftstream-spark image bakes the connector into its jars
            # and sets DRIFTSTREAM_SPARK_PACKAGES to "" (no download).
            spark_packages=os.environ.get(
                "DRIFTSTREAM_SPARK_PACKAGES", str(st.get("spark_packages", ""))
            ),
            spark_driver_memory=str(st.get("spark_driver_memory", "4g")),
            max_offsets_per_trigger=int(st.get("max_offsets_per_trigger", 0)),
            registry=str(st.get("registry", "file")),
            mlflow_uri=os.environ.get(
                "DRIFTSTREAM_MLFLOW_URI", str(st.get("mlflow_uri", ""))
            ),
            max_records=int(st.get("max_records", 5000)),
            drain_seconds=float(st.get("drain_seconds", 10.0)),
            timeout_seconds=float(st.get("timeout_seconds", 7200.0)),
            keep_topics=bool(st.get("keep_topics", False)),
        )


# ------------------------------------------------------------- children
def _serve(
    svc: BaseService,
    settings: KafkaSettings,
    prefix: str,
    stop: Any,
    out_dir: Path,
    batch_window: float,
) -> None:
    """Child process: run one service until ``stop`` is set."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    consumer = KafkaConsumer(
        settings.bootstrap,
        f"{prefix}.{svc.name}",
        [scoped(t, prefix) for t in svc.inputs],
    )
    producer = KafkaProducer(settings.bootstrap, svc.name)
    loop = ServiceLoop(
        svc,
        consumer,
        producer,
        prefix=prefix,
        max_records=settings.max_records,
        batch_window=batch_window,
    )
    idle_since: float | None = None
    try:
        while True:
            n = loop.step(timeout=0.2)
            if not stop.is_set():
                continue
            # Stop requested: finish what is still queued, then leave.
            if n:
                idle_since = None
            elif idle_since is None:
                idle_since = time.monotonic()
            elif time.monotonic() - idle_since > 1.0:
                break
    finally:
        flush = getattr(svc, "flush", None)
        if callable(flush):
            flush()
        stats = {
            "processed": loop.processed,
            "produced": loop.produced,
            "duplicates": loop.dedup.duplicates,
            **svc.stats(),
        }
        (out_dir / "stats").mkdir(parents=True, exist_ok=True)
        (out_dir / "stats" / f"{svc.name}.json").write_text(
            json.dumps(stats, default=str)
        )
        consumer.close()


def _replay(
    flows: list[Flow],
    dataset: str,
    settings: KafkaSettings,
    prefix: str,
    out_dir: Path,
) -> None:
    """Child process: publish the flows with event-time pacing."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    producer = KafkaProducer(settings.bootstrap, "replayer", linger_ms=2)
    replayer = Replayer(
        flows,
        dataset=dataset,
        clock_seconds=settings.clock_seconds,
        pacer=Pacer(settings.replay_speed),
    )
    start = time.perf_counter()
    for topic, msg in replayer.messages():
        producer.produce(
            scoped(topic, prefix), message_key(topic, msg), encode(msg)
        )
    producer.flush(120)
    wall = time.perf_counter() - start
    (out_dir / "stats").mkdir(parents=True, exist_ok=True)
    (out_dir / "stats" / "replayer.json").write_text(
        json.dumps({"n_flows": replayer.n_flows, "replay_seconds": wall})
    )


# --------------------------------------------------------------- parent
def _spark_cmd(
    settings: KafkaSettings,
    prefix: str,
    out_dir: Path,
    threshold: float,
    model_name: str,
) -> list[str]:
    return [
        sys.executable,
        "-m",
        "driftstream.deploy.scorer_job",
        "--bootstrap",
        settings.bootstrap,
        "--prefix",
        prefix,
        "--trigger",
        str(settings.trigger_seconds),
        "--master",
        settings.spark_master,
        "--packages",
        settings.spark_packages,
        "--variant",
        settings.scorer_variant,
        "--registry",
        settings.registry,
        "--registry-path",
        str(out_dir / "registry"),
        "--mlflow-uri",
        settings.mlflow_uri,
        "--model-name",
        model_name,
        "--threshold",
        str(threshold),
        "--checkpoint",
        str(out_dir / "spark-checkpoint"),
        "--partitions",
        str(settings.partitions),
        "--driver-memory",
        settings.spark_driver_memory,
        "--max-offsets",
        str(settings.max_offsets_per_trigger),
        "--ready-file",
        str(out_dir / "scorer.ready"),
        "--stats-file",
        str(out_dir / "stats" / "scorer.json"),
    ]


_REPORT_EVERY_S = 30.0


def _progress(out_dir: Path) -> dict[str, Any]:
    try:
        data: dict[str, Any] = json.loads(
            (out_dir / "progress.json").read_text()
        )
    except (FileNotFoundError, json.JSONDecodeError):
        return {"scored": 0, "final": False}
    return data


class _ResourceProbe:
    """CPU and RSS of each service process (and its children, e.g. the JVM).

    ``psutil`` measures CPU between two calls on the *same* process object,
    so the objects are kept across samples.
    """

    def __init__(self, pids: Mapping[str, int]) -> None:
        self.cache: dict[int, Any] = {}
        try:
            import psutil  # noqa: PLC0415
        except ImportError:  # pragma: no cover - optional
            self.psutil: Any = None
            return
        self.psutil = psutil
        self.roots = {n: psutil.Process(p) for n, p in pids.items()}

    def sample(self, row: dict[str, Any]) -> None:
        """Add ``cpu_<name>`` (percent of one core) and ``rss_mb_<name>``."""
        if self.psutil is None:
            return
        for name, root in self.roots.items():
            try:
                procs = [root, *root.children(recursive=True)]
            except self.psutil.Error:
                continue
            cpu = rss = 0.0
            for p in procs:
                proc = self.cache.setdefault(p.pid, p)
                try:
                    cpu += proc.cpu_percent(None)
                    rss += proc.memory_info().rss
                except self.psutil.Error:
                    continue
            row[f"cpu_{name}"] = cpu
            row[f"rss_mb_{name}"] = rss / 2**20


def _sample(
    settings: KafkaSettings,
    prefix: str,
    probe: _ResourceProbe,
    groups: Mapping[str, list[str]],
    spark: bool,
) -> dict[str, Any]:
    """One E6 resource/lag sample."""
    row: dict[str, Any] = {"wall": time.time()}
    probe.sample(row)
    if spark:  # Spark keeps its offsets in the checkpoint, not in a group
        try:
            raw = end_offsets(settings.bootstrap, [scoped(FLOWS_RAW, prefix)])
            done = end_offsets(
                settings.bootstrap, [scoped(FLOWS_SCORED, prefix)]
            )
            row["lag_scorer"] = raw - done
        except Exception:  # broker hiccup: skip this sample
            pass
    for name, topics in groups.items():
        try:
            row[f"lag_{name}"] = consumer_lag(
                settings.bootstrap, f"{prefix}.{name}", topics
            )
        except Exception:  # broker hiccup: skip this sample
            continue
    return row


def run_kafka(  # noqa: PLR0912, PLR0915 - one linear start/stop sequence
    cfg: Mapping[str, Any],
    seed: int,
    out_dir: Path,
    *,
    run_tag: str | None = None,
) -> StreamOutcome:
    """Run one config through Kafka (and Spark) and sink every topic.

    Args:
        cfg: Resolved config with a ``stream`` node.
        seed: Run seed.
        out_dir: Output directory of this stream run (recreated).
        run_tag: Topic prefix (default: derived from time and pid).

    Raises:
        RuntimeError: If a process dies or the run times out.
    """
    settings = KafkaSettings.from_config(cfg["stream"])
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    prefix = run_tag or f"ds{int(time.time())}p{os.getpid()}"
    wait_for_broker(settings.bootstrap)
    ensure_topics(settings.bootstrap, prefix, settings.partitions)
    topo = build_topology(
        cfg, seed, out_dir, model_name=f"driftstream-{prefix}"
    )
    topo.updater.publish_initial()
    (out_dir / "stats").mkdir()
    ctx = mp.get_context("spawn")
    stop = ctx.Event()
    procs: dict[str, Any] = {}
    spark: subprocess.Popen[bytes] | None = None
    names = list(_PYTHON_SERVICES)
    if settings.scorer == "python":
        names.append("scorer")
    try:
        for name in names:
            window = settings.trigger_seconds if name == "scorer" else 0.0
            proc = ctx.Process(
                target=_serve,
                args=(
                    topo.services[name],
                    settings,
                    prefix,
                    stop,
                    out_dir,
                    window,
                ),
                name=name,
                daemon=True,
            )
            proc.start()
            procs[name] = proc
        if settings.scorer == "spark":
            env = dict(os.environ, PYSPARK_PYTHON=sys.executable)
            log = (out_dir / "scorer.log").open("wb")
            spark = subprocess.Popen(
                _spark_cmd(
                    settings,
                    prefix,
                    out_dir,
                    topo.updater.life.threshold,
                    topo.updater.model_name,
                ),
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
            )
            deadline = time.monotonic() + 300
            while not (out_dir / "scorer.ready").exists():
                if spark.poll() is not None:
                    log_path = out_dir / "scorer.log"
                    raise RuntimeError(f"spark scorer exited: see {log_path}")
                if time.monotonic() > deadline:
                    raise RuntimeError("spark scorer did not start in 300 s")
                time.sleep(0.5)
        replayer = ctx.Process(
            target=_replay,
            args=(
                topo.flows,
                str(topo.built.stream.name),
                settings,
                prefix,
                out_dir,
            ),
            daemon=True,
        )
        start = time.perf_counter()
        replayer.start()
        procs["replayer"] = replayer
        pids = {n: p.pid for n, p in procs.items()}
        if spark is not None:
            pids["scorer"] = spark.pid
        groups = {
            n: [scoped(t, prefix) for t in topo.services[n].inputs]
            for n in names
        }
        samples = _monitor(
            settings, prefix, out_dir, topo, procs, spark, pids, groups
        )
        wall = time.perf_counter() - start
        time.sleep(settings.drain_seconds)
    finally:
        stop.set()
        if spark is not None and spark.poll() is None:
            spark.send_signal(signal.SIGTERM)
            try:
                spark.wait(timeout=60)
            except subprocess.TimeoutExpired:
                spark.kill()
        for proc in procs.values():
            proc.join(timeout=60)
            if proc.is_alive():
                proc.terminate()
        if not settings.keep_topics:
            with contextlib.suppress(Exception):  # best-effort cleanup
                delete_topics(settings.bootstrap, prefix)
    stats = _collect(out_dir)
    if samples:
        import pandas as pd  # noqa: PLC0415

        pd.DataFrame(samples).to_parquet(
            out_dir / "perf_samples.parquet", index=False
        )
    stats.update(
        transport="kafka",
        prefix=prefix,
        scorer_kind=settings.scorer,
        scorer_variant=settings.scorer_variant,
        partitions=settings.partitions,
        trigger_seconds=settings.trigger_seconds,
        replay_speed=settings.replay_speed,
        wall_seconds=wall,
    )
    (out_dir / "stream_stats.json").write_text(
        json.dumps(stats, indent=2, sort_keys=True, default=str)
    )
    scored = int(_progress(out_dir).get("scored", 0))
    return StreamOutcome(out_dir, len(topo.flows), scored, wall, stats)


def _monitor(
    settings: KafkaSettings,
    prefix: str,
    out_dir: Path,
    topo: Topology,
    procs: Mapping[str, Any],
    spark: subprocess.Popen[bytes] | None,
    pids: Mapping[str, int],
    groups: Mapping[str, list[str]],
) -> list[dict[str, Any]]:
    """Wait until every flow is scored; sample lag and resources."""
    n = len(topo.flows)
    deadline = time.monotonic() + settings.timeout_seconds
    samples: list[dict[str, Any]] = []
    probe = _ResourceProbe(pids)
    start = time.monotonic()
    next_report = start + _REPORT_EVERY_S
    while (scored := int(_progress(out_dir).get("scored", 0))) < n:
        now = time.monotonic()
        if now >= next_report:
            # A long replay (e.g. Kyoto x3600: 12 wall minutes per trigger)
            # is otherwise silent and looks hung.
            print(
                f"[stream] trigger={settings.trigger_seconds:g}s "
                f"scored {scored}/{n} ({100 * scored / n:.0f}%) "
                f"after {now - start:.0f} s",
                file=sys.stderr,
                flush=True,
            )
            next_report = now + _REPORT_EVERY_S
        for name, proc in procs.items():
            if name != "replayer" and not proc.is_alive():
                raise RuntimeError(
                    f"service {name} died (exit {proc.exitcode})"
                )
        if spark is not None and spark.poll() is not None:
            raise RuntimeError(
                f"spark scorer died: see {out_dir / 'scorer.log'}"
            )
        if time.monotonic() > deadline:
            raise RuntimeError(
                f"stream run timed out after {settings.timeout_seconds} s"
            )
        samples.append(
            _sample(settings, prefix, probe, groups, spark is not None)
        )
        time.sleep(1.0)
    return samples


def _collect(out_dir: Path) -> dict[str, Any]:
    stats: dict[str, Any] = {}
    for path in sorted((out_dir / "stats").glob("*.json")):
        stats[path.stem] = json.loads(path.read_text())
    return stats
