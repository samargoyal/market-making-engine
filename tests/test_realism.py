"""Phase 2 fixes and realism options, each pinned by a hand-computed case.

- the opening cross and halts: nothing rests through them (order flow and
  fill model);
- ``frozen``: no new order appears while the maker cannot act;
- proportional mode stops resting once the other touch locks or crosses it;
- the realism options, all off by default (best case for the maker on latency and post-only, hidden fills off; docs/03):
  ``post_only_share``, ``hidden_fills``, ``sim.latency``,
  ``sim.requote_interval``.
"""
import math
import warnings

import numpy as np
import pandas as pd
import pytest

from mm_engine import lob, simulator
from mm_engine.fill_model import QueueCarryFill
from mm_engine.schema import MARKET_STATE_COLUMNS
from order_book_fixture import ASK, BEST_BID, BID, TICK, DayBuilder, standard_book

SCALE = lob.PRICE_SCALE


def parse(day):
    messages = pd.DataFrame(day.messages, columns=list(lob.MESSAGE_COLUMNS)).astype(
        {c: "int64" for c in lob.MESSAGE_COLUMNS[1:]}
    )
    book = np.asarray(day.rows, dtype=np.int64)
    book_l1 = pd.DataFrame(book[:, :4], columns=list(lob.BOOK_L1_COLUMNS))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        frame = lob.market_state_from_lobster(messages, book_l1)
    return frame, lob.order_flow_from_lobster(messages, book)


def emit(b: DayBuilder, typ: int, price: int, size: int = 0, side: int = ASK) -> None:
    """A message that leaves the displayed book alone (cross, halt)."""
    b.t += 1.0
    b.day.messages.append((b.t, typ, 0, size, price, side))
    b.day.rows.append(b.ex.snapshot(b.levels))


def drive(frame, flow, quote, size=100.0, **options):
    model = QueueCarryFill(order_flow=flow, **options)
    fills = np.zeros((len(frame), 2))
    ahead = np.full((len(frame), 2), np.nan)
    for t, state in enumerate(frame.to_dict("records")):
        bid, ask = quote(t)
        fills[t] = model.fills(state, None if bid is None else bid / SCALE,
                               None if ask is None else ask / SCALE, size)
        for j, s in enumerate((model.bid, model.ask)):
            if s.resting:
                ahead[t, j] = s.ahead
    return model, fills, ahead


# --- halts: we never rest through one ---------------------------------------------

def test_a_halt_drops_its_steps_and_its_events_and_starts_a_new_segment():
    b = DayBuilder(standard_book(), dt=1.0)
    b.cancel(1, 100)                  # step 0: 100 of the pre-file 300 ahead of us
    emit(b, lob.HALT, -1)             # halt
    b.cancel(1, 100)                  # inside the halt: dropped with it
    emit(b, lob.HALT, 1)              # resume
    b.add(lob.BID_SIDE, BEST_BID - TICK, 50)  # step 1: the first step after the halt
    b.cancel(1, 50)                   # step 2
    frame, flow = parse(b.day)
    assert len(frame) == flow.n_steps == 3
    assert flow.segment_start.tolist() == [True, True, False]
    sizes = flow.size[flow.kind != lob.EVENT_ADD].tolist()
    assert sizes == [100, 50]  # the cancel inside the halt is gone
    # Our bid at $100.00: 400 ahead (300 pre-file + the seed's 100), minus the
    # first cancel. After the halt our order is gone; the new one queues
    # behind everything still there (100 + 100 = 200 at $100.00).
    _, _, ahead = drive(frame, flow, lambda t: (BEST_BID, None))
    np.testing.assert_array_equal(ahead[:, 0], [300, 200, 150])


def test_nothing_rests_before_the_opening_cross():
    b = DayBuilder(standard_book(), dt=1.0)
    b.cancel(1, 100)                  # pre-open
    emit(b, lob.CROSS, BEST_BID, 5000)  # the opening cross
    b.cancel(1, 100)                  # continuous trading from here
    b.market(BID, 50)
    frame, flow = parse(b.day)
    assert len(frame) == 2 and frame["time"].iloc[0] > b.day.messages[2][0]
    assert flow.first_message.tolist() == [3, 4]


# --- frozen: no new order while we cannot act ----------------------------------------

def touch(**kw):
    row = dict(time=0.0, mid=100.0, best_bid=99.99, best_ask=100.01, bid_sz=500.0,
               ask_sz=500.0, mo_buy_vol=0.0, mo_sell_vol=0.0, bid_add_vol=0.0,
               bid_cancel_vol=0.0, ask_add_vol=0.0, ask_cancel_vol=0.0)
    row.update(kw)
    return row


def test_proportional_frozen_steps_place_no_new_order_but_keep_a_resting_one():
    # Regression (audit D1a): a quote the model declined (behind the touch)
    # was retried on every frozen step, placing an order inside a sweep.
    m = QueueCarryFill()
    m.fills(touch(best_ask=100.00), None, 100.01, 10.0)  # behind the touch: not resting
    assert not m.ask.resting
    assert m.fills(touch(mo_buy_vol=50.0), None, 100.01, 10.0, frozen=True) == (0.0, 0.0)
    assert not m.ask.resting
    assert m.fills(touch(), None, 100.01, 10.0) == (0.0, 0.0)  # a new decision: placed
    assert m.ask.resting and m.ask.ahead == 500.0
    m.fills(touch(mo_buy_vol=505.0), None, 100.01, 10.0, frozen=True)  # resting: can fill
    assert m.ask.remaining == 5.0


def test_orders_frozen_steps_place_no_new_order():
    b = DayBuilder(standard_book(), dt=1.0)
    b.cancel(1, 100)
    b.cancel(1, 100)
    frame, flow = parse(b.day)
    m = QueueCarryFill(order_flow=flow)
    rows = frame.to_dict("records")
    m.fills(rows[0], None, None, 100.0)
    m.fills(rows[1], BEST_BID / SCALE, None, 100.0, frozen=True)
    assert not m.bid.resting


# --- proportional mode: a quote the other touch locks or crosses stops resting ----

@pytest.mark.parametrize("bid, ask", [(100.01, 100.03), (100.02, 100.03)])
def test_proportional_a_locked_or_crossed_resting_quote_stops_with_no_fill(bid, ask):
    # Regression (audit D1b): the frozen 100.01 ask, with the market at
    # 100.02 / 100.03, read as "our level cleared" and sold at a stale price.
    m = QueueCarryFill()
    m.fills(touch(), None, 100.01, 10.0)
    out = m.fills(touch(best_bid=bid, best_ask=ask, mo_buy_vol=5.0), None, 100.01, 10.0,
                  frozen=True)
    assert out == (0.0, 0.0) and not m.ask.resting


# --- post_only_share: crossing limit orders --------------------------------------------

def wide():
    """$100.00 x300 bid, $100.03 x300 ask: room to improve both sides."""
    return [(1, BID, BEST_BID, 300), (2, ASK, BEST_BID + 3 * TICK, 300)]


def crossing_day(price):
    b = DayBuilder(wide(), dt=1.0)
    b.cancel(1, 10)                   # step 0: we post our ask at $100.01, alone
    b.add(BID, price, 200)            # step 1: a bid at or through our ask
    return parse(b.day)


@pytest.mark.parametrize("price", [BEST_BID + TICK, BEST_BID + 2 * TICK])
@pytest.mark.parametrize("share, expected", [(1.0, 0.0), (0.0, 60.0), (0.25, 45.0)])
def test_a_crossing_add_trades_with_us_for_the_share_that_is_not_post_only(price, share, expected):
    frame, flow = crossing_day(price)
    model, fills, _ = drive(frame, flow, lambda t: (None, BEST_BID + TICK), size=60.0,
                            post_only_share=share)
    assert fills[:, 1].tolist() == [0.0, expected]  # at our own price, $100.01
    assert model.fills_from_crossing_adds == expected


def test_an_add_that_does_not_reach_us_never_fills():
    frame, flow = crossing_day(BEST_BID)  # a bid at $100.00: below our ask
    _, fills, _ = drive(frame, flow, lambda t: (None, BEST_BID + TICK), post_only_share=0.0)
    assert fills.sum() == 0.0


def test_the_options_need_order_mode():
    with pytest.raises(ValueError, match="order mode"):
        QueueCarryFill(post_only_share=0.5)
    with pytest.raises(ValueError, match="order mode"):
        QueueCarryFill(hidden_fills=True)
    with pytest.raises(ValueError):
        QueueCarryFill(order_flow=crossing_day(BEST_BID)[1], post_only_share=1.5)


# --- hidden_fills ---------------------------------------------------------------------

def hidden_day(prices):
    b = DayBuilder(wide(), dt=1.0)
    b.cancel(1, 10)                   # step 0
    for price in prices:              # mid 100.015 before each
        b.hidden(price, 70)
    return parse(b.day)


def test_hidden_prints_that_reach_our_displayed_bid_fill_us_only_when_asked():
    # 100.01 and 100.00 are below the mid: sellers, who would have hit our
    # $100.01 bid first. 100.02 is above it: a buyer, the other side.
    frame, flow = hidden_day([BEST_BID + TICK, BEST_BID + 2 * TICK, BEST_BID])
    quote = lambda t: (BEST_BID + TICK, None)  # noqa: E731
    _, off, _ = drive(frame, flow, quote, size=100.0)
    model, on, _ = drive(frame, flow, quote, size=100.0, hidden_fills=True)
    assert off.sum() == 0.0
    assert on[:, 0].tolist() == [0.0, 70.0, 0.0, 30.0]
    assert model.fills_from_hidden == 100.0


def test_hidden_prints_never_jump_the_displayed_queue():
    frame, flow = hidden_day([BEST_BID])  # our bid joins $100.00 behind 300 displayed
    _, fills, _ = drive(frame, flow, lambda t: (BEST_BID, None), hidden_fills=True)
    assert fills.sum() == 0.0


# --- sim.latency and sim.requote_interval ------------------------------------------------

class MidQuoter:
    """Quotes mid +/- 0.01, so each posted quote names the mid it was decided on."""

    def quotes(self, mid, q, t_frac, signal, toxicity):
        return mid - 0.01, mid + 0.01


class Recorder:
    def __init__(self):
        self.seen = []

    def fills(self, state, bid_px, ask_px, quote_size, frozen=False):
        self.seen.append((round(bid_px + 0.01, 6), frozen))
        return 0.0, 0.0


TIMES = [0.0, 0.0004, 0.0010, 0.0010, 0.0030, 0.0100]


def frame_of(times):
    n = len(times)
    mid = 100.0 + np.arange(n, dtype=float)
    rows = {"time": times, "mid": mid, "best_bid": mid - 0.005, "best_ask": mid + 0.005,
            "bid_sz": 100.0, "ask_sz": 100.0}
    df = pd.DataFrame(rows)
    for col in MARKET_STATE_COLUMNS[6:]:
        df[col] = 0.0
    return df[list(MARKET_STATE_COLUMNS)]


def posted(latency=0.0, requote=0.0, open_hold=None):
    rec = Recorder()
    cfg = {"quote_size": 1.0, "max_inventory": None, "use_signal": False, "use_toxicity": False,
           "freeze_within_timestamp": True, "latency": latency, "requote_interval": requote}
    if open_hold is not None:
        cfg["open_hold"] = open_hold
    simulator.run(frame_of(TIMES), MidQuoter(), rec, cfg)
    return [m for m, _ in rec.seen], [f for _, f in rec.seen]


def test_zero_latency_is_the_freeze_rule():
    mids, frozen = posted()
    assert mids == [100, 101, 102, 102, 104, 105]  # step 3 shares step 2's timestamp
    assert frozen == [False, False, False, True, False, False]


def test_latency_delays_a_decision_until_after_seen_plus_latency():
    # Decided on the state seen at 0 s, the step-1 quotes count only for
    # messages after 0.001 s; at 0.003 s three decisions have landed and the
    # latest (decided on the state seen at 0.001 s, mid 104) wins.
    mids, frozen = posted(latency=0.001)
    assert mids == [100, 100, 100, 100, 104, 105]
    assert frozen == [False, True, True, True, False, False]


def test_requote_interval_holds_quotes_between_decisions():
    mids, frozen = posted(requote=0.002)
    assert mids == [100, 101, 101, 101, 101, 105]
    assert frozen == [False, False, True, True, True, False]


def test_latency_needs_the_freeze():
    cfg = {"quote_size": 1.0, "max_inventory": None, "use_signal": False, "use_toxicity": False,
           "latency": 0.001}
    with pytest.raises(ValueError, match="freeze"):
        simulator.run(frame_of(TIMES), MidQuoter(), Recorder(), cfg)


def test_a_filled_side_is_not_reposted_while_a_decision_is_in_flight():
    class FillFirstAsk(Recorder):
        def fills(self, state, bid_px, ask_px, quote_size, frozen=False):
            super().fills(state, bid_px, ask_px, quote_size, frozen)
            self.asks = getattr(self, "asks", []) + [ask_px]
            return 0.0, (quote_size if len(self.asks) == 1 else 0.0)

    rec = FillFirstAsk()
    cfg = {"quote_size": 1.0, "max_inventory": None, "use_signal": False, "use_toxicity": False,
           "freeze_within_timestamp": True, "latency": 0.001}
    simulator.run(frame_of(TIMES), MidQuoter(), rec, cfg)
    assert math.isnan(rec.asks[1]) and math.isnan(rec.asks[3])  # filled: gone until step 4
    assert rec.asks[4] == pytest.approx(104.01)


# --- sim.open_hold: no resting quote during the opening release ------------------------------

def test_open_hold_posts_nothing_before_first_time_plus_hold():
    mids, _ = posted(open_hold=0.003)
    assert all(math.isnan(m) for m in mids[:4])      # times 0 .. 0.001 < 0.003
    assert mids[4:] == [104, 105]                     # from 0.003 on, quoting as usual


def test_open_hold_zero_or_absent_changes_nothing():
    assert posted(open_hold=0.0) == posted() == posted(open_hold=None)


def test_open_hold_with_latency_never_posts_inside_the_hold():
    mids, _ = posted(latency=0.001, open_hold=0.001)
    assert all(math.isnan(m) for m in mids[:4])
    assert mids[4:] == [104, 105]


def test_open_hold_must_not_be_negative():
    with pytest.raises(ValueError):
        posted(open_hold=-1.0)


def test_open_hold_takes_no_fills_on_a_real_queue_day():
    # our ask alone at $100.01 is crossed by a bid at step 1 (not post-only: we fill);
    # holding past step 1 leaves nothing resting, so nothing fills
    class AskOnly:
        def quotes(self, mid, q, t_frac, signal, toxicity):
            return math.nan, (BEST_BID + TICK) / SCALE

    def run(hold):
        frame, flow = crossing_day(BEST_BID + TICK)
        cfg = {"quote_size": 60.0, "max_inventory": None, "use_signal": False,
               "use_toxicity": False, "freeze_within_timestamp": True, "open_hold": hold}
        res = simulator.run(frame, AskOnly(), QueueCarryFill(order_flow=flow, post_only_share=0.0), cfg)
        return res["fill_sell"].tolist()

    assert run(0.0) == [0.0, 60.0]
    assert run(10.0) == [0.0, 0.0]
