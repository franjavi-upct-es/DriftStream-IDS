# tests/integration/test_real_data_runs.py
"""Simulator on ETL output (CIC fixture): E1 cells and the E3 injection.

Phase 3 tested the engine on synthetic streams only; this runs the real
path ETL → ``load_stream`` → builder → engine → run directory.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from driftstream.cli import _compose
from driftstream.data.loaders import load_frame
from driftstream.data.splits import WarmupSpec, warmup_mask
from driftstream.etl.cicids2017 import run_cic_etl
from driftstream.simulate.runner import run_config

pytestmark = pytest.mark.integration

CONFIGS = Path(__file__).resolve().parents[2] / "configs"
SMALL_KS = [
    "detector.w_ref=50",
    "detector.w_test=20",
    "detector.check_every=10",
]


@pytest.fixture(scope="module")
def processed(
    cic_raw_dir: Path, tmp_path_factory: pytest.TempPathFactory
) -> Path:
    out = tmp_path_factory.mktemp("cic_proc")
    run_cic_etl(
        cic_raw_dir, out, warmup=WarmupSpec(days=("2017-07-03", "2017-07-04"))
    )
    return out


def _cfg(processed: Path, tmp: Path, extra: list[str]) -> dict[str, object]:
    cfg = _compose(
        CONFIGS,
        "config",
        [
            "dataset=cicids2017",
            f"dataset.processed_dir={processed}",
            f"dataset.onsets={processed}/drift_onsets.json",
            "dataset.subsample=1.0",
            "evaluation.window=50",
            "evaluation.sample_every=10",
            "evaluation.save_predictions=true",
            f"output_root={tmp}",
            "oracle.budget=0.5",
            "oracle.delay.mean_seconds=60",
            *extra,
        ],
    )
    cfg.pop("hydra", None)
    return cfg


@pytest.mark.parametrize(
    "extra",
    [
        ["learner=arf", "learner.n_models=2", "detector=adwin"],
        ["learner=batch", "detector=ks_scores", *SMALL_KS],
        ["learner=oracle", "detector=none"],
    ],
)
def test_e1_cells_run_on_etl_output(
    processed: Path, tmp_path: Path, extra: list[str]
) -> None:
    out = run_config(_cfg(processed, tmp_path, extra))
    s = out.summary
    assert out.status == "done"
    frame = load_frame(processed)
    test_slice = ~warmup_mask(
        frame["event_time"].to_numpy(),
        WarmupSpec(days=("2017-07-03", "2017-07-04")),
    )
    expected = frame.loc[test_slice, "flow_id"].tolist()
    scored = pd.read_parquet(out.run_dir / "predictions.parquet")
    assert s["n_flows"] == len(expected) > 0
    assert scored["flow_id"].tolist() == expected
    assert s["budget_respected"]
    assert (out.run_dir / "_DONE").is_file()


def test_e3_injection_runs_and_is_detected(
    processed: Path, tmp_path: Path
) -> None:
    cfg = _cfg(
        processed,
        tmp_path,
        [
            "experiment=e3_injected",
            "injection.family=DoS Hulk",
            "injection.prevalence=0.2",
            "learner=batch",
            "detector=ks_scores",
            *SMALL_KS,
        ],
    )
    out = run_config(cfg)
    assert out.status == "done"
    meta = out.summary["stream_meta"]
    assert meta["injected_family"] == "DoS Hulk"
    assert meta["prevalence"] == pytest.approx(0.2, abs=0.01)
    det = out.summary["detection"]
    assert [o["name"] for o in det["onsets"]] == ["inject:DoS Hulk"]
    assert det["detection_rate"] == 1.0
    summary = json.loads((out.run_dir / "summary.json").read_text())
    assert summary["family_recall"].keys() == {"DoS Hulk"}
