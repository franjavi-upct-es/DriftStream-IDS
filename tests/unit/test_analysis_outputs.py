# tests/unit/test_analysis_outputs.py
"""Unit tests for the Phase 6 outputs: tables, figure constants, cell key."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from driftstream.analysis import figures, tables
from driftstream.analysis.aggregate import load_runs, stream_signature
from driftstream.analysis.outcomes import change_points, window_counts
from driftstream.deploy.parity import ACCEPT_MEAN_ABS_DF1
from driftstream.evaluation.calibration import cell_key

pytestmark = pytest.mark.unit


def test_figure_threshold_matches_deploy() -> None:
    # analysis may not import deploy; the duplicated constant must agree.
    assert figures.ACCEPT_MEAN_ABS_DF1 == ACCEPT_MEAN_ABS_DF1


def test_tex_escape_and_booktabs() -> None:
    tex = tables._tex("50 % of_x", "tab:x", "p.tex", ["A&B"], "l", [["1_2"]])
    assert r"50 \% of\_x" in tex
    assert r"A\&B" in tex
    assert r"\toprule" in tex and r"\bottomrule" in tex


def test_sota_template_renders_placeholder(tmp_path: Path) -> None:
    src = tmp_path / "sota.yaml"
    src.write_text("entries: []\n")
    md, tex = tables.sota_table(src)
    assert "to be filled in T7.2" in md
    assert r"\label{tab:sota}" in tex


def test_perf_table_handles_missing_values() -> None:
    frame = pd.DataFrame(
        {
            "partitions": [2],
            "trigger_seconds": [5.0],
            "scorer_variant": ["pandas_udf"],
            "throughput_flows_per_s": [np.nan],
        }
    )
    md = tables.perf_table(frame)
    assert "| 2 | 5 | pandas_udf | — |" in md


def test_cell_key_separates_injection_prevalence() -> None:
    base = {
        "dataset": {"name": "cicids2017"},
        "features": {"profile": "default"},
        "learner": {"_target_": "x.BatchLearner"},
    }
    a = cell_key(
        {**base, "injection": {"family": "DoS Hulk", "prevalence": 0.01}}
    )
    b = cell_key(
        {**base, "injection": {"family": "DoS Hulk", "prevalence": 0.2}}
    )
    assert a != b
    assert "injection" not in cell_key(base)
    short = base | {
        "injection": {
            "family": "DoS Hulk",
            "prevalence": 0.2,
            "duration_seconds": 600,
        }
    }
    assert cell_key(short) == b
    assert stream_signature(short | {"seed": 0}) != stream_signature(
        base
        | {
            "seed": 0,
            "injection": {
                "family": "DoS Hulk",
                "prevalence": 0.2,
                "duration_seconds": 7200,
            },
        }
    )


def test_window_counts_uses_cumulative_values_at_inclusive_boundaries() -> (
    None
):
    metrics = pd.DataFrame(
        {
            "t": [1.0, 2.0, 3.0, 4.0],
            "n": [5, 10, 15, 20],
            "cum_errors": [2, 3, 5, 10],
            "cum_attacks": [2, 2, 5, 10],
        }
    )
    assert window_counts(metrics, 2.0, 3.0) == (3.0, 10.0, 3.0)
    assert window_counts(metrics, 0.0, 1.0) == (2.0, 5.0, 2.0)


def test_stream_signature_tracks_the_stream_inputs() -> None:
    cfg = {
        "dataset": {"name": "synth_gaussian", "n_samples": 10},
        "features": {"profile": "default"},
        "seed": 3,
        "oracle": {"budget": 0.01},
        "learner": {"_target_": "a"},
    }
    other = {
        **cfg,
        "oracle": {"budget": 1.0, "delay": {"mean_seconds": 200}},
        "learner": {"_target_": "b"},
        "detector": {"kind": "unsupervised"},
        "policy": {"_target_": "c"},
    }
    assert stream_signature(cfg) == stream_signature(other)
    for changed in (
        {"seed": 4},
        {"dataset": {"name": "synth_gaussian", "n_samples": 11}},
        {"features": {"profile": "strict"}},
        {"slice": {"hours": 1}},
        {"injection": {"family": "DoS Hulk", "duration_seconds": 600}},
    ):
        assert stream_signature(cfg) != stream_signature(cfg | changed), (
            changed
        )
    assert stream_signature(cfg) == stream_signature(cfg | {"injection": {}})


def test_change_points_finds_degradation_only() -> None:
    t = np.arange(300) * 3600.0
    err = np.r_[np.full(100, 0.05), np.full(100, 0.3), np.full(100, 0.05)]
    cps = change_points(t, err, min_gap=24 * 3600.0, min_jump=0.05)
    assert cps == [t[100]]


def test_load_runs_rejects_duplicate_copies(tmp_path: Path) -> None:
    # Two hash directories with the same run (configs differing only in
    # the stream node) would double every sample size.
    for name, stream in (
        ("aaaa0000", {"trigger_seconds": 1}),
        ("bbbb1111", {}),
    ):
        d = tmp_path / "e_x" / name / "seed=0"
        d.mkdir(parents=True)
        (d / "_DONE").write_text("")
        (d / "config.yaml").write_text(
            yaml.safe_dump({"experiment": "e_x", "x": 1, "stream": stream})
        )
    with pytest.raises(ValueError, match="duplicate run copies"):
        load_runs(tmp_path, ["e_x"])
