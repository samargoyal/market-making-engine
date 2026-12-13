"""Stage 4: the toxicity estimator, the widening rule, and toxicity in the
simulator (causality, the quotes it produces, off = unchanged)."""
import math

import numpy as np
import pandas as pd
import pytest

from mm_engine import simulator, synth
from mm_engine.adverse_selection import (
    ToxicityEstimator,
    order_flow_imbalance,
    side_widenings,
    toxicity_widening,
)
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.fill_model import IntensityFill
from mm_engine.schema import FLOW_COLUMNS

SIM = dict(quote_size=1.0, max_inventory=50, use_signal=False, use_toxicity=False)


def market(n=3000, seed=0):
    return synth.generate(n=n, seed=seed, sigma=0.01, info_strength=0.3, mo_rate=2.0)


def run(df, fill_seed=1, **sim_overrides):
    quoter = ASQuoter(gamma=5.0, kappa=100.0, sigma=0.01)
    fills = IntensityFill(A=1.0, kappa=100.0, rng=fill_seed)
    return simulator.run(df, quoter, fills, {**SIM, **sim_overrides})


# --- the estimator ---------------------------------------------------------------

def test_order_flow_imbalance():
    assert order_flow_imbalance(3.0, 1.0) == 0.5
    assert order_flow_imbalance(0.0, 2.0) == -1.0
    assert order_flow_imbalance(0.0, 0.0) == 0.0
    with pytest.raises(ValueError):
        order_flow_imbalance(-1.0, 0.0)


def test_estimator_by_hand():
    est = ToxicityEstimator(window=3, bins=10)
    assert est.value == 0.0 and est.percentile == 0.0
    assert est.update(0.0, 0.0) == 0.0  # no trade: nothing changes
    assert est.update(4.0, 0.0) == 1.0  # |4-0|/4
    assert est.percentile == 0.0  # the window is not full yet
    assert est.update(0.0, 2.0) == pytest.approx(2 / 6)
    assert est.update(0.0, 0.0) == pytest.approx(2 / 6)  # still no change
    v = est.update(1.0, 1.0)  # window full: (4,0),(0,2),(1,1) -> |5-3|/8
    assert v == pytest.approx(0.25)
    assert est.n_values == 1 and est.percentile == 1.0
    v = est.update(0.0, 3.0)  # (0,2),(1,1),(0,3) -> |1-6|/7; the 4-share buy left
    assert v == pytest.approx(5 / 7)
    assert est.n_values == 2 and est.percentile == 1.0  # 0.25 and 5/7 are both <= 5/7
    v = est.update(1.0, 0.0)  # (1,1),(0,3),(1,0) -> |2-4|/6
    assert v == pytest.approx(1 / 3)
    assert est.percentile == pytest.approx(2 / 3)  # 0.25 and 1/3 of three are <= 1/3


def reference(trades, window, bins):
    """Brute force: toxicity after each step and its percentile among the
    values (one per trade once the window is full) seen so far, by bin."""
    out, hist, values = [], [], []
    for b, s in trades:
        if b + s > 0:
            hist.append((b, s))
            last = hist[-window:]
            tb, ts = sum(x for x, _ in last), sum(y for _, y in last)
            v = abs(tb - ts) / (tb + ts)
            if len(hist) >= window:
                values.append(min(int(v * bins), bins - 1))
        if not hist:
            out.append((0.0, 0.0))
            continue
        last = hist[-window:]
        tb, ts = sum(x for x, _ in last), sum(y for _, y in last)
        v = abs(tb - ts) / (tb + ts)
        pct = (sum(k <= values[-1] for k in values) / len(values)) if values else 0.0
        out.append((v, pct))
    return out


def test_estimator_matches_a_brute_force_reference():
    rng = np.random.default_rng(3)
    trades = [(float(rng.integers(0, 4) * rng.integers(0, 2)), float(rng.integers(0, 4) * rng.integers(0, 2)))
              for _ in range(400)]
    est = ToxicityEstimator(window=7, bins=50)
    for (b, s), (v, pct) in zip(trades, reference(trades, 7, 50)):
        est.update(b, s)
        assert est.value == pytest.approx(v, abs=1e-12)
        assert est.percentile == pytest.approx(pct)


def test_estimator_rejects_bad_input():
    with pytest.raises(ValueError):
        ToxicityEstimator(window=0)
    with pytest.raises(ValueError):
        ToxicityEstimator(window=2.5)
    with pytest.raises(ValueError):
        ToxicityEstimator(bins=0)
    with pytest.raises(ValueError):
        ToxicityEstimator().update(-1.0, 0.0)


def test_widening_rule():
    assert toxicity_widening(0.4, 0.95, 0.9) == 0.4
    assert toxicity_widening(0.4, 0.9, 0.9) == 0.4  # at the trigger
    assert toxicity_widening(0.4, 0.89, 0.9) == 0.0
    for bad in (0.0, 1.5, -0.1):
        with pytest.raises(ValueError):
            toxicity_widening(0.4, 0.95, bad)


# --- in the simulator ------------------------------------------------------------

def test_toxicity_off_by_default_is_unchanged():
    """Off is the Stage 3 loop: the toxicity column is 0, and the window and
    trigger keys do nothing while it is off."""
    df = market()
    base = run(df)
    assert (base["toxicity"] == 0).all()
    pd.testing.assert_frame_equal(base, run(df, toxicity_window=5, toxicity_trigger=0.5))


def test_toxicity_column_uses_only_earlier_steps():
    """The widening at step t equals the rule applied to an estimator fed the
    market orders of steps 0..t-1, exactly."""
    df = market(1500)
    res = run(df, use_toxicity=True, toxicity_window=20, toxicity_trigger=0.8, toxicity_min_values=50)
    est = ToxicityEstimator(window=20, min_values=50)
    expected = []
    for b, s in zip(df["mo_buy_vol"], df["mo_sell_vol"]):
        expected.append(toxicity_widening(est.value, est.percentile, 0.8))
        est.update(b, s)
    assert np.array_equal(res["toxicity"].to_numpy(), np.array(expected))
    assert (res["toxicity"] > 0).any() and (res["toxicity"] == 0).any()


def test_toxicity_widens_the_quoted_spread_by_one_plus_toxicity():
    df = market(1500)
    quoter = ASQuoter(gamma=5.0, kappa=100.0, sigma=0.01)
    res = run(df, use_toxicity=True, toxicity_window=20, toxicity_trigger=0.8, toxicity_min_values=50)
    both = res["bid"].notna() & res["ask"].notna()
    spread = (res["ask"] - res["bid"])[both].to_numpy()
    tox = res["toxicity"][both].to_numpy()
    assert np.allclose(spread, 2 * quoter.optimal_half_spread(0.0) * (1 + tox))


@pytest.mark.parametrize("window", [1, 20])
def test_corrupting_the_future_does_not_change_the_past_with_toxicity_on(window):
    df = market(2000)
    t0 = 1200
    corrupted = df.copy()
    future = corrupted.index > t0
    for col in ("mid", "best_bid", "best_ask"):
        corrupted.loc[future, col] += 5.0
    for col in ("bid_sz", "ask_sz", *FLOW_COLUMNS):
        corrupted.loc[future, col] = corrupted.loc[future, col] * 7.0 + 3.0
    kw = dict(use_toxicity=True, toxicity_window=window, toxicity_trigger=0.5, toxicity_min_values=10)
    clean, dirty = run(df, **kw), run(corrupted, **kw)
    pd.testing.assert_frame_equal(clean.iloc[: t0 + 1], dirty.iloc[: t0 + 1])
    assert not clean.iloc[t0 + 1:].equals(dirty.iloc[t0 + 1:])


def test_the_steps_own_trades_do_not_reach_its_quotes():
    """Corrupt ONLY step t0's market orders: its quotes must not move; the next
    step's toxicity may."""
    df = market(1500)
    t0 = 900
    kw = dict(use_toxicity=True, toxicity_window=1, toxicity_trigger=0.01, toxicity_min_values=0)
    clean = run(df, **kw)
    dirty_df = df.copy()
    dirty_df.loc[t0, "mo_buy_vol"] = 50.0
    dirty_df.loc[t0, "mo_sell_vol"] = 0.0
    dirty = run(dirty_df, **kw)
    assert clean["toxicity"].iloc[t0] == dirty["toxicity"].iloc[t0]
    assert clean["bid"].iloc[t0] == dirty["bid"].iloc[t0] or (
        math.isnan(clean["bid"].iloc[t0]) and math.isnan(dirty["bid"].iloc[t0]))
    assert dirty["toxicity"].iloc[t0 + 1] == 1.0


def test_toxicity_needs_an_a_s_quoter():
    class Hook:
        def quotes_for_book(self, book, q, seen):
            return book["best_bid"], book["best_ask"]

    with pytest.raises(ValueError):
        simulator.run(market(100), Hook(), IntensityFill(A=1.0, kappa=100.0, rng=1),
                      {**SIM, "use_toxicity": True})


def test_bad_trigger_is_rejected():
    with pytest.raises(ValueError):
        run(market(100), use_toxicity=True, toxicity_trigger=1.5)


# --- the pre-registered spec: warm-up, size, one-sided (docs/02) -------------------

def test_warm_up_holds_the_percentile_at_zero_until_enough_values():
    est = ToxicityEstimator(window=2, bins=10, min_values=3)
    est.update(1.0, 0.0)          # window not full: no value yet
    est.update(1.0, 0.0)          # value 1 of 3
    assert est.n_values == 1 and est.percentile == 0.0
    est.update(0.0, 1.0)          # value 2 of 3
    assert est.n_values == 2 and est.percentile == 0.0
    est.update(0.0, 1.0)          # value 3: the trigger may fire from here
    assert est.n_values == 3 and est.percentile > 0.0
    with pytest.raises(ValueError):
        ToxicityEstimator(min_values=-1)


def test_imbalance_carries_the_sign_of_the_window():
    est = ToxicityEstimator(window=3)
    est.update(3.0, 1.0)
    assert est.imbalance == pytest.approx(0.5) and est.value == pytest.approx(0.5)
    est.update(0.0, 6.0)
    assert est.imbalance == pytest.approx(-0.4) and est.value == pytest.approx(0.4)


def test_widening_scale_and_sides():
    assert toxicity_widening(0.4, 0.95, 0.9, scale=2.0) == pytest.approx(0.8)
    assert toxicity_widening(0.4, 0.5, 0.9, scale=2.0) == 0.0
    with pytest.raises(ValueError):
        toxicity_widening(0.4, 0.95, 0.9, scale=0.0)
    assert side_widenings(0.3, 0.2, "both") == (0.3, 0.3)
    assert side_widenings(0.3, 0.2, "hit") == (0.0, 0.3)    # buyers lift asks: widen the ask
    assert side_widenings(0.3, -0.2, "hit") == (0.3, 0.0)   # sellers hit bids: widen the bid
    assert side_widenings(0.3, 0.0, "hit") == (0.0, 0.0)
    with pytest.raises(ValueError):
        side_widenings(0.3, 0.2, "ask")


def test_the_primary_spec_warm_up_is_1000_values_by_default():
    """With no toxicity_min_values the simulator applies the spec's 1,000:
    nothing widens before the trade that completes value 1,000."""
    df = market(3000)
    res = run(df, use_toxicity=True, toxicity_window=50, toxicity_trigger=0.5)
    trades = np.flatnonzero((df["mo_buy_vol"] + df["mo_sell_vol"]).to_numpy() > 0)
    first_eligible = trades[50 + 1000 - 2] + 1  # quotes after the 1,000th value's trade
    wide = np.flatnonzero(res["toxicity"].to_numpy() != 0)
    assert len(wide) and wide[0] >= first_eligible


@pytest.mark.parametrize("side", ["both", "hit"])
def test_each_side_is_quoted_at_its_own_widening(side):
    df = market(1500)
    quoter = ASQuoter(gamma=5.0, kappa=100.0, sigma=0.01)
    h = quoter.optimal_half_spread(0.0)
    res = run(df, use_toxicity=True, toxicity_window=20, toxicity_trigger=0.6, toxicity_min_values=20,
              toxicity_scale=2.0, toxicity_side=side)
    q_prev = np.concatenate(([0.0], res["q"].to_numpy()[:-1]))
    r = df["mid"].to_numpy() - q_prev * quoter.gamma * quoter.sigma**2 * quoter.horizon
    tox = res["toxicity"].to_numpy()
    if side == "both":
        bid_w, ask_w = tox, tox
    else:
        bid_w, ask_w = np.maximum(-tox, 0.0), np.maximum(tox, 0.0)
    both = res["bid"].notna().to_numpy() & res["ask"].notna().to_numpy()
    assert np.allclose(res["bid"].to_numpy()[both], (r - h * (1 + bid_w))[both])
    assert np.allclose(res["ask"].to_numpy()[both], (r + h * (1 + ask_w))[both])
    if side == "hit":
        assert (tox > 0).any() and (tox < 0).any()  # both sides get widened at some point


# --- the random-timing control (docs/02; added after the Stage 4 results) ---------

def _episodes(x):
    on = np.concatenate(([False], x > 0, [False]))
    edges = np.flatnonzero(np.diff(on.astype(int)))
    return sorted(tuple(x[a:b]) for a, b in zip(edges[0::2], edges[1::2]))


def _toxicity_script():
    import importlib.util
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "scripts" / "robustness"
    sys.path.insert(0, str(root))
    spec = importlib.util.spec_from_file_location("toxicity_script", root / "toxicity.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_shuffled_schedule_keeps_the_amount_and_moves_the_timing():
    T = _toxicity_script()
    w = np.zeros(400)
    w[50:60], w[100:103], w[200:240], w[390:400] = 0.3, 0.5, np.linspace(0.1, 0.9, 40), 0.2
    out = T.shuffled_schedule(w, 20, np.random.default_rng(1))
    assert out.shape == (400, 2) and (out[:, 0] == out[:, 1]).all()
    s = out[:, 0]
    assert (s[:20] == 0).all()  # nothing before the warm-up
    # the same widened steps and sizes (the trailing episode's empty gap can merge two)
    assert (s > 0).sum() == (w > 0).sum() and s.sum() == pytest.approx(w.sum())
    assert sorted(s[s > 0]) == sorted(w[w > 0])
    # deterministic in the seed, and placed differently from the timed series
    assert np.array_equal(out, T.shuffled_schedule(w, 20, np.random.default_rng(1)))
    assert any(not np.array_equal(T.shuffled_schedule(w, 20, np.random.default_rng(k))[:, 0], w)
               for k in range(5))


def test_shuffled_schedule_episodes_survive_whole_when_gaps_separate_them():
    T = _toxicity_script()
    w = np.zeros(300)
    w[10:20], w[100:130], w[200:205] = 0.4, np.arange(1, 31) / 100, 0.9
    for seed in range(20):
        s = T.shuffled_schedule(w, 0, np.random.default_rng(seed))[:, 0]
        # leading and trailing gaps are non-empty here, so episodes never merge
        assert _episodes(s) == _episodes(w)


def test_shuffled_schedule_without_widening_or_warm_up_is_all_zero():
    T = _toxicity_script()
    rng = np.random.default_rng(0)
    assert not T.shuffled_schedule(np.zeros(50), 0, rng).any()
    assert not T.shuffled_schedule(np.full(50, 0.5), None, rng).any()
    with pytest.raises(ValueError):
        T.shuffled_schedule(np.array([0.1, -0.1]), 0, rng)


def test_warmup_step_matches_the_estimator():
    T = _toxicity_script()
    df = market()
    window, warm = 10, 30
    t0 = T.warmup_step(df, window, warm)
    est = ToxicityEstimator(window=window, min_values=warm)
    first = None
    for t, (b, s) in enumerate(zip(df["mo_buy_vol"], df["mo_sell_vol"])):
        if est.n_values >= warm and first is None:
            first = t  # the first step whose quotes see a completed warm-up
        est.update(b, s)
    assert t0 == first
    assert T.warmup_step(df.iloc[:5], window, warm) is None


def test_a_zero_schedule_is_off_and_the_timed_schedule_is_the_timed_run():
    df = market()
    off = run(df)
    res0 = simulator.run(df, ASQuoter(gamma=5.0, kappa=100.0, sigma=0.01),
                         IntensityFill(A=1.0, kappa=100.0, rng=1), SIM, widening=np.zeros((len(df), 2)))
    pd.testing.assert_frame_equal(res0, off)
    timed = run(df, use_toxicity=True, toxicity_min_values=20)
    assert (timed["toxicity"] > 0).any()
    w = timed["toxicity"].to_numpy()
    again = simulator.run(df, ASQuoter(gamma=5.0, kappa=100.0, sigma=0.01),
                          IntensityFill(A=1.0, kappa=100.0, rng=1), SIM,
                          widening=np.column_stack((w, w)))
    pd.testing.assert_frame_equal(again, timed)


def test_a_widening_schedule_is_validated():
    df = market(n=200)
    quoter = ASQuoter(gamma=5.0, kappa=100.0, sigma=0.01)
    ok = np.zeros((len(df), 2))
    for bad in (np.zeros((len(df) - 1, 2)), np.full((len(df), 2), -0.1), np.full((len(df), 2), np.nan)):
        with pytest.raises(ValueError):
            simulator.run(df, quoter, IntensityFill(A=1.0, kappa=100.0, rng=1), SIM, widening=bad)
    with pytest.raises(ValueError):
        simulator.run(df, quoter, IntensityFill(A=1.0, kappa=100.0, rng=1), {**SIM, "use_toxicity": True},
                      widening=ok)

    class Hook:
        def quotes_for_book(self, book, q, seen):
            return book["best_bid"], book["best_ask"]
    with pytest.raises(ValueError):
        simulator.run(df, Hook(), IntensityFill(A=1.0, kappa=100.0, rng=1), SIM, widening=ok)
