"""LOBSTER-format test data from a tiny reference order book.

Independent of ``mm_engine``: ``ReferenceBook`` applies messages to a
price -> size map per side and snapshots the top levels after every message,
which is exactly what a LOBSTER orderbook file row is. Prices are LOBSTER
integers (USD * 10_000); one tick = $0.01 = 100.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

DUMMY_ASK = 9_999_999_999
DUMMY_BID = -9_999_999_999
TICK = 100
BID, ASK = 1, -1


class ReferenceBook:
    def __init__(self, bids: dict[int, int], asks: dict[int, int]):
        self.bids = dict(bids)
        self.asks = dict(asks)

    @property
    def best_bid(self) -> int:
        return max(self.bids)

    @property
    def best_ask(self) -> int:
        return min(self.asks)

    def side(self, direction: int) -> dict[int, int]:
        return self.bids if direction == BID else self.asks

    def apply(self, typ: int, size: int, price: int, direction: int) -> None:
        if typ not in (1, 2, 3, 4):  # hidden exec, cross, halt: visible book unchanged
            return
        levels = self.side(direction)
        if typ == 1:
            levels[price] = levels.get(price, 0) + size
            return
        remaining = levels[price] - size
        assert remaining >= 0, "fixture bug: removing more than rests at the level"
        if remaining:
            levels[price] = remaining
        else:
            del levels[price]

    def snapshot(self, levels: int) -> list[int]:
        asks = sorted(self.asks.items())[:levels]
        bids = sorted(self.bids.items(), reverse=True)[:levels]
        row: list[int] = []
        for i in range(levels):
            ask_px, ask_sz = asks[i] if i < len(asks) else (DUMMY_ASK, 0)
            bid_px, bid_sz = bids[i] if i < len(bids) else (DUMMY_BID, 0)
            row += [ask_px, ask_sz, bid_px, bid_sz]
        return row


def build_orderbook(messages, bids, asks, levels, replace_deletes=()):
    """Orderbook rows (one per message, post-message state) for ``messages``.

    ``replace_deletes``: indices of deletions that are the first half of a
    replace; like the itch-book export, their row carries the state after the
    WHOLE replace (identical to the following submission's row).
    """
    book = ReferenceBook(bids, asks)
    rows = []
    for _time, typ, _oid, size, price, direction in messages:
        book.apply(typ, size, price, direction)
        rows.append(book.snapshot(levels))
    for k in replace_deletes:
        rows[k] = list(rows[k + 1])
    return rows


def write_lobster(directory: Path, messages, orderbook, stem: str = "TEST"):
    """Write the pair in LOBSTER's headerless CSV format; return (msg_path, ob_path)."""
    levels = len(orderbook[0]) // 4
    msg_path = directory / f"{stem}_message_{levels}.csv"
    ob_path = directory / f"{stem}_orderbook_{levels}.csv"
    msg_path.write_text(
        "".join(f"{t:.9f},{typ},{oid},{size},{price},{d}\n" for t, typ, oid, size, price, d in messages)
    )
    ob_path.write_text("".join(",".join(map(str, row)) + "\n" for row in orderbook))
    return msg_path, ob_path


# --- a hand-written day whose every row is checked by hand in the tests -----

SCENARIO_BIDS = {1_000_000: 300, 999_900: 500}   # $100.00 x300, $99.99 x500
SCENARIO_ASKS = {1_000_100: 200, 1_000_200: 400}  # $100.01 x200, $100.02 x400
SCENARIO_MESSAGES = [
    # time,    type, id, size, price,     dir
    (34200.0, 1, 1, 100, 999_800, BID),      # 0: deep bid add (initialises the book)
    (34200.5, 1, 2, 100, 1_000_100, ASK),    # 1: add at the ask touch
    (34201.0, 4, 3, 300, 1_000_100, ASK),    # 2: buy MO clears the whole ask touch
    (34201.5, 3, 4, 300, 1_000_000, BID),    # 3: delete the whole bid touch
    (34202.0, 1, 5, 100, 1_000_000, BID),    # 4: price-improving bid add (new level)
    (34202.5, 4, 6, 50, 1_000_000, BID),     # 5: sell MO at the bid
    (34203.0, 5, 0, 100, 1_000_100, BID),    # 6: hidden exec AT the mid: unsigned
    (34203.5, 5, 0, 100, 1_000_200, BID),    # 7: hidden exec at the ask: a buy (dir is always +1)
    (34204.0, 3, 8, 100, 1_000_200, ASK),    # 8: replace, deletion half ...
    (34204.0, 1, 9, 150, 1_000_200, ASK),    # 9: ... submission half (same time, same side)
    (34204.5, 2, 9, 100, 1_000_200, ASK),    # 10: partial cancel at the ask touch
]
SCENARIO_REPLACE_DELETES = (8,)


def scenario_files(directory: Path, levels: int = 2):
    book = build_orderbook(
        SCENARIO_MESSAGES, SCENARIO_BIDS, SCENARIO_ASKS, levels, SCENARIO_REPLACE_DELETES
    )
    return write_lobster(directory, SCENARIO_MESSAGES, book)


# --- seeded random days for property tests ----------------------------------

def random_day(seed: int, n_messages: int = 600, levels: int = 3):
    """A valid random LOBSTER day in the itch-book export's conventions.

    Returns (messages, orderbook rows). Mixes touch/deep/improving adds,
    partial cancels and deletes, visible executions (some clearing the touch),
    replaces (a deletion + submission pair sharing the post-replace row),
    hidden executions (direction always +1, as Nasdaq sends it; priced at the
    bid, the mid or the ask) and repeated timestamps. Never empties a side,
    never crosses the book.
    """
    rng = np.random.default_rng(seed)
    bids = {1_000_000 - TICK * i: 200 for i in range(4)}
    asks = {1_000_100 + TICK * i: 200 for i in range(4)}
    book = ReferenceBook(bids, asks)
    messages, replace_deletes = [], []
    t = 34200.0
    oid = 0
    while len(messages) < n_messages:
        oid += 1
        t += float(rng.choice([0.0, 0.001, 0.01]))
        direction = BID if rng.random() < 0.5 else ASK
        levels_on_side = book.side(direction)
        best = book.best_bid if direction == BID else book.best_ask
        u = rng.random()
        if u < 0.35:  # add: improve by a tick (if room), join the touch, or rest deeper
            typ, size = 1, int(rng.integers(1, 5)) * 100
            depth = int(rng.integers(-1, 3))
            price = best - direction * depth * TICK
            if depth < 0 and not book.best_bid < price < book.best_ask:
                price = best
        elif u < 0.42 and levels_on_side[best] > 1:  # replace a touch order in place
            size = int(rng.integers(1, levels_on_side[best]))
            new_size = int(rng.integers(1, 5)) * 100
            book.apply(3, size, best, direction)
            book.apply(1, new_size, best, direction)
            replace_deletes.append(len(messages))
            messages.append((t, 3, oid, size, best, direction))
            messages.append((t, 1, oid + 1, new_size, best, direction))
            oid += 1
            continue
        elif u < 0.95 and not (len(levels_on_side) == 1 and levels_on_side[best] == 1):
            if u < 0.72:  # cancel or delete at the touch or a random level
                typ = int(rng.choice([2, 3]))
                price = best if rng.random() < 0.5 else int(rng.choice(list(levels_on_side)))
            else:  # visible execution at the touch, sometimes clearing it
                typ, price = 4, best
            avail = levels_on_side[price]
            size = avail if rng.random() < 0.25 else int(rng.integers(1, avail + 1))
            if len(levels_on_side) == 1 and size == avail:
                size = avail - 1  # keep the side non-empty
        else:  # hidden execution: no visible depth consumed, side not disseminated
            typ, size, direction = 5, 100, BID
            price = int(rng.choice([book.best_bid, (book.best_bid + book.best_ask) // 2, book.best_ask]))
        book.apply(typ, size, price, direction)
        messages.append((t, typ, oid, size, price, direction))
    messages = messages[:n_messages]
    # Replay to snapshot every row, then give each replace's deletion row the
    # post-replace state, as the export does.
    deletes = [k for k in replace_deletes if k + 1 < len(messages)]
    rows = build_orderbook(messages, bids, asks, levels, deletes)
    return messages, rows
