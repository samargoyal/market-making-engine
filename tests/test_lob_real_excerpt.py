"""Round trip on REAL rows: raw LOBSTER-format CSV -> load_lobster -> canonical frame.

OPTIONAL: runs only when the licensed AAPL file converted from Nasdaq's BX
TotalView-ITCH 5.0 sample day 2019-07-30 is present locally (itch-book 0.2.1,
``itch2parquet lobster 20190730.BX_ITCH_50.gz data/raw/lobster --symbols AAPL
--levels 10``); it skips otherwise. Real rows are not committed: the fixture
slices row ranges of that file into a temporary folder.
``tests/test_lob_hand_excerpt.py`` covers the same edge cases on fictional
hand-made rows and always runs. Every expected value below was derived by hand
from the raw rows: the book of step ``t`` is the orderbook row BEFORE its
first message, its flows are its messages classified against that pre-state,
and prices are integers / 10_000.
"""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mm_engine import lob
from mm_engine.schema import MARKET_STATE_COLUMNS

SOURCE = (Path(__file__).resolve().parents[1] / "data" / "raw" / "lobster"
          / "AAPL_2019-07-30_34200000_57600000")
ROWS = ("20-39", "9015-9066", "137189-137195")  # 0-based, inclusive
FLOWS = list(MARKET_STATE_COLUMNS[6:])

pytestmark = pytest.mark.skipif(
    not Path(f"{SOURCE}_message_10.csv").is_file(),
    reason="licensed BX AAPL 2019-07-30 LOBSTER file not present locally",
)


@pytest.fixture(scope="module", autouse=True)
def excerpts(tmp_path_factory):
    """Slice the excerpt row ranges of the local file into a temporary folder."""
    global DATA
    DATA = tmp_path_factory.mktemp("real_excerpts")
    for kind in ("message", "orderbook"):
        with open(f"{SOURCE}_{kind}_10.csv", encoding="ascii") as fh:
            lines = fh.readlines()
        for rows in ROWS:
            a, b = (int(x) for x in rows.split("-"))
            (DATA / f"rows{rows}_{kind}_10.csv").write_text("".join(lines[a : b + 1]), encoding="ascii")


def paths(rows: str):
    return DATA / f"rows{rows}_message_10.csv", DATA / f"rows{rows}_orderbook_10.csv"


def load(rows: str) -> pd.DataFrame:
    return lob.load_lobster(*paths(rows), levels=10)


def frame(rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=list(MARKET_STATE_COLUMNS))


def assert_rows(actual: pd.DataFrame, expected: pd.DataFrame):
    pd.testing.assert_frame_equal(
        actual.reset_index(drop=True), expected, check_dtype=False, rtol=0, atol=1e-9
    )


# --- the export's raw conventions, read without mm_engine --------------------

@pytest.mark.parametrize("rows", ["20-39", "9015-9066", "137189-137195"])
def test_raw_excerpt_matches_the_lobster_contract(rows):
    msg_path, ob_path = paths(rows)
    msg = pd.read_csv(msg_path, header=None)
    ob = pd.read_csv(ob_path, header=None).to_numpy()
    assert msg.shape[1] == 6 and ob.shape[1] == 40 and len(msg) == len(ob)  # no header
    ask_px, ask_sz, bid_px, bid_sz = ob[:, 0::4], ob[:, 1::4], ob[:, 2::4], ob[:, 3::4]
    sentinels_seen = {}
    for name, px, sz, dummy in (
        ("ask", ask_px, ask_sz, 9_999_999_999),
        ("bid", bid_px, bid_sz, -9_999_999_999),
    ):
        empty = px == dummy
        sentinels_seen[name] = int(empty.sum())
        assert np.all(sz[empty] == 0)                      # sentinel levels carry size 0
        assert np.all(sz[~empty] > 0) and np.all(px[~empty] % 100 == 0)  # whole cents
        assert not np.any(empty[:, :-1] & ~empty[:, 1:])   # empty levels only at the bottom
        assert not np.any(np.abs(px[~empty]) >= 9_000_000_000)  # no other sentinel value
    assert sum(sentinels_seen.values()) > 0, "excerpt should exercise the sentinel"
    if rows == "20-39":  # the thin book at the open has empty levels on both sides
        assert min(sentinels_seen.values()) > 0
    assert np.all(ask_px[:, 0] > bid_px[:, 0])


def test_raw_replace_rows_share_the_post_replace_book():
    # Messages 9062 (delete) and 9063 (submit) are one ITCH replace: the export
    # gives both rows the state AFTER the replace (bid 208.54 x25 on top).
    msg_path, ob_path = paths("9015-9066")
    msg = pd.read_csv(msg_path, header=None).to_numpy()
    ob = pd.read_csv(ob_path, header=None).to_numpy()
    k = 9062 - 9015
    assert msg[k, 1] == 3 and msg[k + 1, 1] == 1 and msg[k, 0] == msg[k + 1, 0]
    assert np.array_equal(ob[k], ob[k + 1])
    assert ob[k, 2] == 2_085_400 and ob[k - 1, 2] == 2_085_300


# --- excerpt A: the open, buy sweeps through hidden liquidity -----------------

EXCERPT_A = [  # message k = 21..39; book = orderbook row k-1; bid 207.74 x300 throughout
    # time,          mid,     bid,    ask,    bsz, asz, buy, sell, badd, bcan, aadd, acan
    (34200.334266955, 208.22, 207.74, 208.70, 300, 200, 0, 0, 0, 0, 400, 0),   # 21 add 400 at the ask
    (34200.3444869,   208.22, 207.74, 208.70, 300, 600, 0, 0, 0, 0, 0, 0),     # 22 delete deeper (208.74)
    (34200.34593136,  208.22, 207.74, 208.70, 300, 600, 0, 0, 0, 0, 0, 100),   # 23 delete 100 at the ask
    (34200.346036335, 208.22, 207.74, 208.70, 300, 500, 0, 0, 0, 0, 0, 100),   # 24 delete 100 at the ask
    (34200.460530567, 208.22, 207.74, 208.70, 300, 400, 100, 0, 0, 0, 0, 0),   # 25 hidden 208.68 > mid: buy
    (34200.460530567, 208.22, 207.74, 208.70, 300, 400, 100, 0, 0, 0, 0, 0),   # 26 hidden 208.68: buy
    (34200.460530567, 208.22, 207.74, 208.70, 300, 400, 200, 0, 0, 0, 0, 0),   # 27 hidden 208.69: buy
    (34200.460530567, 208.22, 207.74, 208.70, 300, 400, 400, 0, 0, 0, 0, 0),   # 28 exec ask (dir -1): clears it
    (34200.88984269,  208.27, 207.74, 208.80, 300, 300, 0, 0, 0, 0, 0, 0),     # 29 ask improves to 208.63
    (34200.891204932, 208.185, 207.74, 208.63, 300, 100, 0, 0, 0, 0, 0, 100),  # 30 ...and is deleted
    (34200.943441089, 208.27, 207.74, 208.80, 300, 300, 0, 0, 0, 0, 0, 0),     # 31 delete deeper (209.02)
    (34200.94463902,  208.27, 207.74, 208.80, 300, 300, 0, 0, 0, 0, 0, 300),   # 32 delete whole ask touch
    (34200.945540378, 208.61, 207.74, 209.48, 300, 300, 0, 0, 0, 0, 0, 0),     # 33 ask improves to 208.70
    (34200.949295103, 208.22, 207.74, 208.70, 300, 300, 0, 0, 0, 0, 0, 0),     # 34 add deeper (208.80)
    (34201.040811132, 208.22, 207.74, 208.70, 300, 300, 50, 0, 0, 0, 0, 0),    # 35 hidden 208.62: buy
    (34201.040811132, 208.22, 207.74, 208.70, 300, 300, 50, 0, 0, 0, 0, 0),    # 36 hidden 208.64: buy
    (34201.040811132, 208.22, 207.74, 208.70, 300, 300, 200, 0, 0, 0, 0, 0),   # 37 exec 200 of the ask
    (34201.117101254, 208.22, 207.74, 208.70, 300, 100, 50, 0, 0, 0, 0, 0),    # 38 hidden 208.58: buy
    (34201.299040892, 208.22, 207.74, 208.70, 300, 100, 0, 0, 0, 0, 0, 0),     # 39 ask improves to 208.63
]


def test_excerpt_a_every_row_by_hand():
    assert_rows(load("20-39"), frame(EXCERPT_A))


def test_excerpt_a_composition_and_audit():
    msg_path, ob_path = paths("20-39")
    messages, book = lob.read_messages(msg_path), lob.read_orderbook_l1(ob_path, 10)
    summary = lob.message_summary(messages, book)
    assert {k: summary[f"type_{k}"] for k in (1, 3, 4, 5)} == {1: 6, 3: 6, 4: 2, 5: 6}
    assert summary["hidden_direction_values"] == [1]  # Nasdaq sends no side for hidden trades
    assert summary["hidden_signed_by_quote_rule"] == 6 and summary["hidden_unsigned_at_mid"] == 0
    audit = lob.touch_consistency(load("20-39"))
    assert audit["violations"] == 0 and audit["hidden_execution_steps"] == 6


# --- excerpt B: sells at the bid, a hidden trade at the mid, a replace --------

def b_step(k: int) -> int:
    """Frame row of message k in excerpt B (9015 seeds; 9062+9063 is one replace)."""
    return k - 9016 if k <= 9061 else (46 if k in (9062, 9063) else k - 9017)


EXCERPT_B = {  # message k -> hand-derived row
    9016: (34945.159559923, 208.495, 208.49, 208.50, 313, 25, 0, 100, 0, 0, 0, 0),  # sell MO at the bid
    9020: (34945.159639296, 208.495, 208.49, 208.50, 13, 25, 0, 13, 0, 0, 0, 0),    # last 13 at the bid
    9021: (34945.161251967, 208.485, 208.47, 208.50, 25, 25, 0, 0, 0, 0, 0, 25),    # delete the ask touch
    9028: (34945.300181163, 208.505, 208.47, 208.54, 25, 25, 0, 0, 0, 0, 0, 0),     # hidden 208.505 == mid: unsigned
    9030: (34945.300221736, 208.51, 208.47, 208.55, 25, 25, 0, 0, 0, 0, 0, 0),      # price-improving bid add
    9042: (34945.410602261, 208.53, 208.51, 208.55, 25, 25, 0, 0, 100, 0, 0, 0),    # add 100 at the bid
    9062: (34946.163052775, 208.555, 208.53, 208.58, 50, 25, 0, 0, 0, 25, 0, 0),    # replace 208.53 -> 208.54
    9066: (34946.17136858, 208.565, 208.54, 208.59, 25, 25, 0, 0, 0, 0, 0, 0),      # price-improving bid add
}


def test_excerpt_b_known_rows_by_hand():
    df = load("9015-9066")
    assert len(df) == 50  # 52 messages - 1 seed - 1 replace half
    picked = df.iloc[[b_step(k) for k in EXCERPT_B]]
    assert_rows(picked, frame(list(EXCERPT_B.values())))


def test_excerpt_b_replace_is_one_event_against_the_pre_replace_book():
    # Read naively, the submit half would be classified against the export's
    # post-replace deletion row (bid 208.54) and booked as a touch add.
    row = load("9015-9066").iloc[b_step(9063)]
    assert row["best_bid"] == pytest.approx(208.53) and row["bid_sz"] == 50
    assert row["bid_cancel_vol"] == 25 and row["bid_add_vol"] == 0


def test_excerpt_b_flow_totals_and_audit():
    df = load("9015-9066")
    totals = df[FLOWS].sum().to_dict()
    assert totals == {
        "mo_buy_vol": 0, "mo_sell_vol": 313,         # 100 + 100 + 100 + 13 (9015 only seeds)
        "bid_add_vol": 125, "bid_cancel_vol": 150,   # adds 9042, 9058; cancels 9046, 9054, 9062
        "ask_add_vol": 0, "ask_cancel_vol": 175,     # every ask add rests deeper; 7 touch deletes x 25
    }
    audit = lob.touch_consistency(df)
    assert audit["violations"] == 0 and audit["hidden_execution_steps"] == 0
    msg_path, ob_path = paths("9015-9066")
    summary = lob.message_summary(lob.read_messages(msg_path), lob.read_orderbook_l1(ob_path, 10))
    assert summary["replace_pairs"] == 1 and summary["hidden_unsigned_at_mid"] == 1


# --- excerpt C: a visible execution printed a tick through the displayed bid --

EXCERPT_C = [  # message k = 137190..137195
    (49202.117737926, 208.605, 208.59, 208.62, 40, 200, 100, 0, 0, 0, 0, 0),   # buy MO at the ask
    (49202.117737926, 208.605, 208.59, 208.62, 40, 100, 100, 0, 0, 0, 0, 0),   # ...clears it
    (49202.118357971, 208.615, 208.59, 208.64, 40, 40, 0, 0, 0, 0, 0, 0),      # bid shown at 208.61 (improving)
    (49202.119124522, 208.625, 208.61, 208.64, 200, 40, 0, 82, 0, 0, 0, 0),    # exec PRINTED 208.62, dir +1
    (49202.12293884, 208.625, 208.61, 208.64, 118, 40, 0, 0, 0, 118, 0, 0),    # rest of that bid deleted
    (49202.499311822, 208.615, 208.59, 208.64, 40, 40, 0, 0, 0, 0, 0, 0),      # delete deeper ask
]


def test_excerpt_c_execution_is_signed_by_direction_not_price():
    df = load("137189-137195")
    assert_rows(df, frame(EXCERPT_C))
    assert lob.touch_consistency(df)["violations"] == 0  # 200 -> 118 at the displayed bid
