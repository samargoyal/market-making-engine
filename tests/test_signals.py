"""Stage 5: the microprice signal, its placebo lag, and the signal in the
simulator (causality, the quotes it produces, coefficient 0 = OFF)."""
import math

import numpy as np
import pandas as pd
import pytest

from mm_engine import simulator, synth
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.calibration import calibrate_kappa
from mm_engine.fill_model import IntensityFill
from mm_engine.schema import FLOW_COLUMNS, MARKET_STATE_COLUMNS
from mm_engine.signals import (
    imbalance,
    lagged_signal,
    microprice,
    microprice_signal,
    signal_asof,
    signal_series,
)

SIM = dict(quote_size=1.0, max_inventory=50, use_signal=False, use_toxicity=False)


def market(n=3000, seed=0):
    return synth.generate(n=n, seed=seed, sigma=0.01, info_strength=0.3, mo_rate=2.0)


def quoter(coef=1.0):
    return ASQuoter(gamma=5.0, kappa=100.0, sigma=0.01, signal_coef=coef)


def run(df, coef=1.0, fill_seed=1, **sim):
    return simulator.run(df, quoter(coef), IntensityFill(A=1.0, kappa=100.0, rng=fill_seed), {**SIM, **sim})


def book(bid, ask, bs, as_):
    return {"best_bid": bid, "best_ask": ask, "bid_sz": bs, "ask_sz": as_, "mid": 0.5 * (bid + ask)}


# --- the signal --------------------------------------------------------------------

def test_microprice_and_imbalance_by_hand():
    # heavy bid: the fair value leans to the ask
    assert microprice(10.00, 10.02, 300, 100) == pytest.approx((10.00 * 100 + 10.02 * 300) / 400)
    assert imbalance(300, 100) == 0.5 and imbalance(100, 300) == -0.5 and imbalance(0, 0) == 0.0
    s = microprice_signal(book(10.00, 10.02, 300, 100))
    assert s == pytest.approx(0.005)  # = half-spread 0.01 x I 0.5
    assert microprice_signal(book(10.00, 10.02, 100, 300)) == pytest.approx(-0.005)
    assert microprice_signal(book(10.00, 10.02, 200, 200)) == 0.0


def test_the_signal_is_half_spread_times_imbalance_and_inside_the_spread():
    df = market()
    s = signal_series(df)
    half = 0.5 * (df["best_ask"] - df["best_bid"]).to_numpy()
    imb = ((df["bid_sz"] - df["ask_sz"]) / (df["bid_sz"] + df["ask_sz"])).to_numpy()
    assert np.allclose(s, half * imb, atol=1e-12)
    assert (np.abs(s) < half).all() and (s != 0).any()


def test_no_information_gives_a_zero_signal():
    for b in (book(10.00, 10.02, 0, 100), book(10.00, 10.02, 100, 0),    # one-sided
              book(10.00, 10.00, 100, 300), book(10.02, 10.00, 100, 300),  # locked, crossed
              book(10.00, 10.02, 0, 0)):
        assert microprice_signal(b) == 0.0
    assert microprice(10.00, 10.02, 0, 100) == pytest.approx(10.01)  # the mid
    assert math.isnan(microprice(math.nan, 10.02, 1, 1))
    df = pd.DataFrame([book(10.00, 10.02, 0, 100), book(10.00, 10.02, 300, 100)])
    assert list(signal_series(df)) == [0.0, pytest.approx(0.005)]


def test_the_threshold_variant_zeroes_small_imbalances():
    assert microprice_signal(book(10.00, 10.02, 125, 75), threshold=0.5) == 0.0    # |I| = 0.25
    assert microprice_signal(book(10.00, 10.02, 300, 100), threshold=0.5) == pytest.approx(0.005)
    df = market()
    s, s_thr = signal_series(df), signal_series(df, threshold=0.5)
    imb = np.abs(((df["bid_sz"] - df["ask_sz"]) / (df["bid_sz"] + df["ask_sz"])).to_numpy())
    assert (s_thr[imb < 0.5] == 0).all() and np.array_equal(s_thr[imb >= 0.5], s[imb >= 0.5])
    with pytest.raises(ValueError):
        signal_series(df, threshold=1.0)


def test_signal_series_matches_the_row_by_row_signal():
    df = market(500)
    rows = [microprice_signal(r) for r in df.to_dict("records")]
    assert np.allclose(signal_series(df), rows, atol=1e-13)


# --- the placebo lag -----------------------------------------------------------------

def test_lagged_signal_reads_the_book_in_effect_lag_before_the_last_seen_event():
    time = np.array([0.0, 1.0, 2.0, 2.0, 5.0, 9.0, 10.0])
    s = np.array([10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0])
    out = lagged_signal(time, s, lag=3.0)
    # step t sees time[t-1]; the book in effect at T is the first row with time > T
    expect = [0.0,                    # step 0: nothing seen
              0.0, 0.0, 0.0, 0.0,     # time[t-1] - 3 < time[0]: no lagged book
              14.0,                   # step 5 saw 5.0 -> T = 2.0 -> row 4 (first time > 2)
              15.0]                   # step 6 saw 9.0 -> T = 6.0 -> row 5 (first time > 6)
    assert list(out) == expect
    assert np.array_equal(out[5:], signal_asof(time, s, time[4:6] - 3.0))
    with pytest.raises(ValueError):
        lagged_signal(time, s, 0.0)


def test_the_lagged_signal_only_ever_reads_earlier_rows():
    df = market()
    time = df["time"].to_numpy(dtype=float)
    s = np.arange(len(df), dtype=float) + 1.0  # the value names its row
    out = lagged_signal(time, s, lag=7.0)
    rows = out[out > 0] - 1.0
    steps = np.flatnonzero(out > 0)
    assert len(steps) and (rows < steps - 1 + 1e-9).all()


# --- in the simulator ------------------------------------------------------------------

def test_signal_off_is_unchanged_and_coefficient_zero_quotes_as_off():
    df = market()
    off = run(df, coef=1.0)
    assert (off["signal"] == 0).all()
    zero = run(df, coef=0.0, use_signal=True)
    cols = [c for c in off.columns if c != "signal"]
    pd.testing.assert_frame_equal(zero[cols], off[cols])
    assert np.allclose(zero["signal"], signal_series(df))


def test_the_quotes_centre_on_mid_minus_skew_plus_coef_times_signal():
    df = market()
    for coef in (0.5, 1.0):
        res = run(df, coef=coef, use_signal=True)
        q_before = np.concatenate(([0.0], res["q"].to_numpy()[:-1]))
        both = res["bid"].notna() & res["ask"].notna()
        centre = 0.5 * (res["bid"] + res["ask"])
        qt = quoter(coef)
        expect = [qt.reservation_price(m, q, 0.0, s)
                  for m, q, s in zip(df["mid"], q_before, signal_series(df))]
        assert np.allclose(centre[both], np.array(expect)[both], atol=1e-12)
        assert np.allclose(res["signal"], signal_series(df))


@pytest.mark.parametrize("sim", [dict(), dict(signal_lag=50.0), dict(signal_threshold=0.5)],
                         ids=["primary", "placebo", "threshold"])
def test_corrupting_the_future_and_the_steps_own_flows_does_not_change_its_quotes(sim):
    df = market(2000)
    t0 = 1200
    dirty = df.copy()
    future = dirty.index > t0
    for col in ("mid", "best_bid", "best_ask"):
        dirty.loc[future, col] += 5.0
    for col in ("bid_sz", "ask_sz", *FLOW_COLUMNS):
        dirty.loc[future, col] = dirty.loc[future, col] * 7.0 + 3.0
    for col in FLOW_COLUMNS:  # step t0's own flows: the future at its decision
        dirty.loc[t0, col] = dirty.loc[t0, col] * 5.0 + 2.0
    clean_res = run(df, use_signal=True, **sim)
    dirty_res = run(dirty, use_signal=True, **sim)
    pd.testing.assert_frame_equal(clean_res.iloc[:t0], dirty_res.iloc[:t0])
    for col in ("bid", "ask", "signal"):
        assert clean_res[col].iloc[t0] == dirty_res[col].iloc[t0] or (
            math.isnan(clean_res[col].iloc[t0]) and math.isnan(dirty_res[col].iloc[t0]))
    assert not clean_res.iloc[t0 + 1:].equals(dirty_res.iloc[t0 + 1:])


def test_the_placebo_quotes_unskewed_until_it_has_a_lagged_book():
    df = market()
    lag = 100.0
    res = run(df, use_signal=True, signal_lag=lag)
    time = df["time"].to_numpy()
    early = np.concatenate(([True], time[:-1] - lag < time[0]))
    assert (res["signal"][early] == 0).all() and (res["signal"][~early] != 0).any()


class NoFills:
    def fills(self, state, bid, ask, size, frozen=False):
        return 0.0, 0.0


def _one_tick_day():
    rows = []
    for bs, as_ in ((300, 100), (100, 300), (200, 200), (300, 100)):
        rows.append({"time": float(len(rows)), "mid": 10.005, "best_bid": 10.00, "best_ask": 10.01,
                     "bid_sz": float(bs), "ask_sz": float(as_), **{c: 0.0 for c in FLOW_COLUMNS}})
    return pd.DataFrame(rows, columns=list(MARKET_STATE_COLUMNS))


@pytest.mark.parametrize("coef", [0.5, 1.0, 1.5])
def test_on_a_one_tick_stock_any_coefficient_backs_off_the_side_the_signal_is_against(coef):
    df = _one_tick_day()
    sigma, tau, gamma = 0.01, 1.0, 0.1
    kappa = calibrate_kappa(0.005, gamma, sigma, tau)  # quotes at the touch (half a tick)
    q = ASQuoter(gamma=gamma, kappa=kappa, sigma=sigma, horizon=tau, signal_coef=coef)
    res = simulator.run(df, q, NoFills(), {**SIM, "use_signal": True, "tick_size": 0.01})
    assert list(res["bid"].round(2)) == [10.00, 9.99, 10.00, 10.00]
    assert list(res["ask"].round(2)) == [10.02, 10.01, 10.01, 10.02]
    off = simulator.run(df, q, NoFills(), {**SIM, "tick_size": 0.01})
    assert list(off["bid"].round(2)) == [10.00] * 4 and list(off["ask"].round(2)) == [10.01] * 4


def test_bad_signal_settings_are_rejected():
    df = market(200)
    with pytest.raises(ValueError):
        run(df, use_signal=True, signal_lag=-1.0)
    with pytest.raises(ValueError):
        run(df, use_signal=True, signal_threshold=1.5)
