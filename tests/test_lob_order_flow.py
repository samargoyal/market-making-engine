"""lob.OrderFlow: the order-level view that powers QueueCarryFill's order mode."""
import warnings

import numpy as np
import pandas as pd
import pytest

from mm_engine import lob
from order_book_fixture import (
    ASK,
    BEST_ASK,
    BEST_BID,
    BID,
    TICK,
    DayBuilder,
    random_order_day,
    standard_book,
)


def parsed(day):
    messages = pd.DataFrame(day.messages, columns=list(lob.MESSAGE_COLUMNS)).astype(
        {c: "int64" for c in lob.MESSAGE_COLUMNS[1:]}
    )
    return messages, np.asarray(day.rows, dtype=np.int64)


def build(day, bin_events=1):
    messages, book = parsed(day)
    book_l1 = pd.DataFrame(book[:, :4], columns=list(lob.BOOK_L1_COLUMNS))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        frame = lob.market_state_from_lobster(messages, book_l1, bin_events)
    return messages, frame, lob.order_flow_from_lobster(messages, book, bin_events)


@pytest.mark.parametrize("seed, bin_events", [(0, 1), (1, 1), (2, 3)])
def test_order_flow_is_aligned_row_for_row_with_the_frame(seed, bin_events):
    day = random_order_day(seed)
    messages, frame, flow = build(day, bin_events)
    first, _ = lob.step_boundaries(messages, parsed(day)[1], bin_events)
    assert flow.n_steps == len(frame)
    np.testing.assert_array_equal(flow.time, frame["time"].to_numpy())
    np.testing.assert_array_equal(flow.first_message, first)
    np.testing.assert_allclose(flow.bid_px[:, 0] / lob.PRICE_SCALE, frame["best_bid"])
    np.testing.assert_allclose(flow.ask_px[:, 0] / lob.PRICE_SCALE, frame["best_ask"])
    np.testing.assert_array_equal(flow.bid_sz[:, 0], frame["bid_sz"])
    np.testing.assert_array_equal(flow.ask_sz[:, 0], frame["ask_sz"])


@pytest.mark.parametrize("seed", range(3))
def hidden_side(book, messages, k):
    """The side a hidden execution traded against, by the quote rule (None at the mid)."""
    twice_mid = book[k - 1, 0] + book[k - 1, 2]
    price = 2 * messages["price"].to_numpy()[k]
    return None if price == twice_mid else (ASK if price > twice_mid else BID)


@pytest.mark.parametrize("seed", range(3))
def test_each_step_holds_its_book_messages_in_order(seed):
    day = random_order_day(seed)
    messages, _, flow = build(day)
    book = parsed(day)[1]
    _, last = lob.step_boundaries(messages, book)
    typ = messages["type"].to_numpy()
    kinds = {1: lob.EVENT_ADD, 2: lob.EVENT_CANCEL, 3: lob.EVENT_CANCEL, 4: lob.EVENT_EXEC,
             5: lob.EVENT_HIDDEN}
    n_hidden = 0
    for t in range(flow.n_steps):
        span = range(flow.first_message[t], last[t] + 1)
        want = [k for k in span
                if typ[k] in kinds and (typ[k] != 5 or hidden_side(book, messages, k) is not None)]
        got = slice(flow.event_start[t], flow.event_start[t + 1])
        assert flow.kind[got].tolist() == [kinds[typ[k]] for k in want]
        assert flow.size[got].tolist() == messages["size"].to_numpy()[want].tolist()
        sides = [hidden_side(book, messages, k) if typ[k] == 5 else messages["direction"][k]
                 for k in want]
        assert flow.side[got].tolist() == sides
        n_hidden += sum(typ[k] == 5 for k in want)
    assert flow.event_start[-1] == len(flow.kind)
    assert n_hidden > 0  # hidden executions were exercised


def test_births_and_displayed_prices_come_from_the_add_and_prints_from_the_message():
    day = random_order_day(4, price_to_comply=0.5)
    messages, _, flow = build(day)
    adds = {oid: (k, price) for k, (_, typ, oid, _, price, _) in enumerate(day.messages) if typ == 1}
    initial = {oid: price for oid, _, price, _ in day.initial}
    events = np.flatnonzero(flow.kind != lob.EVENT_HIDDEN)  # hidden prints: own test
    on_book = [k for k in range(flow.first_message[0], len(day.messages))
               if day.messages[k][1] in (1, 2, 3, 4)]
    assert len(events) == len(on_book)
    printed_through = 0
    for e, k in zip(events, on_book):
        oid, price = day.messages[k][2], day.messages[k][4]
        assert flow.print_price[e] == price
        if oid in adds:
            assert flow.birth[e] == adds[oid][0] and flow.price[e] == adds[oid][1]
            printed_through += price != adds[oid][1]
        else:
            assert flow.birth[e] == lob.PRE_FILE and flow.price[e] == initial[oid] == price
    assert printed_through > 10  # the price-to-comply prints were exercised
    assert flow.n_prefile_exec_off_book == 0


def test_a_prefile_execution_off_every_visible_level_is_counted():
    b = DayBuilder(standard_book(), dt=1.0)
    b.market(BID, 100)  # the pre-file 300 at 100.00
    day = b.day
    t, typ, oid, size, price, side = day.messages[-1]
    day.messages[-1] = (t, typ, oid, size, price + TICK, side)  # 100.01: no bid level
    _, _, flow = build(day)
    assert flow.n_prefile_exec_off_book == 1
    assert flow.price[-1] == BEST_BID + TICK  # no add to correct it from: hence the count


def test_events_of_a_dropped_one_sided_step_join_the_preceding_kept_step():
    b = DayBuilder([(1, BID, BEST_BID, 300), (2, ASK, BEST_ASK, 300)], dt=1.0)
    b.cancel(2)                     # step 0: two-sided before it
    b.add(ASK, BEST_ASK + TICK, 50)  # step 1: no ask before it -> dropped
    b.add(BID, BEST_BID, 70)        # step 2 -> frame row 1
    _, frame, flow = build(b.day)
    assert len(frame) == flow.n_steps == 2
    assert flow.first_message.tolist() == [1, 3]
    assert flow.event_start.tolist() == [0, 2, 3]
    assert flow.size.tolist() == [300, 50, 70]


def test_an_order_id_added_twice_is_refused():
    messages, book = parsed(random_order_day(0, n_messages=100))
    adds = np.flatnonzero(messages["type"].to_numpy() == 1)
    messages.loc[adds[2], "order_id"] = messages.loc[adds[1], "order_id"]
    with pytest.raises(ValueError, match="added twice"):
        lob.order_flow_from_lobster(messages, book)


def test_a_message_about_an_order_added_later_is_refused():
    b = DayBuilder(standard_book(), dt=1.0)
    b.cancel(b.add(BID, BEST_BID, 100))
    messages, book = parsed(b.day)
    swapped = messages.iloc[[0, 2, 1]].reset_index(drop=True)  # the delete before its add
    with pytest.raises(ValueError, match="added later"):
        lob.order_flow_from_lobster(swapped, book)


def test_size_at_reads_the_pre_state_book():
    view = lambda rows: np.array([rows])  # noqa: E731  (one step)
    flow = lob.OrderFlow(
        time=np.array([1.0]), first_message=np.array([1]),
        bid_px=view([BEST_BID, BEST_BID - 2 * TICK]), bid_sz=view([300, 200]),
        ask_px=view([BEST_ASK, lob.DUMMY_ASK_PRICE]), ask_sz=view([400, 0]),
        event_start=np.array([0, 0]), side=np.array([], dtype=np.int8),
        kind=np.array([], dtype=np.int8), price=np.array([], dtype=np.int64),
        print_price=np.array([], dtype=np.int64),
        size=np.array([]), birth=np.array([], dtype=np.int64),
    )
    assert flow.size_at(0, BID, BEST_BID + TICK) == 0.0        # improves: alone
    assert flow.size_at(0, BID, BEST_BID) == 300.0
    assert flow.size_at(0, BID, BEST_BID - TICK) == 0.0        # empty price inside the view
    assert flow.size_at(0, BID, BEST_BID - 2 * TICK) == 200.0
    assert flow.size_at(0, BID, BEST_BID - 3 * TICK) is None   # beyond a full view: unknown
    assert flow.size_at(0, ASK, BEST_ASK + 5 * TICK) == 0.0    # the side has fewer levels


def test_loading_from_files_matches_parsing_in_memory(tmp_path):
    day = random_order_day(5, n_messages=300)
    msg, ob = tmp_path / "X_message_5.csv", tmp_path / "X_orderbook_5.csv"
    msg.write_text("".join(f"{t:.9f},{ty},{o},{s},{p},{d}\n" for t, ty, o, s, p, d in day.messages))
    ob.write_text("".join(",".join(map(str, r)) + "\n" for r in day.rows))
    loaded = lob.load_lobster_order_flow(msg, ob, levels=5)
    _, frame, flow = build(day)
    from_files = lob.load_lobster(msg, ob, levels=5)
    pd.testing.assert_frame_equal(from_files, frame)
    np.testing.assert_array_equal(loaded.time, from_files["time"])  # exact: fills check it
    for field in ("first_message", "bid_px", "ask_sz", "event_start", "kind",
                  "price", "print_price", "size", "birth"):
        np.testing.assert_array_equal(getattr(loaded, field), getattr(flow, field))
    with pytest.raises(ValueError, match="columns"):
        lob.load_lobster_order_flow(msg, ob, levels=4)
