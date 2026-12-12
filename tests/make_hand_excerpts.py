"""Write the fictional hand-made LOBSTER excerpts (3 levels) in tests/data/.

Usage: .venv/Scripts/python tests/make_hand_excerpts.py tests/data

Messages are written by hand below. Each orderbook row is the book AFTER its
message; both halves of a replace (delete + add, same time and side) carry the
book after the whole replace, as the itch-book export writes it.
"""
import sys
from pathlib import Path

LEVELS = 3
DUMMY_ASK, DUMMY_BID = 9_999_999_999, -9_999_999_999

# starting books: order id -> (side, price, size), FIFO = insertion order
START = {
    "open": {11: (1, 498000, 300), 21: (-1, 503000, 200), 22: (-1, 504000, 100)},
    "replace": {31: (1, 500000, 100), 32: (1, 500000, 100), 33: (1, 500000, 100),
                34: (1, 499900, 200), 35: (1, 499800, 100),
                41: (-1, 500100, 100), 42: (-1, 500200, 200), 43: (-1, 500300, 100)},
    "comply": {61: (1, 500000, 40), 62: (1, 499900, 100), 63: (1, 499800, 100),
               51: (-1, 500300, 100), 52: (-1, 500300, 100), 53: (-1, 500500, 40), 54: (-1, 500600, 100)},
}
# time, type, order_id, size, price, direction
MESSAGES = {
    "open": [
        ("34200.100000000", 1, 101, 100, 503500, -1),  # seed: add deeper ask
        ("34200.200000000", 1, 102, 400, 503000, -1),  # add 400 at the ask
        ("34200.300000000", 3, 101, 100, 503500, -1),  # delete deeper
        ("34200.400000000", 3, 21, 200, 503000, -1),   # delete 200 at the ask
        ("34200.500000000", 5, 0, 100, 502800, 1),     # hidden 50.28 > mid: buy
        ("34200.500000000", 5, 0, 100, 502900, 1),     # hidden 50.29: buy
        ("34200.500000000", 4, 102, 400, 503000, -1),  # exec the ask: clears it
        ("34200.600000000", 1, 103, 300, 503300, -1),  # ask improves to 50.33
        ("34200.700000000", 3, 103, 300, 503300, -1),  # ...and is deleted
        ("34200.800000000", 1, 104, 200, 501000, 1),   # bid improves to 50.10
        ("34200.900000000", 5, 0, 50, 503000, 1),      # hidden 50.30 > mid: buy
        ("34200.900000000", 4, 22, 60, 504000, -1),    # exec 60 of the ask
        ("34201.000000000", 5, 0, 30, 502000, 1),      # hidden 50.20 < mid: sell
        ("34201.100000000", 1, 105, 100, 503500, -1),  # ask improves to 50.35
    ],
    "replace": [
        ("34945.000000000", 1, 201, 100, 499800, 1),   # seed: add deeper bid
        ("34945.100000000", 4, 31, 100, 500000, 1),    # sell MO at the bid
        ("34945.100000000", 4, 32, 100, 500000, 1),    # sell MO at the bid
        ("34945.200000000", 2, 33, 40, 500000, 1),     # partial cancel at the bid
        ("34945.300000000", 4, 33, 60, 500000, 1),     # last 60 at the bid
        ("34945.400000000", 3, 41, 100, 500100, -1),   # delete the ask touch
        ("34945.500000000", 1, 202, 100, 500000, 1),   # bid improves to 50.00
        ("34945.600000000", 3, 42, 200, 500200, -1),   # delete the ask touch
        ("34945.700000000", 5, 0, 100, 500150, 1),     # hidden 50.015 == mid: unsigned
        ("34945.800000000", 1, 203, 100, 500200, -1),  # ask improves to 50.02
        ("34945.900000000", 1, 204, 100, 500000, 1),   # add 100 at the bid
        ("34946.000000000", 3, 202, 100, 500000, 1),   # replace 202 at 50.00 ...
        ("34946.000000000", 1, 205, 100, 500100, 1),   # ... -> 205 at 50.01
        ("34946.100000000", 1, 206, 50, 500100, 1),    # add 50 at the bid
    ],
    "comply": [
        ("49202.000000000", 1, 301, 100, 499800, 1),   # seed: add deeper bid
        ("49202.100000000", 4, 51, 100, 500300, -1),   # buy MO at the ask
        ("49202.100000000", 4, 52, 100, 500300, -1),   # ...clears it
        ("49202.200000000", 1, 302, 200, 500200, 1),   # bid shown at 50.02 (improving)
        ("49202.300000000", 4, 302, 82, 500300, 1),    # exec PRINTED 50.03, dir +1
        ("49202.400000000", 3, 302, 118, 500200, 1),   # rest of that bid deleted
        ("49202.500000000", 3, 54, 100, 500600, -1),   # delete deeper ask
    ],
}


def snapshot(book):
    row = []
    levels = {}
    for side, px, sz in book.values():
        levels.setdefault(side, {}).setdefault(px, 0)
        levels[side][px] += sz
    asks = sorted(levels.get(-1, {}).items())[:LEVELS]
    bids = sorted(levels.get(1, {}).items(), reverse=True)[:LEVELS]
    for i in range(LEVELS):
        a = asks[i] if i < len(asks) else (DUMMY_ASK, 0)
        b = bids[i] if i < len(bids) else (DUMMY_BID, 0)
        row += [a[0], a[1], b[0], b[1]]
    return row


def apply(book, msg):
    _, typ, oid, size, price, side = msg
    if typ == 1:
        book[oid] = (side, price, size)
    elif typ in (2, 4):
        s, p, sz = book[oid]
        assert s == side and sz >= size, msg
        if sz == size:
            del book[oid]
        else:
            book[oid] = (s, p, sz - size)
    elif typ == 3:
        s, p, sz = book.pop(oid)
        assert (s, p, sz) == (side, price, size), msg
    # type 5 (hidden) leaves the visible book unchanged


def main(out_dir):
    out_dir = Path(out_dir)
    for name, msgs in MESSAGES.items():
        book = dict(START[name])
        rows = []
        for k, m in enumerate(msgs):
            apply(book, m)
            rows.append(snapshot(book))
            prev = msgs[k - 1] if k else None
            if prev and prev[1] == 3 and m[1] == 1 and prev[0] == m[0] and prev[5] == m[5]:
                rows[k - 1] = rows[k]  # a replace: both halves show the post-replace book
        stem = out_dir / f"XMPL_hand_{name}"
        Path(f"{stem}_message_{LEVELS}.csv").write_text(
            "".join(",".join(str(v) for v in m) + "\n" for m in msgs))
        Path(f"{stem}_orderbook_{LEVELS}.csv").write_text(
            "".join(",".join(str(v) for v in r) + "\n" for r in rows))


if __name__ == "__main__":
    main(sys.argv[1])
