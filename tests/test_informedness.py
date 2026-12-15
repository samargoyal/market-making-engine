"""The informedness map (docs/02): descriptive functions."""
import math

import numpy as np
import pytest

from mm_engine import informedness as inf
from mm_engine.adverse_selection import ToxicityEstimator


def frame():
    # rows: time, mid (pre-state), sizes; executions on rows 1-2 (one buy sweep) and 4 (a sell)
    time = np.array([10.0, 11.0, 11.0, 12.0, 13.0, 20.0, 80.0])
    mid = np.array([100.0, 100.0, 100.01, 100.02, 100.03, 100.05, 99.9])
    bid_sz = np.array([300.0, 300, 300, 300, 200, 200, 200])
    ask_sz = np.array([200.0, 200, 100, 400, 400, 400, 400])
    buy = np.array([0.0, 200, 50, 0, 0, 0, 0])
    sell = np.array([0.0, 0, 0, 0, 150, 0, 0])
    visible = np.array([True, True, False, True, True, True, True])
    return time, mid, bid_sz, ask_sz, buy, sell, visible


def test_orders_merge_a_sweep_and_record_the_pre_trade_state():
    time, mid, bid_sz, ask_sz, buy, sell, visible = frame()
    o = inf.market_orders(time, mid, bid_sz, ask_sz, buy, sell, visible)
    assert o["row"].tolist() == [1, 4] and o["sign"].tolist() == [1.0, -1.0]
    assert o["size"].tolist() == [250.0, 150.0] and o["visible_size"].tolist() == [200.0, 150.0]
    assert o["mid0"].tolist() == [100.0, 100.03] and o["depth"].tolist() == [200.0, 200.0]
    assert inf.sweep_bucket(o["visible_size"], o["depth"]).tolist() == [1, 0]  # 200 >= 200; 150 < 200


def test_markout_sign_and_horizon():
    time, mid, bid_sz, ask_sz, buy, sell, visible = frame()
    o = inf.market_orders(time, mid, bid_sz, ask_sz, buy, sell, visible)
    m = inf.markouts(time, mid, o["time"], o["sign"], o["mid0"], horizons=(1.0, 5.0, 60.0))
    # buy at t=11: mid after events <= 12 is the pre-state of row 4 (100.03); <= 16: row 5 (100.05)
    assert m[0, 0] == pytest.approx(1e4 * 0.03 / 100.0)
    assert m[0, 1] == pytest.approx(1e4 * 0.05 / 100.0)
    assert m[0, 2] == pytest.approx(1e4 * (99.9 - 100.0) / 100.0)  # <= 71: row 6
    # sell at t=13: +1 s -> 14 -> row 5 (100.05): a sell followed by a rise is negative
    assert m[1, 0] == pytest.approx(-1e4 * 0.02 / 100.03)
    assert m[1, 2] == pytest.approx(-1e4 * (99.9 - 100.03) / 100.03)  # <= 73: row 6
    late = inf.markouts(time, mid, o["time"], o["sign"], o["mid0"], horizons=(70.0,))
    assert math.isnan(late[0, 0]) and math.isnan(late[1, 0])  # 81 and 83: past the last row (80)
    on = inf.markouts(time, mid, o["time"], o["sign"], o["mid0"], horizons=(68.9,))
    assert on[0, 0] == pytest.approx(1e4 * (99.9 - 100.0) / 100.0)  # 79.9: still known


def test_index_move_uses_only_events_strictly_before():
    tm = np.array([0.0, 4.0, 10.0, 10.0, 12.0])
    m = np.array([50.0, 50.0, 50.5, 51.0, 52.0])
    # at t = 10: state before 10 is the pre-state of the first row at >= 10 (row 2: 50.5);
    # at t - 5 = 5: first row >= 5 is row 2 as well -> no move
    assert inf.mid_before(tm, m, np.array([10.0, 5.0])).tolist() == [50.5, 50.5]
    move = inf.index_move([(tm, m)], np.array([10.0, 12.0]), seconds=5.0)
    assert move[0] == 0.0
    assert move[1] == pytest.approx(math.log(52.0) - math.log(50.5))  # rows at 10 (both) before 12
    # nothing at or after the trade's own time enters: changing row 4 (t = 12) leaves t = 12 unchanged
    m2 = m.copy()
    m2[4] = 99.0
    assert inf.index_move([(tm, m2)], np.array([12.0]), 5.0)[0] == pytest.approx(math.log(99.0 / 50.5))
    assert inf.index_bucket(np.array([1.0, 1.0, -1.0, 1.0]),
                            np.array([0.01, -0.01, -0.01, np.nan])).tolist() == [0, 1, 0, -1]
    assert inf.index_bucket(np.array([1.0]), np.array([0.0])).tolist() == [2]


def test_vpin_percentile_equals_the_stage4_tracker():
    rng = np.random.default_rng(0)
    n = 3000
    vol = rng.random(n) < 0.4
    buy = np.where(vol & (rng.random(n) < 0.5), rng.integers(1, 500, n), 0).astype(float)
    sell = np.where(vol & (buy == 0), rng.integers(1, 500, n), 0).astype(float)
    rows = np.flatnonzero((buy > 0) | (sell > 0))[::7]
    pct, warm = inf.vpin_before(buy, sell, rows, window=50, min_values=200)
    for k, r in enumerate(rows):
        est = ToxicityEstimator(window=50, min_values=200)
        for i in range(r):
            est.update(buy[i], sell[i])
        assert pct[k] == est.percentile and warm[k] == (est.n_values < 200)
    assert warm.any() and (~warm).any()
    b = inf.vpin_bucket(np.array([0.1, 0.5, 0.95, 0.99]), np.array([False, False, False, True]))
    assert b.tolist() == [0, 1, 2, 3]


def test_buckets():
    assert inf.size_bucket([1999.0, 2000.0, 49_999.0, 50_000.0]).tolist() == [0, 1, 2, 3]
    assert inf.time_bucket([34_300.0, 36_000.0, 55_799.0, 55_800.0]).tolist() == [0, 1, 1, 2]
    assert inf.odd_lot_bucket([99.0, 100.0]).tolist() == [0, 1]
    marks = np.array([[1.0, 2.0], [3.0, np.nan], [5.0, 6.0]])
    s = inf.bucket_stats(marks, np.array([1.0, 1.0, 3.0]), np.array([0, 0, 1]), 2)
    assert s["n"] == [[2, 1], [1, 1]] and s["mean"][0] == [2.0, 2.0] and s["vw_mean"][1] == [5.0, 6.0]


def test_kyle_lambda_recovers_a_planted_slope():
    rng = np.random.default_rng(1)
    start, end, dt = 0.0, 5000.0, 5.0
    k = np.arange(1, int(end / dt) + 1)
    flow = rng.normal(0, 2e5, k.size)  # signed $ per interval
    lam = 0.8  # bps per $100k
    ret_bps = lam * flow / 1e5 + rng.normal(0, 0.5, k.size)
    mid_edges = 100 * np.exp(np.concatenate(([0.0], np.cumsum(ret_bps))) / 1e4)
    # one order in the middle of each interval; the mid changes only at the edges
    t_orders = (k - 0.5) * dt
    time = np.concatenate(([0.0], k * dt))
    mid = np.concatenate(([mid_edges[0]], mid_edges[:-1]))  # pre-state of the row at edge k is the old mid
    time, mid = np.append(time, end + 1.0), np.append(mid, mid_edges[-1])
    r = inf.kyle_lambda(time, mid, t_orders, flow, start, end, dt)
    assert r["slope"] == pytest.approx(lam, abs=4 * r["se"]) and r["n"] == k.size


def test_period_counts():
    B, S = inf.period_counts(np.array([0.0, 899.0, 900.0, 1800.0]), np.array([1.0, -1.0, 1.0, 1.0]),
                             0.0, 1800.0, 900.0)
    assert B.tolist() == [1.0, 2.0] and S.tolist() == [1.0, 0.0]


def test_pin_likelihood_is_ekop_and_the_fit_recovers_planted_parameters():
    from scipy.stats import poisson

    B, S = np.array([3.0, 10.0, 0.0]), np.array([7.0, 2.0, 4.0])
    a, d, mu, eb, es = 0.4, 0.3, 6.0, 4.0, 3.0
    naive = sum(math.log((1 - a) * poisson.pmf(b, eb) * poisson.pmf(s, es)
                         + a * d * poisson.pmf(b, eb) * poisson.pmf(s, mu + es)
                         + a * (1 - d) * poisson.pmf(b, mu + eb) * poisson.pmf(s, es))
                + math.lgamma(b + 1) + math.lgamma(s + 1) for b, s in zip(B, S))
    assert inf.pin_loglik(a, d, mu, eb, es, B, S) == pytest.approx(naive, rel=1e-10)
    rng = np.random.default_rng(2)
    n, a, d, mu, eb, es = 2000, 0.35, 0.4, 300.0, 400.0, 350.0
    event = rng.random(n) < a
    bad = rng.random(n) < d
    B = rng.poisson(eb + mu * (event & ~bad))
    S = rng.poisson(es + mu * (event & bad))
    r = inf.fit_pin(B, S)
    assert r["alpha"] == pytest.approx(a, abs=0.05) and r["delta"] == pytest.approx(d, abs=0.06)
    assert r["mu"] == pytest.approx(mu, rel=0.05) and r["pin"] == pytest.approx(a * mu / (a * mu + eb + es), abs=0.02)
    assert not r["boundary"]


def test_bootstrap_p_and_benjamini_hochberg():
    assert inf.bootstrap_p(np.ones(1999)) == pytest.approx(2 / 2000)
    assert inf.bootstrap_p(np.r_[-np.ones(1000), np.ones(1000)]) == 1.0
    p = np.array([0.001, 0.008, 0.039, 0.041, 0.042, 0.06, 0.074, 0.205, np.nan])
    # m = 8 tested: thresholds 0.05 k / 8; the largest k with p_(k) <= threshold is k = 2 (0.008 <= 0.0125)
    assert inf.benjamini_hochberg(p).tolist() == [True, True] + [False] * 7
    assert inf.benjamini_hochberg(np.array([0.01, 0.02, 0.03])).all()  # step-up: all pass at k = 3


def test_cluster_bootstrap_matches_the_universe_report():
    import importlib.util
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts" / "robustness"))
    spec = importlib.util.spec_from_file_location("universe_report", root / "scripts" / "robustness" / "universe_report.py")
    ur = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ur)
    rng = np.random.default_rng(4)
    syms = [f"S{i % 9}" for i in range(40)]
    vals = rng.normal(0.3, 1.0, 40)
    a = inf.cluster_bootstrap(syms, vals)
    b = ur.cluster_bootstrap([{"symbol": s, "v": v} for s, v in zip(syms, vals)], "v")
    assert a["mean"] == pytest.approx(b["mean"]) and a["ci"] == pytest.approx(b["ci"])
    assert 0.0 < a["p"] <= 1.0


def test_spearman_cluster():
    rng = np.random.default_rng(5)
    syms = [f"S{i % 12}" for i in range(60)]
    x = rng.normal(size=60)
    r = inf.spearman_cluster(syms, x, 2 * x + rng.normal(0, 0.1, 60), reps=200)
    assert r["rho"] > 0.9 and r["ci"][0] > 0.5 and r["n_stocks"] == 12


def test_pin_objective_is_invalid_outside_the_parameter_space_instead_of_raising():
    B, S = np.array([30.0, 5.0, 12.0]), np.array([4.0, 28.0, 11.0])
    z = np.array([0.0, 0.0, math.log(10.0), math.log(8.0), math.log(9.0)])
    assert inf.pin_nll(z, B, S) == pytest.approx(-inf.pin_loglik(0.5, 0.5, 10.0, 8.0, 9.0, B, S))
    for bad in ([0.0, 0.0, 800.0, 0.0, 0.0],      # mu overflows
                [0.0, 0.0, 0.0, -800.0, 0.0],     # eps_b underflows to 0: log(0)
                [800.0, 0.0, 0.0, 0.0, 0.0]):     # alpha rounds to 1
        assert inf.pin_nll(np.array(bad), B, S) == inf.PIN_INVALID


def test_pin_refit_check_finds_a_fit_at_its_optimum_and_one_that_is_not():
    rng = np.random.default_rng(3)
    n, a, d, mu, eb, es = 26, 0.3, 0.5, 2000.0, 3000.0, 2800.0   # a day's 15-minute periods, large counts
    event, bad = rng.random(n) < a, rng.random(n) < d
    B = rng.poisson(eb + mu * (event & ~bad))
    S = rng.poisson(es + mu * (event & bad))
    fit = inf.fit_pin(B, S)
    chk = inf.pin_refit_check(B, S, fit)
    assert abs(chk["d_pin"]) < 1e-3 and chk["d_loglik"] < 1e-2
    off = {**fit, "mu": fit["mu"] * 1.5}                            # not an optimum: the restart improves on it
    off["loglik"] = inf.pin_loglik(off["alpha"], off["delta"], off["mu"], off["eps_b"], off["eps_s"], B, S)
    assert inf.pin_refit_check(B, S, off)["d_loglik"] > 1.0
    assert math.isnan(inf.pin_refit_check(B, S, {"pin": math.nan})["d_pin"])
