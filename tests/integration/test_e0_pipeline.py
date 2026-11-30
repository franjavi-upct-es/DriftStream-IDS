# tests/integration/test_e0_pipeline.py
"""E0 end to end on a small stream: calibrate → refs → runs → analysis."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from driftstream.cli import app

pytestmark = pytest.mark.integration

CONFIGS = Path(__file__).resolve().parents[2] / "configs"
SMALL = [
    "dataset.n_samples=40000",
    "dataset.n_warm=5000",
    "dataset.t0_index=20000",
    "dataset.target_delta_eps=0.3",
    "dataset.m_min=200",
]


def _ok(args: list[str]) -> str:
    result = CliRunner().invoke(app, [*args, "--config-dir", str(CONFIGS)])
    assert result.exit_code == 0, result.output
    return result.output


def test_e0_pipeline(tmp_path: Path) -> None:
    runs, cal = tmp_path / "runs", tmp_path / "cal.json"
    out = f"output_root={runs}"
    _ok(
        [
            "calibrate",
            "experiment=e0_theory",
            *SMALL,
            "--seeds",
            "100",
            "--out",
            str(cal),
        ]
    )
    rec = json.loads(cal.read_text())["cells"][0]["records"][0]
    assert 0.0 < rec["eps0"] < rec["eps1"]
    assert rec["m_a"] is not None
    _ok(["run", "experiment=e0_refs", *SMALL, "seed=0,1", out, "-j", "1"])
    _ok(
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
        ]
    )
    _ok(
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
        ]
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
    assert (agg / "e0_runs.parquet").is_file()
