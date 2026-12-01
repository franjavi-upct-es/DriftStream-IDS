<!-- docs/adr/0017-memory-transport.md -->
# ADR-017 — A deterministic in-memory transport for the stream topology

- **Status:** accepted
- **Date:** 2026-11-25
- **Related:** ARCHITECTURE.md §11.7, §13; ROADMAP T5.5–T5.8

## Context

E5 asks how far the stream deployment drifts from the simulator. A
Kafka run mixes two effects: the micro-batch trigger (models change only
between batches; queries are issued after a batch is scored) and
wall-clock asynchrony (network, scheduling, replay pacing). Unit tests
also need the services without a broker.

## Decision

Services are transport-agnostic (``handle(topic, msg) → outputs``) and
run through one ``ServiceLoop``. Two transports implement the same
producer/consumer protocols: Kafka (``kafka_io``) and an in-memory
broker with one global, ordered log (``bus``). The memory runtime
emulates a trigger of ``T`` wall seconds at speed ``S`` exactly, as
micro-batches of ``W = T·S`` event seconds processed at the end of the
interval. E5 runs every trigger on both transports.

## Consequences

* With ``W = 0`` the topology reproduces the simulator flow by flow
  (scores, alarms, promotions, labels; only the start of a budget burst
  can shift by one flow), which tests the distributed refactoring.
* The memory run isolates the micro-batch part of the deployment gap;
  Kafka minus memory estimates the asynchrony part.
* The batch phase (where a promotion falls inside a batch) adds variance
  to single runs; E5 reports seeds and onsets, not one run.

## Alternatives considered

| Alternative | Why it was not chosen |
|---|---|
| Mock Kafka in tests only | No deterministic decomposition of the gap |
| Simulate latency distributions in the engine | A second simulator, not a test of the deployed services |
