import math

import numpy as np
import pandas as pd
import pytest

from mm_engine import simulator, synth
from mm_engine.adverse_selection import (
    describe_realized_curve,
    market_spread_decomposition,
    markout_curve,
    realized_zero_crossing,
    spread_decomposition,
)
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.fill_model import IntensityFill

NAN = math.nan


def results_frame(rows):
    cols = ["time", "mid", "bid", "ask", "fill_buy", "fill_sell"]
    df = pd.DataFrame(rows, columns=cols)
    for col in ("q", "cash", "signal", "toxicity", "equity"):
        df[col] = 0.0
    return df


def test_our_split_by_hand():
    res = results_frame([
        # time, mid,    bid,   ask,    buy, sell
        (0.0, 100.00, 99.99, 100.01, 1.0, 0.0),   # we buy 1 at 99.99
        (1.0, 100.00, 99.99, 100.01, 0.0, 2.0),   # we sell 2 at 100.01
        (2.0, 100.02, 100.01, 100.03, 0.0, 0.0),
        (3.0, 100.02, 100.01, 100.03, 1.0, 0.0),  # markout past the data: dropped
    ])
    split = spread_decomposition(res, horizon=1.5)
    # buy at t=0: mid at 1.5 = book before the step at t=2 = 100.02
    #   effective 0.01, realized 100.02 - 99.99 = 0.03
    # sell at t=1: mid at 2.5 = book before the step at t=3 = 100.02
    #   effective 0.01, realized 100.01 - 100.02 = -0.01 (weight 2)
    assert split["n_fills"] == 2 and split["volume"] == 3.0
    assert split["effective_half_spread"] == pytest.approx(0.01)
    assert split["realized_half_spread"] == pytest.approx((0.03 - 2 * 0.01) / 3)
    assert split["adverse_selection"] == pytest.approx(0.01 - (0.03 - 0.02) / 3)


def test_market_split_books_trades_at_the_touch_from_the_providers_side():
    df = pd.DataFrame({
        "time": [0.0, 1.0, 2.0],
        "mid": [100.005, 100.015, 100.015],
        "best_bid": [100.00, 100.01, 100.01],
        "best_ask": [100.01, 100.02, 100.02],
        "mo_buy_vol": [5.0, 0.0, 0.0],   # a buy MO lifts 100.01; then the mid ticks up
        "mo_sell_vol": [0.0, 0.0, 0.0],
    })
    split = market_spread_decomposition(df, horizon=0.5)
    assert split["effective_half_spread"] == pytest.approx(0.005)
    assert split["realized_half_spread"] == pytest.approx(100.01 - 100.015)
    assert split["adverse_selection"] == pytest.approx(0.01)


def test_no_fills_gives_nans_not_errors():
    res = results_frame([(0.0, 100.0, 99.99, 100.01, 0.0, 0.0), (1.0, 100.0, 99.99, 100.01, 0.0, 0.0)])
    split = spread_decomposition(res, horizon=0.5)
    assert split["n_fills"] == 0 and math.isnan(split["effective_half_spread"])
    with pytest.raises(ValueError):
        spread_decomposition(res, horizon=0.0)


@pytest.mark.parametrize("info", [0.0, 0.8])
def test_market_adverse_selection_tracks_informed_flow(info):
    df = synth.generate(n=20_000, seed=3, sigma=0.01, info_strength=info, mo_rate=2.0)
    split = market_spread_decomposition(df, horizon=5)
    z = split["adverse_selection"] / split["adverse_selection_se"]
    if info == 0.0:
        assert abs(z) < 3
    else:
        assert z > 10


def test_flow_blind_fills_carry_no_adverse_selection_even_on_informed_flow():
    """Why 'our effective > realized' is a Stage 3 gate, not a Stage 2 one."""
    df = synth.generate(n=20_000, seed=3, sigma=0.01, info_strength=0.8, mo_rate=2.0)
    quoter = ASQuoter(gamma=0.05, kappa=200.0, sigma=0.01, horizon=60.0)
    res = simulator.run(
        df, quoter, IntensityFill(A=2.7, kappa=200.0, rng=1),
        dict(quote_size=1.0, max_inventory=50, use_signal=False, use_toxicity=False, tick_size=0.01),
    )
    ours = spread_decomposition(res, horizon=5)
    market = market_spread_decomposition(df, horizon=5)
    assert market["adverse_selection"] > 10 * market["adverse_selection_se"]
    assert abs(ours["adverse_selection"]) < 3 * ours["adverse_selection_se"]
    assert ours["effective_half_spread"] > 0 and ours["realized_half_spread"] > 0
    assert np.isfinite(ours["adverse_selection_se"])


# --- markout curve and its zero crossing ---------------------------------------------

@pytest.mark.parametrize("realized, crossing", [
    ([0.01, 0.005, 0.002, -0.001, -0.003], 15 + 45 * 0.002 / 0.003),
    ([0.01, 0.0, -0.01, -0.01, -0.01], 5.0),
    ([-0.001, 0.002, 0.003, 0.004, 0.005], 1.0),
    ([0.01, 0.004, NAN, -0.004, -0.01], 5 + 55 * 0.5),   # no estimate at 15: skip it
])
def test_realized_zero_crossing_interpolates_the_first_sign_change(realized, crossing):
    assert realized_zero_crossing([1, 5, 15, 60, 300], realized) == pytest.approx(crossing)


def test_realized_zero_crossing_is_none_when_realized_stays_positive():
    assert realized_zero_crossing([1, 5, 15, 60, 300], [0.01, 0.008, 0.006, 0.004, 0.001]) is None
    assert realized_zero_crossing([1, 5], [NAN, NAN]) is None


@pytest.mark.parametrize("realized, text", [
    ([0.01, 0.005, 0.002, -0.001, -0.003], "reaches zero at ~45 s"),
    ([-0.004, -0.004, -0.003, -0.0002, 0.0046],
     "already <= 0 at the first markout (1 s); positive again by 300 s"),
    ([0.01, 0.004, -0.001, -0.002, 0.001], "reaches zero at ~13 s; positive again by 300 s"),
    ([0.01, 0.008, 0.006, 0.004, 0.001], "stays positive out to 300 s"),
    ([NAN, -0.001, 0.0, 0.002, NAN], "already <= 0 at the first markout (5 s); positive again by 60 s"),
    ([NAN] * 5, "no estimate at any markout"),
])
def test_describe_realized_curve(realized, text):
    assert describe_realized_curve([1, 5, 15, 60, 300], realized, " s") == text


def test_markout_curve_is_the_split_at_each_horizon():
    df = synth.generate(n=3000, seed=3, sigma=0.01, info_strength=0.5, mo_rate=2.0)
    quoter = ASQuoter(gamma=0.05, kappa=200.0, sigma=0.01, horizon=60.0)
    results = simulator.run(
        df, quoter, IntensityFill(A=2.7, kappa=200.0, rng=1),
        dict(quote_size=1.0, max_inventory=50, use_signal=False, use_toxicity=False, tick_size=0.01),
    )
    curve = markout_curve(df, results, [1, 10, 100])
    assert [row["horizon"] for row in curve] == [1.0, 10.0, 100.0]
    for row in curve:
        assert row["market"] == market_spread_decomposition(df, row["horizon"])
        assert row["ours"] == spread_decomposition(results, row["horizon"])
    assert "ours" not in markout_curve(df, None, [10])[0]


# --- the block-bootstrap standard error (audit S1) ---------------------------------

def test_block_bootstrap_se_is_deterministic_and_matches_iid_on_independent_data():
    from mm_engine.adverse_selection import block_bootstrap_se

    rng = np.random.default_rng(0)
    n = 4000
    times = np.sort(rng.uniform(0, 23_400, n))
    x = rng.normal(0.0, 1.0, n)
    w = np.ones(n)
    se = block_bootstrap_se(times, x, w, block=300.0)
    assert se == block_bootstrap_se(times, x, w, block=300.0)  # seeded
    assert se == pytest.approx(x.std(ddof=1) / np.sqrt(n), rel=0.15)


def test_block_bootstrap_se_sees_correlation_inside_blocks_that_iid_misses():
    # Regression: one sweep's many partial fills share one markout. Within
    # each 300 s block the values are identical, so there are really only 78
    # independent observations, not 7,800.
    from mm_engine.adverse_selection import block_bootstrap_se

    rng = np.random.default_rng(1)
    blocks = np.repeat(np.arange(78), 100)
    times = blocks * 300.0 + rng.uniform(0, 299, len(blocks))
    x = rng.normal(0.0, 1.0, 78)[blocks]
    iid = x.std(ddof=1) / np.sqrt(len(x))
    se = block_bootstrap_se(times, x, np.ones(len(x)), block=300.0)
    assert se > 5 * iid
    assert se == pytest.approx(x[::100].std(ddof=1) / np.sqrt(78), rel=0.15)


def test_block_bootstrap_se_weights_by_volume():
    from mm_engine.adverse_selection import block_bootstrap_se

    rng = np.random.default_rng(2)
    times = np.arange(2000) * 30.0  # 10 observations per 300 s block, 200 blocks
    x = rng.normal(0.0, 1.0, 2000)
    heavy = np.where(np.arange(2000) % 10 == 0, 1000.0, 1e-9)  # one obs per block counts
    se = block_bootstrap_se(times, x, heavy, block=300.0)
    assert se == pytest.approx(x[::10].std(ddof=1) / np.sqrt(200), rel=0.15)
    assert math.isnan(block_bootstrap_se(times[:5], x[:5], heavy[:5], block=300.0))  # one block
