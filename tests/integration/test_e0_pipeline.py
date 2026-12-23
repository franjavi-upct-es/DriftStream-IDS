# tests/integration/test_e0_pipeline.py
"""E0 end to end on a small stream: calibrate → refs → runs → analysis."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from driftstream.cli import app

pytestmark = pytest.mark.integration

SMALL = [
    "dataset.n_samples=40000",
    "dataset.n_warm=5000",
    "dataset.t0_index=20000",
    "dataset.target_delta_eps=0.3",
    "dataset.m_min=200",
]


def _ok(config_dir: Path, args: list[str]) -> str:
    result = CliRunner().invoke(app, [*args, "--config-dir", str(config_dir)])
    assert result.exit_code == 0, result.output
    return result.output


def test_e0_pipeline(config_dir: Path, tmp_path: Path) -> None:
    runs, cal = tmp_path / "runs", tmp_path / "cal.json"
    out = f"output_root={runs}"
    _ok(
        config_dir,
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
        ],
    )
    calibration = json.loads(cal.read_text())
    assert calibration["seeds"] == [100]
    (cell,) = calibration["cells"]
    (rec,) = cell["records"]
    assert 0.0 < rec["eps0"] < rec["eps1"]
    assert rec["m_a"] is not None
    for learner in (
        ["learner=oracle"],
        [
            "learner=batch_oracle",
            "learner.max_iter=20",
            "learner.buffer_size=2000",
        ],
    ):
        _ok(
            config_dir,
            [
                "run",
                "experiment=e0_refs",
                *SMALL,
                *learner,
                "seed=0,1",
                out,
                "-j",
                "1",
            ],
        )
    _ok(
        config_dir,
        [
            "run",
            "experiment=e0_theory",
            *SMALL,
            "oracle.delay.mean_seconds=0,500",
            "oracle.budget=0.05",
            "selector.rho=1.0",
            "seed=0,1",
            out,
            "-j",
            "1",
        ],
    )
    _ok(
        config_dir,
        [
            "run",
            "experiment=e0_controls",
            "dataset.n_samples=40000",
            "dataset.n_warm=5000",
            "dataset.t0_index=20000",
            "oracle.delay.mean_seconds=0",
            "oracle.budget=0.05",
            "detector=ks_scores",
            "seed=0",
            out,
            "-j",
            "1",
        ],
    )
    agg = tmp_path / "agg"
    result = CliRunner().invoke(
        app,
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
    )
    assert result.exit_code == 0, result.output
    report = json.loads((agg / "e0_report.json").read_text())
    assert report["n_main_runs"] == 8
    assert report["budget_respected"]
    assert report["H1"]["n_detected"] >= 1
    assert report["H3"]["fraction_above_floor"] >= 0.75
    assert "control" in report["H2"]
    frame = pd.read_parquet(agg / "e0_runs.parquet")
    assert len(frame) == report["n_main_runs"]
    assert frame["run_dir"].is_unique
    assert frame.groupby(["seed", "delay", "detector"]).size().eq(1).all()
    assert set(frame["seed"]) == {0, 1}
    assert set(frame["delay"]) == {0.0, 500.0}
