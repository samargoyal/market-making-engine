import numpy as np
import pandas as pd
import pytest

from lobster_fixture import (
    ASK,
    BID,
    SCENARIO_ASKS,
    SCENARIO_BIDS,
    SCENARIO_MESSAGES,
    TICK,
    build_orderbook,
    random_day,
    scenario_files,
    write_lobster,
)
from mm_engine import lob
from mm_engine.config import load_market_data
from mm_engine.schema import MARKET_STATE_COLUMNS

FLOWS = list(lob.FLOW_FIELDS)


def parsed(messages, orderbook):
    """(messages frame, level-1 book frame) exactly as the file readers return them."""
    msg = pd.DataFrame(messages, columns=list(lob.MESSAGE_COLUMNS))
    msg["time"] = msg["time"].astype(float)
    book = pd.DataFrame([row[:4] for row in orderbook], columns=list(lob.BOOK_L1_COLUMNS))
    return msg, book


# --- the hand-computed scenario ----------------------------------------------

#            time      bid     ask    bid_sz ask_sz mo_buy mo_sell b_add b_can a_add a_can
SCENARIO_ROWS = [
    (34200.5, 100.00, 100.01, 300, 200, 0, 0, 0, 0, 100, 0),    # add at ask touch
    (34201.0, 100.00, 100.01, 300, 300, 300, 0, 0, 0, 0, 0),    # buy MO clears the ask
    (34201.5, 100.00, 100.02, 300, 400, 0, 0, 0, 300, 0, 0),    # bid touch deleted
    (34202.0, 99.99, 100.02, 500, 400, 0, 0, 0, 0, 0, 0),       # improving add: not at touch
    (34202.5, 100.00, 100.02, 100, 400, 0, 50, 0, 0, 0, 0),     # sell MO at the bid
    (34203.0, 100.00, 100.02, 50, 400, 0, 0, 0, 0, 0, 0),       # hidden exec at mid: unsigned
    (34203.5, 100.00, 100.02, 50, 400, 100, 0, 0, 0, 0, 0),     # hidden exec at ask: a buy
    (34204.0, 100.00, 100.02, 50, 400, 0, 0, 0, 0, 150, 100),   # replace pair = ONE step
    (34204.5, 100.00, 100.02, 50, 450, 0, 0, 0, 0, 0, 100),     # partial cancel at ask
]


def expected_frame(rows):
    cols = ["time", "best_bid", "best_ask", "bid_sz", "ask_sz", *FLOWS]
    df = pd.DataFrame(rows, columns=cols).astype(float)
    df.insert(1, "mid", 0.5 * (df["best_bid"] + df["best_ask"]))
    return df[list(MARKET_STATE_COLUMNS)]


def test_scenario_rows_match_hand_computed_values(tmp_path):
    msg_path, ob_path = scenario_files(tmp_path)
    df = lob.load_lobster(msg_path, ob_path, levels=2)
    pd.testing.assert_frame_equal(df, expected_frame(SCENARIO_ROWS))


def test_execution_row_shows_the_pre_trade_touch_and_the_next_row_the_post_trade_touch(tmp_path):
    df = lob.load_lobster(*scenario_files(tmp_path), levels=2)
    trade = df.iloc[1]  # the buy MO that takes out all 300 at $100.01
    assert trade["mo_buy_vol"] == 300
    assert trade["best_ask"] == 100.01 and trade["ask_sz"] == 300  # pre-trade, not post
    assert df.iloc[2]["best_ask"] == 100.02  # the post-trade touch is the NEXT row


def test_full_level_delete_is_classified_against_the_pre_state(tmp_path):
    # After the delete, $100.00 is no longer the best bid; a post-state
    # classifier would miss this cancel at the touch.
    df = lob.load_lobster(*scenario_files(tmp_path), levels=2)
    assert df.iloc[2]["bid_cancel_vol"] == 300


def test_bin_events_aggregates_events_and_keeps_pre_state_book(tmp_path):
    df = lob.load_lobster(*scenario_files(tmp_path), levels=2, bin_events=2)
    expected = expected_frame(
        [
            (34201.0, 100.00, 100.01, 300, 200, 300, 0, 0, 0, 100, 0),   # msgs 1-2
            (34202.0, 100.00, 100.02, 300, 400, 0, 0, 0, 300, 0, 0),     # msgs 3-4
            (34203.0, 100.00, 100.02, 100, 400, 0, 50, 0, 0, 0, 0),      # msgs 5-6
            (34204.0, 100.00, 100.02, 50, 400, 100, 0, 0, 0, 150, 100),  # msg 7 + replace 8-9
        ]  # msg 10 is a trailing partial bin: dropped
    )
    pd.testing.assert_frame_equal(df, expected)


# --- conventions of real ITCH-derived files -----------------------------------

def test_hidden_executions_are_signed_by_the_quote_rule_not_the_direction_field():
    # Nasdaq sends 'B' for every hidden execution, so direction is always +1.
    messages = [(34200.0, 1, 1, 100, 999_800, BID)] + [
        (34200.1 + i, 5, 0, 10, price, BID)
        for i, price in enumerate((1_000_100, 1_000_000, 1_000_050, 1_000_060, 1_000_040))
    ]  # at ask, at bid, at mid, above mid, below mid
    df = lob.market_state_from_lobster(
        *parsed(messages, build_orderbook(messages, {1_000_000: 300}, {1_000_100: 300}, 1))
    )
    assert df["mo_buy_vol"].tolist() == [10, 0, 0, 10, 0]
    assert df["mo_sell_vol"].tolist() == [0, 10, 0, 0, 10]


def test_replace_followers_need_same_time_side_and_book_row():
    messages = pd.DataFrame(
        [
            (1.0, 1, 1, 100, 1_000_000, BID),
            (2.0, 3, 1, 100, 1_000_000, BID),  # delete ...
            (2.0, 1, 2, 100, 1_000_000, BID),  # ... + submit, same time, side and row: a replace
            (3.0, 3, 2, 100, 1_000_000, BID),
            (3.5, 1, 3, 100, 1_000_000, BID),  # different time: not a replace
            (4.0, 3, 3, 100, 1_000_000, BID),
            (4.0, 1, 4, 100, 1_000_100, ASK),  # different side: not a replace
            (5.0, 3, 5, 100, 999_900, BID),    # delete ...
            (5.0, 1, 6, 200, 1_000_000, BID),  # ... + submit, same time and side, rows differ
        ],
        columns=list(lob.MESSAGE_COLUMNS),
    )
    #            ask_px     ask_sz bid_px     bid_sz
    l1 = np.array([
        [1_000_100, 100, 1_000_000, 100],
        [1_000_100, 100, 1_000_000, 100],  # the replace's two rows: the post-replace book
        [1_000_100, 100, 1_000_000, 100],
        [1_000_100, 100, 999_900, 300],
        [1_000_100, 100, 1_000_000, 100],
        [1_000_100, 100, 999_900, 300],
        [1_000_100, 200, 999_900, 300],
        [1_000_100, 200, 999_800, 50],     # the delete alone emptied the $99.99 level ...
        [1_000_100, 200, 1_000_000, 200],  # ... then a separate add posted $100.00
    ])
    want = [False, False, True, False, False, False, False, False, False]
    assert lob.replace_followers(messages, l1).tolist() == want
    assert lob.pre_state_index(messages, l1).tolist() == [-1, 0, 0, 2, 3, 4, 5, 6, 7]


def test_same_instant_delete_and_add_with_different_rows_are_two_steps():
    # Regression (audit D2): adjacency alone merged these into one replace and
    # classified the add against the book before the delete.
    messages = [
        (34200.0, 1, 1, 100, 999_800, BID),      # seed
        (34201.0, 3, 9, 300, 1_000_000, BID),    # delete the whole $100.00 bid ...
        (34201.0, 1, 2, 50, 1_000_000, BID),     # ... and a NEW order rejoins at $100.00
        (34202.0, 2, 4, 10, 1_000_100, ASK),
    ]
    book = build_orderbook(messages, {1_000_000: 300, 999_900: 100}, {1_000_100: 200}, 2)
    msg, l1 = parsed(messages, book)
    assert not lob.replace_followers(msg, l1).any()  # the rows differ: not one ITCH U
    df = lob.market_state_from_lobster(msg, l1)
    assert len(df) == 3
    assert df.iloc[0]["bid_cancel_vol"] == 300 and df.iloc[0]["best_bid"] == 100.00
    # the add is classified against the book after the delete: $99.99 on top,
    # so $100.00 is a price-improving add, not an add at the touch
    assert df.iloc[1]["best_bid"] == 99.99 and df.iloc[1]["bid_add_vol"] == 0
    assert df.iloc[2]["best_bid"] == 100.00 and df.iloc[2]["bid_sz"] == 50


def test_price_improving_replace_is_one_step_with_no_post_state_leak():
    """The export gives a replace's two rows the post-replace book. Unmerged,
    the submission's row would show its own new best price before it happened."""
    messages = [
        (34200.0, 1, 1, 100, 999_800, BID),
        (34201.0, 3, 2, 300, 1_000_000, BID),   # replace: pull the whole $100.00 bid ...
        (34201.0, 1, 3, 300, 1_000_100, BID),   # ... and re-post it at $100.01 (improves)
        (34202.0, 2, 4, 10, 1_000_200, ASK),
    ]
    book = build_orderbook(
        messages, {1_000_000: 300, 999_900: 100}, {1_000_200: 200}, 2, replace_deletes=(1,)
    )
    df = lob.market_state_from_lobster(*parsed(messages, book))
    assert len(df) == 2  # replace = one step
    replace = df.iloc[0]
    assert replace["best_bid"] == 100.00  # the pre-replace touch, not the new $100.01
    assert replace["bid_cancel_vol"] == 300 and replace["bid_add_vol"] == 0  # improving add
    assert df.iloc[1]["best_bid"] == 100.01  # visible only from the next row on


def test_message_summary_reports_composition():
    messages, orderbook = random_day(4, n_messages=1500)
    s = lob.message_summary(*parsed(messages, orderbook))
    assert sum(s[f"type_{k}"] for k in range(1, 8)) == 1500
    assert s["replace_pairs"] > 0
    assert s["hidden_direction_values"] == [1]
    assert s["hidden_signed_by_quote_rule"] > 0 and s["hidden_unsigned_at_mid"] > 0


# --- no look-ahead -------------------------------------------------------------

@pytest.mark.parametrize("bin_events", [1, 3])
@pytest.mark.parametrize("seed", [0, 1])
def test_no_row_depends_on_its_own_post_state(seed, bin_events):
    """Row t must be blind to the book AFTER step t (orderbook row of its last message)."""
    msg, book = parsed(*random_day(seed))
    clean = lob.market_state_from_lobster(msg, book, bin_events)
    _, last = lob.step_boundaries(msg, book, bin_events)
    follower = lob.replace_followers(msg, book)
    rng = np.random.default_rng(seed)
    for t in rng.choice(len(clean) - 1, size=40, replace=False):
        # The export writes a replace's post-state twice (both halves' rows);
        # corrupting the state after the step corrupts both copies.
        post = [last[t] - 1, last[t]] if follower[last[t]] else [last[t]]
        dirty = book.copy()
        dirty.loc[post, ["bid_px", "ask_px"]] += 7 * TICK
        dirty.loc[post, ["bid_sz", "ask_sz"]] = dirty.loc[post, ["bid_sz", "ask_sz"]] * 3 + 1
        out = lob.market_state_from_lobster(msg, dirty, bin_events)
        pd.testing.assert_series_equal(out.iloc[t], clean.iloc[t])
        assert not out.iloc[t + 1].equals(clean.iloc[t + 1])  # the perturbation bit


@pytest.mark.parametrize("bin_events", [1, 3])
def test_corrupting_everything_after_step_t_leaves_rows_up_to_t_unchanged(bin_events):
    msg, book = parsed(*random_day(2))
    clean = lob.market_state_from_lobster(msg, book, bin_events)
    _, last = lob.step_boundaries(msg, book, bin_events)
    follower = lob.replace_followers(msg, book)
    for t in (0, 5, len(clean) // 2, len(clean) - 2):
        cut = last[t]  # book row AFTER step t; messages from cut + 1 are the future
        rows = cut - 1 if follower[cut] else cut  # a replace's post-state is written twice
        d_book, d_msg = book.copy(), msg.copy()
        d_book.loc[rows:, ["bid_px", "ask_px"]] += 3 * TICK
        d_book.loc[rows:, ["bid_sz", "ask_sz"]] *= 5
        d_msg.loc[cut + 1 :, "size"] *= 9
        d_msg.loc[cut + 1 :, "price"] += 2 * TICK
        out = lob.market_state_from_lobster(d_msg, d_book, bin_events)
        pd.testing.assert_frame_equal(out.iloc[: t + 1], clean.iloc[: t + 1])


# --- alignment audit -----------------------------------------------------------

@pytest.mark.parametrize("seed", range(5))
def test_touch_accounting_is_exact_on_random_days(seed):
    msg, book = parsed(*random_day(seed, n_messages=1500))
    report = lob.touch_consistency(lob.market_state_from_lobster(msg, book))
    assert report["eligible_steps"] > 1000
    assert report["violations"] == 0
    assert report["share_consistent"] == 1.0
    assert report["hidden_execution_steps"] > 0  # the hidden-exec exception is exercised


def test_scenario_touch_accounting(tmp_path):
    report = lob.touch_consistency(lob.load_lobster(*scenario_files(tmp_path), levels=2))
    assert report == {
        "eligible_steps": 13,
        "violations": 0,
        "hidden_execution_steps": 1,
        "share_consistent": 1.0,
    }


@pytest.mark.parametrize("shift", [1, -1])
def test_touch_accounting_catches_flows_misaligned_by_one_row(shift):
    msg, book = parsed(*random_day(0, n_messages=1500))
    df = lob.market_state_from_lobster(msg, book)
    df[FLOWS] = df[FLOWS].shift(shift).fillna(0.0)
    assert lob.touch_consistency(df)["violations"] > 100


# --- flow totals and classification ------------------------------------------

def test_market_order_volume_totals_match_the_message_file():
    messages, orderbook = random_day(3)
    df = lob.market_state_from_lobster(*parsed(messages, orderbook))
    buys = sells = 0
    for k, (_, typ, _, size, price, d) in enumerate(messages[1:], start=1):
        if typ == 4:
            buys += size * (d == ASK)
            sells += size * (d == BID)
        elif typ == 5:  # quote rule against the pre-trade mid (orderbook row k-1)
            ask_px, _, bid_px, _ = orderbook[k - 1][:4]
            buys += size * (2 * price > ask_px + bid_px)
            sells += size * (2 * price < ask_px + bid_px)
    assert df["mo_buy_vol"].sum() == buys
    assert df["mo_sell_vol"].sum() == sells


# --- continuous trading only (audit R4: the opening cross; halts) ------------

OPEN_DAY = [
    (34200.0, 1, 1, 100, 999_800, BID),      # 0: seed (pre-open book)
    (34200.1, 1, 2, 100, 1_000_200, ASK),    # 1: pre-open add at $100.02
    (34200.5, 6, 0, 5000, 1_000_000, ASK),   # 2: the opening cross at $100.00
    (34200.5, 4, 7, 100, 1_000_000, BID),    # 3: a pre-open bid executed IN the cross
    (34200.6, 1, 3, 100, 1_000_100, ASK),    # 4: continuous trading: add at the ask touch
    (34200.7, 4, 8, 50, 1_000_000, BID),     # 5: sell MO at the bid
]


def test_steps_up_to_the_opening_cross_instant_are_dropped():
    book = build_orderbook(OPEN_DAY, SCENARIO_BIDS, SCENARIO_ASKS, 2)
    msg, l1 = parsed(OPEN_DAY, book)
    assert lob.outside_continuous_trading(msg).tolist() == [True] * 4 + [False] * 2
    with pytest.warns(UserWarning, match="dropped 3 of 5 steps outside continuous trading"):
        df = lob.market_state_from_lobster(msg, l1)
    assert df["time"].tolist() == [34200.6, 34200.7]
    assert df["ask_add_vol"].tolist() == [100, 0] and df["mo_sell_vol"].tolist() == [0, 50]
    assert df["mo_sell_vol"].sum() == 50  # the in-cross execution is not continuous flow
    assert lob.message_summary(msg, l1)["outside_continuous_trading"] == 4


def test_a_file_that_starts_after_the_open_is_not_trimmed():
    messages = [
        (34200.0, 1, 1, 100, 999_800, BID),
        (34200.1, 4, 7, 50, 1_000_000, BID),     # an execution before any cross
        (34200.2, 6, 0, 500, 1_000_000, ASK),    # so this cross is not the opening one
        (34200.3, 1, 3, 100, 1_000_100, ASK),
    ]
    book = build_orderbook(messages, SCENARIO_BIDS, SCENARIO_ASKS, 2)
    msg, l1 = parsed(messages, book)
    assert not lob.outside_continuous_trading(msg).any()
    df = lob.market_state_from_lobster(msg, l1)
    assert len(df) == 3 and df.iloc[1][FLOWS].eq(0).all()  # a cross carries no flow


HALT_DAY = [
    (34200.0, 1, 1, 100, 999_800, BID),      # 0: seed
    (34201.0, 1, 2, 100, 1_000_100, ASK),    # 1: continuous
    (34202.0, 7, 0, 0, -1, ASK),             # 2: halt
    (34203.0, 1, 3, 100, 999_900, BID),      # 3: an add during the halt
    (34204.0, 7, 0, 0, 0, ASK),              # 4: quoting period
    (34205.0, 7, 0, 0, 1, ASK),              # 5: trading resumes ...
    (34205.0, 6, 0, 800, 1_000_000, ASK),    # 6: ... with the reopening cross
    (34205.0, 4, 9, 100, 1_000_000, BID),    # 7: and its execution, same instant
    (34206.0, 1, 4, 100, 1_000_100, ASK),    # 8: continuous again
    (34207.0, 4, 8, 50, 1_000_000, BID),     # 9
]


def test_halts_are_dropped_through_the_resume_instant():
    book = build_orderbook(HALT_DAY, SCENARIO_BIDS, SCENARIO_ASKS, 2)
    msg, l1 = parsed(HALT_DAY, book)
    outside = lob.outside_continuous_trading(msg).tolist()
    assert outside == [False, False, True, True, True, True, True, True, False, False]
    with pytest.warns(UserWarning, match="dropped 6 of 9 steps outside continuous trading"):
        df = lob.market_state_from_lobster(msg, l1)
    assert df["time"].tolist() == [34201.0, 34206.0, 34207.0]
    assert df["mo_sell_vol"].tolist() == [0, 0, 50]


def test_one_sided_book_steps_are_dropped_with_a_warning():
    asks = {1_000_100: 100}
    messages = [
        (34200.0, 1, 1, 100, 999_800, BID),
        (34200.1, 4, 2, 100, 1_000_100, ASK),    # empties the only ask level
        (34200.2, 1, 3, 100, 1_000_200, ASK),    # ask side refills
        (34200.3, 1, 4, 100, 999_700, BID),
    ]
    book = build_orderbook(messages, SCENARIO_BIDS, asks, 2)
    with pytest.warns(UserWarning, match="dropped 1 of 3"):
        df = lob.market_state_from_lobster(*parsed(messages, book))
    assert len(df) == 2
    assert (df["best_ask"] > df["best_bid"]).all()


# --- file format guards --------------------------------------------------------

def test_wrong_level_count_is_rejected(tmp_path):
    msg_path, ob_path = scenario_files(tmp_path, levels=2)
    with pytest.raises(ValueError, match="expected 4\\*levels"):
        lob.load_lobster(msg_path, ob_path, levels=5)


def test_mismatched_row_counts_are_rejected(tmp_path):
    book = build_orderbook(SCENARIO_MESSAGES, SCENARIO_BIDS, SCENARIO_ASKS, 2)
    msg_path, ob_path = write_lobster(tmp_path, SCENARIO_MESSAGES, book[:-1])
    with pytest.raises(ValueError, match="rows"):
        lob.load_lobster(msg_path, ob_path, levels=2)


def test_off_grid_prices_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="tick grid"):
        lob.load_lobster(*scenario_files(tmp_path), levels=2, tick_size=0.05)


def test_config_loader_resolves_relative_paths_and_reports_missing_files(tmp_path):
    msg_path, ob_path = scenario_files(tmp_path)
    cfg = {
        "source": "lobster",
        "lobster": {
            "message_path": msg_path.name,
            "orderbook_path": ob_path.name,
            "levels": 2,
            "bin_events": 1,
            "tick_size": 0.01,
        },
    }
    assert len(load_market_data(cfg, base_dir=tmp_path)) == len(SCENARIO_ROWS)
    cfg["lobster"]["message_path"] = "nope_message_2.csv"
    with pytest.raises(FileNotFoundError, match="data/raw/lobster"):
        load_market_data(cfg, base_dir=tmp_path)


@pytest.mark.parametrize("seed", [0, 1])
def test_kept_step_messages_line_up_with_the_frame(seed):
    """The informedness map reads each frame row's message type through these indices."""
    msg, book = parsed(*random_day(seed))
    df = lob.market_state_from_lobster(msg, book)
    first, last = lob.kept_step_messages(msg, book)
    assert len(first) == len(df)
    assert np.array_equal(msg["time"].to_numpy()[last], df["time"].to_numpy())
    flows = lob.classify_flows(msg, book)
    assert np.array_equal(flows[first][:, list(lob.FLOW_FIELDS).index("mo_buy_vol")], df["mo_buy_vol"].to_numpy())


def test_kept_step_messages_drop_the_same_steps_as_the_frame():
    book = build_orderbook(OPEN_DAY, SCENARIO_BIDS, SCENARIO_ASKS, 2)
    msg, l1 = parsed(OPEN_DAY, book)
    with pytest.warns(UserWarning):
        df = lob.market_state_from_lobster(msg, l1)
    first, last = lob.kept_step_messages(msg, l1)
    assert len(first) == len(df) and msg["time"].to_numpy()[last].tolist() == df["time"].tolist()
