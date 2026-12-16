"""The cross-entropy policy-search maker (docs/02, item 3): the linear policy at
theta_AS equals the calibrated A-S quotes (formula and simulator); features
from row t's book only, and the placebo's lagged imbalance before t; the CEM
update on hand-made rewards (elite mean and sd, the floor, ties, seeded
draws); a toy search moves toward a known optimum; PnL reconciles and the
cap holds. The runner's pass rule and outcomes.
"""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mm_engine import cem as K
from mm_engine import simulator, synth
from mm_engine.attribution import attribute, reconciles
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.calibration import calibrate_gamma, calibrate_kappa
from mm_engine.fill_model import QueueCarryFill

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "robustness"))
import cem_maker as R  # noqa: E402

TICK = 0.01
SIM = dict(quote_size=1.0, max_inventory=6, use_signal=False, use_toxicity=False,
           tick_size=TICK, freeze_within_timestamp=True)


def calibrated(h=0.005, cap=6.0, S=1.0, sigma=0.01, tau=9.0):
    gamma = calibrate_gamma(S * 2.0 * h, 0.5 * cap, sigma, tau)
    kappa = calibrate_kappa(h, gamma, sigma, tau)
    return ASQuoter(gamma=gamma, kappa=kappa, sigma=sigma, horizon=tau, mode="infinite", min_half_spread=0.0)


def market(n=3000, seed=0):
    df = synth.generate(n=n, seed=seed, sigma=0.01, info_strength=0.3, mo_rate=2.0)
    df["time"] = np.floor(np.arange(n) / 2.0)
    return df


# --- the policy ----------------------------------------------------------------------

@pytest.mark.parametrize("S", [0.5, 1.0, 2.0])
def test_theta_as_equals_the_calibrated_as_quotes(S):
    h, cap = 0.005, 6.0
    quoter = calibrated(h, cap, S)
    theta = K.theta_as(S)
    for mid in (99.995, 100.0, 100.013):
        for q in (-6.0, -2.0, 0.0, 1.0, 5.0):
            for imb in (-0.9, 0.0, 0.5):
                got = K.policy_quotes(theta, mid, h, q / cap, imb)
                np.testing.assert_allclose(got, quoter.quotes(mid, q, 0.0), rtol=0, atol=1e-10)


def test_theta_as_reproduces_the_as_run_in_the_simulator():
    df = market(4000, 1)
    quoter = calibrated(0.005, 6.0, 1.0)
    off = simulator.run(df, quoter, QueueCarryFill(flows_observed=False), SIM)
    pol = simulator.run(df, K.LinearPolicy(K.theta_as(1.0), 0.005, 6.0), QueueCarryFill(flows_observed=False), SIM)
    assert R.quotes_differ(off, pol) == 0
    pd.testing.assert_frame_equal(off, pol)


def test_the_policy_terms():
    th = np.array([0.2, -1.0, 0.5, 0.3, 1.0, -0.4])
    bid, ask = K.policy_quotes(th, 100.0, 0.01, 0.5, -0.5)
    c = 0.01 * (0.2 - 0.5 - 0.25)
    w = 0.01 * (1 + 0.3 + 0.5 - 0.2)
    assert (bid, ask) == pytest.approx((100.0 + c - w, 100.0 + c + w))
    bid, ask = K.policy_quotes([0, 0, 0, -3.0, 0, 0], 100.0, 0.01, 0.0, 0.0)  # half-width floored at 0
    assert bid == ask == pytest.approx(100.0)
    with pytest.raises(ValueError):
        K.LinearPolicy(np.zeros(5), 0.01, 6.0)
    with pytest.raises(ValueError):
        K.LinearPolicy(np.zeros(6), 0.0, 6.0)


def test_touch_imbalance_and_invalid_books():
    assert K.touch_imbalance(100.0, 100.01, 9.0, 1.0) == pytest.approx(0.8)
    assert K.touch_imbalance(100.0, 100.01, 0.0, 1.0) == 0.0
    assert K.touch_imbalance(100.0, 100.0, 5.0, 1.0) == 0.0  # locked
    assert K.touch_imbalance(math.nan, 100.01, 5.0, 1.0) == 0.0
    df = pd.DataFrame({"best_bid": [1.0, 1.0, 1.0], "best_ask": [1.01, 1.0, 1.01],
                       "bid_sz": [3.0, 3.0, 0.0], "ask_sz": [1.0, 1.0, 2.0]})
    np.testing.assert_allclose(K.imbalance_series(df), [0.5, 0.0, 0.0])


def test_features_use_the_book_handed_over_only():
    pol = K.LinearPolicy([0.0, -4.0, 1.0, 0.0, 0.0, 0.5], 0.01, 6.0)
    book = {"mid": 100.005, "best_bid": 100.0, "best_ask": 100.01, "bid_sz": 9.0, "ask_sz": 1.0}
    a = pol.quotes_for_book(book, 2.0, 5.0)
    assert a == pytest.approx(K.policy_quotes(pol.theta, 100.005, 0.01, 2.0 / 6.0, 0.8))
    assert pol.quotes_for_book(book, 2.0, 1e9) == a  # the clock does not enter without the placebo


def test_the_placebo_reads_the_book_ten_minutes_before_and_nothing_earlier():
    df = market(4000, 2)
    df["time"] = np.floor(np.arange(len(df)) / 2.0) * 0.5  # 1,000 s
    rng = np.random.default_rng(3)
    df["bid_sz"] = rng.integers(1, 20, len(df)).astype(float)
    lag = K.LaggedImbalance(df)
    time, imb = df["time"].to_numpy(), K.imbalance_series(df)
    for t in range(1, len(df), 97):
        seen = time[t - 1]
        if seen - 600.0 < time[0]:
            assert lag(seen) == 0.0
            continue
        r = int(np.searchsorted(time, seen - 600.0, side="right"))
        assert r < t and lag(seen) == imb[r]
    assert lag(-math.inf) == 0.0
    # no look-ahead: a different future leaves the lagged values unchanged
    bad = df.copy()
    bad.loc[3000:, "bid_sz"] = 1.0
    lag2 = K.LaggedImbalance(bad)
    for seen in time[1:3000:50]:
        assert lag(seen) == lag2(seen)


# --- the cross-entropy method ---------------------------------------------------------

def test_update_takes_the_elite_mean_and_floored_sd():
    c = np.array([[0.0, 0.0], [1.0, 2.0], [3.0, 2.0], [5.0, 5.0], [9.0, 9.0]])
    r = np.array([1.0, 4.0, 3.0, math.nan, 2.0])
    mean, sd = K.update(c, r, elite=2, floor=0.05)
    np.testing.assert_allclose(mean, [2.0, 2.0])  # rows 1 and 2
    np.testing.assert_allclose(sd, [1.0, 0.05])  # second coordinate: sd 0, floored
    # ties by draw order; NaN ranks last
    mean, _ = K.update(c, np.array([1.0, 1.0, 1.0, 1.0, math.nan]), elite=1)
    np.testing.assert_allclose(mean, c[0])
    mean, _ = K.update(c, r, elite=5)
    np.testing.assert_allclose(mean, c.mean(axis=0))
    with pytest.raises(ValueError):
        K.update(c, r, elite=0)


def test_draws_are_seeded_and_scaled():
    a = K.sample(np.random.default_rng(0), [1.0, 2.0], [0.5, 0.0], 1000)
    b = K.sample(np.random.default_rng(0), [1.0, 2.0], [0.5, 0.0], 1000)
    np.testing.assert_array_equal(a, b)
    assert a[:, 0].std() == pytest.approx(0.5, rel=0.1) and (a[:, 1] == 2.0).all()


def test_a_toy_search_moves_toward_the_optimum():
    target = np.array([0.3, -1.0, 0.2, 0.1, -0.2, 0.0])
    start = K.theta_as(0.25)
    seen = []
    res = K.search(lambda c: -((c - target) ** 2).sum(axis=1), start, log=seen.append)
    assert len(res["history"]) == K.ITERATIONS == len(seen)
    assert np.abs(res["mean"] - target).max() < 0.15
    assert np.linalg.norm(res["mean"] - target) < 0.5 * np.linalg.norm(start - target)
    again = K.search(lambda c: -((c - target) ** 2).sum(axis=1), start)
    np.testing.assert_array_equal(res["mean"], again["mean"])  # seed 0: reproducible
    with pytest.raises(ValueError):
        K.search(lambda c: np.zeros(3), start)


@pytest.mark.parametrize("seed", [0, 1])
def test_pnl_reconciles_and_the_cap_holds(seed):
    df = market(4000, seed)
    rng = np.random.default_rng(seed)
    for placebo in (False, True):
        theta = K.theta_as(1.0) + rng.normal(0, 0.5, 6)
        pol = K.LinearPolicy(theta, 0.005, 6.0, K.LaggedImbalance(df) if placebo else None)
        res = simulator.run(df, pol, QueueCarryFill(flows_observed=False), SIM)
        assert reconciles(attribute(res))
        assert np.abs(res["q"].to_numpy()).max() <= 6


# --- the runner -----------------------------------------------------------------------

def fake_rows(d_off, d_placebo, n_stocks=6):
    rows = []
    for s in range(n_stocks):
        r = {"symbol": f"S{s}", "date": "2025-12-08", "stress": False, "tick_type": "large-tick"}
        base = {k: 1.0 for k in R.KEYS}
        r["off"] = {**base, "pnl_net": -100.0}
        r["placebo"] = {**base, "pnl_net": -100.0 + d_off - d_placebo}
        r["cem"] = {**base, "pnl_net": -100.0 + d_off + 5.0 * s}
        rows.append(r)
    return rows


def test_pass_rule_and_outcomes():
    main = [R.flat(r) for r in fake_rows(200.0, 150.0)]
    pr = R.pass_rule(main, 500, 0, 0.95)
    assert pr["a"]["passes"] and pr["b"]["passes"] and pr["outcome"] == "PASSES"
    assert pr["a"]["p_one_sided"] < 0.01
    main = [R.flat(r) for r in fake_rows(200.0, -10.0)]
    pr = R.pass_rule(main, 500, 0, 0.95)
    assert pr["a"]["passes"] and not pr["b"]["passes"]
    assert pr["outcome"] == "the learned policy beats A–S, but not through the imbalance"
    assert R.outcome(False, False) == "no evidence"


def test_secondary_bps_is_the_mean_paired_difference():
    """The secondary metric: CEM − OFF and CEM − placebo of net PnL per
    traded notional, the mean of the per-stock-day differences."""
    rows = fake_rows(200.0, 150.0)
    for s, r in enumerate(rows):
        r["off"]["pnl_bps_of_notional"] = -1.0
        r["placebo"]["pnl_bps_of_notional"] = -0.5
        r["cem"]["pnl_bps_of_notional"] = -1.0 + 0.1 * s
    main = [R.flat(r) for r in rows]
    sec = R.secondary_bps(main, 200, 0, 0.95)
    n = len(rows)
    assert sec["a"]["mean"] == pytest.approx(np.mean([0.1 * s for s in range(n)]))
    assert sec["b"]["mean"] == pytest.approx(np.mean([-0.5 + 0.1 * s for s in range(n)]))
    assert sec["a"]["ci"][0] <= sec["a"]["mean"] <= sec["a"]["ci"][1]


def test_quotes_differ_counts_steps_nan_aware():
    a = pd.DataFrame({"bid": [1.0, math.nan, 2.0], "ask": [3.0, 3.0, math.nan]})
    b = pd.DataFrame({"bid": [1.0, math.nan, 2.01], "ask": [3.0, math.nan, math.nan]})
    assert R.quotes_differ(a, b) == 2


def test_runner_per_stock_on_an_order_level_day():
    """OFF, CEM and the placebo end to end with order-mode queue fills."""
    from order_book_fixture import random_order_day

    import common as C
    from mm_engine import lob
    from mm_engine.config import load_config

    day = random_order_day(4, n_messages=1500)
    messages = pd.DataFrame(day.messages, columns=list(lob.MESSAGE_COLUMNS)).astype(
        {c: "int64" for c in lob.MESSAGE_COLUMNS[1:]})
    book = np.asarray(day.rows, dtype=np.int64)
    frame = lob.market_state_from_lobster(messages, pd.DataFrame(book[:, :4], columns=list(lob.BOOK_L1_COLUMNS)))
    flow = lob.order_flow_from_lobster(messages, book)
    cfg = load_config(Path(__file__).resolve().parents[1] / "config.yaml.example")
    cfg["eval"]["markout_horizon"] = 5.0
    cfg["robustness"].update({"block_seconds": 10, "bootstrap_reps": 50, "bootstrap_seed": 0, "ci_level": 0.95})
    sim = {**SIM, "quote_size": 100.0, "max_inventory": 600.0}
    st = C.Stock("XMPL", "2019-07-30", frame, flow, TICK,
                 {"quote_size": 100.0, "max_inventory": 600.0, "open_mid": float(frame["mid"].iloc[0])},
                 9.0, {"target_half_spread": 0.005}, cfg, sim)
    out = R.per_stock(st, cfg, theta=K.theta_as(1.0) + np.array([0.1, 0.0, 0.5, 0.2, 0.0, -0.3]))
    for name in R.RUNS:
        assert out[name]["reconciled"] and out[name]["cap_holds"]
        assert out[name]["n_fills"] > 0
    assert out["cem"]["pnl_net"] != out["off"]["pnl_net"]
    r = {"symbol": "XMPL", "stress": False, "date": "2019-07-30", "tick_type": "large-tick", **out}
    assert any("Mechanics checks" in line for line in R.report([r], cfg))


def _toy_rows(targets):
    """A deterministic stand-in for one stock-day's runs: candidate j's
    reward on stock-day i is minus its squared distance to target i."""
    calls = []

    def row(i, cands):
        calls.append(i)
        return [-float(np.sum((c - targets[i]) ** 2)) for c in cands]
    return row, calls


def test_checkpointed_training_pauses_and_resumes_to_the_same_policy(tmp_path):
    """A run paused at stock-day boundaries and resumed (twice) replays the
    saved rewards and learns exactly the uninterrupted run's policy, with
    every row computed once."""
    targets = np.random.default_rng(3).normal(size=(3, K.N_PARAMS))
    settings = {"toy": 1}
    row, _ = _toy_rows(targets)
    per_ref: list = []
    ref = K.search(R.checkpointed(row, 3, tmp_path / "ref.json", settings, per=per_ref), K.theta_as(1.0),
                   iterations=4)

    path = tmp_path / "ck.json"
    row, calls = _toy_rows(targets)
    budget = iter([5, 4])  # rows each paused run may compute before the pause
    for allowed in budget:
        left = [allowed]

        def pause():
            left[0] -= 1
            return left[0] < 0
        with pytest.raises(R.Paused):
            K.search(R.checkpointed(row, 3, path, settings, pause), K.theta_as(1.0), iterations=4)
    per: list = []
    res = K.search(R.checkpointed(row, 3, path, settings, per=per), K.theta_as(1.0), iterations=4)
    assert np.array_equal(res["mean"], ref["mean"]) and np.array_equal(res["sd"], ref["sd"])
    assert [h["candidates"] for h in res["history"]] == [h["candidates"] for h in ref["history"]]
    assert per == per_ref
    assert len(calls) == 4 * 3  # every (iteration, stock-day) row computed exactly once


def test_checkpoint_refuses_other_settings_or_other_draws(tmp_path):
    targets = np.zeros((2, K.N_PARAMS))
    row, _ = _toy_rows(targets)
    path = tmp_path / "ck.json"
    left = [1]

    def pause():
        left[0] -= 1
        return left[0] < 0
    with pytest.raises(R.Paused):
        K.search(R.checkpointed(row, 2, path, {"a": 1}, pause), K.theta_as(1.0), iterations=2)
    with pytest.raises(ValueError, match="other settings"):
        R.checkpointed(row, 2, path, {"a": 2})
    with pytest.raises(ValueError, match="differ"):
        K.search(R.checkpointed(row, 2, path, {"a": 1}), K.theta_as(1.0), iterations=2, seed=1)


def test_train_command_line_exit_codes(monkeypatch, tmp_path):
    """--train exits 0 when the policy is learned and 3 when it paused;
    --pause-file reaches train()."""
    seen = []
    monkeypatch.setattr(R, "train", lambda pause_file=None: seen.append(pause_file) or None)
    assert R.main(["--train", "--pause-file", str(tmp_path / "p")]) == 3
    assert seen == [tmp_path / "p"]
    monkeypatch.setattr(R, "train", lambda pause_file=None: {"theta": []})
    assert R.main(["--train"]) == 0
