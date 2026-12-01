<!-- docs/adr/0015-oracle-watermarks-and-policy-owner.md -->
# ADR-015 — Oracle watermarks and a single owner of the policy

- **Status:** accepted
- **Date:** 2026-11-25
- **Related:** ARCHITECTURE.md §13.1–§13.5; ROADMAP T5.5; ADR-009

## Context

The simulator processes, at equal event time, label releases before
policy ticks (``EventKind``). In the first topology draft the policy
controller read ``sim.clock`` from the replayer, which runs ahead of the
oracle, so it would run a tick before the labels released at that time.
The draft also split the policy's decisions between two services (label
actions in the updater, alarms and ticks in the policy controller),
which breaks policies whose state links the two (ODS/ODU keep a pending
change time set by an alarm and checked on every label).

## Decision

1. The oracle is the clock authority for label-driven services: after
   each ``sim.clock`` tick ``T`` it publishes the labels it released and
   then a **watermark** ``T`` on ``labels.delayed`` (same single
   partition, so Kafka keeps that order). The policy controller runs the
   ticks ``< r`` before a label released at ``r`` and the ticks ``<= T``
   on a watermark ``T``: the simulator's order.
2. The policy controller is the **only** owner of the policy object. It
   reads ``labels.delayed``, ``drift.events`` and ``model.updates`` and
   publishes one ``control.commands`` message per decision, with the
   actions in the policy's order, label actions (``buffer``,
   ``learn_one``) included. It keeps a mirror of the updater's buffer
   (event times only) for ``labels_since``.
3. The updater consumes ``control.commands`` only.

## Consequences

The services reproduce the simulator exactly when every flow is its own
micro-batch (integration test). The price is that label actions travel
twice (``labels.delayed`` and ``control.commands``), which is small at
budgets of 0.1–5 %. A watermark is a promise about the requests the
oracle has *received*: a request that arrives after ``T`` for a flow
older than ``T`` is released at once, a genuine effect of asynchrony
that E5 measures.

## Alternatives considered

| Alternative | Why it was not chosen |
|---|---|
| Policy reads `sim.clock` from the replayer | Ticks before releases at the same time |
| Merge policy, updater and drift monitor into one service | Loses the service boundaries the testbed is meant to exercise |
| Event-time merge with a fixed allowed lateness | A guess instead of a guarantee; still nondeterministic |
