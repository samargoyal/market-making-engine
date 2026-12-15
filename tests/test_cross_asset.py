"""Stage 8 inputs (mm_engine/cross_asset.py) and the simulator's shift/active
inputs: the as-of join, no look-ahead, beta on a lead-lag pair, the
selection mask on hand-made paths, the widening rule, OFF reproduced."""
import math

import numpy as np
import pandas as pd
import pytest

from mm_engine import cross_asset as X
from mm_engine import simulator, synth
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.fill_model import QueueCarryFill


# --- the as-of join -------------------------------------------------------------------

def test_asof_reads_the_state_in_effect_never_later():
    # row t's book is the state before step t; time[t] is when step t happened
    time = np.array([10.0, 12.0, 12.0, 15.0])
    mid = np.array([100.0, 101.0, 102.0, 103.0])
    at = np.array([-np.inf, 9.0, 10.0, 11.9, 12.0, 14.99, 15.0])
    out = X.asof(time, mid, at)
    assert np.isnan(out[0])
    # before the first step: row 0's book; at 10.0 step 0 happened: row 1's
    # book; at 12.0 both steps sharing the stamp happened: row 3's book;
    # from the last step on the state is unknown
    np.testing.assert_array_equal(out[1:6], [100.0, 101.0, 101.0, 103.0, 103.0])
    assert np.isnan(out[6])


def test_log_move_over_the_window():
    time = np.arange(0.0, 20.0)
    mid = 100.0 * np.exp(0.001 * np.arange(20))
    move = X.log_move(time, mid, np.array([10.0]), w=5.0)
    assert move[0] == pytest.approx(0.005)


def test_etf_x_uses_the_other_etf_for_spy_and_qqq():
    moves = {"SPY": np.array([1.0]), "QQQ": np.array([3.0])}
    assert X.etf_x("SPY", moves)[0] == 3.0 and X.etf_x("QQQ", moves)[0] == 1.0
    assert X.etf_x("IWM", moves)[0] == 2.0 and X.etf_x("AAPL", moves)[0] == 2.0


def test_decision_times_are_the_last_event_seen():
    np.testing.assert_array_equal(X.decision_times(np.array([1.0, 2.0, 4.0])), [-np.inf, 1.0, 2.0])


# --- no look-ahead ------------------------------------------------------------------

def path(n, seed, start=9.5 * 3600):
    rng = np.random.default_rng(seed)
    time = start + np.cumsum(rng.uniform(0.05, 0.5, n))
    mid = 100.0 + np.cumsum(rng.choice([-0.01, 0.0, 0.01], n))
    spread = rng.choice([0.01, 0.02, 0.03], n)
    return time, mid, spread


def inputs(etf, stock, at):
    """x and the selection mask (and the placebo's) at information times ``at``."""
    moves = {"SPY": X.log_move(etf[0], etf[1], at), "QQQ": X.log_move(etf[0], etf[2], at)}
    x = X.etf_x("AAPL", moves)
    t, m, s = stock
    clock, sg = X.one_second_grid(t, s, t[0], t[-1])
    _, mg = X.one_second_grid(t, m, t[0], t[-1])
    cond = X.rolling_conditions(clock, sg, mg)
    mask = X.selection_mask(at, X.asof(t, s, at), cond)
    lag = at - X.PLACEBO_LAG
    placebo = X.selection_mask(at, X.asof(t, s, lag), cond, clock_at=lag)
    return x, mask, placebo


def test_changing_data_after_a_decision_changes_neither_x_nor_the_conditions():
    n = 120_000
    t, m, s = path(n, 0)
    etf = (t, m * 1.0, 300.0 + np.cumsum(np.random.default_rng(1).choice([-0.01, 0.01], n)))
    stock = (t, m, s)
    at = t[60_000:60_100]  # decisions well after 10:10
    assert at[0] > X.STAY_OUT_UNTIL
    x0, k0, p0 = inputs(etf, stock, at)
    assert np.isfinite(x0).all() and k0.any() and (~k0).any()
    # corrupt every row whose step happens after the last decision's information
    # time (the row holding the state at that time stays)
    cut = np.searchsorted(t, at[-1], side="right") + 1
    m2, s2, e2 = m.copy(), s.copy(), etf[2].copy()
    m2[cut:] *= 3.0
    s2[cut:] = 9.99
    e2[cut:] *= 0.5
    x1, k1, p1 = inputs((t, m2, e2), (t, m2, s2), at)
    np.testing.assert_array_equal(x0, x1)
    np.testing.assert_array_equal(k0, k1)
    np.testing.assert_array_equal(p0, p1)


# --- beta ---------------------------------------------------------------------------

def test_beta_recovers_the_slope_of_a_lead_lag_pair():
    rng = np.random.default_rng(3)
    clock = np.arange(9.5 * 3600, 16 * 3600 + 1, 0.25)  # 4 events a second
    etf_log = np.cumsum(rng.normal(0, 1e-4, len(clock)))
    true = 0.6
    # the stock follows the ETF's move with a 5-s lag, plus noise
    lag = int(5 / 0.25)
    stock_log = np.concatenate((np.zeros(lag), true * etf_log[:-lag])) + np.cumsum(rng.normal(0, 3e-5, len(clock)))
    etfs = {"SPY": (clock, 400 * np.exp(etf_log)), "QQQ": (clock, 300 * np.exp(etf_log))}
    fit = X.fit_beta("AAPL", (clock, 100 * np.exp(stock_log)), etfs)
    assert fit["n"] == len(X.beta_clock())
    assert fit["beta"] == pytest.approx(true, abs=0.05)


def test_beta_through_zero_by_hand():
    assert X.beta_through_zero([1.0, 2.0, np.nan], [2.0, 4.0, 5.0]) == pytest.approx(2.0)
    assert math.isnan(X.beta_through_zero([0.0, 0.0], [1.0, 2.0]))


# --- the selection mask -------------------------------------------------------------

def test_selection_mask_on_hand_made_paths():
    clock = np.arange(0.0, 4000.0)
    spread = np.full(len(clock), 0.02)
    spread[2500:] = 0.01            # the spread narrows at 2500 s
    mid = 100.0 + 0.01 * (np.arange(len(clock)) % 2)  # a steady 1-tick flicker: rv = 0.01
    mid[3000:3100] = 100.0 + 0.05 * (np.arange(100) % 2)  # a burst of volatility
    cond = X.rolling_conditions(clock, spread, mid)
    assert np.isnan(cond["spread_median"][298]) and np.isfinite(cond["spread_median"][299])
    assert cond["rv"][100] == pytest.approx(0.01)
    at = np.array([2000.0, 2600.0, 2900.0, 3050.0, 3500.0])
    spread_now = np.array([0.02, 0.01, 0.01, 0.01, 0.01])
    got = X.selection_mask(at, spread_now, cond, stay_out_until=0.0)
    # 2000: spread at its median, calm -> in. 2600: the spread fell below its
    # 5-min median -> out. 2900: the median caught up -> in. 3050: the burst
    # lifts rv above its 30-min median -> out. 3500: calm again -> in
    assert got.tolist() == [True, False, True, False, True]
    assert not X.selection_mask(at, spread_now, cond, stay_out_until=3000.0)[:3].any()
    early = X.selection_mask(np.array([1000.0]), np.array([0.02]), cond, stay_out_until=0.0)
    assert not early[0]  # the 30-min median needs 30 minutes of history


def test_widen_factor_only_for_wide_stocks_and_never_the_etfs():
    assert X.widen_factor(3.0, "AAPL") == 2.0 and X.widen_factor(5.2, "TXN") == 2.0
    assert X.widen_factor(2.9, "AAPL") == 1.0 and X.widen_factor(math.nan, "AAPL") == 1.0
    assert X.widen_factor(4.0, "IWM") == 1.0 and X.widen_factor(4.0, "SPY") == 1.0


# --- the simulator's shift and active inputs ----------------------------------------

SIM = dict(quote_size=1.0, max_inventory=6, use_signal=False, use_toxicity=False,
           tick_size=0.01, freeze_within_timestamp=True)


def market(n=3000, seed=0):
    df = synth.generate(n=n, seed=seed, sigma=0.01, info_strength=0.3, mo_rate=2.0)
    df["time"] = np.floor(np.arange(n) / 2.0)
    return df


def run(df, **kw):
    q = ASQuoter(gamma=0.5, kappa=400.0, sigma=0.01, mode="infinite")
    return simulator.run(df, q, QueueCarryFill(flows_observed=False), SIM, **kw)


def test_neutral_inputs_reproduce_off_exactly():
    df = market()
    off = run(df)
    n = len(df)
    pd.testing.assert_frame_equal(off, run(df, shift=np.zeros(n), active=np.ones(n, dtype=bool)))
    pd.testing.assert_frame_equal(off, run(df, widening=np.zeros((n, 2))))  # widen_factor 1


def test_active_false_pulls_both_sides_and_carries_inventory():
    df = market()
    n = len(df)
    active = np.ones(n, dtype=bool)
    active[1000:2000] = False
    res = run(df, active=active)
    out = res.iloc[1000:2000]
    assert out["bid"].isna().all() and out["ask"].isna().all()
    assert (out["fill_buy"] == 0).all() and (out["fill_sell"] == 0).all()
    assert (out["q"] == res["q"].iat[999]).all()
    assert res["bid"].iloc[2000:].notna().any()


def test_shift_moves_both_quotes_before_rounding():
    df = market(400)
    n = len(df)
    off = run(df)
    up = run(df, shift=np.full(n, 0.004))
    # the first decision: same state, quotes moved 0.4 cents then rounded passively
    q = ASQuoter(gamma=0.5, kappa=400.0, sigma=0.01, mode="infinite")
    b, a = q.quotes(df["mid"].iat[0], 0.0, 0.0, 0.0, 0.0)
    want = simulator.quote_on_grid(b + 0.004, a + 0.004, df["best_bid"].iat[0], df["best_ask"].iat[0], 0.01)
    assert (up["bid"].iat[0], up["ask"].iat[0]) == pytest.approx(want)
    assert not off[["bid", "ask"]].equals(up[["bid", "ask"]])


def test_bad_inputs_are_rejected():
    df = market(50)
    with pytest.raises(ValueError, match="shift"):
        run(df, shift=np.full(len(df), np.nan))
    with pytest.raises(ValueError, match="active"):
        run(df, active=np.ones(len(df)))
