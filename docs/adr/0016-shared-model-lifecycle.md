<!-- docs/adr/0016-shared-model-lifecycle.md -->
# ADR-016 — One model-lifecycle class for both modes

- **Status:** accepted
- **Date:** 2026-11-25
- **Related:** ARCHITECTURE.md §14; ROADMAP T5.5; ADR-002

## Context

Buffering, retraining, the promotion gate (with deferral) and promotion
lived inside the simulator's ``Engine``. The stream ``updater`` needs
the same logic; copying it would let the two modes drift apart.

## Decision

``simulate/lifecycle.py`` holds ``LabelBuffer`` and ``ModelLifecycle``.
The ``Engine`` delegates to it (its ``learner``, ``version``,
``registry``, ``promotions`` and ``gate_decisions`` are read-only views)
and the updater service wraps the same class. Gate and promotion events
go through a callback, so the simulator records them in its evaluator
and the updater turns them into ``model.updates``.

## Consequences

The refactoring is behaviour-preserving: ten simulator configurations
(promotions, gate promote/reject/defer, bursts, alarms, the oracle
reference) produce byte-identical ``summary.json`` files before and
after. ``deploy`` imports ``simulate``, which ARCHITECTURE §4.2 already
allows (both are composition roots; nothing imports ``deploy``).

## Alternatives considered

| Alternative | Why it was not chosen |
|---|---|
| Re-implement the lifecycle in `deploy/` | Duplicated logic; parity would test two codebases |
| Move it to `core/` | `core` must stay free of scikit-learn/metrics (contract `core-is-foundation`) |
