import math

import numpy as np
import pandas as pd
import pytest

from mm_engine import stylized_facts as sf
from mm_engine import synth


def book_frame(bids, asks, bid_sz=None, ask_sz=None):
    n = len(bids)
    return pd.DataFrame(
        {
            "best_bid": bids,
            "best_ask": asks,
            "bid_sz": bid_sz if bid_sz is not None else [1.0] * n,
            "ask_sz": ask_sz if ask_sz is not None else [1.0] * n,
        }
    )


def sign_frame(signs, times=None):
    signs = np.asarray(signs, dtype=float)
    return pd.DataFrame(
        {
            "time": np.arange(len(signs)) if times is None else times,
            "mo_buy_vol": np.where(signs > 0, 1.0, 0.0),
            "mo_sell_vol": np.where(signs < 0, 1.0, 0.0),
        }
    )


def run_length_signs(seed, n, draw_lengths):
    """Signs in runs of random length; run-length tails set the memory.

    Pareto(alpha) run lengths give C(l) ~ l^-(alpha-1): long memory for
    1 < alpha < 2 (Lillo–Mike–Farmer order splitting). Geometric lengths give
    exponential decay, i.e. short memory. n runs of length >= 1 always cover n.
    """
    rng = np.random.default_rng(seed)
    lengths = draw_lengths(rng, n)
    signs = rng.choice([-1.0, 1.0], size=n)
    return np.repeat(signs, lengths)[:n]


def PARETO_1_5(rng, size):  # true gamma = 0.5
    return np.ceil(rng.pareto(1.5, size) + 1.0).astype(int)


def GEOMETRIC(rng, size):
    return rng.geometric(0.3, size)


def IID(rng, size):
    return np.ones(size, dtype=int)


# --- spread / depth ----------------------------------------------------------

def test_spread_summary_counts_ticks():
    df = book_frame([100.00, 100.00, 100.00, 100.00], [100.01, 100.01, 100.02, 100.03])
    s = sf.spread_summary(df, tick_size=0.01)
    assert s["share_1_tick"] == 0.5 and s["share_2_ticks"] == 0.25
    assert s["share_3plus_ticks"] == 0.25
    assert s["mean_ticks"] == pytest.approx(1.75) and s["median_ticks"] == 1.5


def test_depth_summary_per_side():
    df = book_frame([1.0] * 4, [2.0] * 4, bid_sz=[100, 200, 300, 400], ask_sz=[50, 50, 50, 50])
    d = sf.depth_summary(df)
    assert d["bid_mean"] == 250 and d["bid_median"] == 250
    assert d["ask_mean"] == 50 and d["ask_p99"] == 50


# --- order signs ---------------------------------------------------------------

def test_executions_sharing_a_timestamp_and_sign_merge_into_one_order():
    df = pd.DataFrame(
        {
            #           walking buy MO   sell  buy  sell  none  both
            "time":     [1, 1, 1,         2,    3,   3,    4,    5],
            "mo_buy_vol":  [100, 200, 50,  0,    10,  0,    0,    30],
            "mo_sell_vol": [0, 0, 0,       70,   0,   20,   0,    30],
        }
    )
    # same time but opposite sign (t=3) stays two orders; net-zero row (t=5) drops
    assert sf.market_order_signs(df).tolist() == [1.0, -1.0, 1.0, -1.0]


def test_autocorrelation_matches_direct_computation():
    x = np.random.default_rng(0).normal(size=500)
    acf = sf.autocorrelation(x, 5)
    xc = x - x.mean()
    for k in range(1, 6):
        assert acf[k - 1] == pytest.approx((xc[:-k] @ xc[k:]) / (xc @ xc))


def test_autocorrelation_of_alternating_signs():
    acf = sf.autocorrelation(np.tile([1.0, -1.0], 500), 2)
    assert acf[0] == pytest.approx(-1.0, abs=2e-3)
    assert acf[1] == pytest.approx(1.0, abs=3e-3)


def test_autocorrelation_rejects_bad_input():
    with pytest.raises(ValueError):
        sf.autocorrelation(np.ones(100), 5)
    with pytest.raises(ValueError):
        sf.autocorrelation(np.arange(10.0), 10)


def test_power_law_fit_recovers_an_exact_exponent():
    lags = np.arange(1, 1001)
    fit = sf.fit_power_law(0.4 * lags**-0.55, lag_min=5, lag_max=200)
    assert fit["gamma"] == pytest.approx(0.55, abs=1e-3)
    assert fit["amplitude"] == pytest.approx(0.4, rel=1e-2)
    assert fit["r2"] == pytest.approx(1.0, abs=1e-6)


def test_power_law_fit_needs_positive_bins():
    fit = sf.fit_power_law(-np.ones(300), lag_min=5, lag_max=200)
    assert math.isnan(fit["gamma"]) and fit["n_bins"] == 0


def _verdicts(draw_lengths, seeds, n=40000):
    return [
        sf.sign_memory(sign_frame(run_length_signs(s, n, draw_lengths)), 200, 5, 200)["long_memory"]
        for s in seeds
    ]


def test_long_memory_is_detected_on_order_splitting_signs():
    assert sum(_verdicts(PARETO_1_5, range(10))) >= 7


@pytest.mark.parametrize("draw_lengths", [GEOMETRIC, IID], ids=["short-memory", "iid"])
def test_long_memory_is_never_claimed_without_it(draw_lengths):
    assert not any(_verdicts(draw_lengths, range(10)))


def test_sign_memory_reports_the_acf_and_noise_band():
    m = sf.sign_memory(sign_frame(run_length_signs(0, 40000, PARETO_1_5)), 1000, 5, 200)
    assert m["n_market_orders"] == 40000
    assert m["noise_band"] == pytest.approx(2 / math.sqrt(40000))
    assert len(m["acf"]) == 1000
    assert m["acf_lag_1"] > m["acf_lag_10"] > m["acf_lag_100"] > 0


# --- touch flow / volatility / whole report ------------------------------------

def test_touch_flow_summary_ratios():
    df = pd.DataFrame(
        {
            "bid_add_vol": [10.0, 0], "bid_cancel_vol": [6.0, 2], "mo_sell_vol": [1.0, 1],
            "ask_add_vol": [5.0, 5], "ask_cancel_vol": [3.0, 0], "mo_buy_vol": [0.0, 0],
        }
    )
    t = sf.touch_flow_summary(df)
    assert t["bid_cancel_to_exec"] == pytest.approx(4.0)
    assert t["ask_executed_vol"] == 0 and math.isnan(t["ask_cancel_to_exec"])


def test_synthetic_generator_facts_are_reported_honestly():
    df = synth.generate(n=20000, seed=0, sigma=0.01, info_strength=0.3, mo_rate=2.0)
    facts = sf.stylized_facts(df, tick_size=0.01)
    assert facts["n_steps"] == 20000
    assert facts["spread"]["share_1_tick"] == 1.0  # constant one-tick spread by design
    # Stage 0 synth flow has no order-sign memory: a known, documented gap.
    assert facts["sign_memory"]["long_memory"] is False
    assert facts["volatility"]["sigma_per_step"] == pytest.approx(0.0108, rel=0.1)
