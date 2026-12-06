# tests/unit/test_sanity.py
"""Unit tests for the T6.5 sanity checks (``analysis/sanity.py``)."""

from __future__ import annotations

import pandas as pd
import pytest

from driftstream.analysis import sanity

pytestmark = pytest.mark.unit


def _runs(
    rows: list[tuple[str, bool, float]], within: dict[int, float] | None = None
) -> pd.DataFrame:
    """(learner, oracle_reference, regret_1000) rows on one stream.

    ``within`` maps a row index to its regret against the reference of its
    own learner; rows not in it have no such reference.
    """
    within = within or {}
    return pd.DataFrame(
        {
            "run_dir": [f"r{i}" for i in range(len(rows))],
            "learner": [r[0] for r in rows],
            "oracle_reference": [r[1] for r in rows],
            "regret_1000": [r[2] for r in rows],
            "regret_1000_within": [
                within.get(i, float("nan")) for i in range(len(rows))
            ],
            "has_oracle_within": [i in within for i in range(len(rows))],
            "stream_signature": "s",
            "has_oracle": True,
            "policy": "p",
            "detector": "d",
        }
    )


def test_oracle_check_uses_the_reference_of_each_learner() -> None:
    # The batch run beats the arf oracle (-6.5) but not batch_oracle (+1.0).
    rows = [
        ("arf", True, 0.0),
        ("batch", True, -8.0),
        ("arf", False, 3.0),
        ("batch", False, -6.5),
    ]
    out = sanity._oracle(_runs(rows, within={2: 3.0, 3: 1.0}), tol=1.0)
    assert out["ok"] is True
    assert out["n"] == 2
    assert out["oracle_learners"] == ["arf", "batch"]
    assert out["other_learners"]["n"] == 0


def test_oracle_check_fails_against_the_own_reference() -> None:
    rows = [("batch", True, -8.0), ("batch", False, -6.5)]
    out = sanity._oracle(_runs(rows, within={1: -2.0}), tol=1.0)
    assert out["ok"] is False
    assert out["runs"] == [
        {"run_dir": "r1", "regret_1000": -2.0, "learner": "batch"}
    ]


def test_learner_without_reference_is_reported_not_gated() -> None:
    # No batch_oracle yet: the batch run is compared with the arf oracle.
    rows = [("arf", True, 0.0), ("arf", False, 3.0), ("batch", False, -6.5)]
    out = sanity._oracle(_runs(rows, within={1: 3.0}), tol=1.0)
    assert out["ok"] is True
    assert out["n"] == 1
    assert out["other_learners"]["n_better_than_oracle"] == 1
    assert out["other_learners"]["runs"][0]["learner"] == "batch"


def test_static_check_allows_a_small_share() -> None:
    # 1 of 20 adaptive runs loses to static by more than tol: 5 %.
    rows = [("static", False, 100.0)] + [("arf", False, 50.0)] * 19
    rows.append(("arf", False, 102.0))
    out = sanity._static(_runs(rows), tol=1.0, max_share=0.05)
    assert out["n_worse_than_static"] == 1
    assert out["share_worse_than_static"] == pytest.approx(0.05)
    assert out["ok"] is True
    assert sanity._static(_runs(rows), tol=1.0, max_share=0.04)["ok"] is False


def test_static_check_ignores_losses_within_tolerance() -> None:
    rows = [("static", False, 100.0), ("batch", False, 100.9)]
    out = sanity._static(_runs(rows), tol=1.0, max_share=0.0)
    assert out["n_worse_than_static"] == 0
    assert out["ok"] is True
