import math

import numpy as np
import pytest

from mm_engine.fill_model import IntensityFill

MID = 100.0
STATE = {
    "time": 0,
    "mid": MID,
    "best_bid": 99.995,
    "best_ask": 100.005,
    "bid_sz": 10.0,
    "ask_sz": 10.0,
    "mo_buy_vol": 1.0,
    "mo_sell_vol": 1.0,
    "bid_add_vol": 0.0,
    "bid_cancel_vol": 0.0,
    "ask_add_vol": 0.0,
    "ask_cancel_vol": 0.0,
}


def test_fill_probability_closed_form_and_monotone():
    fm = IntensityFill(A=1.0, kappa=100.0, dt=1.0, rng=0)
    assert fm.fill_probability(0.0) == pytest.approx(1.0 - math.exp(-1.0))
    d = 0.01
    assert fm.fill_probability(d) == pytest.approx(1.0 - math.exp(-math.exp(-1.0)))
    probs = [fm.fill_probability(x) for x in (-0.01, 0.0, 0.005, 0.01, 0.05)]
    assert all(a > b for a, b in zip(probs, probs[1:]))


def test_quote_far_through_mid_fills_without_overflow():
    fm = IntensityFill(A=1.0, kappa=100.0, rng=0)
    assert fm.fill_probability(-100.0) == 1.0


def test_dt_scales_intensity():
    fm = IntensityFill(A=0.5, kappa=100.0, dt=2.0, rng=0)
    assert fm.fill_probability(0.0) == pytest.approx(1.0 - math.exp(-1.0))


def test_empirical_fill_frequency_matches_probability():
    fm = IntensityFill(A=1.0, kappa=100.0, rng=123)
    n = 20000
    bid, ask = MID - 0.01, MID + 0.02
    fills = np.array([fm.fills(STATE, bid, ask, 1.0) for _ in range(n)])
    for col, dist in ((0, 0.01), (1, 0.02)):
        p = fm.fill_probability(dist)
        se = math.sqrt(p * (1 - p) / n)
        assert abs(fills[:, col].mean() - p) < 4 * se


def test_fill_is_all_or_nothing_quote_size():
    fm = IntensityFill(A=1.0, kappa=100.0, rng=5)
    sizes = {s for _ in range(500) for s in fm.fills(STATE, MID - 0.01, MID + 0.01, 3.0)}
    assert sizes == {0.0, 3.0}


@pytest.mark.parametrize("pulled", [None, math.nan])
def test_pulled_side_never_fills(pulled):
    fm = IntensityFill(A=50.0, kappa=100.0, rng=0)  # near-certain fills when quoted
    for _ in range(200):
        fb, fs = fm.fills(STATE, pulled, MID + 0.005, 1.0)
        assert fb == 0.0
        fb, fs = fm.fills(STATE, MID - 0.005, pulled, 1.0)
        assert fs == 0.0


def test_same_seed_same_fills():
    a = IntensityFill(A=1.0, kappa=100.0, rng=42)
    b = IntensityFill(A=1.0, kappa=100.0, rng=42)
    seq_a = [a.fills(STATE, MID - 0.01, MID + 0.01, 1.0) for _ in range(300)]
    seq_b = [b.fills(STATE, MID - 0.01, MID + 0.01, 1.0) for _ in range(300)]
    assert seq_a == seq_b


def test_pulling_one_side_does_not_shift_the_other_sides_draws():
    a = IntensityFill(A=1.0, kappa=100.0, rng=7)
    b = IntensityFill(A=1.0, kappa=100.0, rng=7)
    asks_a = [a.fills(STATE, MID - 0.01, MID + 0.01, 1.0)[1] for _ in range(300)]
    asks_b = [b.fills(STATE, math.nan, MID + 0.01, 1.0)[1] for _ in range(300)]
    assert asks_a == asks_b


def test_flow_blind_fills_ignore_market_order_flow():
    # The naive baseline's defining weakness: fills do not depend on flow.
    heavy = {**STATE, "mo_buy_vol": 50.0, "mo_sell_vol": 0.0}
    quiet = {**STATE, "mo_buy_vol": 0.0, "mo_sell_vol": 0.0}
    a = IntensityFill(A=1.0, kappa=100.0, rng=9)
    b = IntensityFill(A=1.0, kappa=100.0, rng=9)
    seq_a = [a.fills(heavy, MID - 0.01, MID + 0.01, 1.0) for _ in range(300)]
    seq_b = [b.fills(quiet, MID - 0.01, MID + 0.01, 1.0) for _ in range(300)]
    assert seq_a == seq_b


@pytest.mark.parametrize("kw", [{"A": 0.0}, {"kappa": 0.0}, {"dt": -1.0}])
def test_rejects_invalid_parameters(kw):
    params = dict(A=1.0, kappa=100.0, dt=1.0)
    params.update(kw)
    with pytest.raises(ValueError):
        IntensityFill(**params)


def test_rejects_nonpositive_quote_size():
    with pytest.raises(ValueError):
        IntensityFill(A=1.0, kappa=100.0, rng=0).fills(STATE, MID - 0.01, MID + 0.01, 0.0)
