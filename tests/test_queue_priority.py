"""Queue-priority-aware quoting (``sim.queue_priority``; spec in docs/02).

OFF unchanged; a kept quote never more aggressive than OFF's (property); on a
hand-built queue a one-tick move keeps the order's price and ``ahead``, a
two-tick move re-posts; the placebo posts the same prices with ``ahead``
reset to the level's size; PnL reconciles and the cap holds.
"""
import math

import numpy as np
import pandas as pd
import pytest

from mm_engine import lob, simulator, synth
from mm_engine.attribution import attribute, reconciles
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.fill_model import QueueCarryFill
from order_book_fixture import (
    ASK, BEST_ASK, BEST_BID, BID, TICK, DayBuilder, random_order_day, standard_book,
)

SCALE = lob.PRICE_SCALE
SIM = dict(quote_size=1.0, max_inventory=6, use_signal=False, use_toxicity=False,
           tick_size=0.01, freeze_within_timestamp=True)


# --- the rule itself --------------------------------------------------------------

def test_keep_resting_one_tick_less_aggressive_only():
    keep = simulator.keep_resting
    # bid: OFF's new price 100.00; the touch 100.00 / 100.01
    assert keep("bid", 100.00, 100.00, 100.00, 100.01, 0.01)       # same price
    assert keep("bid", 99.99, 100.00, 100.00, 100.01, 0.01)        # one tick less aggressive
    assert not keep("bid", 99.98, 100.00, 100.00, 100.01, 0.01)    # two ticks
    assert not keep("bid", 100.00, 99.99, 100.00, 100.01, 0.01)    # more aggressive: never
    assert not keep("bid", 99.99, math.nan, 100.00, 100.01, 0.01)  # OFF pulls the side
    assert not keep("bid", math.nan, 100.00, 100.00, 100.01, 0.01)
    # ask, mirrored
    assert keep("ask", 100.02, 100.01, 100.00, 100.01, 0.01)
    assert not keep("ask", 100.03, 100.01, 100.00, 100.01, 0.01)
    assert not keep("ask", 100.00, 100.01, 99.99, 100.01, 0.01)


def test_keep_resting_needs_the_old_price_still_passive():
    keep = simulator.keep_resting
    assert not keep("bid", 100.01, 100.01, 100.00, 100.01, 0.01)   # would lock the ask
    assert not keep("ask", 100.00, 99.99, 100.00, 100.02, 0.01)    # would lock the bid
    assert keep("ask", 100.01, 100.00, 99.99, 100.01, 0.01)
    with pytest.raises(ValueError):
        keep("buy", 1.0, 1.0, 1.0, 1.0, 0.01)


# --- simulator: OFF unchanged, the property, reconciliation and the cap -----------

def market(n=4000, seed=0):
    df = synth.generate(n=n, seed=seed, sigma=0.01, info_strength=0.3, mo_rate=2.0)
    df["time"] = np.floor(np.arange(n) / 2.0)  # pairs of steps share a timestamp
    return df


class Recorder:
    """An A-S quoter that records the raw quotes of each decision."""

    def __init__(self):
        self.q = ASQuoter(gamma=0.5, kappa=400.0, sigma=0.01, mode="infinite")
        self.calls = []

    def quotes(self, mid, q, t_frac, signal, toxicity):
        out = self.q.quotes(mid, q, t_frac, signal, toxicity)
        self.calls.append(out)
        return out


def run(df, **over):
    quoter = Recorder()
    model = QueueCarryFill(flows_observed=False)
    res = simulator.run(df, quoter, model, {**SIM, **over})
    return res, quoter, model


def test_off_is_the_default_and_unchanged():
    df = market(1500)
    a, _, _ = run(df)
    b, _, _ = run(df, queue_priority=False, queue_priority_placebo=False)
    pd.testing.assert_frame_equal(a, b)
    assert "queue_priority" not in a.attrs


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_a_kept_quote_is_never_more_aggressive_than_offs(seed):
    df = market(4000, seed)
    res, quoter, _ = run(df, queue_priority=True)
    stats = res.attrs["queue_priority"]
    assert stats["kept_sides"] > 0  # the rule acts on this data
    time = df["time"].to_numpy()
    decisions = [t for t in range(len(df)) if t == 0 or time[t] != time[t - 1]]
    assert len(decisions) == len(quoter.calls)
    for t, (raw_bid, raw_ask) in zip(decisions, quoter.calls):
        new_bid, new_ask = simulator.quote_on_grid(raw_bid, raw_ask, df["best_bid"].iat[t],
                                                   df["best_ask"].iat[t], 0.01)
        bid, ask = res["bid"].iat[t], res["ask"].iat[t]
        if not math.isnan(bid):
            assert new_bid - 0.01 - 1e-9 <= bid <= new_bid + 1e-9
        if not math.isnan(ask):
            assert new_ask - 1e-9 <= ask <= new_ask + 0.01 + 1e-9


@pytest.mark.parametrize("placebo", [False, True])
def test_pnl_reconciles_and_the_cap_holds(placebo):
    df = market(4000, 3)
    res, _, _ = run(df, queue_priority=True, queue_priority_placebo=placebo)
    assert reconciles(attribute(res))
    assert np.abs(res["q"].to_numpy()).max() <= SIM["max_inventory"]


class RandomTouch:
    """A book hook quoting at the touch or a tick behind it, at random (seeded):
    the same quotes on the same books whatever we hold."""

    def __init__(self, seed):
        self.rng = np.random.default_rng(seed)

    def quotes_for_book(self, book, q, seen):
        j = self.rng.integers(0, 2, size=2)
        return book["best_bid"] - 0.01 * j[0], book["best_ask"] + 0.01 * j[1]


@pytest.mark.parametrize("seed", range(3))
def test_placebo_posts_the_same_prices_as_sticky_but_loses_the_priority(seed):
    frame, flow = parse(random_order_day(seed, n_messages=1500))
    cfg = {**SIM, "max_inventory": None, "quote_size": 250.0, "queue_priority": True}
    sticky = simulator.run(frame, RandomTouch(seed), QueueCarryFill(order_flow=flow), cfg)
    placebo = simulator.run(frame, RandomTouch(seed), QueueCarryFill(order_flow=flow),
                            {**cfg, "queue_priority_placebo": True})
    fills = lambda r: r[["fill_buy", "fill_sell"]].to_numpy()
    differ = np.flatnonzero((fills(sticky) != fills(placebo)).any(axis=1))
    assert len(differ) and differ[0] > 0  # the priority changes the fills, not at once
    first = differ[0]  # until the fills differ, the inventory and resting orders agree
    for col in ("bid", "ask"):
        np.testing.assert_array_equal(sticky[col].to_numpy()[:first + 1], placebo[col].to_numpy()[:first + 1])
    assert sticky.attrs["queue_priority"]["kept_sides"] > 0
    for res in (sticky, placebo):
        assert reconciles(attribute(res))


def test_bad_settings_are_rejected():
    df = market(50)
    with pytest.raises(ValueError, match="needs queue_priority"):
        run(df, queue_priority_placebo=True)
    with pytest.raises(ValueError, match="tick_size"):
        run(df, queue_priority=True, tick_size=None)
    with pytest.raises(ValueError, match="tick_size"):
        run(df, queue_priority=True, latency=0.5)

    class NoRequeue:
        def fills(self, state, bid_px, ask_px, quote_size, frozen=False):
            return 0.0, 0.0

    with pytest.raises(ValueError, match="requeue"):
        simulator.run(df, Recorder(), NoRequeue(),
                      {**SIM, "queue_priority": True, "queue_priority_placebo": True})


# --- a hand-built queue (order mode) ------------------------------------------------
# The standard book: 300 pre-file per level, bids from $100.00 down, asks from
# $100.01 up; the builder's seed adds 100 at $100.00, so it holds 400.

def parse(day):
    messages = pd.DataFrame(day.messages, columns=list(lob.MESSAGE_COLUMNS)).astype(
        {c: "int64" for c in lob.MESSAGE_COLUMNS[1:]})
    book = np.asarray(day.rows, dtype=np.int64)
    book_l1 = pd.DataFrame(book[:, :4], columns=list(lob.BOOK_L1_COLUMNS))
    return lob.market_state_from_lobster(messages, book_l1), lob.order_flow_from_lobster(messages, book)


class Script:
    """A book-hook quoter posting a scripted bid per decision (LOBSTER ints)."""

    def __init__(self, bids):
        self.bids = list(bids)
        self.k = 0

    def quotes_for_book(self, book, q, seen):
        px = self.bids[min(self.k, len(self.bids) - 1)]
        self.k += 1
        return px / SCALE, math.nan


class Watched(QueueCarryFill):
    """Records (price, ahead) of our bid after each step."""

    def __init__(self, flow):
        super().__init__(order_flow=flow)
        self.seen = []

    def fills(self, state, bid_px, ask_px, quote_size, frozen=False):
        out = super().fills(state, bid_px, ask_px, quote_size, frozen)
        self.seen.append((self.bid.price, self.bid.ahead) if self.bid.resting else None)
        return out


def queue_day():
    b = DayBuilder(standard_book(), levels=5, dt=1.0)
    b.add(BID, BEST_BID - TICK, 200)      # step 0: at $99.99, behind us
    b.add(ASK, BEST_ASK + 2 * TICK, 10)   # step 1: elsewhere
    b.add(ASK, BEST_ASK + 2 * TICK, 10)   # step 2: elsewhere
    return parse(b.day)


def hand_run(bids, **over):
    frame, flow = queue_day()
    model = Watched(flow)
    cfg = {**SIM, "max_inventory": None, "quote_size": 100.0, **over}
    simulator.run(frame, Script(bids), model, cfg)
    return model.seen


def test_one_tick_move_keeps_the_order_and_its_ahead():
    bids = [BEST_BID - TICK, BEST_BID, BEST_BID]  # the target moves up one tick
    assert hand_run(bids) == [(BEST_BID - TICK, 300.0), (BEST_BID, 400.0), (BEST_BID, 400.0)]  # OFF
    assert hand_run(bids, queue_priority=True) == [(BEST_BID - TICK, 300.0)] * 3


def test_two_tick_move_reposts():
    bids = [BEST_BID - 2 * TICK, BEST_BID, BEST_BID]
    seen = hand_run(bids, queue_priority=True)
    assert seen == [(BEST_BID - 2 * TICK, 300.0), (BEST_BID, 400.0), (BEST_BID, 400.0)]


def test_placebo_same_price_ahead_reset_to_the_levels_size():
    bids = [BEST_BID - TICK, BEST_BID, BEST_BID]
    seen = hand_run(bids, queue_priority=True, queue_priority_placebo=True)
    # 300 ahead at placement; the 200 added behind us at step 0 is ahead of
    # the re-entered order: 500 displayed at $99.99
    assert seen == [(BEST_BID - TICK, 300.0), (BEST_BID - TICK, 500.0), (BEST_BID - TICK, 500.0)]


def test_requeue_in_proportional_mode():
    model = QueueCarryFill()
    row = dict(time=0.0, mid=100.0, best_bid=99.99, best_ask=100.01, bid_sz=500.0, ask_sz=500.0,
               mo_buy_vol=0.0, mo_sell_vol=0.0, bid_add_vol=200.0, bid_cancel_vol=0.0,
               ask_add_vol=0.0, ask_cancel_vol=0.0)
    model.fills(row, 99.99, 100.02, 10.0)
    assert (model.bid.ahead, model.bid.behind) == (500.0, 200.0)
    model.requeue({**row, "bid_sz": 700.0}, "bid")
    assert (model.bid.ahead, model.bid.behind, model.bid.remaining) == (700.0, 0.0, 10.0)
    model.requeue(row, "ask")  # not resting (behind the touch): untouched
    assert not model.ask.resting


# --- scripts/robustness/queue_priority.py -------------------------------------------

def script():
    import importlib.util
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts" / "robustness"))
    spec = importlib.util.spec_from_file_location("queue_priority_script",
                                                  root / "scripts" / "robustness" / "queue_priority.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_time_at_touch_is_clock_weighted_over_both_sides():
    from types import SimpleNamespace

    df = pd.DataFrame({"time": [0.0, 1.0, 4.0, 5.0], "best_bid": [99.99] * 4, "best_ask": [100.01] * 4})
    res = pd.DataFrame({"bid": [99.99, 99.98, math.nan, 99.99], "ask": [100.01, 100.01, 100.02, 100.01]})
    st = SimpleNamespace(df=df, tick=0.01)
    # weights 1, 3, 1: bid at the touch 1 of 5 s, ask 4 of 5 s; the last step has no weight
    assert script().time_at_touch(st, res) == pytest.approx((1 + 4) / 10)


def test_requeue_audit_counts_reentries_at_the_back():
    frame, flow = queue_day()
    audit = script().RequeueAudit(QueueCarryFill(order_flow=flow))
    cfg = {**SIM, "max_inventory": None, "quote_size": 100.0, "queue_priority": True,
           "queue_priority_placebo": True}
    res = simulator.run(frame, Script([BEST_BID - TICK, BEST_BID, BEST_BID]), audit, cfg)
    assert audit.requeues == 2 and audit.at_back == 2
    assert res.attrs["queue_priority"]["kept_sides"] == 2
    assert audit.priority_anomalies == 0  # forwarded to the model
