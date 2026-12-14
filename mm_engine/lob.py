"""LOBSTER loader (docs/05, Tier 2) -> canonical market-state frame.

LOBSTER files (lobsterdata.com), no header row:

* message file, one row per event:
  ``time`` (seconds after midnight), ``type``, ``order_id``, ``size``,
  ``price`` (USD * 10_000), ``direction``.
  type: 1 add, 2 partial cancel, 3 delete, 4 visible execution,
  5 hidden execution, 6 cross (auction) trade, 7 trading halt.
  direction: side of the RESTING order, +1 bid, -1 ask. An executed ask
  (-1) is a buyer-initiated trade, i.e. a buy market order.
* orderbook file: row ``k`` is the book AFTER message ``k``; per level
  ``i = 1..L``: ask_px_i, ask_sz_i, bid_px_i, bid_sz_i. Empty levels carry
  dummy prices (ask 9999999999, bid -9999999999) and size 0.

Events. An ITCH replace (U) is one atomic message, but LOBSTER-format files
split it into a deletion (3) followed by a submission (1) with the same
timestamp and side; the itch-book export also gives BOTH rows the book state
after the whole replace. Such a pair (identical level-1 rows) is one EVENT
here, and every other message is an event on its own. A deletion and a
submission that share an instant but not their book rows are two messages.
Telling whether a deletion is the first half of a replace needs the next
message and the two halves' rows (the export writes the post-replace state
on both). That is the only peek the loader makes, and it only reassembles
the atomic message that the raw feed sent; no row's values use it.

Continuous trading only. Steps up to and including the opening cross's
instant, and steps inside a halt (through the resume's instant, which holds
the reopening cross), are dropped (``outside_continuous_trading``): before
the open the book is the pre-open book, and executions in a cross's instant
are the auction's, not continuous matching a resting quote can join.

Row alignment (the timing rule in ``schema.py``), with ``B = bin_events``:

* message 0 (with its replace half, if any) only initialises the book;
* step ``t`` covers ``B`` consecutive events (``step_boundaries``);
* book fields of row ``t`` = orderbook row just before step ``t``'s first
  message: the state BEFORE the step, i.e. what a quoter sees when it posts;
* flow fields of row ``t`` = sums over step ``t``'s messages, each classified
  against its PRE-state: orderbook row ``k - 1``, or for the submit half of
  a replace the row before its deletion (the state before the replace);
* ``time`` of row ``t`` = timestamp of step ``t``'s last message;
* the state AFTER step ``t`` is row ``t+1``'s book and is never read for row
  ``t``. A trailing partial bin is dropped.

Flow classification of message ``k`` against its pre-state:

* visible execution (type 4): ``mo_buy_vol`` if direction == -1 (an ask was
  hit), ``mo_sell_vol`` if direction == +1;
* hidden execution (type 5): signed by the quote rule, because ITCH's
  non-cross trade message no longer carries the side (Nasdaq sends 'B', so
  direction is always +1). Price above the pre-trade mid = buy, below = sell,
  exactly at mid (midpoint pegs) = unsigned and left out of ``mo_*_vol``.
  Hidden executions consume no visible depth;
* ``bid_add_vol`` += size if type == 1, direction == +1 and price == best bid;
* ``bid_cancel_vol`` += size if type in {2, 3}, direction == +1, price == best bid;
* ask side mirrors with direction == -1 and the best ask.

A price-improving add opens a new level, so it is not an add AT the touch.
Types 6 (cross) and 7 (halt) carry no flow.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from mm_engine.schema import MARKET_STATE_COLUMNS, validate_market_state

PRICE_SCALE = 10_000
CENT = PRICE_SCALE // 100  # one cent in LOBSTER price units
DUMMY_ASK_PRICE = 9_999_999_999
DUMMY_BID_PRICE = -9_999_999_999
MESSAGE_COLUMNS = ("time", "type", "order_id", "size", "price", "direction")
BOOK_L1_COLUMNS = ("ask_px", "ask_sz", "bid_px", "bid_sz")

ADD, PARTIAL_CANCEL, DELETE, EXEC_VISIBLE, EXEC_HIDDEN, CROSS, HALT = 1, 2, 3, 4, 5, 6, 7
BID_SIDE, ASK_SIDE = 1, -1

FLOW_FIELDS = (
    "mo_buy_vol",
    "mo_sell_vol",
    "bid_add_vol",
    "bid_cancel_vol",
    "ask_add_vol",
    "ask_cancel_vol",
)


def _is_parquet(path: str | Path) -> bool:
    return Path(path).suffix == ".parquet"


def lobster_to_parquet(message_path: str | Path, orderbook_path: str | Path) -> tuple[Path, Path]:
    """Archive a LOBSTER CSV pair as Parquet next to it (same stem, ``.parquet``).

    Messages keep ``MESSAGE_COLUMNS`` (time float64, the rest int64); the
    orderbook keeps every column as int64. Both are read back and compared
    with the CSVs before returning; the caller may then delete the CSVs.
    """
    msg_csv, ob_csv = Path(message_path), Path(orderbook_path)
    msg_pq, ob_pq = msg_csv.with_suffix(".parquet"), ob_csv.with_suffix(".parquet")
    messages = pd.read_csv(msg_csv, header=None, names=list(MESSAGE_COLUMNS),
                           dtype={c: "int64" for c in MESSAGE_COLUMNS[1:]} | {"time": "float64"})
    book = pd.read_csv(ob_csv, header=None, dtype="int64")
    book.columns = [f"c{i}" for i in range(book.shape[1])]
    messages.to_parquet(msg_pq, index=False)
    book.to_parquet(ob_pq, index=False)
    if not (pd.read_parquet(msg_pq).equals(messages) and pd.read_parquet(ob_pq).equals(book)):
        msg_pq.unlink(missing_ok=True)
        ob_pq.unlink(missing_ok=True)
        raise ValueError(f"Parquet round trip of {msg_csv.name} / {ob_csv.name} is not exact")
    return msg_pq, ob_pq


def read_messages(path: str | Path) -> pd.DataFrame:
    """Read a LOBSTER message file (first six columns) with integer fields.
    A ``.parquet`` path is the archive written by ``lobster_to_parquet``."""
    if _is_parquet(path):
        return pd.read_parquet(path, columns=list(MESSAGE_COLUMNS))
    messages = pd.read_csv(
        path,
        header=None,
        usecols=range(len(MESSAGE_COLUMNS)),
        names=list(MESSAGE_COLUMNS),
        dtype={c: "int64" for c in MESSAGE_COLUMNS[1:]} | {"time": "float64"},
    )
    return messages


def _check_orderbook_width(path: str | Path, levels: int) -> None:
    if _is_parquet(path):
        import pyarrow.parquet as pq

        width = len(pq.read_schema(path).names)
    else:
        width = pd.read_csv(path, header=None, nrows=1).shape[1]
    if width != 4 * levels:
        raise ValueError(
            f"{path}: orderbook has {width} columns, expected 4*levels = {4 * levels}"
        )


def read_orderbook_l1(path: str | Path, levels: int) -> pd.DataFrame:
    """Read level 1 of a LOBSTER orderbook file, checking it has ``levels`` levels."""
    _check_orderbook_width(path, levels)
    if _is_parquet(path):
        book = pd.read_parquet(path, columns=["c0", "c1", "c2", "c3"])
        book.columns = list(BOOK_L1_COLUMNS)
        return book
    return pd.read_csv(
        path, header=None, usecols=range(4), names=list(BOOK_L1_COLUMNS), dtype="int64"
    )


def read_orderbook(path: str | Path, levels: int) -> np.ndarray:
    """Read every level of a LOBSTER orderbook file: int64 array (rows, 4*levels)."""
    _check_orderbook_width(path, levels)
    if _is_parquet(path):
        return pd.read_parquet(path).to_numpy(dtype=np.int64)
    return pd.read_csv(path, header=None, dtype="int64").to_numpy()


def _level1(book_l1) -> np.ndarray:
    """Level 1 (ask_px, ask_sz, bid_px, bid_sz) per row, from ``read_orderbook_l1``'s
    frame or ``read_orderbook``'s full array (whose first four columns are level 1)."""
    return np.asarray(book_l1)[:, :4]


def replace_followers(messages: pd.DataFrame, book_l1) -> np.ndarray:
    """True for message ``k`` when it is the submit half of a split replace.

    That is: a submission (1) right after a deletion (3) with the same
    timestamp and the same side, whose level-1 orderbook rows are identical
    (the export gives both halves the post-replace book). A pair whose rows
    differ is two messages that share an instant. Comparing level 1 is
    enough: rows that differ only deeper belong to messages that both rest
    behind the touch, which carry no touch flow either way.
    """
    typ = messages["type"].to_numpy()
    time = messages["time"].to_numpy()
    side = messages["direction"].to_numpy()
    l1 = _level1(book_l1)
    if len(l1) != len(typ):
        raise ValueError(f"message file has {len(typ)} rows but orderbook has {len(l1)}")
    follower = np.zeros(len(typ), dtype=bool)
    follower[1:] = (
        (typ[1:] == ADD) & (typ[:-1] == DELETE) & (time[1:] == time[:-1]) & (side[1:] == side[:-1])
        & np.all(l1[1:] == l1[:-1], axis=1)
    )
    return follower


def pre_state_index(messages: pd.DataFrame, book_l1) -> np.ndarray:
    """Orderbook row holding the state just BEFORE each message (-1 = unknown).

    ``k - 1``, except for the submit half of a replace, whose pre-state is
    the row before its deletion (the state before the whole replace).
    """
    pre = np.arange(len(messages)) - 1
    pre[replace_followers(messages, book_l1)] -= 1
    return pre


def outside_continuous_trading(messages: pd.DataFrame) -> np.ndarray:
    """True for each message outside continuous trading.

    * The open: every message at or before the instant of the file's first
      cross (type 6), when that cross is the opening one: no execution
      printed at an earlier timestamp, and it is not inside a halt. Before
      it the book is the pre-open book; executions in its instant are the
      auction's.
    * Halts: from a halt or pause (type 7, price -1; price 0 is the quoting
      period) until trading resumes (price 1), including the resume's
      instant, which carries the reopening cross and its executions.

    A file with no cross, or one starting after the open (an execution
    before its first cross), is not trimmed at the start. A window ending at
    16:00 leaves the closing cross out; this function does not look for it.
    """
    typ = messages["type"].to_numpy()
    time = messages["time"].to_numpy()
    price = messages["price"].to_numpy()
    halts = typ == HALT
    state = np.full(len(typ), np.nan)
    state[halts] = price[halts] != 1
    halted = pd.Series(state).ffill().fillna(0.0).to_numpy().astype(bool)
    halted |= np.isin(time, time[halts & (price == 1)])
    outside = halted.copy()
    crosses = np.flatnonzero(typ == CROSS)
    if len(crosses):
        k = crosses[0]
        executed_before = np.any(np.isin(typ, (EXEC_VISIBLE, EXEC_HIDDEN)) & (time < time[k]))
        if not halted[k] and not executed_before:
            outside |= time <= time[k]
    return outside


def _steps_touching(mask: np.ndarray, first: np.ndarray, last: np.ndarray) -> np.ndarray:
    """Per step: does any of its messages have ``mask`` set?"""
    span = mask[first[0] : last[-1] + 1].astype(np.int8)
    return np.maximum.reduceat(span, first - first[0]).astype(bool)


def step_boundaries(
    messages: pd.DataFrame, book_l1, bin_events: int = 1
) -> tuple[np.ndarray, np.ndarray]:
    """First and last message index of every step.

    Events are single messages or replace pairs; message 0 (and a replace half
    joined to it) seeds the book; each step is ``bin_events`` consecutive
    events; a trailing partial bin is dropped.
    """
    if bin_events < 1:
        raise ValueError("bin_events must be >= 1")
    starts = np.flatnonzero(~replace_followers(messages, book_l1))
    starts = starts[starts >= 1]
    n_steps = len(starts) // bin_events
    if n_steps < 1:
        raise ValueError(
            f"need at least {bin_events} events after the seed message, got {len(starts)}"
        )
    ends = np.append(starts[1:], len(messages))  # exclusive end of each event
    first = starts[: n_steps * bin_events : bin_events]
    last = ends[bin_events - 1 : n_steps * bin_events : bin_events] - 1
    return first, last


def classify_flows(messages: pd.DataFrame, book_l1: pd.DataFrame) -> np.ndarray:
    """Per-message flow volumes, shape (M, 6) in ``FLOW_FIELDS`` order.

    Each message is classified against its pre-state (``pre_state_index``),
    never against its own post-state. Row 0 is meaningless (no pre-state) and
    is never used.
    """
    typ = messages["type"].to_numpy()
    size = messages["size"].to_numpy(dtype=float)
    price = messages["price"].to_numpy()
    direction = messages["direction"].to_numpy()
    pre = np.maximum(pre_state_index(messages, book_l1), 0)
    pre_bid = book_l1["bid_px"].to_numpy()[pre]
    pre_ask = book_l1["ask_px"].to_numpy()[pre]

    on_bid = direction == BID_SIDE
    on_ask = direction == ASK_SIDE
    visible = typ == EXEC_VISIBLE
    hidden = (typ == EXEC_HIDDEN) & (pre_bid != DUMMY_BID_PRICE) & (pre_ask != DUMMY_ASK_PRICE)
    twice_mid = pre_bid + pre_ask
    is_add = typ == ADD
    is_cancel = (typ == PARTIAL_CANCEL) | (typ == DELETE)
    at_bid = on_bid & (price == pre_bid)
    at_ask = on_ask & (price == pre_ask)
    # A visible execution printing off the cent grid at $1 or more (Reg NMS
    # rule 612 keeps every displayed price on it) traded at a non-display
    # price (ITCH "C", e.g. the midpoint of a one-tick spread): nobody hit
    # the touch. Its resting order leaves the touch queue, like a cancel.
    off_grid = visible & (price >= PRICE_SCALE) & (price % CENT != 0)

    masks = (
        (visible & on_ask & ~off_grid) | (hidden & (2 * price > twice_mid)),  # buy market orders
        (visible & on_bid & ~off_grid) | (hidden & (2 * price < twice_mid)),  # sell market orders
        is_add & at_bid,
        (is_cancel & at_bid) | (off_grid & on_bid),
        is_add & at_ask,
        (is_cancel & at_ask) | (off_grid & on_ask),
    )
    return np.column_stack([np.where(m, size, 0.0) for m in masks])


def message_summary(messages: pd.DataFrame, book_l1: pd.DataFrame) -> dict:
    """Event composition of a LOBSTER file: counts by type, replaces, hidden signing."""
    typ = messages["type"].to_numpy()
    flows = classify_flows(messages, book_l1)
    hidden = typ == EXEC_HIDDEN
    signed = hidden & ((flows[:, 0] > 0) | (flows[:, 1] > 0))
    out = {f"type_{k}": int((typ == k).sum()) for k in range(1, 8)}
    out["replace_pairs"] = int(replace_followers(messages, book_l1).sum())
    out["outside_continuous_trading"] = int(outside_continuous_trading(messages).sum())
    out["hidden_signed_by_quote_rule"] = int(signed.sum())
    out["hidden_unsigned_at_mid"] = int((hidden & ~signed).sum())
    out["hidden_direction_values"] = sorted(set(messages["direction"].to_numpy()[hidden].tolist()))
    price = messages["price"].to_numpy()
    out["visible_executions_off_grid"] = int(np.sum((typ == EXEC_VISIBLE) & (price >= PRICE_SCALE)
                                                    & (price % CENT != 0)))
    return out


def _touch_is_valid(bid_px: np.ndarray, ask_px: np.ndarray) -> np.ndarray:
    """Two-sided, strictly positive spread: the steps the canonical frame keeps."""
    return (bid_px != DUMMY_BID_PRICE) & (ask_px != DUMMY_ASK_PRICE) & (ask_px > bid_px)


def market_state_from_lobster(
    messages: pd.DataFrame, book_l1: pd.DataFrame, bin_events: int = 1
) -> pd.DataFrame:
    """Build the canonical frame from parsed LOBSTER data (no file I/O).

    Steps outside continuous trading (``outside_continuous_trading``: up to
    the opening cross's instant, or in a halt) are dropped with a warning, and
    so are steps whose pre-state touch is one-sided (dummy price) or not
    strictly positive in spread.
    """
    n_messages = len(messages)
    if len(book_l1) != n_messages:
        raise ValueError(
            f"message file has {n_messages} rows but orderbook has {len(book_l1)}"
        )
    first, last = step_boundaries(messages, book_l1, bin_events)
    n_steps = len(first)
    outside = _steps_touching(outside_continuous_trading(messages), first, last)

    flows = classify_flows(messages, book_l1)[first[0] : last[-1] + 1]
    binned = np.add.reduceat(flows, first - first[0], axis=0)

    pre_rows = first - 1
    last_message = last
    bid_px = book_l1["bid_px"].to_numpy()[pre_rows]
    ask_px = book_l1["ask_px"].to_numpy()[pre_rows]

    best_bid = bid_px / PRICE_SCALE
    best_ask = ask_px / PRICE_SCALE
    frame = {
        "time": messages["time"].to_numpy()[last_message],
        "mid": 0.5 * (best_bid + best_ask),
        "best_bid": best_bid,
        "best_ask": best_ask,
        "bid_sz": book_l1["bid_sz"].to_numpy(dtype=float)[pre_rows],
        "ask_sz": book_l1["ask_sz"].to_numpy(dtype=float)[pre_rows],
    }
    frame.update({name: binned[:, i] for i, name in enumerate(FLOW_FIELDS)})
    df = pd.DataFrame(frame, columns=list(MARKET_STATE_COLUMNS))

    valid = _touch_is_valid(bid_px, ask_px)
    n_outside = int(outside.sum())
    if n_outside:
        warnings.warn(
            f"dropped {n_outside} of {n_steps} steps outside continuous trading "
            "(up to the opening cross, or in a halt)",
            stacklevel=2,
        )
    n_invalid = int((~valid & ~outside).sum())
    if n_invalid:
        warnings.warn(
            f"dropped {n_invalid} of {n_steps} steps with a one-sided or crossed touch",
            stacklevel=2,
        )
    kept = valid & ~outside
    if not kept.all():
        df = df[kept].reset_index(drop=True)
    validate_market_state(df)
    return df


def kept_step_messages(
    messages: pd.DataFrame, book_l1: pd.DataFrame, bin_events: int = 1
) -> tuple[np.ndarray, np.ndarray]:
    """First and last message index of every step ``market_state_from_lobster``
    keeps, row for row with its frame (the informedness map reads each row's
    message type through it). Same steps, same drops; no frame is built."""
    first, last = step_boundaries(messages, book_l1, bin_events)
    outside = _steps_touching(outside_continuous_trading(messages), first, last)
    bid_px = book_l1["bid_px"].to_numpy()[first - 1]
    ask_px = book_l1["ask_px"].to_numpy()[first - 1]
    kept = _touch_is_valid(bid_px, ask_px) & ~outside
    return first[kept], last[kept]


def load_lobster(
    message_path: str | Path,
    orderbook_path: str | Path,
    levels: int = 5,
    bin_events: int = 1,
    tick_size: float = 0.01,
) -> pd.DataFrame:
    """Load a LOBSTER message/orderbook pair into the canonical frame.

    ``bin_events`` aggregates that many messages per step (1 = event time, the
    faithful choice for queue modelling and order-sign statistics).
    ``tick_size`` is checked against the touch prices: off-grid prices mean a
    wrong price scale or a mismatched file.
    """
    messages = read_messages(message_path)
    book_l1 = read_orderbook_l1(orderbook_path, levels)
    df = market_state_from_lobster(messages, book_l1, bin_events)
    for col in ("best_bid", "best_ask"):
        ticks = df[col].to_numpy() / tick_size
        if not np.allclose(ticks, np.round(ticks), rtol=0.0, atol=1e-6):
            raise ValueError(f"{col} prices are not on the {tick_size} tick grid")
    return df


# --- Order-level flow (Stage 3: true queue position for QueueCarryFill) --------

EVENT_ADD, EVENT_CANCEL, EVENT_EXEC, EVENT_HIDDEN = 0, 1, 2, 3
PRE_FILE = -1  # birth of an order that was resting before the file's first message


@dataclass(frozen=True)
class OrderFlow:
    """Order-level view of a LOBSTER day, aligned row for row with the frame.

    For each step ``t`` (row ``t`` of ``market_state_from_lobster``'s frame):

    * ``time[t]``: the frame's ``time``, so a fill model can check alignment;
    * ``first_message[t]``: index of the step's first message. An order we
      place at step ``t`` arrives just before it, so a resting order at our
      price is AHEAD of ours iff its ``birth`` is < ``first_message[t]``;
    * ``bid_px[t]``, ``bid_sz[t]``, ``ask_px[t]``, ``ask_sz[t]``: the pre-state
      book, every level (LOBSTER integer prices; empty levels keep the dummy
      price and size 0);
    * ``event_start[t] : event_start[t + 1]``: the events that resolve during
      the step, in message order. Each has ``side`` (+1 bid, -1 ask),
      ``kind`` (``EVENT_ADD``, ``EVENT_CANCEL`` for partial cancels and
      deletes, ``EVENT_EXEC`` for visible executions, ``EVENT_HIDDEN`` for
      hidden executions), ``price``, ``print_price``, ``size`` and ``birth``;
    * ``segment_start[t]``: True on the first kept step and on the first
      kept step after a stretch outside continuous trading (a halt). No
      order of ours survives into it.

    A hidden execution moves no displayed queue. Its ``side`` is the side it
    traded against, signed by the quote rule against its pre-state mid
    (above the mid: a buyer hit a hidden sell, ``side`` -1); executions
    exactly at the mid are unsigned and left out. Its ``price`` and
    ``print_price`` are its print and its ``birth`` is ``PRE_FILE``.

    ``price`` is the order's DISPLAYED price, taken from its add: the depth
    it adds and removes is at that price. ``print_price`` is the message's
    own price, where an execution printed. The two differ for Nasdaq's
    price-to-comply orders: displayed at ``p`` but ranked, non-displayed, one
    tick better, so they trade before ``p``'s displayed queue and print a
    tick through it. ``birth`` is the message index of the order's add, or
    ``PRE_FILE`` for an order resting before the file starts. Such orders
    are older than anything placed in-file; with no add to read, their
    displayed price is taken from their messages (wrong only for an
    execution printing off every visible level of its side: counted in
    ``n_prefile_exec_off_book``).

    Crosses and halts are left out. Events of steps the frame drops for a
    one-sided or crossed touch are kept, on the preceding kept step: they
    happen after its own events and before the next placement. Events outside
    continuous trading are left out (the next kept step starts a segment).
    """

    time: np.ndarray
    first_message: np.ndarray
    bid_px: np.ndarray
    bid_sz: np.ndarray
    ask_px: np.ndarray
    ask_sz: np.ndarray
    event_start: np.ndarray
    side: np.ndarray
    kind: np.ndarray
    price: np.ndarray
    print_price: np.ndarray
    size: np.ndarray
    birth: np.ndarray
    n_prefile_exec_off_book: int = 0
    price_scale: int = PRICE_SCALE
    segment_start: np.ndarray | None = None

    @property
    def n_steps(self) -> int:
        return len(self.time)

    def size_at(self, t: int, side: int, price: int) -> float | None:
        """Resting size at ``price`` on ``side`` in step ``t``'s pre-state.

        0 for a price better than the best (an improving order is alone) or
        an empty price inside the visible book; None beyond the last visible
        level of a full view (the size there is unknown).
        """
        bid = side == BID_SIDE
        px = self.bid_px[t] if bid else self.ask_px[t]
        sz = self.bid_sz[t] if bid else self.ask_sz[t]
        if (price > px[0]) if bid else (price < px[0]):
            return 0.0
        hit = np.flatnonzero(px == price)
        if len(hit):
            return float(sz[hit[0]])
        dummy = DUMMY_BID_PRICE if bid else DUMMY_ASK_PRICE
        if (px == dummy).any():
            return 0.0  # fewer real levels than the view: nothing rests beyond them
        inside = (price > px[-1]) if bid else (price < px[-1])
        return 0.0 if inside else None


def order_flow_from_lobster(
    messages: pd.DataFrame, book: np.ndarray, bin_events: int = 1
) -> OrderFlow:
    """Build the ``OrderFlow`` for parsed LOBSTER data (no file I/O).

    ``book`` is the full orderbook array from ``read_orderbook``. The steps
    are exactly the frame's: same boundaries, same dropped rows.
    """
    n = len(messages)
    if len(book) != n:
        raise ValueError(f"message file has {n} rows but orderbook has {len(book)}")
    first, last = step_boundaries(messages, book, bin_events)
    pre_rows = first - 1
    outside_msg = outside_continuous_trading(messages)
    outside = _steps_touching(outside_msg, first, last)
    kept = _touch_is_valid(book[pre_rows, 2], book[pre_rows, 0]) & ~outside
    if not kept.any():
        raise ValueError("no step left in continuous trading with a two-sided touch")
    kept_first = first[kept]
    kept_pre = pre_rows[kept]

    typ = messages["type"].to_numpy()
    oid = messages["order_id"].to_numpy()
    size = messages["size"].to_numpy(dtype=float)
    price = messages["price"].to_numpy()
    direction = messages["direction"].to_numpy()

    # The order map: every add opens a new order id (Nasdaq never reuses one
    # within a day); every other message refers back to it.
    add_index = np.flatnonzero(typ == ADD)
    add_oid = oid[add_index]
    order = np.argsort(add_oid, kind="stable")
    sorted_oid = add_oid[order]
    if np.any(sorted_oid[1:] == sorted_oid[:-1]):
        raise ValueError("an order id is added twice; the order map needs unique ids")
    index = np.arange(n)
    if len(sorted_oid):
        pos = np.minimum(np.searchsorted(sorted_oid, oid), len(sorted_oid) - 1)
        known = sorted_oid[pos] == oid
        add_of = add_index[order][pos]
    else:
        known = np.zeros(n, dtype=bool)
        add_of = index
    birth = np.where(known, add_of, PRE_FILE)
    if np.any(known & (birth > index)):
        raise ValueError("a message refers to an order added later in the file")
    resting_price = np.where(known, price[add_of], price)

    # Hidden executions, signed by the quote rule against the pre-state mid
    # (a hidden print is never half of a replace, so its pre-state is k - 1).
    pre = np.maximum(index - 1, 0)
    pre_bid, pre_ask = book[pre, 2], book[pre, 0]
    two_sided = (pre_bid != DUMMY_BID_PRICE) & (pre_ask != DUMMY_ASK_PRICE)
    twice_mid = pre_bid + pre_ask
    hidden = (typ == EXEC_HIDDEN) & two_sided & (index >= 1) & (2 * price != twice_mid)
    side = np.where(hidden, np.where(2 * price > twice_mid, ASK_SIDE, BID_SIDE), direction)
    birth = np.where(hidden, PRE_FILE, birth)

    on_book = np.isin(typ, (ADD, PARTIAL_CANCEL, DELETE, EXEC_VISIBLE)) | hidden
    in_range = (index >= kept_first[0]) & (index <= last[-1])
    events = np.flatnonzero(on_book & in_range & ~outside_msg)
    step_of = np.searchsorted(kept_first, events, side="right") - 1
    kind = np.select(
        [typ[events] == ADD, typ[events] == EXEC_VISIBLE, typ[events] == EXEC_HIDDEN],
        [EVENT_ADD, EVENT_EXEC, EVENT_HIDDEN],
        EVENT_CANCEL,
    )

    # A kept step starts a segment when messages outside continuous trading
    # (a halt) came between it and the previous kept step.
    n_outside = np.cumsum(outside_msg)
    segment_start = np.ones(len(kept_first), dtype=bool)
    segment_start[1:] = n_outside[kept_first[1:] - 1] > n_outside[kept_first[:-1] - 1]

    # Pre-file executions printing off every visible level of their side.
    prefile_exec = np.flatnonzero((typ == EXEC_VISIBLE) & ~known & (index >= 1))
    side_px = np.where(direction[prefile_exec, None] == BID_SIDE,
                       book[prefile_exec - 1, 2::4], book[prefile_exec - 1, 0::4])
    off_book = int((~(side_px == price[prefile_exec, None]).any(axis=1)).sum())

    return OrderFlow(
        time=messages["time"].to_numpy()[last[kept]],
        first_message=kept_first,
        bid_px=book[kept_pre, 2::4],
        bid_sz=book[kept_pre, 3::4],
        ask_px=book[kept_pre, 0::4],
        ask_sz=book[kept_pre, 1::4],
        event_start=np.searchsorted(step_of, np.arange(len(kept_first) + 1)),
        side=side[events].astype(np.int8),
        kind=kind.astype(np.int8),
        price=resting_price[events],
        print_price=price[events],
        size=size[events],
        birth=birth[events],
        n_prefile_exec_off_book=off_book,
        segment_start=segment_start,
    )


def load_lobster_order_flow(
    message_path: str | Path,
    orderbook_path: str | Path,
    levels: int = 5,
    bin_events: int = 1,
) -> OrderFlow:
    """Load the ``OrderFlow`` matching ``load_lobster``'s frame for the same files."""
    return order_flow_from_lobster(
        read_messages(message_path), read_orderbook(orderbook_path, levels), bin_events
    )


def touch_consistency(df: pd.DataFrame) -> dict:
    """Exact visible-depth accounting between consecutive rows: an alignment audit.

    Where a side's touch price is unchanged from row ``t`` to ``t+1``, its
    size must satisfy ``sz[t+1] - sz[t] == add[t] - cancel[t] - executed[t]``.
    The one exception is a hidden execution, which trades without consuming
    visible depth (``sz[t+1] - sz[t] == add[t] - cancel[t]`` with executed > 0).
    A frame whose flows are shifted by even one row against its book fails
    this check. Exact for ``bin_events == 1``; with coarser bins an
    intra-bin touch move can also break the identity.
    """
    out = {"eligible_steps": 0, "violations": 0, "hidden_execution_steps": 0}
    sides = (
        ("best_bid", "bid_sz", "bid_add_vol", "bid_cancel_vol", "mo_sell_vol"),
        ("best_ask", "ask_sz", "ask_add_vol", "ask_cancel_vol", "mo_buy_vol"),
    )
    for px_col, sz_col, add_col, cancel_col, exec_col in sides:
        px = df[px_col].to_numpy()
        sz = df[sz_col].to_numpy()
        add = df[add_col].to_numpy()[:-1]
        cancel = df[cancel_col].to_numpy()[:-1]
        executed = df[exec_col].to_numpy()[:-1]
        same_level = px[1:] == px[:-1]
        change = sz[1:] - sz[:-1]
        visible_ok = change == add - cancel - executed
        hidden_ok = (executed > 0) & (change == add - cancel)
        out["eligible_steps"] += int(same_level.sum())
        out["violations"] += int((same_level & ~(visible_ok | hidden_ok)).sum())
        out["hidden_execution_steps"] += int((same_level & hidden_ok & ~visible_ok).sum())
    eligible = out["eligible_steps"]
    out["share_consistent"] = 1.0 - out["violations"] / eligible if eligible else float("nan")
    return out
