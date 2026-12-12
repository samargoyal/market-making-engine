"""QueueCarryFill (docs/03): proportional mode, order mode, and the regression
against IntensityFill.

docs/03's acceptance tests are numbered 1–6 in the names. Order mode is
checked twice: on scripted scenarios with hand-computed queues, and against
``order_book_fixture.counterfactual``, an independent FIFO exchange that
replays the day with our order actually in the book.
"""
import math

import numpy as np
import pandas as pd
import pytest

from mm_engine import lob, simulator, synth
from mm_engine.adverse_selection import spread_decomposition
from mm_engine.attribution import metrics
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.fill_model import IntensityFill, QueueCarryFill
from order_book_fixture import (
    ASK,
    BEST_ASK,
    BEST_BID,
    BID,
    TICK,
    DayBuilder,
    counterfactual,
    random_order_day,
    standard_book,
)

SCALE = lob.PRICE_SCALE

# --- proportional mode (no order ids): docs/03's algorithm on the frame --------


def touch(**kw):
    """One canonical row: $99.99 / $100.01 touch, 500 a side, no flow."""
    row = dict(time=0.0, mid=100.0, best_bid=99.99, best_ask=100.01, bid_sz=500.0,
               ask_sz=500.0, mo_buy_vol=0.0, mo_sell_vol=0.0, bid_add_vol=0.0,
               bid_cancel_vol=0.0, ask_add_vol=0.0, ask_cancel_vol=0.0)
    row.update(kw)
    return row


def test_1_proportional_deep_queue_without_trades_never_fills():
    m = QueueCarryFill()
    for _ in range(50):
        assert m.fills(touch(ask_add_vol=20.0, bid_add_vol=20.0), 99.99, 100.01, 10.0) == (0.0, 0.0)
    assert m.ask.ahead == 500.0 and m.bid.ahead == 500.0
    assert m.ask.behind == 50 * 20.0


def test_1_proportional_trades_smaller_than_the_queue_ahead_never_fill():
    m = QueueCarryFill()
    for _ in range(4):
        assert m.fills(touch(mo_buy_vol=100.0), None, 100.01, 10.0) == (0.0, 0.0)
    assert m.ask.ahead == 100.0


def test_2_proportional_improving_order_is_alone_and_fills_on_the_first_market_order():
    m = QueueCarryFill()
    assert m.fills(touch(mo_buy_vol=3.0), None, 100.00, 10.0) == (0.0, 3.0)
    assert m.ask.ahead == 0.0 and m.ask.remaining == 7.0


def test_3_proportional_cancels_advance_us_without_any_trade():
    m = QueueCarryFill()
    m.fills(touch(ask_add_vol=300.0), None, 100.01, 10.0)  # ahead 500, behind 300
    m.fills(touch(ask_cancel_vol=400.0), None, 100.01, 10.0)  # no trade
    # Cancels come off the others pro rata: 400 * 500/800 ahead, 400 * 300/800 behind.
    assert m.ask.ahead == pytest.approx(250.0) and m.ask.behind == pytest.approx(150.0)
    assert m.fills(touch(mo_buy_vol=255.0), None, 100.01, 10.0) == (0.0, 5.0)


def test_proportional_cancels_are_apportioned_over_the_other_orders_only():
    # docs/03 writes tot = q_ahead + q_behind + our_remaining. We never cancel,
    # so every cancel is someone else's: including our size would understate
    # the advance (here 300 * 300/700 = 128.6 instead of 150).
    m = QueueCarryFill()
    m.fills(touch(ask_sz=300.0, ask_add_vol=300.0), None, 100.01, 100.0)
    m.fills(touch(ask_sz=300.0, ask_cancel_vol=300.0), None, 100.01, 100.0)
    assert m.ask.ahead == pytest.approx(150.0) and m.ask.behind == pytest.approx(150.0)


def test_proportional_leftover_market_volume_consumes_the_queue_behind_us():
    m = QueueCarryFill()
    m.fills(touch(ask_add_vol=300.0), None, 100.01, 10.0)
    assert m.fills(touch(mo_buy_vol=600.0), None, 100.01, 10.0) == (0.0, 10.0)
    assert m.ask.ahead == 0.0 and m.ask.behind == 210.0 and not m.ask.resting


@pytest.mark.parametrize("seed", range(5))
def test_4_proportional_conservation_on_random_flow(seed):
    rng = np.random.default_rng(seed)
    m = QueueCarryFill()
    size = 7.0
    for _ in range(3000):
        bb = 99.99 + 0.01 * int(rng.integers(-1, 2))
        state = touch(best_bid=bb, best_ask=bb + 0.02, bid_sz=float(rng.integers(1, 50)),
                      ask_sz=float(rng.integers(1, 50)), mo_buy_vol=float(rng.poisson(3.0)),
                      mo_sell_vol=float(rng.poisson(3.0)), bid_add_vol=float(rng.poisson(2.0)),
                      ask_add_vol=float(rng.poisson(2.0)), bid_cancel_vol=float(rng.poisson(2.0)),
                      ask_cancel_vol=float(rng.poisson(2.0)))
        bid = bb + 0.01 * int(rng.integers(-1, 2)) if rng.random() < 0.9 else None
        ask = bb + 0.02 + 0.01 * int(rng.integers(-1, 2)) if rng.random() < 0.9 else None
        before = {s: (q.remaining if q.resting else 0.0) for s, q in (("b", m.bid), ("a", m.ask))}
        fb, fa = m.fills(state, bid, ask, size)
        for fill, q, prev in ((fb, m.bid, before["b"]), (fa, m.ask, before["a"])):
            assert 0.0 <= fill <= size
            assert 0.0 <= q.remaining <= size
            assert q.ahead >= 0.0 and q.behind >= 0.0
            # without a re-placement this step, the fill came out of what was left
            if q.remaining + fill <= prev + 1e-12:
                assert q.remaining == pytest.approx(prev - fill)


def test_5_proportional_reprice_resets_the_queue_per_the_rule():
    m = QueueCarryFill()
    m.fills(touch(ask_add_vol=100.0), None, 100.01, 10.0)
    assert (m.ask.ahead, m.ask.behind) == (500.0, 100.0)  # join: the whole touch ahead
    m.fills(touch(ask_sz=600.0), None, 100.01, 10.0)  # same price: queue kept
    assert m.ask.ahead == 500.0
    m.fills(touch(ask_sz=600.0), None, 100.00, 10.0)  # improve: alone
    assert (m.ask.ahead, m.ask.behind) == (0.0, 0.0)
    m.fills(touch(ask_sz=600.0), None, 100.01, 10.0)  # back: the back of the queue
    assert m.ask.ahead == 600.0
    m.fills(touch(ask_sz=600.0), None, 100.02, 10.0)  # behind the touch: not resting
    assert not m.ask.resting


def test_proportional_a_reprice_on_one_side_leaves_the_other_alone():
    m = QueueCarryFill()
    m.fills(touch(), 99.99, 100.01, 10.0)
    m.fills(touch(bid_cancel_vol=100.0, ask_cancel_vol=100.0), 99.99, 100.01, 10.0)
    m.fills(touch(), 100.00, 100.01, 10.0)  # bid improves; the ask keeps its place
    assert m.bid.ahead == 0.0 and m.ask.ahead == 400.0


def test_proportional_touch_moving_past_us_takes_us_off_the_touch():
    m = QueueCarryFill()
    m.fills(touch(), None, 100.01, 10.0)
    # The best ask improves to 100.00: our 100.01 ask is no longer at the touch.
    assert m.fills(touch(best_ask=100.00, mo_buy_vol=900.0), None, 100.01, 10.0) == (0.0, 0.0)
    assert not m.ask.resting


def test_proportional_our_level_clearing_leaves_us_alone_at_the_front():
    m = QueueCarryFill()
    m.fills(touch(), None, 100.01, 10.0)
    # The best ask worsens to 100.02 with our 100.01 still quoted: the 100.01
    # level cleared, so nobody is left ahead of us.
    assert m.fills(touch(best_ask=100.02, mo_buy_vol=4.0), None, 100.01, 10.0) == (0.0, 4.0)


def test_proportional_crossing_or_unquoted_sides_never_fill():
    m = QueueCarryFill()
    rich = touch(mo_buy_vol=900.0, mo_sell_vol=900.0)
    assert m.fills(rich, 100.01, 99.99, 10.0) == (0.0, 0.0)  # both would cross
    assert m.fills(rich, None, math.nan, 10.0) == (0.0, 0.0)
    with pytest.raises(ValueError):
        m.fills(rich, 99.99, 100.01, 0.0)


def test_proportional_net_size_fallback_infers_cancels_and_adds_one_step_late():
    m = QueueCarryFill(flows_observed=False)
    m.fills(touch(mo_buy_vol=100.0), None, 100.01, 10.0)  # ahead 500 -> 400
    # The size went 500 -> 300 with 100 executed: 100 cancelled, nothing added.
    m.fills(touch(ask_sz=300.0), None, 100.01, 10.0)
    assert m.ask.ahead == pytest.approx(300.0) and m.ask.behind == 0.0
    # 300 -> 450 with nothing executed: 150 added, behind us. Then this
    # step's own 50 executed drains the front: ahead 300 -> 250.
    m.fills(touch(ask_sz=450.0, mo_buy_vol=50.0), None, 100.01, 10.0)
    assert m.ask.ahead == pytest.approx(250.0) and m.ask.behind == pytest.approx(150.0)
    # 450 -> 430 with 50 executed: 30 added (behind), nothing cancelled.
    m.fills(touch(ask_sz=430.0), None, 100.01, 10.0)
    assert m.ask.ahead == pytest.approx(250.0) and m.ask.behind == pytest.approx(180.0)


def test_proportional_net_size_fallback_skips_a_moved_touch():
    m = QueueCarryFill(flows_observed=False)
    m.fills(touch(), None, 100.01, 10.0)
    m.fills(touch(best_bid=99.98, best_ask=100.02, ask_sz=50.0), None, 100.01, 10.0)
    assert m.ask.ahead == 0.0  # level cleared, not "450 cancelled from a queue of 500"


# --- order mode (order ids): true queue position --------------------------------


def parse(day):
    """The canonical frame and the order flow for a fixture day, in memory."""
    messages = pd.DataFrame(day.messages, columns=list(lob.MESSAGE_COLUMNS)).astype(
        {c: "int64" for c in lob.MESSAGE_COLUMNS[1:]}
    )
    book = np.asarray(day.rows, dtype=np.int64)
    book_l1 = pd.DataFrame(book[:, :4], columns=list(lob.BOOK_L1_COLUMNS))
    return (lob.market_state_from_lobster(messages, book_l1),
            lob.order_flow_from_lobster(messages, book))


def step_at(flow, message):
    """The step whose first message is ``message``."""
    (hit,) = np.flatnonzero(flow.first_message == message)
    return int(hit)


def drive(frame, flow, quote, size=100.0):
    """Run an order-mode model over the frame. ``quote(t) -> (bid, ask)`` in
    LOBSTER integer prices or None. Returns the model, per-step fills (n, 2)
    and per-step ``ahead`` (n, 2; NaN while not resting)."""
    model = QueueCarryFill(order_flow=flow)
    rows = frame.to_dict("records")
    fills = np.zeros((len(rows), 2))
    ahead = np.full((len(rows), 2), np.nan)
    for t, state in enumerate(rows):
        bid, ask = quote(t)
        fills[t] = model.fills(state, None if bid is None else bid / SCALE,
                               None if ask is None else ask / SCALE, size)
        for j, side in enumerate((model.bid, model.ask)):
            if side.resting:
                ahead[t, j] = side.ahead
    return model, fills, ahead


def scripted(initial=None, levels=5):
    return DayBuilder(standard_book() if initial is None else initial, levels=levels, dt=1.0)


def wide_book():
    """The standard book with the asks a tick higher: a two-tick spread,
    room for a price-to-comply bid ranked at $100.01."""
    return [(o, side, px + TICK if side == ASK else px, sz) for o, side, px, sz in standard_book()]


def bid_from(start, price):
    return lambda t: (price if t >= start else None, None)


# The standard book: one pre-file order of 300 per level, bids from $100.00
# down, asks from $100.01 up; the builder's seed adds 100 at the best bid
# (message 0). So 100.00 holds 400: 300 pre-file, then 100 in-file.


def test_1_orders_deep_queue_never_fills_while_volume_is_ahead():
    b = scripted()
    first = b.add(BID, BEST_BID, 200)  # step 0: placed before this add, so it is behind us
    b.add(BID, BEST_BID - TICK, 500)
    b.cancel(first)
    b.market(ASK, 200)                  # buyers: the other side
    b.hidden(BEST_BID)                  # no displayed queue moves
    b.market(BID, 300)                  # takes the pre-file 300 ahead of us
    frame, flow = parse(b.day)
    model, fills, ahead = drive(frame, flow, bid_from(0, BEST_BID))
    assert fills.sum() == 0.0
    np.testing.assert_array_equal(ahead[:, 0], [400, 400, 400, 400, 400, 100])
    assert model.priority_anomalies == 0


def test_2_orders_improving_quote_is_alone_and_fills_on_the_first_sell():
    initial = [(1, BID, BEST_BID, 300), (2, ASK, BEST_BID + 3 * TICK, 300)]
    b = scripted(initial)
    b.add(ASK, BEST_BID + 4 * TICK, 100)
    b.market(BID, 150)  # prints at 100.00, below our 100.01: it reached us first
    frame, flow = parse(b.day)
    model, fills, ahead = drive(frame, flow, bid_from(0, BEST_BID + TICK), size=50.0)
    assert ahead[0, 0] == 0.0
    assert fills[:, 0].tolist() == [0.0, 50.0]


def test_3_orders_cancels_ahead_advance_us_exactly_then_a_trade_fills_us():
    b = scripted()
    behind = b.add(BID, BEST_BID, 200)  # step 0 (we are placed before it)
    b.cancel(1, 100)                     # pre-file order ahead: partial
    b.cancel(b.seed)                     # in-file order ahead: delete
    b.cancel(behind)                     # behind us: no change
    b.cancel(1)                          # the last 200 ahead
    b.add(BID, BEST_BID, 300)
    b.market(BID, 150)                   # hits the newest order: behind us
    frame, flow = parse(b.day)
    model, fills, ahead = drive(frame, flow, bid_from(0, BEST_BID))
    np.testing.assert_array_equal(ahead[:6, 0], [400, 300, 200, 200, 0, 0])
    assert fills[:, 0].tolist() == [0, 0, 0, 0, 0, 0, 100]
    assert model.priority_anomalies == 0


def test_5_orders_reprice_resets_priority_and_a_steady_quote_keeps_it():
    b = scripted()
    b.add(BID, BEST_BID, 200)            # step 0: we join 100.00 behind 400
    b.add(BID, BEST_BID, 100)            # step 1: same price, queue kept
    b.add(BID, BEST_BID - TICK, 50)      # step 2: we move to 99.99, behind 300
    b.add(ASK, BEST_ASK, 10)             # step 3: back to 100.00: behind all 700
    frame, flow = parse(b.day)
    prices = [BEST_BID, BEST_BID, BEST_BID - TICK, BEST_BID]
    _, _, ahead = drive(frame, flow, lambda t: (prices[t], None))
    np.testing.assert_array_equal(ahead[:, 0], [400, 400, 300, 700])


def test_orders_a_reprice_on_one_side_leaves_the_other_alone():
    b = scripted()
    b.cancel(5, 100)  # pre-file ask at 100.01, ahead of our ask
    b.add(BID, BEST_BID, 10)
    frame, flow = parse(b.day)
    bids = [BEST_BID, BEST_BID - TICK]
    _, _, ahead = drive(frame, flow, lambda t: (bids[t], BEST_ASK))
    np.testing.assert_array_equal(ahead[:, 1], [200, 200])
    np.testing.assert_array_equal(ahead[:, 0], [400, 300])


def test_orders_hidden_executions_never_fill_us():
    initial = [(1, BID, BEST_BID, 300), (2, ASK, BEST_BID + 3 * TICK, 300)]
    b = scripted(initial)
    for price in (BEST_BID + TICK, BEST_BID + 2 * TICK, BEST_BID):
        b.hidden(price, 500)
    frame, flow = parse(b.day)
    _, fills, ahead = drive(frame, flow, bid_from(0, BEST_BID + TICK))
    assert fills.sum() == 0.0 and (ahead[:, 0] == 0.0).all()


def test_orders_better_priced_executions_skip_us_and_a_sweep_through_our_level_fills_us():
    b = scripted()
    b.market(BID, 400)  # all of 100.00: better than our 99.99
    b.market(BID, 400)  # 99.99's pre-file 300 (ahead), then 100 at 99.98: past us
    frame, flow = parse(b.day)
    model, fills, ahead = drive(frame, flow, bid_from(0, BEST_BID - TICK), size=60.0)
    # steps: two executions (100.00), then two (99.99, 99.98)
    assert fills[:, 0].tolist() == [0, 0, 0, 60]
    np.testing.assert_array_equal(ahead[:3, 0], [300, 300, 0])
    assert model.priority_anomalies == 0


# Nasdaq's price-to-comply orders display at p but rank (and print) a tick
# better, non-displayed: they trade before p's displayed queue.


def test_orders_a_price_to_comply_order_arriving_after_us_still_trades_first():
    b = scripted(wide_book())
    b.add(BID, BEST_BID, 100, comply=True)  # step 0, after our placement: displayed 100.00
    b.market(BID, 900)  # it (100 @ 100.01), then 400 ahead of us @ 100.00, then 99.99, 99.98
    frame, flow = parse(b.day)
    prints = [m[4] for m in b.day.messages if m[1] == 4]
    assert prints[0] == BEST_BID + TICK and prints[3] == BEST_BID - TICK
    model, fills, ahead = drive(frame, flow, bid_from(0, BEST_BID), size=200.0)
    assert ahead[0, 0] == 400  # it was not in the queue we joined
    # no fill and no priority anomaly from its print; the 99.99 print reaches us
    assert fills[:5, 0].tolist() == [0, 0, 0, 0, 200]
    assert model.priority_anomalies == 0


def test_orders_a_price_to_comply_print_does_not_reach_us_even_with_nothing_ahead():
    b = scripted(wide_book())
    b.cancel(1)                              # step 0: the 400 ahead of us leave
    b.cancel(b.seed)
    b.add(BID, BEST_BID, 100, comply=True)   # displayed at our 100.00, ranked 100.01
    b.market(BID, 100)                       # takes it at 100.01: never reached 100.00
    b.market(BID, 50)                        # 99.99: past us
    frame, flow = parse(b.day)
    _, fills, ahead = drive(frame, flow, bid_from(0, BEST_BID), size=80.0)
    assert ahead[1, 0] == 0
    assert fills[:, 0].tolist() == [0, 0, 0, 0, 50]


def test_orders_a_midpoint_execution_does_not_fill_us_and_reads_as_a_cancel():
    # Regression (AAPL, MSFT, MU 2019-08-30; PFE 2019-07-30): a displayed bid
    # at the touch executes at the MIDPOINT of a one-tick spread (ITCH "C",
    # a non-display price), with a hidden print of the same trade. Nobody
    # sold at the bid: it never fills our bid there, and in the canonical
    # frame it is the order leaving the touch queue, not a sell market order.
    b = scripted()                          # $100.00 / $100.01: mid $100.005
    b.cancel(1)                             # step 0: nothing ahead of us at 100.00
    b.cancel(b.seed)
    behind = b.add(BID, BEST_BID, 100)      # joins behind us
    b.market(BID, 100)                      # it executes (printed at the mid, below)
    mid = BEST_BID + TICK // 2
    b.hidden(mid, 100)                      # the hidden half of that trade
    b.market(BID, 50)                       # 99.99: through our level
    (k,) = [i for i, m in enumerate(b.day.messages) if m[1] == 4 and m[2] == behind]
    t, typ, oid, size, _, side = b.day.messages[k]
    b.day.messages[k] = (t, typ, oid, size, mid, side)
    frame, flow = parse(b.day)
    _, fills, ahead = drive(frame, flow, bid_from(0, BEST_BID), size=80.0)
    s = step_at(flow, k)
    assert ahead[s, 0] == 0 and fills[s, 0] == 0
    assert fills[:, 0].sum() == 50 and fills[-1, 0] == 50
    assert frame.loc[s, "mo_sell_vol"] == 0 and frame.loc[s, "bid_cancel_vol"] == 100
    assert frame["mo_sell_vol"].sum() == 50  # the 99.99 sell only (the mid print is unsigned)


def test_orders_a_displayed_order_beats_a_non_displayed_one_at_its_price():
    b = scripted(wide_book())
    b.add(BID, BEST_BID, 100, comply=True)   # step 0: ranked 100.01, where we display
    b.market(BID, 150)                       # 100 of it @ 100.01, then 50 @ 100.00
    frame, flow = parse(b.day)
    _, fills, ahead = drive(frame, flow, bid_from(0, BEST_BID + TICK), size=120.0)
    assert ahead[0, 0] == 0
    # we display at 100.01, so the aggressor took us before it: both prints reach us
    assert fills[:, 0].tolist() == [0, 100, 20]


def test_orders_true_priority_at_a_deeper_level():
    b = scripted()
    b.add(BID, BEST_BID - 2 * TICK, 100)  # behind us at 99.98
    b.cancel(3)                           # the pre-file 300 ahead of us at 99.98
    b.market(BID, 1000)                   # 100.00 (400), 99.99 (300), then 99.98: us first
    frame, flow = parse(b.day)
    _, fills, ahead = drive(frame, flow, bid_from(0, BEST_BID - 2 * TICK), size=80.0)
    assert ahead[0, 0] == 300 and ahead[1, 0] == 0
    # steps 2-6 are the sweep's executions: 100.00 twice, 99.99, 99.98 (behind us), 99.97
    assert fills[:6, 0].tolist() == [0, 0, 0, 0, 0, 80]


def test_orders_a_crossing_quote_or_one_beyond_the_visible_book_does_not_rest():
    b = scripted(levels=2)
    b.market(BID, 1100)  # down to 99.97
    b.market(ASK, 1100)  # up to 100.04
    frame, flow = parse(b.day)
    best = frame[["best_bid", "best_ask"]].to_numpy() * SCALE
    crossing = lambda t: (round(best[t, 1]), round(best[t, 0]))  # noqa: E731  (each step's book)
    _, fills, ahead = drive(frame, flow, crossing)
    assert fills.sum() == 0.0 and np.isnan(ahead).all()
    # The 4th level, with 2 visible: unknown size ahead, so the order is not placed.
    beyond = lambda t: (BEST_BID - 3 * TICK, BEST_ASK + 3 * TICK) if t == 0 else (None, None)  # noqa: E731
    _, fills, ahead = drive(frame, flow, beyond)
    assert fills.sum() == 0.0 and np.isnan(ahead).all()


def test_orders_executions_behind_us_with_volume_ahead_count_as_anomalies():
    level = np.array([[BEST_BID, BEST_BID - TICK]] * 2)
    asks = np.array([[BEST_ASK, BEST_ASK + TICK]] * 2)
    sizes = np.array([[300, 300]] * 2)
    flow = lob.OrderFlow(
        time=np.array([1.0, 2.0]), first_message=np.array([1, 2]),
        bid_px=level, bid_sz=sizes, ask_px=asks, ask_sz=sizes,
        event_start=np.array([0, 0, 1]), side=np.array([BID], dtype=np.int8),
        kind=np.array([lob.EVENT_EXEC], dtype=np.int8), price=np.array([BEST_BID]),
        print_price=np.array([BEST_BID]),
        size=np.array([100.0]), birth=np.array([5]),
    )
    model = QueueCarryFill(order_flow=flow)
    model.fills({"time": 1.0}, BEST_BID / SCALE, None, 10.0)
    assert model.fills({"time": 2.0}, BEST_BID / SCALE, None, 10.0) == (0.0, 0.0)
    assert model.priority_anomalies == 1 and model.bid.ahead == 300


def test_orders_refuse_a_frame_they_were_not_built_for():
    b = scripted()
    b.add(BID, BEST_BID, 10)
    frame, flow = parse(b.day)
    model = QueueCarryFill(order_flow=flow)
    with pytest.raises(ValueError, match="order-flow time"):
        model.fills({**frame.iloc[0].to_dict(), "time": 0.5}, None, None, 1.0)
    model = QueueCarryFill(order_flow=flow)
    model.fills(frame.iloc[0].to_dict(), None, None, 1.0)
    with pytest.raises(IndexError):
        model.fills(frame.iloc[0].to_dict(), None, None, 1.0)


@pytest.mark.parametrize("seed", range(4))
def test_4_orders_conservation_with_random_quotes(seed):
    day = random_order_day(seed, n_messages=600)
    frame, flow = parse(day)
    rng = np.random.default_rng(100 + seed)
    size = 250.0
    model = QueueCarryFill(order_flow=flow)
    for t, state in enumerate(frame.to_dict("records")):
        bid = state["best_bid"] - 0.01 * int(rng.integers(-1, 4)) if rng.random() < 0.95 else None
        ask = state["best_ask"] + 0.01 * int(rng.integers(-1, 4)) if rng.random() < 0.95 else None
        if t % 7:  # mostly keep the previous quote, so queues build up
            bid, ask = (model.bid.price / SCALE if model.bid.price is not None else bid,
                        model.ask.price / SCALE if model.ask.price is not None else ask)
        before = [s.remaining if s.resting else 0.0 for s in (model.bid, model.ask)]
        out = model.fills(state, bid, ask, size)
        for fill, s, prev in zip(out, (model.bid, model.ask), before):
            assert 0.0 <= fill <= size
            assert 0.0 <= s.remaining <= size and s.ahead >= 0.0
            if s.remaining + fill <= prev:
                assert s.remaining == prev - fill
    assert model.priority_anomalies == 0


def placements(day, flow, rng, n):
    """Random (step, side, price) placements at action starts, inside the book."""
    starts = {first for _, first, _, _ in day.actions}
    steps = [t for t in range(flow.n_steps - 50) if int(flow.first_message[t]) in starts]
    out = []
    for t in rng.choice(steps, size=n, replace=False):
        side = BID if rng.random() < 0.5 else ASK
        px = flow.bid_px[t] if side == BID else flow.ask_px[t]
        other = flow.ask_px[t, 0] if side == BID else flow.bid_px[t, 0]
        choices = [int(p) for p in px[:4] if abs(p) < 9_000_000_000]
        improve = int(px[0]) + side * TICK
        if (improve < other) if side == BID else (improve > other):
            choices.append(improve)
        out.append((int(t), side, int(rng.choice(choices))))
    return out


@pytest.mark.parametrize("seed", range(6))
def test_orders_match_a_fifo_exchange_with_our_order_in_the_book(seed):
    """Fills and queue position equal a replay with our order really resting.

    The counterfactual exchange inserts our order at the back of its level
    and lets every market order walk the queues, ours included. Order mode
    sees only the real stream, so this checks every rule at once: pre-file
    orders, replaces, partial cancels, sweeps through levels, hidden and
    price-to-comply executions, and deeper levels.
    """
    day = random_order_day(seed, n_messages=1200)
    frame, flow = parse(day)
    last = np.append(flow.first_message[1:], len(day.messages)) - 1
    rng = np.random.default_rng(seed)
    filled_somewhere = 0
    for t0, side, price in placements(day, flow, rng, 12):
        size = float(rng.integers(1, 6) * 100)
        want_fill, want_ahead = counterfactual(day, side, price, int(flow.first_message[t0]), int(size))
        j = 0 if side == BID else 1
        model = QueueCarryFill(order_flow=flow)
        got_fill = np.zeros(flow.n_steps)
        total = 0.0
        for t, state in enumerate(frame.to_dict("records")):
            quoting = t >= t0 and total < size  # stop once fully filled: no re-placement
            px = price / SCALE if quoting else None
            out = model.fills(state, px if j == 0 else None, px if j == 1 else None, size)
            total += out[j]
            got_fill[t] = total
            if t < t0:
                continue
            k = last[t]
            if not math.isnan(want_fill[k]):
                assert got_fill[t] == want_fill[k], (seed, t0, side, price, t)
            if not math.isnan(want_ahead[k]):
                assert (model.bid if j == 0 else model.ask).ahead == want_ahead[k], (seed, t0, t)
        assert model.priority_anomalies == 0
        filled_somewhere += total > 0
    assert filled_somewhere >= 3  # the check exercised real fills


# --- docs/03 test 6: the regression against IntensityFill -------------------------

REGRESSION_SIM = dict(quote_size=1.0, max_inventory=50, use_signal=False,
                      use_toxicity=False, tick_size=0.01)


def regression_pair(seed, info_strength, sigma=0.002, n=20_000, horizon=5):
    """The queue model and IntensityFill on the same synthetic data and quoter.

    Synthetic, so proportional mode with flows inferred from net size changes.
    gamma puts the reservation price one spread away at half the cap.
    """
    df = synth.generate(n=n, seed=seed, sigma=sigma, info_strength=info_strength, mo_rate=2.0)
    out = {}
    for name, model in (("queue", QueueCarryFill(flows_observed=False)),
                        ("intensity", IntensityFill(A=2.8, kappa=250.0, rng=1))):
        quoter = ASQuoter(gamma=0.01 / (25 * sigma**2), kappa=250.0, sigma=sigma)
        res = simulator.run(df, quoter, model, REGRESSION_SIM)
        out[name] = (metrics(res)["fill_rate"], spread_decomposition(res, horizon))
    (fq, q), (fi, i) = out["queue"], out["intensity"]
    z = (q["adverse_selection"] - i["adverse_selection"]) / math.hypot(
        q["adverse_selection_se"], i["adverse_selection_se"])
    return fq, fi, z


@pytest.mark.parametrize("seed", range(3))
def test_6_queue_fills_less_often_and_more_adversely_than_intensity_on_informed_flow(seed):
    fill_queue, fill_intensity, z = regression_pair(seed, info_strength=0.3)
    assert fill_queue < 0.5 * fill_intensity
    assert z > 2.0


@pytest.mark.parametrize("seed", range(3))
def test_6_control_without_informed_flow_the_adverse_selection_gap_vanishes(seed):
    # The gap above comes from the flow's information, not from queue mechanics.
    fill_queue, fill_intensity, z = regression_pair(seed, info_strength=0.0)
    assert fill_queue < 0.5 * fill_intensity
    assert abs(z) < 2.0
