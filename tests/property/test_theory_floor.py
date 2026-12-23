# tests/property/test_theory_floor.py
"""Property: no policy of the model beats the recovery floor (H3)."""

from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from driftstream.theory.bounds import (
    LabelOrigin,
    collection_time,
    recovery_floor,
    recovery_floor_two_tier,
    tau_rec_burst,
    tau_rec_continuous,
    tau_rec_on_detect,
    tau_rec_periodic,
)

pytestmark = pytest.mark.property

delays = st.floats(0, 7 * 86_400)
budgets = st.floats(1e-4, 1.0)
rates = st.floats(0.1, 1e4)
labels = st.floats(0, 1e5)
tau = st.floats(0, 1e6)
capacity = st.floats(0, 1e5)


@settings(max_examples=300, deadline=None)
@given(
    d=delays,
    b=budgets,
    lam=rates,
    m=labels,
    t=tau,
    c=capacity,
    k=st.floats(1, 100),
    h=st.floats(0, 1e6),
    origin=st.sampled_from(list(LabelOrigin)),
    period=st.floats(1, 1e6),
)
def test_every_policy_respects_the_floor(
    d: float,
    b: float,
    lam: float,
    m: float,
    t: float,
    c: float,
    k: float,
    h: float,
    origin: LabelOrigin,
    period: float,
) -> None:
    floor = recovery_floor(d, m, b, lam, bucket_capacity=c)
    tol = 1e-6 * (1 + floor)
    assert tau_rec_continuous(d, m, b, lam) >= floor - tol
    assert tau_rec_periodic(d, m, b, lam, period) >= floor - tol
    assert tau_rec_on_detect(t, d, m, b, lam, origin=origin) >= floor - tol
    burst = tau_rec_burst(
        t,
        d,
        m,
        b,
        lam,
        burst_factor=k,
        burst_horizon=h,
        bucket_capacity=c,
        origin=origin,
    )
    assert burst >= floor - tol


@settings(max_examples=300, deadline=None)
@given(
    m=labels,
    b=budgets,
    lam=rates,
    c=capacity,
    k=st.floats(1, 100),
    h=st.floats(0, 1e6),
    start=st.floats(0, 1e6),
)
def test_burst_gain_is_bounded_by_saved_tokens(
    m: float, b: float, lam: float, c: float, k: float, h: float, start: float
) -> None:
    """A burst starting anywhere saves at most C / (B lambda) seconds."""
    plain = collection_time(m, b, lam)
    fast = collection_time(
        m,
        b,
        lam,
        burst_factor=k,
        burst_horizon=h,
        bucket_capacity=c,
        burst_start=start,
    )
    assert fast <= plain + 1e-9 * (1 + plain)
    assert plain - fast <= c / (b * lam) + 1e-6 * (1 + plain)
    if m <= b * lam * start:
        assert fast == pytest.approx(plain)  # done before the burst starts


@settings(max_examples=200, deadline=None)
@given(d=delays, extra=st.floats(1, 1e5), b=budgets, lam=rates, m=labels)
def test_floor_is_increasing_in_delay(
    d: float, extra: float, b: float, lam: float, m: float
) -> None:
    lo = recovery_floor(d, m, b, lam)
    hi = recovery_floor(d + extra, m, b, lam)
    # hi - lo loses a few ulps of hi (floors reach ~1e10 s)
    tol = 1e-6 + 8 * math.ulp(hi)
    assert hi - lo == pytest.approx(extra, rel=1e-9, abs=tol)


@settings(max_examples=150, deadline=None)
@given(
    fast_delay=st.integers(0, 1000),
    lane_gap=st.integers(1, 1000),
    fast_percent=st.integers(1, 99),
    need=st.integers(1, 2000),
    rate=st.integers(1, 100),
)
def test_two_tier_floor_releases_exactly_the_required_label_mass(
    fast_delay: int, lane_gap: int, fast_percent: int, need: int, rate: int
) -> None:
    slow_delay = fast_delay + lane_gap
    share = fast_percent / 100
    floor = recovery_floor_two_tier(
        fast_delay, slow_delay, share, need + 10, 0.5, rate, bucket_capacity=10
    )
    released = (
        0.5
        * rate
        * (
            share * max(floor - fast_delay, 0)
            + (1 - share) * max(floor - slow_delay, 0)
        )
    )
    assert released == pytest.approx(need, rel=1e-12, abs=1e-10)


@settings(max_examples=300, deadline=None)
@given(
    df=delays,
    extra=st.floats(0, 7 * 86_400),
    phi=st.floats(0, 1),
    dphi=st.floats(0, 1),
    b=budgets,
    lam=rates,
    m=labels,
    c=capacity,
)
def test_two_tier_floor_lies_between_its_lanes(
    df: float,
    extra: float,
    phi: float,
    dphi: float,
    b: float,
    lam: float,
    m: float,
    c: float,
) -> None:
    ds = df + extra
    fast = recovery_floor(df, m, b, lam, c)
    slow = recovery_floor(ds, m, b, lam, c)
    lo_phi, hi_phi = phi, min(phi + dphi, 1.0)
    two = recovery_floor_two_tier(df, ds, lo_phi, m, b, lam, c)
    tol = 1e-6 + 8 * math.ulp(slow)
    assert fast - tol <= two <= slow + tol
    more_fast = recovery_floor_two_tier(df, ds, hi_phi, m, b, lam, c)
    assert more_fast <= two + tol
    assert recovery_floor_two_tier(df, ds, 0.0, m, b, lam, c) == slow
    assert recovery_floor_two_tier(df, ds, 1.0, m, b, lam, c) == fast
