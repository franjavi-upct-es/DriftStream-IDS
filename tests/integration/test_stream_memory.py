# tests/integration/test_stream_memory.py
"""The stream topology on the in-memory bus vs. the simulator (T5.6).

With a zero-length micro-batch every flow is scored alone and the
services reproduce the simulator **exactly** (same scores, alarms,
promotions and labels): the distributed refactoring adds no logic.
Longer batches only delay model updates, so the stream can differ but
the evaluation pairs the same flows. Also covered: slices, the offline
evaluation, ``parity.json`` and the ``stream run`` command.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from typer.testing import CliRunner

from driftstream.cli import _compose, app
from driftstream.deploy.metrics_sink import read_topic
from driftstream.deploy.parity import compare, evaluate_stream
from driftstream.deploy.runtime import batch_window, run_memory
from driftstream.simulate.builder import build, build_stream
from driftstream.simulate.runner import run_config

pytestmark = pytest.mark.integration

CONFIGS = Path(__file__).resolve().parents[2] / "configs"
BASE = [
    "dataset=synth_gaussian",
    "dataset.n_samples=5000",
    "dataset.n_warm=1500",
    "dataset.t0_index=2500",
    "dataset.m_min=60",
    "oracle.budget=0.08",
    "oracle.delay.mean_seconds=20",
    "evaluation.window=300",
    "evaluation.sample_every=50",
    "evaluation.save_predictions=true",
]

CASES = {
    "batch-adwin-ods": ["learner=batch", "detector=adwin", "seed=1"],
    "arf-ks-odu": [
        "learner=arf",
        "learner.n_models=3",
        "detector=ks_scores",
        "detector.w_ref=500",
        "detector.w_test=200",
        "seed=2",
    ],
    "batch-periodic-gate": [
        "learner=batch",
        "detector=none",
        "run.gate=true",
        "+run.gate_spec.min_holdout=10",
        "dataset.periodic_seconds=60",
        "seed=3",
    ],
}


def _cfg(extra: list[str]) -> dict[str, object]:
    return _compose(CONFIGS, "config", BASE + extra)


@pytest.mark.parametrize("case", list(CASES))
def test_zero_window_reproduces_the_simulator(
    case: str, tmp_path: Path
) -> None:
    cfg = _cfg(CASES[case])
    seed = int(cfg["seed"])  # type: ignore[call-overload]
    built = build(cfg, seed)
    res = built.engine.run(built.stream.flows)
    sim = pd.DataFrame(
        res.evaluator.predictions,
        columns=["flow_id", "event_time", "score", "pred", "model_version"],
    )
    out = run_memory(cfg, seed, tmp_path, window=0.0)
    scored = read_topic(tmp_path, "flows.scored")
    m = sim.merge(
        scored, on="flow_id", suffixes=("_sim", "_st"), validate="1:1"
    )
    assert len(m) == len(sim) == len(scored) == out.n_flows == out.scored
    np.testing.assert_array_equal(m["event_time_sim"], m["event_time_st"])
    np.testing.assert_array_equal(m["pred_sim"], m["pred_st"])
    np.testing.assert_allclose(
        m["score_sim"], m["score_st"], rtol=0, atol=1e-12
    )
    np.testing.assert_array_equal(
        m["model_version_sim"], m["model_version_st"]
    )
    stats = json.loads((tmp_path / "stream_stats.json").read_text())
    assert stats["labels_spent"] == res.labels_spent
    assert stats["labels_released"] == res.labels_released
    assert stats["alarms"] == len(res.alarms)
    assert stats["promotions"] == res.promotions
    assert stats["gate_decisions"] == res.gate_decisions


def test_offline_evaluation_and_parity_match_at_zero_window(
    tmp_path: Path,
) -> None:
    cfg = _cfg(CASES["batch-adwin-ods"])
    cfg["output_root"] = str(tmp_path / "sim")
    sim_dir = run_config(cfg).run_dir
    run_memory(cfg, 1, tmp_path / "stream", window=0.0)
    frames = evaluate_stream(cfg, 1, tmp_path / "stream")
    sim_metrics = pd.read_parquet(sim_dir / "metrics.parquet")
    cols = ["n", "last_flow_id", "macro_f1", "cum_errors", "model_version"]
    pd.testing.assert_frame_equal(frames["metrics"][cols], sim_metrics[cols])
    parity = compare(frames, sim_dir)
    assert parity["mean_abs_delta_macro_f1"] == 0.0
    assert parity["pred_disagreement"] == 0.0
    assert parity["delta_errors"] == 0
    assert parity["alarms_stream"] == parity["alarms_sim"]
    assert parity["accepted"]
    assert (tmp_path / "stream" / "eval" / "metrics.parquet").is_file()


def test_micro_batches_delay_updates_but_pair_the_same_flows(
    tmp_path: Path,
) -> None:
    cfg = _cfg(CASES["batch-adwin-ods"])
    cfg["output_root"] = str(tmp_path / "sim")
    sim_dir = run_config(cfg).run_dir
    window = batch_window(5, 60)
    assert window == 300.0
    run_memory(cfg, 1, tmp_path / "w", window=window)
    parity = compare(evaluate_stream(cfg, 1, tmp_path / "w"), sim_dir)
    assert parity["flows_compared"] == 3500
    assert parity["max_version_lag"] <= 1
    assert 0.0 <= parity["mean_abs_delta_macro_f1"] <= 1.0
    stats = json.loads((tmp_path / "w" / "stream_stats.json").read_text())
    assert stats["scorer_batches"] < 3500  # batched, not per flow


def test_slice_restricts_the_stream_for_both_modes() -> None:
    cfg = _cfg(["learner=batch", "detector=none", "slice={hours:0.05}"])
    stream = build_stream(cfg, 0)
    times = [f.event_time for f in stream.flows]
    lo, hi = stream.meta["slice_start"], stream.meta["slice_end"]
    assert hi - lo == pytest.approx(180.0)
    assert 1650 < len(times) < 1950  # Poisson arrivals at 10 flows/s
    assert lo <= min(times)
    assert max(times) < hi


def test_stream_run_command_on_the_memory_transport(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app,
        [
            "stream",
            "run",
            *BASE,
            *CASES["batch-adwin-ods"],
            f"stream.output_root={tmp_path}",
            "--transport",
            "memory",
            "--triggers",
            "0,1",
            "--seeds",
            "1",
        ],
    )
    assert result.exit_code == 0, result.output
    summary = pd.read_csv(tmp_path / "adhoc" / "parity_summary.csv")
    assert list(summary["trigger_seconds"]) == [0.0, 1.0]
    assert summary.loc[0, "mean_abs_delta_macro_f1"] == 0.0
    parity_files = list(tmp_path.rglob("parity.json"))
    assert len(parity_files) == 2
