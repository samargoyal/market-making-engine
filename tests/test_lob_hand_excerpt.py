"""Round trip on hand-made rows: raw LOBSTER-format CSV -> load_lobster -> canonical frame.

The excerpts in tests/data/XMPL_hand_* are FICTIONAL (a made-up $50 stock, 3
levels), written by hand to cover the edge cases of the real export
(tests/data/README.md). Every expected value below was derived by hand from
the raw rows: the book of step ``t`` is the orderbook row BEFORE its first
message, its flows are its messages classified against that pre-state, and
prices are integers / 10_000. ``tests/test_lob_real_excerpt.py`` runs the
same checks on real rows when the licensed data is present locally.
"""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mm_engine import lob
from mm_engine.schema import MARKET_STATE_COLUMNS

DATA = Path(__file__).parent / "data"
LEVELS = 3
FLOWS = list(MARKET_STATE_COLUMNS[6:])


def paths(name: str):
    stem = DATA / f"XMPL_hand_{name}"
    return Path(f"{stem}_message_{LEVELS}.csv"), Path(f"{stem}_orderbook_{LEVELS}.csv")


def load(name: str) -> pd.DataFrame:
    return lob.load_lobster(*paths(name), levels=LEVELS)


def frame(rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=list(MARKET_STATE_COLUMNS))


def assert_rows(actual: pd.DataFrame, expected: pd.DataFrame):
    pd.testing.assert_frame_equal(
        actual.reset_index(drop=True), expected, check_dtype=False, rtol=0, atol=1e-9
    )


# --- the export's raw conventions, read without mm_engine --------------------

@pytest.mark.parametrize("name", ["open", "replace", "comply"])
def test_raw_excerpt_matches_the_lobster_contract(name):
    msg_path, ob_path = paths(name)
    msg = pd.read_csv(msg_path, header=None)
    ob = pd.read_csv(ob_path, header=None).to_numpy()
    assert msg.shape[1] == 6 and ob.shape[1] == 4 * LEVELS and len(msg) == len(ob)  # no header
    ask_px, ask_sz, bid_px, bid_sz = ob[:, 0::4], ob[:, 1::4], ob[:, 2::4], ob[:, 3::4]
    sentinels_seen = {}
    for side, px, sz, dummy in (
        ("ask", ask_px, ask_sz, 9_999_999_999),
        ("bid", bid_px, bid_sz, -9_999_999_999),
    ):
        empty = px == dummy
        sentinels_seen[side] = int(empty.sum())
        assert np.all(sz[empty] == 0)                      # sentinel levels carry size 0
        assert np.all(sz[~empty] > 0) and np.all(px[~empty] % 100 == 0)  # whole cents
        assert not np.any(empty[:, :-1] & ~empty[:, 1:])   # empty levels only at the bottom
        assert not np.any(np.abs(px[~empty]) >= 9_000_000_000)  # no other sentinel value
    assert sum(sentinels_seen.values()) > 0, "excerpt should exercise the sentinel"
    if name == "open":  # the thin book at the open has empty levels on both sides
        assert min(sentinels_seen.values()) > 0
    assert np.all(ask_px[:, 0] > bid_px[:, 0])


def test_raw_replace_rows_share_the_post_replace_book():
    # Messages 11 (delete) and 12 (submit) are one replace: the export gives
    # both rows the state AFTER the replace (bid 50.01 x100 on top).
    msg_path, ob_path = paths("replace")
    msg = pd.read_csv(msg_path, header=None).to_numpy()
    ob = pd.read_csv(ob_path, header=None).to_numpy()
    k = 11
    assert msg[k, 1] == 3 and msg[k + 1, 1] == 1 and msg[k, 0] == msg[k + 1, 0]
    assert np.array_equal(ob[k], ob[k + 1])
    assert ob[k, 2] == 500_100 and ob[k - 1, 2] == 500_000


# --- excerpt "open": the thin book at the open, buys through hidden liquidity -

OPEN = [  # message k = 1..13 (0 seeds); book = orderbook row k-1
    # time,   mid,    bid,   ask,   bsz, asz, buy, sell, badd, bcan, aadd, acan
    (34200.2, 50.05,  49.80, 50.30, 300, 200, 0, 0, 0, 0, 400, 0),    # 1 add 400 at the ask
    (34200.3, 50.05,  49.80, 50.30, 300, 600, 0, 0, 0, 0, 0, 0),      # 2 delete deeper (50.35)
    (34200.4, 50.05,  49.80, 50.30, 300, 600, 0, 0, 0, 0, 0, 200),    # 3 delete 200 at the ask
    (34200.5, 50.05,  49.80, 50.30, 300, 400, 100, 0, 0, 0, 0, 0),    # 4 hidden 50.28 > mid: buy
    (34200.5, 50.05,  49.80, 50.30, 300, 400, 100, 0, 0, 0, 0, 0),    # 5 hidden 50.29: buy
    (34200.5, 50.05,  49.80, 50.30, 300, 400, 400, 0, 0, 0, 0, 0),    # 6 exec the ask (dir -1): clears it
    (34200.6, 50.10,  49.80, 50.40, 300, 100, 0, 0, 0, 0, 0, 0),      # 7 ask improves to 50.33
    (34200.7, 50.065, 49.80, 50.33, 300, 300, 0, 0, 0, 0, 0, 300),    # 8 ...and is deleted
    (34200.8, 50.10,  49.80, 50.40, 300, 100, 0, 0, 0, 0, 0, 0),      # 9 bid improves to 50.10
    (34200.9, 50.25,  50.10, 50.40, 200, 100, 50, 0, 0, 0, 0, 0),     # 10 hidden 50.30 > mid: buy
    (34200.9, 50.25,  50.10, 50.40, 200, 100, 60, 0, 0, 0, 0, 0),     # 11 exec 60 of the ask
    (34201.0, 50.25,  50.10, 50.40, 200, 40, 0, 30, 0, 0, 0, 0),      # 12 hidden 50.20 < mid: sell
    (34201.1, 50.25,  50.10, 50.40, 200, 40, 0, 0, 0, 0, 0, 0),       # 13 ask improves to 50.35
]


def test_open_every_row_by_hand():
    assert_rows(load("open"), frame(OPEN))


def test_open_composition_and_audit():
    msg_path, ob_path = paths("open")
    messages, book = lob.read_messages(msg_path), lob.read_orderbook_l1(ob_path, LEVELS)
    summary = lob.message_summary(messages, book)
    assert {k: summary[f"type_{k}"] for k in (1, 3, 4, 5)} == {1: 5, 3: 3, 4: 2, 5: 4}
    assert summary["hidden_direction_values"] == [1]  # Nasdaq sends no side for hidden trades
    assert summary["hidden_signed_by_quote_rule"] == 4 and summary["hidden_unsigned_at_mid"] == 0
    audit = lob.touch_consistency(load("open"))
    assert audit["violations"] == 0 and audit["hidden_execution_steps"] == 4


# --- excerpt "replace": sells at the bid, a hidden trade at the mid, a replace

REPLACE = [  # message k = 1..10, then the replace 11+12 as one step, then 13
    (34945.1, 50.005, 50.00, 50.01, 300, 100, 0, 100, 0, 0, 0, 0),  # 1 sell MO at the bid
    (34945.1, 50.005, 50.00, 50.01, 200, 100, 0, 100, 0, 0, 0, 0),  # 2 sell MO at the bid
    (34945.2, 50.005, 50.00, 50.01, 100, 100, 0, 0, 0, 40, 0, 0),   # 3 partial cancel at the bid
    (34945.3, 50.005, 50.00, 50.01, 60, 100, 0, 60, 0, 0, 0, 0),    # 4 last 60 at the bid
    (34945.4, 50.00,  49.99, 50.01, 200, 100, 0, 0, 0, 0, 0, 100),  # 5 delete the ask touch
    (34945.5, 50.005, 49.99, 50.02, 200, 200, 0, 0, 0, 0, 0, 0),    # 6 bid improves to 50.00
    (34945.6, 50.01,  50.00, 50.02, 100, 200, 0, 0, 0, 0, 0, 200),  # 7 delete the ask touch
    (34945.7, 50.015, 50.00, 50.03, 100, 100, 0, 0, 0, 0, 0, 0),    # 8 hidden 50.015 == mid: unsigned
    (34945.8, 50.015, 50.00, 50.03, 100, 100, 0, 0, 0, 0, 0, 0),    # 9 ask improves to 50.02
    (34945.9, 50.01,  50.00, 50.02, 100, 100, 0, 0, 100, 0, 0, 0),  # 10 add 100 at the bid
    (34946.0, 50.01,  50.00, 50.02, 200, 100, 0, 0, 0, 100, 0, 0),  # 11+12 replace 50.00 -> 50.01
    (34946.1, 50.015, 50.01, 50.02, 100, 100, 0, 0, 50, 0, 0, 0),   # 13 add 50 at the bid
]


def test_replace_every_row_by_hand():
    df = load("replace")
    assert len(df) == 12  # 14 messages - 1 seed - 1 replace half
    assert_rows(df, frame(REPLACE))


def test_replace_is_one_event_against_the_pre_replace_book():
    # Read naively, the submit half would be classified against the export's
    # post-replace deletion row (bid 50.01) and booked as a touch add.
    row = load("replace").iloc[10]
    assert row["best_bid"] == pytest.approx(50.00) and row["bid_sz"] == 200
    assert row["bid_cancel_vol"] == 100 and row["bid_add_vol"] == 0


def test_replace_flow_totals_and_audit():
    df = load("replace")
    totals = df[FLOWS].sum().to_dict()
    assert totals == {
        "mo_buy_vol": 0, "mo_sell_vol": 260,        # 100 + 100 + 60
        "bid_add_vol": 150, "bid_cancel_vol": 140,  # adds 10, 13; cancels 3 (partial) and the replace
        "ask_add_vol": 0, "ask_cancel_vol": 300,    # both ask adds improve the touch
    }
    audit = lob.touch_consistency(df)
    assert audit["violations"] == 0 and audit["hidden_execution_steps"] == 0
    msg_path, ob_path = paths("replace")
    summary = lob.message_summary(lob.read_messages(msg_path), lob.read_orderbook_l1(ob_path, LEVELS))
    assert summary["replace_pairs"] == 1 and summary["hidden_unsigned_at_mid"] == 1
    assert summary["type_2"] == 1


# --- excerpt "comply": an execution printed a tick through the displayed bid --

COMPLY = [  # message k = 1..6
    (49202.1, 50.015, 50.00, 50.03, 40, 200, 100, 0, 0, 0, 0, 0),  # buy MO at the ask
    (49202.1, 50.015, 50.00, 50.03, 40, 100, 100, 0, 0, 0, 0, 0),  # ...clears it
    (49202.2, 50.025, 50.00, 50.05, 40, 40, 0, 0, 0, 0, 0, 0),     # bid shown at 50.02 (improving)
    (49202.3, 50.035, 50.02, 50.05, 200, 40, 0, 82, 0, 0, 0, 0),   # exec PRINTED 50.03, dir +1
    (49202.4, 50.035, 50.02, 50.05, 118, 40, 0, 0, 0, 118, 0, 0),  # rest of that bid deleted
    (49202.5, 50.025, 50.00, 50.05, 40, 40, 0, 0, 0, 0, 0, 0),     # delete deeper ask
]


def test_comply_execution_is_signed_by_direction_not_price():
    df = load("comply")
    assert_rows(df, frame(COMPLY))
    assert lob.touch_consistency(df)["violations"] == 0  # 200 -> 118 at the displayed bid


# --- the Parquet archive (Phase 3) -------------------------------------------

@pytest.mark.parametrize("name", ["open", "replace", "comply"])
def test_parquet_archive_loads_exactly_like_the_csvs(name, tmp_path):
    import shutil

    csvs = [shutil.copy(p, tmp_path / p.name) for p in paths(name)]
    msg_pq, ob_pq = lob.lobster_to_parquet(*csvs)
    assert msg_pq.suffix == ob_pq.suffix == ".parquet"
    pd.testing.assert_frame_equal(lob.load_lobster(msg_pq, ob_pq, levels=LEVELS), load(name))
    pd.testing.assert_frame_equal(lob.read_messages(msg_pq), lob.read_messages(paths(name)[0]))
    assert np.array_equal(lob.read_orderbook(ob_pq, LEVELS), lob.read_orderbook(paths(name)[1], LEVELS))
    pq_flow = lob.load_lobster_order_flow(msg_pq, ob_pq, levels=LEVELS)
    csv_flow = lob.load_lobster_order_flow(*paths(name), levels=LEVELS)
    for field in csv_flow.__dataclass_fields__:
        a, b = getattr(pq_flow, field), getattr(csv_flow, field)
        assert np.array_equal(a, b) if isinstance(a, np.ndarray) else a == b, field


def test_parquet_archive_keeps_the_width_check(tmp_path):
    import shutil

    csvs = [shutil.copy(p, tmp_path / p.name) for p in paths("open")]
    _, ob_pq = lob.lobster_to_parquet(*csvs)
    with pytest.raises(ValueError):
        lob.read_orderbook(ob_pq, LEVELS + 1)
