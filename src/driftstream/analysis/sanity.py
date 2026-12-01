# src/driftstream/analysis/sanity.py
"""Sanity review of the aggregated results (ROADMAP T6.5).

Checks that must hold by construction; a failure points at a bug or a
label leak, not at a finding (theory.md §8):

1. **Oracle dominates:** no run has clearly negative whole-stream regret
   against the oracle of its stream (tolerance: ``-tol_regret`` errors per
   1,000 flows, for the oracle's own noise).
2. **Static is the worst:** on each stream, adaptive runs do not lose to
   the static model by more than the same tolerance (reported as a share;
   a few configurations may legitimately match the static model).
3. **Budget:** ``labels_spent ≤ B·N + C`` for every run, and released
   labels never exceed queried ones.
4. **No negative durations:** ``tau_det ≥ 0`` and ``tau_rec ≥ 0``.
5. **Coverage:** every configuration has the modal number of seeds of its
   experiment (missing runs are listed).

The output (``sanity.json``) lists the offending runs so that each can
be explained in the lab notebook.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from driftstream.analysis.hypotheses import load_family

__all__ = ["sanity_report"]

_LIST_MAX = 20


def _oracle(runs: pd.DataFrame, tol: float) -> dict[str, Any]:
    sub = runs[~runs["oracle_reference"] & runs["has_oracle"]]
    sub = sub[np.isfinite(sub["regret_1000"])]
    bad = sub[sub["regret_1000"] < -tol]
    return {
        "n": len(sub),
        "n_better_than_oracle": len(bad),
        "min_regret_1000": float(sub["regret_1000"].min())
        if len(sub)
        else math.nan,
        "runs": bad[["run_dir", "regret_1000"]]
        .head(_LIST_MAX)
        .to_dict("records"),
        "ok": len(bad) == 0,
    }


def _static(runs: pd.DataFrame, tol: float) -> dict[str, Any]:
    static = runs[runs["learner"] == "static"]
    if static.empty:
        return {"n": 0, "ok": None, "note": "no static reference"}
    ref = static.groupby("stream_signature")["regret_1000"].first()
    sub = runs[
        ~runs["oracle_reference"]
        & (runs["learner"] != "static")
        & runs["stream_signature"].isin(ref.index)
    ]
    worse = sub["regret_1000"] > sub["stream_signature"].map(ref) + tol
    bad = sub[worse]
    return {
        "n": len(sub),
        "n_worse_than_static": len(bad),
        "share_worse_than_static": float(worse.mean())
        if len(sub)
        else math.nan,
        "runs": bad[["run_dir", "regret_1000", "policy", "detector"]]
        .head(_LIST_MAX)
        .to_dict("records"),
        "ok": len(bad) == 0,
    }


def _budget(runs: pd.DataFrame) -> dict[str, Any]:
    over = runs[~runs["budget_respected"].astype(bool)]
    leak = runs[runs["labels_released"] > runs["labels_spent"]]
    return {
        "n": len(runs),
        "n_over_budget": len(over),
        "n_released_gt_spent": len(leak),
        "runs": pd.concat([over, leak])["run_dir"].head(_LIST_MAX).tolist(),
        "ok": over.empty and leak.empty,
    }


def _durations(onsets: pd.DataFrame) -> dict[str, Any]:
    if onsets.empty:
        return {"n": 0, "ok": None}
    neg_det = onsets[onsets["tau_det"] < 0]
    neg_rec = onsets[onsets["tau_rec"] < 0]
    return {
        "n": len(onsets),
        "n_negative_tau_det": len(neg_det),
        "n_negative_tau_rec": len(neg_rec),
        "runs": pd.concat([neg_det, neg_rec])["run_dir"]
        .head(_LIST_MAX)
        .tolist(),
        "ok": neg_det.empty and neg_rec.empty,
    }


def _coverage(runs: pd.DataFrame) -> dict[str, Any]:
    sub = runs[~runs["oracle_reference"]]
    if sub.empty:
        return {"ok": None}
    seeds = (
        sub.groupby(["experiment", "config_hash"])["seed"]
        .nunique()
        .reset_index(name="seeds")
    )
    modal = {
        str(e): int(g["seeds"].mode().iloc[0])
        for e, g in seeds.groupby("experiment")
    }
    expected = seeds["experiment"].astype(str).map(modal)
    short = seeds[seeds["seeds"] < expected]
    return {
        "configs": len(seeds),
        "modal_seeds": modal,
        "short_configs": short.head(_LIST_MAX).to_dict("records"),
        "ok": short.empty,
    }


def sanity_report(
    agg_dir: Path,
    families: Mapping[str, Any],
    *,
    tol_regret: float = 1.0,
) -> dict[str, Any]:
    """Run every check on every aggregated family.

    Args:
        agg_dir: ``results/aggregated``.
        families: Family names (keys) to check.
        tol_regret: Regret tolerance, errors per 1,000 flows.

    Returns:
        ``{family: {check: result}}`` plus ``all_ok``.
    """
    out: dict[str, Any] = {"tol_regret_1000": tol_regret, "families": {}}
    flags: list[bool] = []
    for name in families:
        runs, onsets = load_family(Path(agg_dir), name)
        if runs.empty:
            continue
        checks = {
            "oracle_dominates": _oracle(runs, tol_regret),
            "static_is_worst": _static(runs, tol_regret),
            "budget": _budget(runs),
            "durations": _durations(onsets),
            "coverage": _coverage(runs),
        }
        flags.extend(c["ok"] for c in checks.values() if c["ok"] is not None)
        out["families"][name] = checks
    out["all_ok"] = bool(all(flags)) if flags else None
    return out
