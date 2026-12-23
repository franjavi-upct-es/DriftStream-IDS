# tests/unit/test_prereg_v2.py
"""Decision code of preregistration_v2.md on tables with known answers."""

from __future__ import annotations

import itertools
from collections.abc import Callable

import numpy as np
import pandas as pd
import pytest

from driftstream.analysis import prereg_v2

pytestmark = pytest.mark.unit

E_STATIC, E_ORACLE = 1000.0, 100.0
LAM, BUDGET, CAP, M_A = 4.0, 0.05, 50.0, 100.0  # label term 250 s


def _e7(
    g_of: Callable[[float, np.random.Generator], float], seeds: int = 3
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """E7-like runs: ``g_of(g_max, rng)`` gives each adaptive run's share."""
    rng = np.random.default_rng(0)
    rows, ons = [], []
    for fam, a, seed in itertools.product(
        ["DoS Hulk", "Portscan"], [600.0, 7200.0], range(seeds)
    ):
        sig = f"{fam}|{a}|{seed}"
        base = {
            "stream_signature": sig,
            "injected_family": fam,
            "attack_duration": a,
            "seed": seed,
            "win_flows": LAM * a,
            "win_seconds": a,
            "budget": BUDGET,
            "bucket_capacity": CAP,
        }
        rows.append(
            base
            | {
                "run_dir": f"{sig}|oracle",
                "learner": "arf",
                "oracle_reference": True,
                "win_errors": E_ORACLE,
                "delay": 0.0,
                "policy": "continuous",
            }
        )
        rows.append(
            base
            | {
                "run_dir": f"{sig}|static",
                "learner": "static",
                "oracle_reference": False,
                "win_errors": E_STATIC,
                "delay": 0.0,
                "policy": "none",
            }
        )
        for d, pol in itertools.product(
            [0.0, 300.0, 1800.0, 7200.0], ["continuous", "on_detect_sup"]
        ):
            floor = d + (M_A - CAP) / (BUDGET * LAM)
            g_max = max(a - floor, 0.0) / a
            g = g_of(g_max, rng)
            run = f"{sig}|{d}|{pol}"
            rows.append(
                base
                | {
                    "run_dir": run,
                    "learner": "arf",
                    "oracle_reference": False,
                    "win_errors": E_STATIC - g * (E_STATIC - E_ORACLE),
                    "delay": d,
                    "policy": pol,
                }
            )
            ons.append(
                {
                    "run_dir": run,
                    "m_a": M_A,
                    "m_a_known": True,
                    "m_a_censored": False,
                }
            )
    return pd.DataFrame(rows), pd.DataFrame(ons)


def test_h6_table_recovers_floor_and_share() -> None:
    runs, ons = _e7(lambda gm, rng: 0.8 * gm)
    tab = prereg_v2.h6_table(runs, ons)
    assert len(tab) == 2 * 2 * 3 * 8
    one = tab[(tab["attack_duration"] == 7200.0) & (tab["delay"] == 300.0)]
    assert one["floor"].to_numpy() == pytest.approx(550.0)
    assert one["g_max"].to_numpy() == pytest.approx((7200 - 550) / 7200)
    assert one["g"].to_numpy() == pytest.approx(0.8 * (7200 - 550) / 7200)
    crossover = tab.loc[tab["delay"] >= tab["attack_duration"]]
    assert len(crossover) == 36
    assert crossover[["g", "g_max"]].eq(0.0).all().all()
    assert not tab["excluded"].any()


def test_h6_supported_when_gain_stays_under_the_window() -> None:
    runs, ons = _e7(lambda gm, rng: 0.8 * gm + rng.normal(0, 0.01))
    out = prereg_v2.h6(runs, ons)
    assert out["criteria"] == {
        "1_bound": True,
        "2_crossover": True,
        "3_shape": True,
    }
    assert out["decision"] == "supported"


def test_h6_refuted_when_gain_exceeds_the_bound() -> None:
    # Recovery by prior knowledge: half the gap regardless of the floor.
    runs, ons = _e7(lambda gm, rng: max(gm, 0.5) + rng.normal(0, 0.01))
    out = prereg_v2.h6(runs, ons)
    assert out["criteria"]["1_bound"] is False
    assert out["decision"] == "refuted"


def test_h6_excludes_streams_without_a_gap_and_censored_m_a() -> None:
    runs, ons = _e7(lambda gm, rng: 0.8 * gm)
    first = runs["stream_signature"].iloc[0]
    runs.loc[
        (runs["stream_signature"] == first) & (runs["learner"] == "static"),
        "win_errors",
    ] = E_ORACLE + 5
    ons["m_a_censored"] = True
    tab = prereg_v2.h6_table(runs, ons)
    assert tab.loc[tab["stream_signature"] == first, "excluded"].all()
    assert tab["m_a_floor"].eq(0.0).all()  # floor = D
    assert (tab["floor"] == tab["delay"]).all()


def _e8(r_of: dict[float, float], noise: float = 2.0) -> pd.DataFrame:
    rng = np.random.default_rng(1)
    rows = []
    for d, pol, seed, phi in itertools.product(
        [7200.0, 86400.0],
        ["continuous", "on_detect_sup"],
        range(5),
        [0.0, 0.1, 0.25, 0.5, 1.0],
    ):
        rows.append(
            {
                "delay": d,
                "policy": pol,
                "seed": seed,
                "fast_share": phi,
                "regret_1000": r_of[phi] + rng.normal(0, noise),
                "learner": "arf",
                "oracle_reference": False,
                "has_oracle": True,
            }
        )
    return pd.DataFrame(rows)


@pytest.mark.parametrize(
    ("r01", "decision"), [(180.0, "supported"), (230.0, "not supported")]
)
def test_h7_compares_the_recovery_with_half_the_gap(
    r01: float, decision: str
) -> None:
    runs = _e8({0.0: 250.0, 0.1: r01, 0.25: 170.0, 0.5: 160.0, 1.0: 150.0})
    out = prereg_v2.h7(runs)
    assert out["n_pairs"] == 20
    assert out["criteria"]["1_gap"] is True
    assert out["decision"] == decision
    expected = (250.0 - r01) / 100.0
    assert out["share_recovered"]["estimate"] == pytest.approx(
        expected, abs=0.05
    )


def test_h7_inconclusive_without_a_gap() -> None:
    runs = _e8({phi: 200.0 for phi in [0.0, 0.1, 0.25, 0.5, 1.0]})
    assert prereg_v2.h7(runs)["decision"] == "inconclusive"


def test_h7_requires_matched_seeds_at_all_three_lane_shares() -> None:
    runs = _e8({0.0: 250.0, 0.1: 180.0, 0.25: 170.0, 0.5: 160.0, 1.0: 150.0})
    missing = runs["seed"].eq(0) & runs["fast_share"].eq(0.1)
    result = prereg_v2.h7(runs.loc[~missing])
    assert result["n_pairs"] == 16
    assert result["decision"] == "supported"
    assert prereg_v2.h7(runs.loc[runs["fast_share"] != 0.1]) == {
        "available": False,
        "decision": "pending",
    }


def test_h8_splits_violations_by_recurrence() -> None:
    def onset(name: str, t0: float, violates: bool) -> dict[str, object]:
        return {
            "onset": name,
            "onset_t0": t0,
            "tau_rec": 10.0 if violates else 1000.0,
            "floor": 500.0,
            "tol": 1.0,
            "delay": 300.0,
            "rec_censored": False,
            "label_dependent": True,
            "has_oracle": True,
            "m_a_censored": False,
        }

    e1 = pd.DataFrame(
        [
            onset("DoS Slowloris", 1.0, False),
            onset("DoS Hulk", 2.0, True),
            onset("Infiltration - Portscan", 3.0, False),
            onset("Portscan", 4.0, True),
            onset("Portscan", 4.0, False),
        ]
    )
    e3 = pd.DataFrame(
        [
            onset("inject:DoS Hulk", 1.0, True) | {"m_a_censored": True},
            onset("inject:DoS Hulk", 1.0, True),
            onset("inject:DoS Hulk", 1.0, True) | {"rec_censored": True},
        ]
    )
    out = prereg_v2.h8(e1, e3)
    by = out["violations_by_recurrence"]
    assert (by["novel"]["k"], by["novel"]["n"], by["novel"]["share"]) == (
        0,
        2,
        0,
    )
    assert (by["recurrent"]["k"], by["recurrent"]["n"]) == (2, 3)
    assert out["recover_before_any_label"]["k"] == 2
    e3_count = out["e3_violations_m_a_censored"]
    assert (e3_count["k"], e3_count["n"], e3_count["share"]) == (1, 2, 0.5)
