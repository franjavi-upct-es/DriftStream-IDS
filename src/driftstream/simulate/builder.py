# src/driftstream/simulate/builder.py
"""Resolved config → wired components (composition root, §5).

Components are built explicitly from the config nodes (the ``_target_``
keys name the classes, and the mapping below is checked against them), so
an invalid combination fails at build time with a clear message.

**Policy pairing** (``run.policy_pairing: auto``, PROJECT_STRUCTURE §5.3):

============== ============================== ===========================
Detector kind  Online learner (``arf``)       Batch learner (``batch``)
============== ============================== ===========================
none           ``continuous``                 ``periodic``
supervised     ``on_detect_sup`` (ODS)        ``on_detect_sup`` (ODS)
unsupervised   ``on_detect_unsup`` (ODU)      ``on_detect_unsup`` (ODU)
============== ============================== ===========================

``static`` always gets the null policy. With ``run.policy_pairing:
explicit`` the ``policy`` node is used as given (E4). ``run.gate: true``
wraps the retraining policy in the promotion gate. A reference learner
(``reference: oracle``) forces ``D = 0`` and ``B = 1``: the ``oracle``
(ARF) learns every label continuously, the ``batch_oracle`` refits every
``m_min`` labels on its label buffer (``RefitEveryPolicy``).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from driftstream.core.errors import ConfigError
from driftstream.core.interfaces import (
    AdaptationPolicy,
    DriftDetector,
    Learner,
)
from driftstream.data.features import load_profile
from driftstream.data.injection import make_injection
from driftstream.data.loaders import (
    StreamData,
    load_stream,
    release_unused_memory,
)
from driftstream.data.slicing import SliceSpec, slice_flows
from driftstream.data.splits import WarmupSpec, warmup_mask
from driftstream.data.subsample import keep_mask
from driftstream.data.synthetic import gaussian_shift_stream, sea_stream
from driftstream.detectors.adwin import ADWINDetector
from driftstream.detectors.ddm import DDMDetector
from driftstream.detectors.ks_scores import KSScoreDetector
from driftstream.detectors.mmd_features import MMDFeatureDetector
from driftstream.evaluation.prequential import PrequentialEvaluator
from driftstream.learners.arf import ARFLearner
from driftstream.learners.batch import BatchLearner, StaticLearner
from driftstream.oracle.delay_models import (
    ConstantDelay,
    LogNormalDelay,
    TwoTierDelay,
)
from driftstream.oracle.label_oracle import LabelOracle
from driftstream.policies.base import NullPolicy
from driftstream.policies.budget_burst import BudgetBurstPolicy
from driftstream.policies.continuous import ContinuousPolicy
from driftstream.policies.gate import GatePolicy
from driftstream.policies.on_detect import (
    OnDetectSupervised,
    OnDetectUnsupervised,
)
from driftstream.policies.periodic import PeriodicPolicy
from driftstream.policies.refit import RefitEveryPolicy
from driftstream.seeds import child_seeds, generators
from driftstream.selection.hybrid import HybridSelector
from driftstream.selection.random_selector import RandomSelector
from driftstream.selection.uncertainty import UncertaintySelector
from driftstream.simulate.engine import Engine

__all__ = ["REQUIRED_DETECTOR_KIND", "Built", "build", "pairing_error"]

Cfg = Mapping[str, Any]


def _cls(node: Cfg) -> str:
    return str(node.get("_target_") or "").rsplit(".", 1)[-1]


def _params(node: Cfg, drop: tuple[str, ...] = ()) -> dict[str, Any]:
    skip = {"_target_", "kind", "reference", *drop}
    return {k: v for k, v in node.items() if k not in skip}


#: Detector kind each explicitly chosen policy needs (E4 cells).
REQUIRED_DETECTOR_KIND = {
    "ContinuousPolicy": "none",
    "PeriodicPolicy": "none",
    "OnDetectSupervised": "supervised",
    "OnDetectUnsupervised": "unsupervised",
    "BudgetBurstPolicy": "unsupervised",
}


def pairing_error(cfg: Cfg) -> str | None:  # noqa: PLR0911
    """Why a config is an invalid policy/detector/learner cell, if it is.

    Sweeps use this to drop impossible cells of a cartesian product (for
    example ODS with an unsupervised detector) before running anything.
    """
    det_kind = cfg["detector"].get("kind", "none")
    if is_oracle_reference(cfg):
        # The reference ignores detector and policy: one cell, not three.
        return (
            None
            if det_kind == "none"
            else "oracle reference uses detector=none"
        )
    learner = _cls(cfg["learner"])
    if cfg["run"].get("policy_pairing", "auto") == "explicit":
        pol = _cls(cfg["policy"])
        need = REQUIRED_DETECTOR_KIND.get(pol)
        if need is None:
            return f"policy {pol} cannot be chosen explicitly"
        if need != det_kind:
            return f"{pol} needs a {need} detector, got {det_kind}"
        if pol == "ContinuousPolicy" and learner != "ARFLearner":
            return "continuous policy needs an online learner"
    if learner == "StaticLearner" and det_kind != "none":
        return "the static learner never adapts: use detector=none"
    if cfg["run"].get("gate", False) and _never_retrains(
        cfg, det_kind, learner
    ):
        return "the gate needs a retraining policy (continuous never retrains)"
    return None


def _never_retrains(cfg: Cfg, det_kind: str, learner: str) -> bool:
    if cfg["run"].get("policy_pairing", "auto") == "explicit":
        return _cls(cfg["policy"]) == "ContinuousPolicy"
    return det_kind == "none" and learner == "ARFLearner"


def is_oracle_reference(cfg: Cfg) -> bool:
    """Whether the config is the ``D = 0, B = 1`` oracle reference."""
    return bool(cfg["learner"].get("reference") == "oracle")


# ------------------------------------------------------------------ streams
def build_stream(cfg: Cfg, seed: int) -> StreamData:
    """Build the dataset stream of a config, sliced if it has a ``slice``.

    Args:
        cfg: Resolved config.
        seed: Run seed (subsample and synthetic generation).
    """
    stream = _dataset_stream(cfg, seed)
    spec = SliceSpec.from_config(cfg.get("slice"))
    if spec is None:
        return stream
    start = float(stream.meta.get("stream_start", float("-inf")))
    lo, hi = spec.window(start)
    stream.flows = slice_flows(stream.flows, lo, hi)
    stream.onsets = [(n, t) for n, t in stream.onsets if lo <= t < hi]
    end = float(stream.meta.get("stream_end", hi))
    stream.meta.update(
        slice_start=lo,
        slice_end=hi,
        stream_start=max(start, lo),
        stream_end=min(end, hi),
    )
    return stream


def _dataset_stream(cfg: Cfg, seed: int) -> StreamData:
    ds = cfg["dataset"]
    gens = generators(seed)
    name = ds["name"]
    if name == "synth_gaussian":
        return gaussian_shift_stream(
            n_samples=int(ds["n_samples"]),
            n_warm=int(ds["n_warm"]),
            t0_index=int(ds["t0_index"]),
            rate=float(ds["rate"]),
            target_delta_eps=float(ds["target_delta_eps"]),
            dim=int(ds.get("dim", 10)),
            eps0=float(ds.get("eps0", 0.05)),
            rng=gens["synthetic"],
        )
    if name == "synth_sea":
        return sea_stream(
            n_samples=int(ds["n_samples"]),
            n_warm=int(ds["n_warm"]),
            t0_index=int(ds["t0_index"]),
            rate=float(ds["rate"]),
            variant_before=int(ds.get("variant_before", 0)),
            variant_after=int(ds.get("variant_after", 2)),
            rng=gens["synthetic"],
        )
    if name not in {"cicids2017", "kyoto2006"}:
        raise ConfigError(f"unknown dataset {name!r}")
    data_dir = Path(ds["processed_dir"])
    profile = load_profile(data_dir, cfg["features"]["profile"])
    warm = WarmupSpec.from_config(ds["warmup"])
    frac = float(ds.get("subsample", 1.0))
    sub_seed = child_seeds(seed)["subsample"]
    keep = (
        None if frac >= 1.0 else (lambda ids: keep_mask(ids, frac, sub_seed))
    )
    onsets: list[tuple[str, float]] = []
    onset_file = Path(str(ds.get("onsets") or ""))
    if ds.get("onsets") and onset_file.is_file():
        fams = json.loads(onset_file.read_text())["families"]
        onsets = [
            (f, float(e["onset_event_time"]))
            for f, e in fams.items()
            if e["eligible_per_onset"]
        ]
    inj = cfg.get("injection") or {}
    transform = None
    if inj.get("family"):
        transform = make_injection(
            str(inj["family"]),
            float(inj["prevalence"]),
            t0_fraction=float(inj.get("t0_fraction", 1.0 / 3.0)),
            duration_seconds=(
                None
                if inj.get("duration_seconds") is None
                else float(inj["duration_seconds"])
            ),
            seed=child_seeds(seed)["synthetic"],
        )
    return load_stream(
        data_dir,
        name=name,
        warmup_mask_fn=lambda t: warmup_mask(t, warm),
        numeric=profile.numeric,
        categorical=profile.categorical,
        keep=keep,
        onsets=onsets,
        transform=transform,
    )


# --------------------------------------------------------------- components
def build_learner(cfg: Cfg, stream: StreamData, seed: int) -> Learner:
    """Build the (unfitted) production learner."""
    node = cfg["learner"]
    lseed = child_seeds(seed)["learner"]
    kind = _cls(node)
    if kind == "ARFLearner":
        return ARFLearner(
            int(node.get("n_models", 10)),
            seed=lseed,
            max_categories=int(node.get("max_categories", 32)),
        )
    if kind in {"BatchLearner", "StaticLearner"}:
        cls = BatchLearner if kind == "BatchLearner" else StaticLearner
        return cls(
            stream.numeric, stream.categorical, seed=lseed, **_params(node)
        )
    raise ConfigError(f"unknown learner {node.get('_target_')!r}")


def _selector(cfg: Cfg, seed: int, oracle_ref: bool) -> Any:
    node, oracle = cfg["selector"], cfg["oracle"]
    rng = generators(seed)["selector"]
    budget = 1.0 if oracle_ref else float(oracle["budget"])
    cap = max(1.0, float(oracle.get("bucket_capacity", 50)))
    thr = float(cfg["run"]["threshold"])
    kind = _cls(node)
    if oracle_ref or kind == "RandomSelector":
        return RandomSelector(budget, cap, rng)
    if kind == "UncertaintySelector":
        return UncertaintySelector(budget, cap, rng, threshold=thr)
    if kind == "HybridSelector":
        return HybridSelector(
            budget, cap, rng, rho=float(node.get("rho", 0.5)), threshold=thr
        )
    raise ConfigError(f"unknown selector {node.get('_target_')!r}")


def _oracle(cfg: Cfg, seed: int, oracle_ref: bool) -> LabelOracle:
    node = cfg["oracle"]["delay"]
    rng = generators(seed)["oracle_delay"]
    if oracle_ref:
        return LabelOracle(ConstantDelay(0.0), rng)
    kind = _cls(node)
    if kind == "ConstantDelay":
        return LabelOracle(ConstantDelay(float(node["mean_seconds"])), rng)
    if kind == "LogNormalDelay":
        delay = LogNormalDelay(
            float(node["mean_seconds"]), float(node.get("sigma", 1.0))
        )
        return LabelOracle(delay, rng)
    if kind == "TwoTierDelay":
        two = TwoTierDelay(
            float(node["mean_seconds"]),
            float(node["fast_seconds"]),
            float(node["fast_share"]),
        )
        return LabelOracle(two, rng)
    raise ConfigError(f"unknown delay model {node.get('_target_')!r}")


def _detectors(
    cfg: Cfg, stream: StreamData, seed: int, oracle_ref: bool
) -> list[DriftDetector]:
    node = cfg["detector"]
    if oracle_ref or node.get("kind") == "none":
        return []
    kind = _cls(node)
    if kind == "ADWINDetector":
        return [ADWINDetector(**_params(node))]
    if kind == "DDMDetector":
        return [DDMDetector()]
    if kind == "KSScoreDetector":
        return [KSScoreDetector(**_params(node))]
    if kind == "MMDFeatureDetector":
        p = _params(node)
        return [
            MMDFeatureDetector(
                stream.numeric,
                generators(seed)["detector_perm"],
                n_features=int(p.get("n_features", 256)),
                n_permutations=int(p.get("n_permutations", 200)),
                subsample=int(p.get("subsample", 500)),
                check_every=int(p.get("check_every", 500)),
                alpha=float(p.get("alpha", 0.01)),
                persistence=int(p.get("persistence", 2)),
            )
        ]
    raise ConfigError(f"unknown detector {node.get('_target_')!r}")


def _policy(cfg: Cfg, learner: Learner, oracle_ref: bool) -> AdaptationPolicy:
    ds, run, pnode = cfg["dataset"], cfg["run"], cfg["policy"]
    m_min = int(ds.get("m_min", 500))
    if oracle_ref:
        return (
            ContinuousPolicy() if learner.online else RefitEveryPolicy(m_min)
        )
    if isinstance(learner, StaticLearner):
        return NullPolicy()
    det_kind = cfg["detector"].get("kind", "none")
    pairing = run.get("policy_pairing", "auto")
    policy: AdaptationPolicy
    if pairing == "auto":
        if det_kind == "none":
            policy = (
                ContinuousPolicy()
                if learner.online
                else PeriodicPolicy(float(ds.get("periodic_seconds", 3600)))
            )
        elif det_kind == "supervised":
            policy = OnDetectSupervised(m_min)
        else:
            policy = OnDetectUnsupervised(m_min)
    elif pairing == "explicit":
        if (err := pairing_error(cfg)) is not None:
            raise ConfigError(err)
        kind = _cls(pnode)
        p = _params(pnode)
        factories: dict[str, Callable[[], AdaptationPolicy]] = {
            "ContinuousPolicy": ContinuousPolicy,
            "PeriodicPolicy": lambda: PeriodicPolicy(
                float(
                    p.get("period_seconds", ds.get("periodic_seconds", 3600))
                )
            ),
            "OnDetectSupervised": lambda: OnDetectSupervised(
                int(p.get("m_min", m_min))
            ),
            "OnDetectUnsupervised": lambda: OnDetectUnsupervised(
                int(p.get("m_min", m_min))
            ),
            "BudgetBurstPolicy": lambda: BudgetBurstPolicy(
                int(p.get("m_min", m_min)),
                float(p.get("factor", 5.0)),
                float(p.get("horizon_seconds", 3600.0)),
            ),
        }
        policy = factories[kind]()
    else:
        raise ConfigError(f"unknown run.policy_pairing {pairing!r}")
    if run.get("gate", False):
        g = run.get("gate_spec", {}) or {}
        policy = GatePolicy(policy, **g)
    return policy


@dataclass
class Built:
    """Everything needed to run one simulation.

    Attributes:
        engine: The engine, with a production model fitted on warm-up.
        stream: The stream; its warm-up slice was consumed and emptied
            (``warm_x`` and ``warm_y`` are ``[]``).
        oracle_reference: Whether this is the ``D = 0, B = 1`` reference.
    """

    engine: Engine
    stream: StreamData
    oracle_reference: bool


def build(cfg: Cfg, seed: int) -> Built:
    """Build and warm up every component of one run.

    Args:
        cfg: Resolved config (plain mapping).
        seed: Run seed.

    Returns:
        The engine and its stream.
    """
    oracle_ref = is_oracle_reference(cfg)
    stream = build_stream(cfg, seed)
    learner = build_learner(cfg, stream, seed)
    if not stream.warm_x:
        raise ConfigError("empty warm-up slice")
    learner.fit_batch(stream.warm_x, stream.warm_y)
    spawn = getattr(learner, "spawn", None)
    if spawn is None:
        raise ConfigError("learner cannot spawn candidates")
    ev = cfg["evaluation"]
    evaluator = PrequentialEvaluator(
        window=int(ev["window"]),
        sample_every=int(ev["sample_every"]),
        fading_alpha=float(ev["fading_alpha"]),
        save_predictions=bool(ev.get("save_predictions", False)),
    )
    buffer = int(cfg["learner"].get("buffer_size", 20_000))
    engine = Engine(
        learner=learner,
        learner_factory=spawn,
        selector=_selector(cfg, seed, oracle_ref),
        oracle=_oracle(cfg, seed, oracle_ref),
        detectors=_detectors(cfg, stream, seed, oracle_ref),
        policy=_policy(cfg, learner, oracle_ref),
        evaluator=evaluator,
        threshold=float(cfg["run"]["threshold"]),
        tick_seconds=float(cfg["run"]["tick_seconds"]),
        buffer_size=max(buffer, 1),
    )
    # The warm-up dicts only feed the fit above (≈ 0.5 GB on CIC): drop
    # them for the rest of the run. Rebind, never clear in place, since
    # a learner may keep the list it was fitted on.
    stream.warm_x, stream.warm_y = [], []
    release_unused_memory()
    return Built(engine, stream, oracle_ref)
