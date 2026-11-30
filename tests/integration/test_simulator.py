# tests/integration/test_simulator.py
"""End-to-end simulator checks (ROADMAP T3.11).

* **River parity**: with ``B = 1``, a constant delay ``D`` and continuous
  learning, the engine's scores equal those of a reference loop built on
  River's own delayed evaluation (``river.stream.simulate_qa``).
* **No label leak**: only the oracle and the evaluator open
  ``allow_labels`` (checked on the source), and a full simulation runs
  with every other label read failing.
* **Determinism**: the same config and seed give identical outputs.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from river import forest
from river import stream as river_stream

from driftstream.core.guards import allow_labels
from driftstream.data.synthetic import gaussian_shift_stream
from driftstream.evaluation.prequential import PrequentialEvaluator
from driftstream.learners.arf import ARFLearner
from driftstream.oracle.delay_models import ConstantDelay
from driftstream.oracle.label_oracle import LabelOracle
from driftstream.policies.continuous import ContinuousPolicy
from driftstream.selection.random_selector import RandomSelector
from driftstream.simulate.engine import Engine
from driftstream.simulate.runner import run_config

pytestmark = pytest.mark.integration

SRC = Path(__file__).resolve().parents[2] / "src" / "driftstream"
CONFIGS = Path(__file__).resolve().parents[2] / "configs"


def _stream(seed: int = 0, n: int = 4_000) -> object:
    return gaussian_shift_stream(
        n_samples=n,
        n_warm=500,
        t0_index=n // 2,
        rate=10.0,
        target_delta_eps=0.25,
        rng=np.random.default_rng(seed),
    )


@pytest.mark.parametrize("delay", [0.0, 7.5, 60.0])
def test_engine_matches_river_delayed_evaluation(delay: float) -> None:
    stream = _stream()
    learner = ARFLearner(n_models=3, seed=1)
    learner.fit_batch(stream.warm_x, stream.warm_y)
    engine = Engine(
        learner=learner,
        learner_factory=learner.spawn,
        selector=RandomSelector(1.0, 10.0, np.random.default_rng(0)),
        oracle=LabelOracle(ConstantDelay(delay), np.random.default_rng(0)),
        detectors=[],
        policy=ContinuousPolicy(),
        evaluator=PrequentialEvaluator(
            window=500, sample_every=100, save_predictions=True
        ),
    )
    flows = list(stream.flows)
    engine.run(flows)
    ours = [p[2] for p in engine.evaluator.predictions]

    # Reference: River's own delayed-label simulation on the same data.
    ref = forest.ARFClassifier(n_models=3, seed=1)
    for x, y in zip(stream.warm_x, stream.warm_y, strict=True):
        ref.learn_one(x, y)
    with allow_labels("evaluator"):
        data = [({**f.x, "_t": f.event_time}, f.y) for f in flows]
    theirs: list[float] = []
    for _, x, y in river_stream.simulate_qa(data, moment="_t", delay=delay):
        feats = {k: v for k, v in x.items() if k != "_t"}
        if y is None:
            proba = ref.predict_proba_one(feats)
            theirs.append(float(proba.get(1, 0.0)) if proba else 0.0)
        else:
            ref.learn_one(feats, y)
    assert len(ours) == len(theirs) == len(flows)
    np.testing.assert_array_equal(np.asarray(ours), np.asarray(theirs))


def _calls_allow_labels(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            name = (
                fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", "")
            )
            if name == "allow_labels":
                return True
    return False


def test_only_oracle_and_evaluator_open_labels() -> None:
    # The rule is per package (ARCHITECTURE.md §3.2): only oracle/ and
    # evaluation/ (plus the guard itself) may open the label scope.
    allowed_dirs = {SRC / "oracle", SRC / "evaluation"}
    offenders = [
        str(p.relative_to(SRC))
        for p in SRC.rglob("*.py")
        if p.parent not in allowed_dirs
        and p != SRC / "core" / "guards.py"
        and _calls_allow_labels(p)
    ]
    # ETL/analysis read the label column directly (no Flow objects): they
    # never call allow_labels either, which is what this asserts.
    assert offenders == []


def test_full_simulation_runs_with_label_guard_closed() -> None:
    """Any stray ``flow.y`` read in detectors, selectors, policies, learners
    or the engine raises LabelLeakError and fails this run."""
    stream = _stream(seed=4)
    learner = ARFLearner(n_models=3, seed=0)
    learner.fit_batch(stream.warm_x, stream.warm_y)
    from driftstream.detectors.ks_scores import KSScoreDetector  # noqa: PLC0415
    from driftstream.policies.on_detect import OnDetectUnsupervised  # noqa: PLC0415
    from driftstream.selection.hybrid import HybridSelector  # noqa: PLC0415

    engine = Engine(
        learner=learner,
        learner_factory=learner.spawn,
        selector=HybridSelector(0.1, 50.0, np.random.default_rng(0)),
        oracle=LabelOracle(ConstantDelay(30.0), np.random.default_rng(0)),
        detectors=[KSScoreDetector(w_ref=500, w_test=200, check_every=100)],
        policy=OnDetectUnsupervised(m_min=20),
        evaluator=PrequentialEvaluator(window=500, sample_every=100),
    )
    res = engine.run(stream.flows)
    assert res.n_flows == 3_500


def _tiny_cfg(tmp_path: Path, seed: int = 0) -> dict[str, object]:
    from driftstream.cli import _compose  # noqa: PLC0415

    cfg = _compose(
        CONFIGS,
        "config",
        [
            "dataset=synth_gaussian",
            "dataset.n_samples=6000",
            "dataset.n_warm=1000",
            "dataset.t0_index=3500",
            "learner.n_models=3",
            "oracle.delay.mean_seconds=60",
            "oracle.budget=0.05",
            f"output_root={tmp_path}",
            f"seed={seed}",
        ],
    )
    cfg.pop("hydra", None)
    return cfg


def test_run_config_is_deterministic_and_skips_when_done(
    tmp_path: Path,
) -> None:
    cfg = _tiny_cfg(tmp_path / "a")
    first = run_config(cfg)
    assert first.status == "done"
    assert run_config(cfg).status == "skipped"
    again = run_config(_tiny_cfg(tmp_path / "b"))
    m1 = pd.read_parquet(first.run_dir / "metrics.parquet")
    m2 = pd.read_parquet(again.run_dir / "metrics.parquet")
    pd.testing.assert_frame_equal(m1, m2)
    raw1 = (first.run_dir / "summary.json").read_bytes()
    raw2 = (again.run_dir / "summary.json").read_bytes()
    assert raw1 == raw2  # byte-identical (ARCHITECTURE §15 determinism)
    s1 = json.loads(raw1)
    assert s1["budget_respected"]
    assert (first.run_dir / "theory.json").is_file()
    manifest = json.loads((first.run_dir / "manifest.json").read_text())
    assert manifest["config_hash"] == first.run_dir.parent.name


def test_cli_run_sweep(tmp_path: Path) -> None:
    from typer.testing import CliRunner  # noqa: PLC0415

    from driftstream.cli import app  # noqa: PLC0415

    args = [
        "run",
        "dataset=synth_gaussian",
        "dataset.n_samples=4000",
        "dataset.n_warm=800",
        "dataset.t0_index=2400",
        "learner.n_models=2",
        f"output_root={tmp_path}",
        "detector=none,adwin",
        "seed=0,1",
        "--jobs",
        "1",
        "--config-dir",
        str(CONFIGS),
    ]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    assert '"done": 4' in result.output
    assert len(list(tmp_path.rglob("_DONE"))) == 4
