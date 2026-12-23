# src/driftstream/deploy/scorer_job.py
r"""Spark Structured Streaming scorer (T5.4, ARCHITECTURE.md §13.7).

Reads ``flows.raw`` from Kafka with a processing-time trigger and scores
every micro-batch with the champion model. Two variants (ADR-008):

* ``foreach_batch`` (default): the micro-batch is collected to the
  driver, scored there by :class:`~driftstream.deploy.scoring.
  ScoringCore` (champion reloaded only when its pointer moved) and
  published with an idempotent producer. River models are small,
  stateful Python objects, so shipping them to executors buys little.
* ``map_in_pandas``: the driver broadcasts the champion snapshot when it
  changes and executors score their partitions with ``mapInPandas``; the
  result goes back to Kafka through Spark's Kafka sink. Benchmarked in
  E6 against the default.

Restarts resume from the Spark checkpoint (committed offsets); a batch
replayed after a failure produces the same ``flow_id`` keys, which the
consumers downstream deduplicate.

Run (host, local mode)::

    python -m driftstream.deploy.scorer_job --bootstrap 127.0.0.1:9092 \\
        --prefix ds-... --registry file --registry-path results/.../registry

The parent runtime starts it with the right arguments; it writes
``--ready-file`` once the query is running and stops cleanly on SIGTERM.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

__all__ = ["main", "parse_args"]

_OUT_SCHEMA = "key string, value string"


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Command-line arguments of the job."""
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("--bootstrap", required=True)
    p.add_argument("--prefix", default="")
    p.add_argument("--trigger", type=float, default=1.0)
    p.add_argument("--master", default="local[2]")
    p.add_argument("--packages", default="")
    p.add_argument(
        "--variant",
        choices=("foreach_batch", "map_in_pandas"),
        default="foreach_batch",
    )
    p.add_argument("--registry", choices=("file", "mlflow"), default="file")
    p.add_argument("--registry-path", default="")
    p.add_argument("--mlflow-uri", default="")
    p.add_argument("--model-name", default="")
    p.add_argument("--threshold", type=float, default=0.5)
    p.add_argument("--checkpoint", required=True)
    p.add_argument("--partitions", type=int, default=1)
    p.add_argument("--max-offsets", type=int, default=0)
    p.add_argument("--driver-memory", default="4g")
    p.add_argument("--ready-file", default="")
    p.add_argument("--stats-file", default="")
    return p.parse_args(argv)


def _store(args: argparse.Namespace) -> Any:
    if args.registry == "file":
        from driftstream.deploy.champion import (  # noqa: PLC0415
            FileChampionStore,
        )

        return FileChampionStore(Path(args.registry_path))
    from driftstream.deploy.registry_mlflow import (  # noqa: PLC0415
        MlflowChampionStore,
    )

    return MlflowChampionStore(args.mlflow_uri, args.model_name)


def _session(args: argparse.Namespace) -> Any:
    from pyspark.sql import SparkSession  # noqa: PLC0415

    builder = (
        SparkSession.builder.master(args.master)
        .appName("driftstream-scorer")
        .config("spark.sql.execution.arrow.pyspark.enabled", "true")
        .config("spark.sql.shuffle.partitions", str(max(1, args.partitions)))
        .config("spark.ui.enabled", "false")
        .config("spark.ui.showConsoleProgress", "false")
        .config("spark.sql.streaming.stopGracefullyOnShutdown", "true")
        # With replay_speed=max a long trigger can pull a whole day into
        # one micro-batch, and foreach_batch collects it with toPandas().
        .config("spark.driver.memory", args.driver_memory)
        # An OOM kills only a JVM thread and leaves the query hung; exit
        # instead, so the runtime sees the scorer die (scorer.log).
        .config("spark.driver.extraJavaOptions", "-XX:+ExitOnOutOfMemoryError")
    )
    if args.packages:
        builder = builder.config("spark.jars.packages", args.packages)
    return builder.getOrCreate()


def _score_partitions(
    blob_var: Any, pointer: tuple[int, int], threshold: float
) -> Any:
    """Executor-side scoring function for ``mapInPandas``."""

    def score(frames: Iterator[Any]) -> Iterator[Any]:
        import pandas as pd  # noqa: PLC0415

        from driftstream.deploy.clock import wall_ms  # noqa: PLC0415
        from driftstream.deploy.schemas import (  # noqa: PLC0415
            FlowRaw,
            FlowScored,
        )
        from driftstream.learners.serialization import (  # noqa: PLC0415
            restore,
        )

        model = restore(blob_var.value)
        many = getattr(model, "predict_proba_many", None)
        for pdf in frames:
            flows = [FlowRaw.model_validate_json(v) for v in pdf["value"]]
            xs = [f.features for f in flows]
            if xs and many is not None and not model.online:
                values = [float(v) for v in many(xs)]
            else:
                values = [float(model.predict_proba_one(x)) for x in xs]
            now = wall_ms()
            out = [
                FlowScored(
                    flow_id=f.flow_id,
                    event_time=f.event_time,
                    score=s,
                    pred=int(s >= threshold),
                    model_version=pointer[0],
                    model_revision=pointer[1],
                    emitted_wall_ms=f.emitted_wall_ms,
                    scored_wall_ms=now,
                )
                for f, s in zip(flows, values, strict=True)
            ]
            yield pd.DataFrame(
                {
                    "key": [str(m.flow_id) for m in out],
                    "value": [m.model_dump_json() for m in out],
                }
            )

    return score


def main(argv: Sequence[str] | None = None) -> int:  # noqa: PLR0915
    """Run the scoring query until SIGTERM/SIGINT."""
    args = parse_args(argv)
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    from driftstream.deploy.kafka_io import KafkaProducer  # noqa: PLC0415
    from driftstream.deploy.schemas import FlowRaw  # noqa: PLC0415
    from driftstream.deploy.scoring import ScoringCore  # noqa: PLC0415
    from driftstream.deploy.topics import (  # noqa: PLC0415
        FLOWS_RAW,
        FLOWS_SCORED,
        encode,
        scoped,
    )

    spark = _session(args)
    spark.sparkContext.setLogLevel("WARN")
    store = _store(args)
    core = ScoringCore(store, args.threshold)
    raw, out_topic = (
        scoped(FLOWS_RAW, args.prefix),
        scoped(FLOWS_SCORED, args.prefix),
    )
    stats: dict[str, Any] = {"batches": 0, "rows": 0, "batch_ms": []}
    reader = (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", args.bootstrap)
        .option("subscribe", raw)
        .option("startingOffsets", "earliest")
        .option("failOnDataLoss", "false")
    )
    if args.max_offsets > 0:
        reader = reader.option("maxOffsetsPerTrigger", str(args.max_offsets))
    frame = reader.load().selectExpr(
        "CAST(value AS STRING) AS value", "partition", "offset"
    )

    producer = None
    broadcast: dict[str, Any] = {"pointer": None, "var": None}

    def foreach_batch(batch_df: Any, batch_id: int) -> None:
        nonlocal producer
        start = time.perf_counter()
        pdf = batch_df.toPandas()
        if pdf.empty:
            return
        pdf = pdf.sort_values(["partition", "offset"], kind="stable")
        flows = [FlowRaw.model_validate_json(v) for v in pdf["value"]]
        if producer is None:
            producer = KafkaProducer(args.bootstrap, "scorer")
        for msg in core.score(flows):
            producer.produce(out_topic, str(msg.flow_id), encode(msg))
        producer.flush()
        _account(start, len(flows))

    def map_in_pandas(batch_df: Any, batch_id: int) -> None:
        start = time.perf_counter()
        ptr = store.pointer()
        if ptr is None:
            raise RuntimeError("no champion published yet")
        if ptr != broadcast["pointer"]:
            if broadcast["var"] is not None:
                broadcast["var"].unpersist()
            broadcast["var"] = spark.sparkContext.broadcast(store.load(ptr))
            broadcast["pointer"] = ptr
            core.reloads += 1
        fn = _score_partitions(broadcast["var"], ptr, args.threshold)
        scored = batch_df.select("value").mapInPandas(fn, _OUT_SCHEMA)
        (
            scored.write.format("kafka")
            .option("kafka.bootstrap.servers", args.bootstrap)
            .option("topic", out_topic)
            .save()
        )
        _account(start, -1)

    def _account(start: float, rows: int) -> None:
        stats["batches"] += 1
        stats["rows"] += max(rows, 0)
        stats["batch_ms"].append(
            round(1000 * (time.perf_counter() - start), 3)
        )

    sink = foreach_batch if args.variant == "foreach_batch" else map_in_pandas
    query = (
        frame.writeStream.foreachBatch(sink)
        .trigger(processingTime=f"{args.trigger} seconds")
        .option("checkpointLocation", args.checkpoint)
        .start()
    )
    stopping = {"flag": False}

    def _stop(_sig: int, _frame: Any) -> None:
        stopping["flag"] = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    if args.ready_file:
        Path(args.ready_file).write_text("ready\n")
    try:
        while query.isActive and not stopping["flag"]:
            query.awaitTermination(0.5)
    finally:
        if query.isActive:
            query.stop()
        if producer is not None:
            producer.flush()
        if args.stats_file:
            stats["reloads"] = core.reloads
            stats["variant"] = args.variant
            Path(args.stats_file).write_text(json.dumps(stats))
        spark.stop()
    return 0


if __name__ == "__main__":  # pragma: no cover - entry point
    raise SystemExit(main())
