# src/driftstream/simulate/calibration.py
"""Calibrate the analytic model on held-out seeds (ROADMAP T4.1, T4.2).

For every onset of a stream, with the production model frozen after the
warm-up, this module measures (pre-registration §4.3):

* ``eps0`` / ``eps1``: the frozen model's error before / after the onset;
* ``ks_distance``: the KS distance between its pre- and post-onset scores
  (feeds the ``c_KS`` of the unsupervised detection bound);
* ``m_a`` for **retrain** policies (procedure v2, ROADMAP T6.2): the
  post-onset segment (until the next onset) is split in time into a
  training pool (first half) and an evaluation pool (second half).
  Candidates are fitted on ``m`` labels drawn at random from the training
  pool (nested draws, ``D = 0``) and scored on a random sample of the
  evaluation pool; ``m_a`` is the smallest grid size from which **every**
  larger size reaches ``(1 - kappa)`` of a saturated candidate fitted on
  ``m_ref`` labels. Random draws spread the labels over the segment as a
  budgeted policy does (the first ``m`` consecutive flows of a CIC burst
  are a few seconds of one class), and the stable rule ignores sizes that
  pass only by chance. If the evaluation sample holds fewer than
  ``min_class`` flows of either class, ``m_a`` is not measurable
  (``None``, with a note) and the floor falls back to ``D``;
* ``m_a_continuous`` for **online** learners: post-onset labels after
  which a copy of the production model, learning every label at once,
  stays within ``(1 - kappa)`` of the saturated level (first stable window
  after the first violation; the count is the window start, so it does
  not include the window's own lag).

Labels are obtained through a zero-delay :class:`LabelOracle`, so the
label guard is respected; the macro-F1 values come from
:mod:`driftstream.evaluation.calibration`. Calibration seeds (100-104)
are disjoint from the analysis seeds, so the floor is never fitted to the
runs it judges.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
from numpy.typing import NDArray

from driftstream.core.interfaces import Learner
from driftstream.core.types import DelayedLabel, Flow, LabelRequest
from driftstream.evaluation.calibration import (
    cell_key,
    drift_quantities,
    labels_of,
    macro_f1_of,
    rolling_macro_f1,
)
from driftstream.oracle.delay_models import ConstantDelay
from driftstream.oracle.label_oracle import LabelOracle
from driftstream.simulate.builder import build

__all__ = [
    "DEFAULT_M_GRID",
    "PROCEDURE_VERSION",
    "OnsetCalibration",
    "calibrate",
    "cell_key",
]

#: Retraining-set sizes of the pre-registered sweep (§4.3).
DEFAULT_M_GRID = (100, 200, 500, 1000, 2000)

#: Version of the ``m_a`` procedure, written into calibration outputs.
PROCEDURE_VERSION = 2


@dataclass
class OnsetCalibration:
    """Calibration of one onset for one seed.

    Attributes:
        onset: Onset name.
        t0: Onset event time, seconds.
        seed: Calibration seed.
        eps0: Frozen model's pre-onset error, fraction.
        eps1: Frozen model's post-onset error, fraction.
        ks_distance: KS distance of pre- vs. post-onset scores.
        n_pre: Stream flows before the onset (since the previous onset).
        n_post: Flows after the onset (until the next onset).
        m_a: Labels a retrain needs (``None`` if not measurable).
        m_a_censored: ``m_a`` hit the reference size without passing.
        f1_by_m: Held-out macro-F1 of each candidate size.
        f1_ref: Held-out macro-F1 of the saturated candidate.
        m_ref: Size of the saturated candidate, labels.
        m_a_continuous: Labels an online copy needs (online learners).
        m_a_note: Why ``m_a`` could not be measured, if it could not.
        n_eval: Flows in the evaluation sample.
        eval_attack_share: Attack share of the evaluation sample.
    """

    onset: str
    t0: float
    seed: int
    eps0: float
    eps1: float
    ks_distance: float
    n_pre: int
    n_post: int
    m_a: float | None = None
    m_a_censored: bool = False
    f1_by_m: dict[str, float] = field(default_factory=dict)
    f1_ref: float | None = None
    m_ref: int | None = None
    m_a_continuous: float | None = None
    m_a_note: str | None = None
    n_eval: int = 0
    eval_attack_share: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly form."""
        return asdict(self)


def _scores(learner: Learner, flows: Sequence[Flow]) -> NDArray[np.float64]:
    many = getattr(learner, "predict_proba_many", None)
    if many is not None and not learner.online:
        out = np.empty(len(flows))
        for i in range(0, len(flows), 4096):
            chunk = flows[i : i + 4096]
            out[i : i + len(chunk)] = many([f.x for f in chunk])
        return out
    return np.array([learner.predict_proba_one(f.x) for f in flows])


def _labels(flows: Sequence[Flow], seed: int) -> list[DelayedLabel]:
    """Labels of ``flows`` through a zero-delay oracle (D = 0, B = 1)."""
    oracle = LabelOracle(ConstantDelay(0.0), np.random.default_rng(seed))
    for f in flows:
        oracle.request(
            LabelRequest(f.flow_id, f.event_time, 0.0, 0, "random"), f
        )
    labs = oracle.release_until(math.inf)
    order = {f.flow_id: i for i, f in enumerate(flows)}
    return sorted(labs, key=lambda lab: order[lab.flow_id])


def _stable_m_a(curve: Mapping[int, float], target: float) -> int | None:
    """Smallest size from which every larger size reaches ``target``."""
    sizes = sorted(curve)
    for i, m in enumerate(sizes):
        if all(curve[k] >= target for k in sizes[i:]):
            return m
    return None


def _retrain_curve(
    factory: Any,
    labs: Sequence[DelayedLabel],
    eval_flows: Sequence[Flow],
    grid: Sequence[int],
    m_ref: int,
    threshold: float,
) -> dict[int, float]:
    out: dict[int, float] = {}
    for m in [*(g for g in grid if g < m_ref), m_ref]:
        cand = factory()
        sub = labs[:m]
        cand.fit_batch([lab.x for lab in sub], [lab.y for lab in sub])
        preds = (_scores(cand, eval_flows) >= threshold).astype(np.int8)
        out[m] = macro_f1_of(eval_flows, preds)
    return out


def _continuous_m_a(
    learner: Learner,
    post: Sequence[Flow],
    labs: Sequence[DelayedLabel],
    target: float,
    threshold: float,
    window: int,
    w_stab: int,
) -> float | None:
    model = copy.deepcopy(learner)
    preds = np.empty(len(labs), np.int8)
    for i, (f, lab) in enumerate(zip(post, labs, strict=False)):
        preds[i] = int(model.predict_proba_one(f.x) >= threshold)
        model.learn_one(lab.x, lab.y)
    step = max(window // 10, 1)
    ends, f1 = rolling_macro_f1(
        post[: len(labs)], preds, window=window, step=step
    )
    ok = f1 >= target
    bad = np.flatnonzero(~ok)
    if bad.size == 0:
        return 0.0
    run = 0
    for j in range(int(bad[0]) + 1, ok.size):
        run = run + 1 if ok[j] else 0
        if run == w_stab:
            return float(max(int(ends[j - w_stab + 1]) - window, 0))
    return None


def calibrate(
    cfg: Mapping[str, Any],
    seed: int,
    *,
    m_grid: Sequence[int] = DEFAULT_M_GRID,
    m_ref: int = 5000,
    n_eval: int = 10_000,
    min_eval: int = 1000,
    min_class: int = 25,
    kappa: float | None = None,
    window: int = 200,
    w_stab: int | None = None,
) -> list[OnsetCalibration]:
    """Calibrate every onset of the config's stream for one seed.

    Args:
        cfg: Resolved config (dataset, features and learner matter).
        seed: Calibration seed (pre-registration: 100-104).
        m_grid: Retraining-set sizes to try, labels.
        m_ref: Size of the saturated reference candidate, labels.
        n_eval: Size of the evaluation sample, flows.
        min_eval: Fewest evaluation-pool flows for ``m_a`` to be measured.
        min_class: Fewest flows of each class in the evaluation sample.
        kappa: Relative tolerance (default: ``evaluation.recovery_kappa``).
        window: Rolling window of the continuous measurement, flows.
        w_stab: Stable samples needed (default:
            ``evaluation.recovery_stable_samples``).

    Returns:
        One record per onset, in time order.
    """
    ev = cfg.get("evaluation", {})
    kappa = float(ev.get("recovery_kappa", 0.05)) if kappa is None else kappa
    w_stab = (
        int(ev.get("recovery_stable_samples", 5)) if w_stab is None else w_stab
    )
    thr = float(cfg["run"]["threshold"])
    built = build(cfg, seed)
    learner = built.engine.learner
    factory = built.engine.learner_factory
    flows = list(built.stream.flows)
    times = np.fromiter((f.event_time for f in flows), float, len(flows))
    scores = _scores(learner, flows)
    onsets = sorted(built.stream.onsets, key=lambda o: o[1])
    out: list[OnsetCalibration] = []
    for k, (name, t0) in enumerate(onsets):
        lo = onsets[k - 1][1] if k else -math.inf
        hi = onsets[k + 1][1] if k + 1 < len(onsets) else math.inf
        i_lo, i0, i_hi = np.searchsorted(times, [lo, t0, hi])
        pre, post = flows[i_lo:i0], flows[i0:i_hi]
        if not pre or not post:
            continue
        dq = drift_quantities(pre, post, scores[i_lo:i0], scores[i0:i_hi], thr)
        rec = OnsetCalibration(
            name,
            float(t0),
            seed,
            dq.eps0,
            dq.eps1,
            dq.ks_distance,
            dq.n_pre,
            dq.n_post,
        )
        rng = np.random.default_rng([seed, k])
        half = len(post) // 2
        pool, eval_pool = post[:half], post[half:]
        ref = min(m_ref, len(pool))
        if ref >= min(m_grid) and len(eval_pool) >= min_eval:
            order = rng.permutation(len(pool))[:ref]
            labs = _labels([pool[i] for i in order], seed)
            pick = np.sort(
                rng.choice(len(eval_pool), min(n_eval, len(eval_pool)), False)
            )
            eval_flows = [eval_pool[i] for i in pick]
            ys = labels_of(eval_flows)
            rec.n_eval = len(eval_flows)
            rec.eval_attack_share = float(ys.mean())
            n_att = int(ys.sum())
            if min(n_att, len(ys) - n_att) < min_class:
                rec.m_a_note = (
                    f"evaluation sample has < {min_class} flows of one class"
                )
            else:
                curve = _retrain_curve(
                    factory, labs, eval_flows, m_grid, ref, thr
                )
                target = (1.0 - kappa) * curve[ref]
                stable = _stable_m_a(curve, target)
                rec.f1_by_m = {str(m): v for m, v in curve.items()}
                rec.f1_ref, rec.m_ref = curve[ref], ref
                rec.m_a = float(stable if stable is not None else ref)
                rec.m_a_censored = stable is None or stable >= ref
        if learner.online and rec.f1_ref is not None:
            # Online copy learning every label in arrival order (D = 0,
            # B = 1), against the same saturated level.
            seq = post[: min(len(post), m_ref + n_eval)]
            rec.m_a_continuous = _continuous_m_a(
                learner,
                seq,
                _labels(seq, seed),
                (1.0 - kappa) * rec.f1_ref,
                thr,
                window,
                w_stab,
            )
        out.append(rec)
    return out
