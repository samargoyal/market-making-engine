import math

import numpy as np
import pandas as pd
import pytest

from mm_engine import simulator, synth
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.fill_model import IntensityFill
from mm_engine.schema import FLOW_COLUMNS, RESULT_COLUMNS

SIM = dict(quote_size=1.0, max_inventory=50, use_signal=False, use_toxicity=False)


def market(n=3000, seed=0):
    return synth.generate(n=n, seed=seed, sigma=0.01, info_strength=0.3, mo_rate=2.0)


def run(df, gamma=5.0, mode="infinite", fill_seed=1, **sim_overrides):
    quoter = ASQuoter(gamma=gamma, kappa=100.0, sigma=0.01, mode=mode)
    fills = IntensityFill(A=1.0, kappa=100.0, rng=fill_seed)
    return simulator.run(df, quoter, fills, {**SIM, **sim_overrides})


def test_results_schema_and_length():
    df = market(500)
    res = run(df)
    assert tuple(res.columns) == RESULT_COLUMNS
    assert len(res) == len(df)
    assert (res["time"].to_numpy() == df["time"].to_numpy()).all()


def test_bookkeeping_matches_fills_at_quoted_prices():
    res = run(market())
    fb, fs = res["fill_buy"].to_numpy(), res["fill_sell"].to_numpy()
    bid, ask = res["bid"].to_numpy(), res["ask"].to_numpy()
    assert np.allclose(res["q"], np.cumsum(fb - fs))
    cash_flow = np.where(fs > 0, fs * ask, 0.0) - np.where(fb > 0, fb * bid, 0.0)
    assert np.allclose(res["cash"], np.cumsum(cash_flow))
    assert np.allclose(res["equity"], res["cash"] + res["q"] * res["mid"])
    assert fb.sum() > 0 and fs.sum() > 0


def test_same_seeds_same_results():
    df = market()
    pd.testing.assert_frame_equal(run(df), run(df))


# --- inventory cap -----------------------------------------------------------

def test_apply_inventory_cap_pulls_the_side_that_would_breach():
    nan = math.isnan
    assert simulator.apply_inventory_cap(99.0, 101.0, 0.0, 1.0, 3) == (99.0, 101.0)
    bid, ask = simulator.apply_inventory_cap(99.0, 101.0, 3.0, 1.0, 3)
    assert nan(bid) and ask == 101.0
    bid, ask = simulator.apply_inventory_cap(99.0, 101.0, -3.0, 1.0, 3)
    assert bid == 99.0 and nan(ask)
    bid, ask = simulator.apply_inventory_cap(99.0, 101.0, 2.5, 1.0, 3)  # 3.5 > 3
    assert nan(bid)
    assert simulator.apply_inventory_cap(99.0, 101.0, 1e6, 1.0, None) == (99.0, 101.0)


def test_inventory_never_exceeds_cap_even_when_uncontrolled():
    # gamma ~ 0 => no inventory skew, so inventory random-walks into the cap.
    cap = 3
    res = run(market(5000), gamma=1e-6, max_inventory=cap)
    assert res["q"].abs().max() <= cap
    assert res["q"].abs().max() == cap  # the cap actually binds in this run
    assert res["bid"].isna().any() or res["ask"].isna().any()


# --- no look-ahead (the most important property in the repo) -----------------

@pytest.mark.parametrize("mode", ["infinite", "finite"])
def test_corrupting_the_future_does_not_change_the_past(mode):
    df = market(2000)
    t0 = 1200
    corrupted = df.copy()
    future = corrupted.index > t0
    for col in ("mid", "best_bid", "best_ask"):
        corrupted.loc[future, col] += 5.0
    for col in ("bid_sz", "ask_sz", *FLOW_COLUMNS):
        corrupted.loc[future, col] = corrupted.loc[future, col] * 7.0 + 3.0

    clean_res = run(df, mode=mode)
    dirty_res = run(corrupted, mode=mode)
    pd.testing.assert_frame_equal(clean_res.iloc[: t0 + 1], dirty_res.iloc[: t0 + 1])
    assert not clean_res.iloc[t0 + 1 :].equals(dirty_res.iloc[t0 + 1 :])  # corruption bit


# --- contract enforcement ----------------------------------------------------

def test_signal_flag_needs_an_a_s_quoter():  # the signal itself: tests/test_signals.py
    class Hook:
        def quotes_for_book(self, book, q, seen):
            return book["best_bid"], book["best_ask"]
    with pytest.raises(ValueError):
        simulator.run(market(100), Hook(), IntensityFill(A=1.0, kappa=100.0, rng=1),
                      {**SIM, "use_signal": True})


def test_missing_cfg_key_and_impossible_cap_are_rejected():
    df = market(100)
    quoter = ASQuoter(gamma=5.0, kappa=100.0, sigma=0.01)
    fills = IntensityFill(A=1.0, kappa=100.0, rng=0)
    with pytest.raises(KeyError):
        simulator.run(df, quoter, fills, {"quote_size": 1.0})
    with pytest.raises(ValueError):
        simulator.run(df, quoter, fills, {**SIM, "quote_size": 5.0, "max_inventory": 2})


class OverfillingModel:
    def fills(self, state, bid_px, ask_px, quote_size, frozen=False):
        return 2.0 * quote_size, 0.0


def test_fill_model_that_breaks_its_contract_is_caught():
    quoter = ASQuoter(gamma=5.0, kappa=100.0, sigma=0.01)
    with pytest.raises(RuntimeError):
        simulator.run(market(100), quoter, OverfillingModel(), SIM)


def test_invalid_market_frame_is_rejected():
    df = market(100).drop(columns=["ask_cancel_vol"])
    with pytest.raises(ValueError):
        run(df)


# --- Stage 2: tick grid, post-only, clock time ----------------------------------

def test_quote_on_grid_rounds_passively():
    bid, ask = simulator.quote_on_grid(99.9937, 100.0012, 99.99, 100.01, 0.01)
    assert bid == pytest.approx(99.99) and ask == pytest.approx(100.01)
    # already on the grid up to float error: unchanged, not pushed a tick away
    bid, ask = simulator.quote_on_grid(100.005 - 0.015, 100.005 + 0.005, 99.99, 100.01, 0.01)
    assert bid == pytest.approx(99.99) and ask == pytest.approx(100.01)


def test_quote_on_grid_is_post_only():
    # a skewed ask through the best bid, a bid through the best ask
    bid, ask = simulator.quote_on_grid(100.02, 99.97, 99.99, 100.01, 0.01)
    assert bid == pytest.approx(100.00)  # best ask - 1 tick
    assert ask == pytest.approx(100.00)  # best bid + 1 tick
    bid, ask = simulator.quote_on_grid(math.nan, 99.97, 99.99, 100.01, 0.01)
    assert math.isnan(bid) and ask == pytest.approx(100.00)
    with pytest.raises(ValueError):
        simulator.quote_on_grid(99.99, 100.01, 99.99, 100.01, 0.0)


def test_run_with_a_tick_quotes_on_grid_never_crosses_and_reconciles():
    from mm_engine.attribution import attribute, reconciles

    df = market(3000)
    res = run(df, gamma=0.05, tick_size=0.01)
    for col, touch, side in (("bid", "best_ask", -1), ("ask", "best_bid", 1)):
        px = res[col].to_numpy()
        live = ~np.isnan(px)
        assert np.allclose(px[live] / 0.01, np.round(px[live] / 0.01), atol=1e-6)
        assert np.all(side * (px[live] - df[touch].to_numpy()[live]) >= 0.01 - 1e-9)
    assert reconciles(attribute(res))


def test_quote_clock_reads_the_last_event_already_seen():
    t_frac = simulator.quote_clock_fraction(np.array([10.0, 11.0, 15.0, 20.0]))
    np.testing.assert_allclose(t_frac, [0.0, 0.0, 0.1, 0.5])
    np.testing.assert_array_equal(simulator.quote_clock_fraction(np.array([5.0, 5.0])), [0.0, 0.0])


def test_finite_horizon_follows_the_clock_not_the_step_count():
    # 90% of the events happen in the first 10% of the session: by step count the
    # middle event is "half way", by the clock it is barely started.
    time = np.concatenate((np.linspace(0, 10, 900), np.linspace(11, 100, 100)))
    t_frac = simulator.quote_clock_fraction(time)
    assert t_frac[500] < 0.1
    quoter = ASQuoter(gamma=0.05, kappa=200.0, sigma=0.02, horizon=100.0, mode="finite")
    assert quoter.tau(float(t_frac[500])) > 90.0


# --- Stage 3: no acting inside one matching event (freeze_within_timestamp) ------

class CountingQuoter:
    """Quotes a cent either side of mid, a cent wider on every call."""

    def __init__(self):
        self.calls = 0

    def quotes(self, mid, q, t_frac, signal, toxicity):
        self.calls += 1
        return mid - 0.01 * self.calls, mid + 0.01 * self.calls


class ScriptedFills:
    """Fills from a script: ``script[t] = (buy, sell)``; records what it was quoted."""

    def __init__(self, script):
        self.script = script
        self.quoted = []

    def fills(self, state, bid_px, ask_px, quote_size, frozen=False):
        self.quoted.append((bid_px, ask_px))
        buy, sell = self.script.get(len(self.quoted) - 1, (0.0, 0.0))
        return (buy if not math.isnan(bid_px) else 0.0), (sell if not math.isnan(ask_px) else 0.0)


def timed(times):
    df = market(len(times))
    df["time"] = np.asarray(times, dtype=float)
    return df


def test_freeze_reuses_the_posted_quotes_while_the_clock_stands_still():
    df = timed([0, 1, 1, 1, 2])
    quoter = CountingQuoter()
    res = simulator.run(df, quoter, ScriptedFills({}), {**SIM, "freeze_within_timestamp": True})
    assert quoter.calls == 3
    assert res["bid"].iloc[1] == res["bid"].iloc[2] == res["bid"].iloc[3]
    assert res["bid"].iloc[4] != res["bid"].iloc[3]
    quoter = CountingQuoter()
    simulator.run(df, quoter, ScriptedFills({}), SIM)  # off by default
    assert quoter.calls == 5


def test_freeze_lets_the_inventory_cap_pull_a_side_but_never_repost_it():
    df = timed([0, 1, 1, 1, 2])
    cfg = {**SIM, "max_inventory": 2, "freeze_within_timestamp": True}
    fills = ScriptedFills({0: (1.0, 0.0), 1: (0.5, 0.0), 2: (0.0, 1.0)})
    res = simulator.run(df, CountingQuoter(), fills, cfg)
    # q = 1.5 after step 1 (a partial fill: the bid still rests). The cap pulls
    # it at step 2, and it stays pulled at step 3 although the sell at step 2
    # brought q back to 0.5.
    assert res["q"].tolist() == [1.0, 1.5, 0.5, 0.5, 0.5]
    assert np.isnan(res["bid"].iloc[2]) and np.isnan(res["bid"].iloc[3])
    assert not np.isnan(res["bid"].iloc[4])


def test_freeze_does_not_replace_an_order_filled_in_full_inside_the_event():
    df = timed([0, 1, 1, 1, 1, 2])
    cfg = {**SIM, "quote_size": 1.0, "freeze_within_timestamp": True}
    # bid: 0.4 then 0.6 fill the order at steps 1-2; ask: fills in full at step 1
    fills = ScriptedFills({1: (0.4, 1.0), 2: (0.6, 0.0)})
    res = simulator.run(df, CountingQuoter(), fills, cfg)
    bid_up = ~np.isnan(res["bid"].to_numpy())
    ask_up = ~np.isnan(res["ask"].to_numpy())
    assert bid_up.tolist() == [True, True, True, False, False, True]   # partial fill: still resting
    assert ask_up.tolist() == [True, True, False, False, False, True]


def test_track_open_orders_follows_the_queue_models_placement_rule():
    track = simulator.track_open_orders
    nan = math.nan
    assert track((0.0, 0.0), (nan, nan), (99.0, 101.0), 5.0) == (5.0, 5.0)    # new orders
    assert track((2.0, 3.0), (99.0, 101.0), (99.0, 101.0), 5.0) == (2.0, 3.0)  # kept
    assert track((2.0, 3.0), (99.0, 101.0), (98.0, nan), 5.0) == (5.0, 0.0)   # moved; pulled
    assert track((0.0, 3.0), (99.0, 101.0), (99.0, 101.0), 5.0) == (5.0, 3.0)  # spent: a new one


# --- the book-only quoter hook (robustness baselines) ------------------------

class BookRecorder:
    """Joins the touch and records exactly what the simulator hands it."""

    def __init__(self):
        self.calls = []

    def quotes_for_book(self, book, q, seen):
        self.calls.append((dict(book), q, seen))
        return book["best_bid"], book["best_ask"]


class NoFills:
    def fills(self, state, bid_px, ask_px, quote_size, frozen=False):
        return 0.0, 0.0


def test_book_hook_sees_the_pre_state_book_and_the_last_seen_time_only():
    df = market(200)
    rec = BookRecorder()
    res = simulator.run(df, rec, NoFills(), SIM)
    assert len(rec.calls) == len(df)
    assert all(set(b) == set(simulator.QUOTER_BOOK_FIELDS) for b, _, _ in rec.calls)
    for t, (book, q, seen) in enumerate(rec.calls):
        for k in simulator.QUOTER_BOOK_FIELDS:
            assert book[k] == df[k].iloc[t]
        assert seen == (df["time"].iloc[t - 1] if t else -math.inf)
    assert np.array_equal(res["bid"], df["best_bid"]) and np.array_equal(res["ask"], df["best_ask"])


def test_book_hook_never_sees_the_steps_own_flows_or_end_time():
    df = market(200)
    corrupt = df.copy()
    corrupt[list(FLOW_COLUMNS)] = 9_999.0
    corrupt.loc[corrupt.index[-1], "time"] += 1e6  # the last step's end; seen by no one
    a, b = BookRecorder(), BookRecorder()
    simulator.run(df, a, NoFills(), SIM)
    simulator.run(corrupt, b, NoFills(), SIM)
    assert a.calls == b.calls
