"""mm_engine/hawkes.py and mm_engine/stay_out.py: Stage 8b's two stay-out
conditions (docs/02, "Stage 8b"): the Hawkes likelihood and fit, the
top-10%-so-far trigger, the book-shock condition, and no look-ahead."""
import math

import numpy as np
import pandas as pd
import pytest

from mm_engine import hawkes as H
from mm_engine import stay_out as S


def direct_R(t, beta):
    return np.array([np.sum(np.exp(-beta * (t[i] - t[:i]))) for i in range(len(t))])


@pytest.mark.parametrize("beta", [0.3, 20.0, 5000.0])
def test_excitation_equals_the_double_sum_across_segments(beta):
    rng = np.random.default_rng(0)
    t = np.sort(rng.uniform(0, 100, 300))
    np.testing.assert_allclose(H.excitation(t, beta), direct_R(t, beta), rtol=1e-9, atol=1e-300)
    assert H.excitation(t[:1], beta).tolist() == [0.0]


def test_loglik_equals_a_direct_computation():
    t = np.array([0.4, 0.9, 1.0, 2.5, 4.0, 4.05])
    mu, alpha, beta, T0, T1 = 0.7, 0.4, 3.0, 0.0, 5.0
    lam = mu + alpha * beta * direct_R(t, beta)
    want = np.sum(np.log(lam)) - mu * (T1 - T0) - alpha * np.sum(1 - np.exp(-beta * (T1 - t)))
    assert H.loglik(mu, alpha, beta, t, T0, T1) == pytest.approx(want, rel=1e-12)


def test_the_fit_recovers_the_branching_ratio_of_a_simulated_path():
    t = H.simulate(0.5, 0.6, 2.0, 20000.0, np.random.default_rng(1))
    assert t.size == pytest.approx(0.5 * 20000 / (1 - 0.6), rel=0.1)
    f = H.fit(t, 0.0, 20000.0)
    assert f["converged"] and abs(f["alpha"] - 0.6) < 0.05 and f["beta"] == pytest.approx(2.0, rel=0.25)


def test_a_poisson_path_gives_a_branching_ratio_near_zero():
    t = H.simulate(2.0, 0.0, 1.0, 5000.0, np.random.default_rng(2))
    f = H.fit(t, 0.0, 5000.0)
    assert f["converged"] and f["alpha"] < 0.05 and f["mu"] == pytest.approx(2.0, rel=0.1)


def test_too_few_events_give_nan():
    t = np.linspace(1, 299, H.MIN_EVENTS - 1)
    f = H.fit(t, 0.0, 300.0)
    assert not f["converged"] and math.isnan(f["alpha"]) and f["n"] == H.MIN_EVENTS - 1
    assert not H.fit(np.linspace(1, 299, 80), 0.0, 300.0)["n"] == 0
    # events outside (T0, T1] are not used
    assert H.fit(np.linspace(-500, 0, 400), 0.0, 300.0)["n"] == 0


def test_trigger_is_the_days_top_ten_percent_so_far_with_thirty_earlier_fits():
    alpha = np.concatenate((np.linspace(0.1, 0.4, 30), [0.45, 0.2, np.nan, 0.5]))
    trig = S.hawkes_trigger(alpha)
    assert not trig[:30].any()              # fewer than 30 earlier finite fits
    assert trig[30]                         # 0.45: at or above the 90th percentile of the 31 so far
    assert not trig[31] and not trig[32]    # 0.2: below; NaN never triggers
    assert trig[33]                         # the NaN did not count as a fit
    # the 30 earlier fits must be finite
    assert not S.hawkes_trigger(np.concatenate((np.full(29, np.nan), np.linspace(0.1, 0.4, 29), [0.9])))[-1]
    assert S.hawkes_trigger(np.concatenate((np.full(29, np.nan), np.linspace(0.1, 0.4, 30), [0.9])))[-1]


def test_latest_reads_the_last_fit_at_or_before_the_decision():
    times = np.array([600.0, 660.0, 720.0])
    flags = np.array([False, True, False])
    at = np.array([-np.inf, 599.0, 600.0, 659.9, 660.0, 719.0, 800.0])
    assert S.latest(at, times, flags).tolist() == [False, False, False, False, True, True, False]
    assert S.fit_times(9.5 * 3600 + 12.3, 9.5 * 3600 + 400)[0] == 9 * 3600 + 35 * 60


def test_shock_thresholds_trailing_median_and_empty_side():
    n = 400
    clock = np.arange(n, dtype=float)
    spread, depth, valid = np.ones(n), np.full(n, 100.0), np.ones(n, bool)
    spread[300], spread[301] = 2.0, 1.9          # 2 x the median: a shock; 1.9 x: not
    depth[310], depth[311] = 50.0, 51.0          # 0.5 x: a shock; 0.51 x: not
    spread[100] = 50.0                           # too little history: no median, no shock
    valid[350] = False                           # an empty side is a shock
    sh = S.shock_seconds(clock, spread, depth, valid)
    assert np.flatnonzero(sh).tolist() == [300, 310, 350]
    # the median excludes the current second: a long run of 2-tick seconds keeps shocking
    # until the trailing median itself moves
    spread2 = np.ones(1000)
    spread2[300:] = 2.0
    sh2 = S.shock_seconds(np.arange(1000.0), spread2, np.full(1000, 100.0), np.ones(1000, bool))
    assert sh2[300] and sh2[449] and not sh2[451]


def test_shock_out_waits_thirty_seconds_after_the_last_shocked_second():
    clock = np.arange(2000.0)
    last = np.where(clock >= 1000, 1000.0, np.nan)
    sc = {"clock": clock, "last_shock": last}
    at = np.array([999.5, 1000.0, 1000.5, 1030.0, 1030.5, -np.inf])
    assert S.shock_out(at, sc).tolist() == [False, True, True, True, False, False]


def frame(seed=0, start=9.5 * 3600, end=10.5 * 3600):
    """A frame with market orders in bursts and a few shocked moments."""
    rng = np.random.default_rng(seed)
    t = np.sort(np.concatenate((H.simulate(0.4, 0.5, 1.0, end - start, rng) + start,
                                rng.uniform(start, end, 4000))))
    n = len(t)
    mid = 50 + np.cumsum(rng.normal(0, 0.002, n))
    df = pd.DataFrame({"time": t, "mid": mid, "best_bid": mid - 0.005, "best_ask": mid + 0.005,
                       "bid_sz": rng.integers(100, 900, n).astype(float),
                       "ask_sz": rng.integers(100, 900, n).astype(float),
                       "mo_buy_vol": 0.0, "mo_sell_vol": 0.0})
    mo = rng.uniform(size=n) < 0.5
    df.loc[mo, "mo_buy_vol"] = 100.0
    wide = rng.uniform(size=n) < 0.002
    df.loc[wide, "best_ask"] += 0.03
    return df


def test_no_look_ahead_in_either_condition():
    df = frame()
    T = np.array([10 * 3600 + 5 * 60 + 0.3, 10 * 3600 + 17 * 60 + 41.0])
    base = S.StayOut(df)
    want = {m: base.out(T, m) for m in ("hawkes", "shock", "both")}
    assert base.summary()["fits"] > 50 and base.summary()["nan_share"] < 1
    for t_cut in T:
        idx = np.searchsorted(df.time.to_numpy(), t_cut, side="right")   # the row in effect at t_cut
        later = df.copy()
        later.loc[idx + 1:, "mo_buy_vol"] = 0.0
        later.loc[idx + 1:, "mo_sell_vol"] = 500.0
        later.loc[idx + 1:, "best_ask"] += 0.10
        later.loc[idx + 1:, "bid_sz"] = 1.0
        so = S.StayOut(later)
        k = T <= t_cut
        for m, w in want.items():
            np.testing.assert_array_equal(so.out(T[k], m), w[k])
    assert not base.out(T, "none").any()
    with pytest.raises(ValueError):
        base.out(T, "all")
