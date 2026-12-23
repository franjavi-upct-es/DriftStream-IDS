# tests/integration/test_analysis_pipeline.py
"""Phase 6 end to end on a synthetic mini-study (ROADMAP T6.1-T6.5).

Small Gaussian runs stand in for every family (E0, an "E1" grid, the E4
burst and its baseline), plus two hand-written stream summaries for
E5/E6. The test drives the CLI exactly as ``make results`` does:
``analyze e0`` -> ``aggregate`` -> ``hypotheses`` -> ``sanity`` ->
``figures`` -> ``tables``, and checks that each step writes its outputs.
The numbers are not judged here (the streams are tiny); the decisions
must be well-formed and nothing may be drawn from missing data.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from typer.testing import CliRunner

from driftstream.cli import app

pytestmark = [pytest.mark.integration, pytest.mark.slow]

CONFIGS = Path(__file__).resolve().parents[2] / "configs"
SMALL = [
    "dataset.n_samples=40000",
    "dataset.n_warm=5000",
    "dataset.t0_index=20000",
    "dataset.target_delta_eps=0.3",
    "dataset.m_min=200",
]
EVAL = ["evaluation.window=1000", "evaluation.sample_every=100"]


def _ok(args: list[str], *, config: bool = True) -> str:
    extra = ["--config-dir", str(CONFIGS)] if config else []
    result = CliRunner().invoke(app, [*args, *extra])
    assert result.exit_code == 0, result.output
    return result.output


def _stream_summaries(root: Path) -> None:
    par = root / "e5_parity_cic"
    par.mkdir(parents=True)
    pd.DataFrame(
        {
            "seed": [0, 0, 1, 1],
            "transport": ["memory", "kafka", "memory", "kafka"],
            "trigger_seconds": [1.0, 1.0, 5.0, 5.0],
            "mean_abs_delta_macro_f1": [0.0, 0.002, 0.0, 0.004],
            "accepted": [True] * 4,
        }
    ).to_csv(par / "parity_summary.csv", index=False)
    perf = root / "e6_throughput"
    perf.mkdir(parents=True)
    pd.DataFrame(
        {
            "partitions": [1, 4],
            "trigger_seconds": [1.0, 1.0],
            "scorer_variant": ["foreach_batch", "pandas_udf"],
            "throughput_flows_per_s": [900.0, 2500.0],
            "score_latency_p50_ms": [12.0, 30.0],
            "score_latency_p95_ms": [40.0, 80.0],
            "score_latency_p99_ms": [60.0, 120.0],
            "e2e_latency_p95_ms": [900.0, 1500.0],
            "bottleneck": ["flows.scored", "flows.scored"],
        }
    ).to_csv(perf / "perf_summary.csv", index=False)


def _check_within_class(runs_parquet: Path) -> int:
    """e0_refs sweeps oracle (arf) and batch_oracle: batch runs keep their
    regret against the arf oracle and gain a within-class one."""
    e1 = pd.read_parquet(runs_parquet)
    refs = e1[e1["oracle_reference"]]
    assert refs.groupby("learner")["seed"].agg(set).to_dict() == {
        "arf": {0, 1},
        "batch": {0, 1},
    }
    assert refs["has_oracle_within"].all()
    assert refs["regret_1000_within"].eq(0).all()
    assert refs.loc[refs["learner"] == "arf", "regret_1000"].eq(0).all()
    main = e1[~e1["oracle_reference"] & (e1["learner"] == "batch")]
    assert not main.empty
    assert main["has_oracle"].all() and main["has_oracle_within"].all()
    assert np.isfinite(main["regret_1000_within"]).all()
    assert not np.allclose(main["regret_1000_within"], main["regret_1000"])
    return len(main)


def test_analysis_pipeline(tmp_path: Path) -> None:
    runs, cal = tmp_path / "runs", tmp_path / "cal.json"
    agg, stream = tmp_path / "agg", tmp_path / "stream"
    out = f"output_root={runs}"
    _ok(
        [
            "calibrate",
            "experiment=e0_theory",
            *SMALL,
            "oracle.delay.mean_seconds=0",
            "oracle.budget=0.05",
            "detector=adwin",
            "selector.rho=1.0",
            "seed=0",
            "--seeds",
            "100",
            "--out",
            str(cal),
        ]
    )
    _ok(
        [
            "run",
            "experiment=e0_refs",
            *SMALL,
            "learner=oracle",
            "seed=0,1",
            out,
            "-j",
            "2",
        ]
    )
    # Keep the frequent reference refits small while exercising the same
    # pairing and retraining paths as the experiment.
    bo = [
        "learner=batch_oracle",
        "learner.max_iter=20",
        "learner.buffer_size=2000",
        "seed=0,1",
    ]
    _ok(["run", "experiment=e0_refs", *SMALL, *bo, out, "-j", "2"])
    _ok(
        [
            "run",
            "experiment=e0_refs",
            *SMALL,
            "learner=static",
            "seed=0,1",
            out,
            "-j",
            "2",
        ]
    )
    _ok(
        [
            "run",
            "experiment=e0_theory",
            *SMALL,
            "oracle.delay.mean_seconds=0,500",
            "oracle.budget=0.02,0.05",
            "selector.rho=1.0",
            "seed=0,1",
            out,
            "-j",
            "4",
        ]
    )
    burst = [
        "dataset=synth_gaussian",
        *SMALL,
        *EVAL,
        "oracle.budget=0.05",
        "oracle.bucket_capacity=50,500",
        "oracle.delay.mean_seconds=100,500",
        "seed=0,1",
        out,
        "-j",
        "4",
    ]
    _ok(["run", "experiment=e4_burst", "policy.factor=2", *burst])
    _ok(["run", "experiment=e4_burst_baseline", *burst])
    _stream_summaries(stream)
    fams = tmp_path / "families.yaml"
    fams.write_text(
        "families:\n"
        f"  E0: {{runs: [e0_theory], refs: [e0_refs], calibration: {cal}}}\n"
        f"  E1: {{runs: [e0_theory], refs: [e0_refs], calibration: {cal}}}\n"
        "  E4_burst: {runs: [e4_burst, e4_burst_baseline], refs: [e0_refs],"
        f" calibration: {cal}}}\n"
    )
    a = ["--agg-dir", str(agg)]
    _ok(
        [
            "analyze",
            "e0",
            "--runs-root",
            str(runs),
            "--calibration",
            str(cal),
            "--out-dir",
            str(agg),
        ],
        config=False,
    )
    _ok(
        [
            "analyze",
            "aggregate",
            "--families-file",
            str(fams),
            "--runs-root",
            str(runs),
            "--stream-root",
            str(stream),
            "--out-dir",
            str(agg),
        ],
        config=False,
    )
    for fam in ("E0", "E1", "E4_burst"):
        for f in ("runs", "onsets", "series"):
            assert (agg / fam / f"{f}.parquet").is_file()
    onsets = pd.read_parquet(agg / "E1" / "onsets.parquet")
    assert onsets["has_oracle"].all()
    dep = onsets[onsets["label_dependent"]]
    assert len(dep) == 16
    assert dep["m_a_known"].all()
    assert (
        not onsets.loc[~onsets["label_dependent"], "learner"]
        .ne("static")
        .any()
    )
    assert (agg / "stream" / "e5_parity.parquet").is_file()
    n_batch = _check_within_class(agg / "E1" / "runs.parquet")

    _ok(["analyze", "hypotheses", *a], config=False)
    rep = json.loads((agg / "hypotheses.json").read_text())
    assert set(rep["summary"]) == {"H1", "H2", "H3", "H4"}
    assert rep["H4"]["E4b"]["available"]
    assert rep["H4"]["E4b"]["n_pairs"] == 8
    assert rep["H3"]["families"]["E1"]["n"] > 0
    # Families absent from the mini-study keep H3/H4 pending, never supported.
    assert rep["H3"]["decision"].startswith(("pending", "refuted"))

    _ok(["analyze", "sanity", *a, "--families-file", str(fams)], config=False)
    san = json.loads((agg / "sanity.json").read_text())
    assert san["families"]["E1"]["budget"]["ok"]
    assert san["families"]["E1"]["durations"]["ok"]
    orc = san["families"]["E1"]["oracle_dominates"]
    assert orc["oracle_learners"] == ["arf", "batch"]
    assert orc["n"] == n_batch  # every batch run gated within class

    figs = _ok(
        ["analyze", "figures", *a, "--out-dir", str(tmp_path / "fig")],
        config=False,
    )
    expected_figures = {
        "fig1_theory_vs_empirical",
        "fig2_regret_heatmap",
        "fig3_cic_timeline",
        "fig4_policies_burst",
        "fig5_stream_parity",
    }
    generated = {p.stem: p for p in (tmp_path / "fig").glob("*.pdf")}
    assert generated.keys() == expected_figures, figs
    for path in generated.values():
        assert path.read_bytes().startswith(b"%PDF-"), path.name
    tabs = _ok(
        ["analyze", "tables", *a, "--out-dir", str(tmp_path / "tab")],
        config=False,
    )
    for name in ("tab2_regret_DxB", "tab3_stream_perf", "tab4_hypotheses"):
        assert (tmp_path / "tab" / f"{name}.md").is_file(), tabs
        assert (tmp_path / "tab" / f"{name}.tex").is_file(), tabs
    assert (
        "\\toprule" in (tmp_path / "tab" / "tab2_regret_DxB.tex").read_text()
    )
