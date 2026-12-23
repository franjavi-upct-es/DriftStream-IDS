# tests/unit/test_cli.py
"""The CLI exposes every planned command (ROADMAP T0.4 acceptance)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from driftstream import __version__
from driftstream.cli import (
    EXIT_NOT_IMPLEMENTED,
    _compose,
    _not_implemented,
    _sweep_configs,
    app,
)
from driftstream.core.errors import ConfigError

pytestmark = pytest.mark.unit

runner = CliRunner()
CONFIG_DIR = Path(__file__).resolve().parents[2] / "configs"


# Command paths from PROJECT_STRUCTURE.md §6, with the minimum arguments
# each one needs to get past argument parsing.
def test_help_lists_top_level_commands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in ("run", "bench", "data", "theory", "analyze", "stream"):
        assert name in result.output
    assert "essay" in result.output


def test_version_prints_package_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert result.output.strip() == __version__


def test_not_implemented_helper_exits_with_code_3() -> None:
    # Every planned command is implemented since Phase 7; the helper stays
    # for future commands (PROJECT_STRUCTURE.md §6).
    with pytest.raises(typer.Exit) as exc:
        _not_implemented("future command", "T9.9")
    assert exc.value.exit_code == EXIT_NOT_IMPLEMENTED


def test_analyze_commands_are_implemented() -> None:
    # Phase 6: the analysis group is real; its help lists every command.
    result = runner.invoke(app, ["analyze", "--help"])
    assert result.exit_code == 0
    for name in (
        "aggregate",
        "e0",
        "hypotheses",
        "sanity",
        "figures",
        "tables",
    ):
        assert name in result.output


def test_analyze_on_empty_results_skips_cleanly(tmp_path: Path) -> None:
    # No aggregated data: figures and tables are skipped, never faked.
    figs = runner.invoke(
        app,
        [
            "analyze",
            "figures",
            "--agg-dir",
            str(tmp_path),
            "--out-dir",
            str(tmp_path / "f"),
        ],
    )
    assert figs.exit_code == 0, figs.output
    assert "skipped" in figs.output
    tabs = runner.invoke(
        app,
        [
            "analyze",
            "tables",
            "--agg-dir",
            str(tmp_path),
            "--out-dir",
            str(tmp_path / "t"),
        ],
    )
    assert tabs.exit_code == 0, tabs.output
    assert "tab2_regret_DxB: skipped" in tabs.output


def test_stream_commands_are_implemented() -> None:
    # Phase 5: the stream group is real; its help lists every command.
    result = runner.invoke(app, ["stream", "--help"])
    assert result.exit_code == 0
    for name in ("up", "down", "status", "run", "compare"):
        assert name in result.output
    compare = runner.invoke(app, ["stream", "compare", "--help"])
    # On GitHub Actions Typer forces colour, which splits "--sim" with codes.
    assert "--sim" in re.sub(r"\x1b\[[0-9;]*m", "", compare.output)


def test_stream_docker_commands_build_compose_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess  # noqa: PLC0415

    calls: list[list[str]] = []

    def fake_run(
        cmd: list[str], check: bool
    ) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert runner.invoke(app, ["stream", "up", "--monitoring"]).exit_code == 0
    assert runner.invoke(app, ["stream", "down", "--volumes"]).exit_code == 0
    up, down = calls
    assert up[:4] == [
        "docker",
        "compose",
        "-f",
        "deploy/docker/docker-compose.yml",
    ]
    assert "core" in up
    assert "monitoring" in up
    assert up[-3:] == ["-d", "--build", "--wait"]
    assert down[-2:] == ["down", "-v"]


def test_theory_predict_prints_json(tmp_path: Path) -> None:
    out = tmp_path / "theory.json"
    argv = [
        "theory",
        "predict",
        "--rate",
        "10",
        "--eps0",
        "0.05",
        "--eps1",
        "0.25",
        "--m-a",
        "500",
        "--n-pre-flows",
        "100000",
        "--n-flows",
        "200000",
        "--config-dir",
        str(CONFIG_DIR),
        "--out",
        str(out),
        "oracle.delay.mean_seconds=600",
        "detector=ks_scores",
    ]
    result = runner.invoke(app, argv)
    assert result.exit_code == 0, result.output
    payload = json.loads(out.read_text())
    assert payload["inputs"]["delay"] == 600.0
    pred = payload["prediction"]
    assert pred["tau_det_sup"] is None  # KS config: no supervised detector
    assert pred["tau_det_unsup"] is None  # no KS distance given
    assert pred["floor"] == pytest.approx(600 + 450 / 0.1)


def test_data_commands_end_to_end(cic_raw_dir: Path, tmp_path: Path) -> None:
    """etl + validate through the CLI, with config overrides for paths."""
    out = tmp_path / "processed"
    paths = [f"dataset.raw_dir={cic_raw_dir}", f"dataset.processed_dir={out}"]
    common = ["--config-dir", str(CONFIG_DIR)]
    etl = runner.invoke(
        app, ["data", "etl", "--dataset", "cic", *common, *paths]
    )
    assert etl.exit_code == 0, etl.output
    assert "rows written" in etl.output
    ok = runner.invoke(
        app, ["data", "validate", "--dataset", "cic", *common, *paths]
    )
    assert ok.exit_code == 0, ok.output
    assert "0 failed" in ok.output
    (out / "stats.json").unlink()
    bad = runner.invoke(
        app, ["data", "validate", "--dataset", "cic", *common, *paths]
    )
    assert bad.exit_code == 1
    assert "stats.json" in bad.output


def test_data_download_uses_the_checksum_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import zipfile  # noqa: PLC0415

    from driftstream.data import download  # noqa: PLC0415

    archive = tmp_path / "CICIDS2017_improved.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("monday.csv", "a\n")
    data_root = tmp_path / "data"
    data_root.mkdir()
    monkeypatch.setattr(download, "CIC_URL", archive.as_uri())
    argv = [
        "data",
        "download",
        "--dataset",
        "cic",
        "--data-root",
        str(data_root),
        "--config-dir",
        str(CONFIG_DIR),
    ]
    first = runner.invoke(app, argv)
    assert first.exit_code == 0, first.output
    assert "checksum recorded" in first.output
    strict = runner.invoke(app, [*argv, "--strict"])
    assert strict.exit_code == 0, strict.output
    assert "checksum verified" in strict.output


def test_unknown_dataset_is_rejected() -> None:
    result = runner.invoke(app, ["data", "etl", "--dataset", "unsw"])
    assert result.exit_code == 2  # Click usage error


def test_sweep_expansion_equals_full_compose() -> None:
    """Cached group composes + value overrides == one Hydra compose."""
    cfgs, dropped, _ = _sweep_configs(
        [
            "dataset=synth_gaussian,synth_sea",
            "oracle.budget=0.02,0.05",
            "seed=3",
        ],
        CONFIG_DIR,
        "config",
    )
    assert len(cfgs) == 4
    assert dropped == 0
    expected = []
    for dataset in ("synth_gaussian", "synth_sea"):
        for budget in (0.02, 0.05):
            full = _compose(
                CONFIG_DIR,
                "config",
                [f"dataset={dataset}", f"oracle.budget={budget}", "seed=3"],
            )
            full.pop("hydra", None)
            expected.append(full)
    assert cfgs == expected


def test_sweep_rejects_unknown_value_key() -> None:
    with pytest.raises(ConfigError, match="not in the config"):
        _sweep_configs(["oracle.budgett=0.1,0.2"], CONFIG_DIR, "config")


def test_bench_prints_throughput(tmp_path: Path) -> None:
    out = tmp_path / "bench.json"
    result = runner.invoke(
        app,
        [
            "bench",
            "--n-samples",
            "3000",
            "--max-flows",
            "1000",
            "--config-dir",
            str(CONFIG_DIR),
            "--out",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(out.read_text())
    assert json.loads(result.stdout) == payload
    assert set(payload) == {
        "arf+adwin+ods",
        "arf+ks+odu",
        "arf+none+continuous",
        "batch+none+periodic",
    }
    for row in payload.values():
        assert row["flows"] == 1000
        assert row["seconds"] > 0
        assert row["flows_per_second"] > 0
