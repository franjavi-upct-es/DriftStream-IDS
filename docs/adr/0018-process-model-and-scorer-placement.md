<!-- docs/adr/0018-process-model-and-scorer-placement.md -->
# ADR-018 — Spawned service processes; the Spark driver on the host by default

- **Status:** accepted
- **Date:** 2026-11-25
- **Related:** ARCHITECTURE.md §13.8; ROADMAP T5.1, T5.4; ADR-008

## Context

The Kafka runtime needs one OS process per Python service. Forking after
the parent has fitted a scikit-learn model (OpenMP threads) and created
librdkafka clients deadlocked the scorer during development. The Spark
driver also needs the run's champion store and the same Python as its
executors (PySpark requires equal minor versions; the Spark image ships
Python 3.10, the project needs 3.11).

## Decision

1. The parent builds the topology once and starts every service with the
   ``spawn`` method; each child receives its pickled service and creates
   its own Kafka clients.
2. The Spark scorer runs as a driver on the host in ``local[k]`` mode by
   default (same uv environment, Java 17+ required). The
   ``driftstream-spark`` image (Spark 4.3 + Python 3.11 + the project +
   the Kafka connector) runs the master, the worker and an ``apps``
   runner, so a whole experiment can also run inside the compose network
   with the driver in the runner and executors on the worker
   (``stream.spark_master=spark://spark-master:7077``).

## Consequences

No fork hazards; data is pickled once per child (a few MB for E5
slices). Host runs need a JRE; containerised runs need only Docker. The
worker runs the code baked into the image, so the image is rebuilt when
`src/` changes (`make stream-up` builds).

## Alternatives considered

| Alternative | Why it was not chosen |
|---|---|
| `fork` (copy-on-write, no pickling) | Deadlocks with OpenMP and librdkafka threads |
| Driver on the host, executors in containers | Two Kafka addresses and a routable driver host; fragile |
| Threads in one process | GIL; not a deployment |
