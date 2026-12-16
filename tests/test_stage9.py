"""Stage 9 (docs/02): the market-measure scanner and the selection rules.

The scanner (scripts/data/mktscan.c) is compiled with gcc into a temporary
folder and fed hand-built ITCH 5.0 streams. Its engine variant must equal the
engine's own market measure (lob.market_state_from_lobster ->
adverse_selection.market_spread_decomposition at 60 s) computed on the same
messages, exported to LOBSTER rows the way itch-book does.
"""
from __future__ import annotations

import shutil
import struct
import subprocess
import sys
import warnings
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "robustness"))

from mm_engine import lob  # noqa: E402
from mm_engine.adverse_selection import market_spread_decomposition  # noqa: E402
from mm_engine.schema import mid_asof  # noqa: E402
import stage9  # noqa: E402

S = 1_000_000_000  # ns per second
OPEN = 34_200 * S
CLOSE = 57_600 * S


# ---------------------------------------------------------------- ITCH packer
def _head(t: bytes, loc: int, ts: int) -> bytes:
    return t + struct.pack(">HH", loc, 0) + ts.to_bytes(6, "big")


def _sym(s: str) -> bytes:
    return s.encode().ljust(8)


def R(loc, ts, sym, auth=b"P", etp=b"N"):
    return (_head(b"R", loc, ts) + _sym(sym) + b"Q" + b"N" + struct.pack(">I", 100) + b"N" + b"C" + b"Z "
            + auth + b" " + b"N" + b"1" + etp + struct.pack(">I", 0) + b"N")


def A(loc, ts, ref, side, shares, price, sym="X"):
    return _head(b"A", loc, ts) + struct.pack(">Q", ref) + side + struct.pack(">I", shares) + _sym(sym) \
        + struct.pack(">I", price)


def E(loc, ts, ref, shares):
    return _head(b"E", loc, ts) + struct.pack(">QIQ", ref, shares, 0)


def C(loc, ts, ref, shares, price, printable=b"Y"):
    return _head(b"C", loc, ts) + struct.pack(">QIQ", ref, shares, 0) + printable + struct.pack(">I", price)


def X(loc, ts, ref, shares):
    return _head(b"X", loc, ts) + struct.pack(">QI", ref, shares)


def D(loc, ts, ref):
    return _head(b"D", loc, ts) + struct.pack(">Q", ref)


def U(loc, ts, old, new, shares, price):
    return _head(b"U", loc, ts) + struct.pack(">QQII", old, new, shares, price)


def P(loc, ts, shares, price, sym="X"):
    return _head(b"P", loc, ts) + struct.pack(">Q", 0) + b"B" + struct.pack(">I", shares) + _sym(sym) \
        + struct.pack(">IQ", price, 0)


def Q(loc, ts, shares, price, sym="X", kind=b"O"):
    return _head(b"Q", loc, ts) + struct.pack(">Q", shares) + _sym(sym) + struct.pack(">IQ", price, 0) + kind


def H(loc, ts, state, sym="X"):
    return _head(b"H", loc, ts) + _sym(sym) + state + b" " + b"    "


def stream(msgs: list[bytes]) -> bytes:
    return b"".join(struct.pack(">H", len(m)) + m for m in msgs)


# ---------------------------------------------------------------- the scanner
@pytest.fixture(scope="module")
def scanner(tmp_path_factory):
    gcc = shutil.which("gcc")
    if gcc is None:
        pytest.skip("gcc not available")
    exe = tmp_path_factory.mktemp("mktscan") / "mktscan.exe"
    subprocess.run([gcc, "-O2", "-D__USE_MINGW_ANSI_STDIO=1", "-o", str(exe),
                    str(REPO_ROOT / "scripts" / "data" / "mktscan.c")], check=True)
    return exe


def scan(exe: Path, msgs: list[bytes], tmp: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    sym, blk = tmp / "s.csv", tmp / "b.csv"
    subprocess.run([str(exe), str(sym), str(blk)], input=stream(msgs), check=True, capture_output=True)
    return (pd.read_csv(sym, keep_default_na=False, dtype={"symbol": str}),
            pd.read_csv(blk, keep_default_na=False, dtype={"symbol": str}))


# ---------------------------------------------------------------- the reference: itch-book export + engine
HALT_PRICE = {b"H": -1, b"P": -1, b"Q": 0, b"T": 1}


def export(msgs: list[bytes], loc: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """LOBSTER message rows and level-1 book of one symbol, as itch-book writes them."""
    orders: dict[int, list] = {}
    books: dict[int, dict] = defaultdict(lambda: {1: defaultdict(int), -1: defaultdict(int)})
    book = books[loc]
    rows, l1 = [], []

    def level1():
        bids = [p for p, s in book[1].items() if s > 0]
        asks = [p for p, s in book[-1].items() if s > 0]
        bp = max(bids) if bids else lob.DUMMY_BID_PRICE
        ap = min(asks) if asks else lob.DUMMY_ASK_PRICE
        return (ap, book[-1][ap] if asks else 0, bp, book[1][bp] if bids else 0)

    for m in msgs:
        t = m[0:1]
        mloc = struct.unpack(">H", m[1:3])[0]
        ts = int.from_bytes(m[5:11], "big")
        out = []
        if t in (b"A", b"F"):
            ref, side, sh, px = struct.unpack(">Q", m[11:19])[0], m[19:20], struct.unpack(">I", m[20:24])[0], \
                struct.unpack(">I", m[32:36])[0]
            d = 1 if side == b"B" else -1
            orders[ref] = [mloc, d, px, sh]
            books[mloc][d][px] += sh
            out.append((1, ref, sh, px, d))
        elif t == b"U":
            old, new, sh, px = struct.unpack(">QQII", m[11:35])
            o = orders.pop(old)
            books[o[0]][o[1]][o[2]] -= o[3]
            out.append((3, old, o[3], o[2], o[1]))
            orders[new] = [o[0], o[1], px, sh]
            books[o[0]][o[1]][px] += sh
            out.append((1, new, sh, px, o[1]))
        elif t in (b"E", b"C", b"X", b"D"):
            ref = struct.unpack(">Q", m[11:19])[0]
            o = orders[ref]
            sh = o[3] if t == b"D" else struct.unpack(">I", m[19:23])[0]
            px = struct.unpack(">I", m[32:36])[0] if t == b"C" else o[2]
            books[o[0]][o[1]][o[2]] -= sh
            o[3] -= sh
            if o[3] == 0:
                del orders[ref]
            out.append(({b"E": 4, b"C": 4, b"X": 2, b"D": 3}[t], ref, sh, px, o[1]))
        elif t == b"P":
            out.append((5, 0, struct.unpack(">I", m[20:24])[0], struct.unpack(">I", m[32:36])[0], 1))
        elif t == b"Q":
            out.append((6, 0, struct.unpack(">Q", m[11:19])[0], struct.unpack(">I", m[27:31])[0], -1))
        elif t == b"H":
            out.append((7, 0, 0, HALT_PRICE[m[19:20]], -1))
        if mloc != loc or not (OPEN <= ts < CLOSE):
            continue
        state = level1()
        for r in out:
            rows.append((ts / 1e9,) + r)
            l1.append(state)
    messages = pd.DataFrame(rows, columns=list(lob.MESSAGE_COLUMNS))
    book_l1 = pd.DataFrame(l1, columns=list(lob.BOOK_L1_COLUMNS))
    return messages, book_l1


def engine_measure(msgs, loc, displayed=False):
    messages, book_l1 = export(msgs, loc)
    if displayed:
        messages.loc[messages["type"] == lob.EXEC_HIDDEN, "size"] = 0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = lob.market_state_from_lobster(messages, book_l1)
    split = market_spread_decomposition(df, 60.0)
    later = mid_asof(df["time"].to_numpy(), df["mid"].to_numpy(), df["time"].to_numpy() + 60.0)
    known = np.isfinite(later)
    sv, bv = df["mo_sell_vol"].to_numpy(), df["mo_buy_vol"].to_numpy()
    mid, bb, ba = df["mid"].to_numpy(), df["best_bid"].to_numpy(), df["best_ask"].to_numpy()
    num = np.sum(np.where(known & (sv > 0), sv * (later - bb) / mid, 0.0)) \
        + np.sum(np.where(known & (bv > 0), bv * (ba - later) / mid, 0.0))
    vol = np.sum(np.where(known, sv + bv, 0.0))
    split["bps"] = num / vol * 1e4 if vol else float("nan")
    return split


def scanned(symbols: pd.DataFrame, sym: str, variant: str) -> dict:
    r = symbols.set_index("symbol").loc[sym]
    vol = float(r[f"{variant}_volume"])
    return {"n": int(r[f"{variant}_n"]), "volume": vol,
            "real": float(r[f"{variant}_sum_v_real_usd"]) / vol if vol else float("nan"),
            "eff": float(r[f"{variant}_sum_v_eff_usd"]) / vol if vol else float("nan"),
            "bps": float(r[f"{variant}_sum_v_real_bps"]) / vol if vol else float("nan")}


def random_day(seed: int, n: int = 8000) -> list[bytes]:
    """Two symbols, random adds/replaces/cancels/executions/hidden trades, a cross and a halt."""
    rng = np.random.default_rng(seed)
    msgs = [R(1, 1 * S, "AAA"), R(2, 1 * S, "BBB")]
    live = {1: [], 2: []}
    sides: dict[int, bytes] = {}
    ref = 1
    ts = OPEN - 3 * S
    crossed = {1: False, 2: False}
    halted_once = False
    for i in range(n):
        ts += int(rng.choice([0, 0, 1, 1000, 1_000_000, 150_000_000]))
        loc = int(rng.integers(1, 3))
        mid = 200_000 if loc == 1 else 51_200
        if ts >= OPEN + S // 2 and not crossed[loc]:
            crossed[loc] = True
            if loc == 2 and rng.random() < 0.5:  # an execution first: no trim
                pass
            else:
                msgs.append(Q(loc, ts, int(rng.integers(0, 500)), mid))
                continue
        if loc == 2 and not halted_once and ts > OPEN + 120 * S:
            halted_once = True
            msgs += [H(2, ts, b"H"), H(2, ts + 5 * S, b"Q"), H(2, ts + 30 * S, b"T")]
            ts += 30 * S
            continue
        r = rng.random()
        if r < 0.45 or len(live[loc]) < 6:
            side = b"B" if rng.random() < 0.5 else b"S"
            off = int(rng.integers(0, 6)) * 100
            px = mid - 100 - off if side == b"B" else mid + 100 + off
            if rng.random() < 0.02:  # locks or crosses the touch for a microsecond
                px = mid + 100 if side == b"B" else mid - 100
                msgs += [A(loc, ts, ref, side, 100, px), D(loc, ts + 1000, ref)]
                ts += 1000
                ref += 1
                continue
            msgs.append(A(loc, ts, ref, side, int(rng.integers(1, 5)) * 100, px))
            live[loc].append(ref)
            sides[ref] = side
            ref += 1
        elif r < 0.55:
            k = int(rng.integers(len(live[loc])))
            old = live[loc][k]
            off = int(rng.integers(1, 6)) * 100
            px = mid - off if sides[old] == b"B" else mid + off
            msgs.append(U(loc, ts, old, ref, int(rng.integers(1, 5)) * 100, px))
            live[loc][k] = ref
            sides[ref] = sides[old]
            ref += 1
        elif r < 0.7:
            k = int(rng.integers(len(live[loc])))
            msgs.append(D(loc, ts, live[loc].pop(k)))
        elif r < 0.9:
            k = int(rng.integers(len(live[loc])))
            o = live[loc].pop(k)
            if rng.random() < 0.15:
                price = mid + 50 if rng.random() < 0.5 else mid + 100
                msgs.append(C(loc, ts, o, 100, price, b"Y" if rng.random() < 0.9 else b"N"))
            else:
                msgs.append(E(loc, ts, o, 100))
            # the rest of the order (adds are >= 100 shares) is cancelled
            msgs.append(D(loc, ts, o))
        else:
            msgs.append(P(loc, ts, int(rng.integers(1, 3)) * 100, mid + int(rng.integers(-2, 3)) * 50))
    return msgs


def _fix_partial(msgs: list[bytes]) -> list[bytes]:
    """Drop D messages for orders fully executed by a 100-share E/C (100-share adds)."""
    remaining: dict[int, int] = {}
    out = []
    for m in msgs:
        t = m[0:1]
        if t in (b"A",):
            remaining[struct.unpack(">Q", m[11:19])[0]] = struct.unpack(">I", m[20:24])[0]
        elif t == b"U":
            old, new, sh, _ = struct.unpack(">QQII", m[11:35])
            remaining.pop(old, None)
            remaining[new] = sh
        elif t in (b"E", b"C"):
            r = struct.unpack(">Q", m[11:19])[0]
            remaining[r] -= struct.unpack(">I", m[19:23])[0]
            if remaining[r] == 0:
                del remaining[r]
        elif t == b"D":
            r = struct.unpack(">Q", m[11:19])[0]
            if r not in remaining:
                continue
            del remaining[r]
        out.append(m)
    return out


# ---------------------------------------------------------------- tests: equal to the engine
@pytest.mark.parametrize("seed", [0, 1, 2])
def test_scanner_equals_engine_on_random_days(scanner, tmp_path, seed):
    msgs = _fix_partial(random_day(seed))
    symbols, blocks = scan(scanner, msgs, tmp_path)
    for loc, sym in ((1, "AAA"), (2, "BBB")):
        for variant, displayed in (("eng", False), ("disp", True)):
            ref = engine_measure(msgs, loc, displayed)
            got = scanned(symbols, sym, variant)
            assert got["n"] == ref["n_fills"], (sym, variant)
            assert got["volume"] == pytest.approx(ref["volume"]), (sym, variant)
            assert got["real"] == pytest.approx(ref["realized_half_spread"], abs=1e-12), (sym, variant)
            assert got["eff"] == pytest.approx(ref["effective_half_spread"], abs=1e-12), (sym, variant)
            assert got["bps"] == pytest.approx(ref["bps"], abs=1e-9), (sym, variant)
            b = blocks[(blocks["symbol"] == sym) & (blocks["variant"] == variant)]
            assert b["volume"].sum() == pytest.approx(got["volume"])
            assert b["sum_v_real_bps"].sum() == pytest.approx(got["bps"] * got["volume"], rel=1e-9)
        assert scanned(symbols, sym, "eng")["n"] > scanned(symbols, sym, "disp")["n"] > 20


# ---------------------------------------------------------------- tests: hand-built rules
def _base(loc=1, sym="AAA"):
    """A one-cent book 20.00 / 20.01 and an opening cross at 09:30:00."""
    return [R(loc, S, sym), A(loc, OPEN - 2 * S, 1, b"B", 500, 200_000), A(loc, OPEN - 2 * S, 2, b"S", 500, 200_100),
            Q(loc, OPEN, 0, 0), A(loc, OPEN + S, 3, b"B", 100, 199_900)]


def test_markout_takes_the_first_kept_row_strictly_after_60s(scanner, tmp_path):
    t = OPEN + 10 * S
    msgs = _base() + [
        E(1, t, 1, 100),                                # provider bought 100 at 20.00, mid 20.005
        A(1, t + 30 * S, 4, b"S", 100, 200_300),        # an ask at 20.03
        D(1, t + 60 * S, 2),                            # at exactly t + 60 s: the 20.01 ask leaves
        A(1, t + 60 * S + 1, 5, b"B", 100, 199_800),    # first row strictly after: pre-state 20.00 / 20.03
    ]
    symbols, _ = scan(scanner, msgs, tmp_path)
    got = scanned(symbols, "AAA", "eng")
    # "strictly after" reads the book after the t + 60 s deletion: mid 20.015, realized +0.015;
    # "at or after" would read the row at t + 60 s, whose pre-state mid is 20.005 (realized +0.005).
    assert got["n"] == 1
    assert got["real"] == pytest.approx(0.015)
    assert got["real"] == pytest.approx(engine_measure(msgs, 1)["realized_half_spread"])


def test_off_grid_and_at_mid_hidden_prints_are_left_out(scanner, tmp_path):
    t = OPEN + 10 * S
    msgs = _base() + [
        C(1, t, 1, 100, 200_050),            # off the cent grid: left out
        P(1, t + 1, 100, 200_050),           # hidden at the mid: unsigned, left out
        P(1, t + 2, 100, 200_100),           # hidden above the mid: a buy, provider sells at the ask
        E(1, t + 3, 2, 100),                 # visible, against the ask
        A(1, t + 100 * S, 9, b"B", 100, 199_800),
    ]
    symbols, _ = scan(scanner, msgs, tmp_path)
    assert scanned(symbols, "AAA", "eng")["n"] == 2
    assert scanned(symbols, "AAA", "disp")["n"] == 1
    for variant, displayed in (("eng", False), ("disp", True)):
        ref = engine_measure(msgs, 1, displayed)
        assert scanned(symbols, "AAA", variant)["real"] == pytest.approx(ref["realized_half_spread"])


def test_opening_cross_instant_is_outside(scanner, tmp_path):
    msgs = [R(1, S, "AAA"), A(1, OPEN - 2 * S, 1, b"B", 500, 200_000), A(1, OPEN - 2 * S, 2, b"S", 500, 200_100),
            A(1, OPEN, 3, b"B", 100, 199_900),
            Q(1, OPEN + 5, 100, 200_050),
            E(1, OPEN + 5, 1, 100),           # at the cross's instant: the auction's, left out
            E(1, OPEN + S, 2, 100),           # continuous trading
            A(1, OPEN + 200 * S, 4, b"S", 100, 200_300)]
    symbols, _ = scan(scanner, msgs, tmp_path)
    assert scanned(symbols, "AAA", "eng")["n"] == 1
    assert scanned(symbols, "AAA", "eng")["n"] == engine_measure(msgs, 1)["n_fills"]


def test_execution_before_the_cross_keeps_the_open(scanner, tmp_path):
    msgs = [R(1, S, "AAA"), A(1, OPEN - 2 * S, 1, b"B", 500, 200_000), A(1, OPEN - 2 * S, 2, b"S", 500, 200_100),
            A(1, OPEN, 3, b"B", 100, 199_900),
            E(1, OPEN + 1, 1, 100),           # strictly before the cross: nothing is trimmed
            Q(1, OPEN + 5, 0, 0),
            E(1, OPEN + 5, 2, 100),
            A(1, OPEN + 200 * S, 4, b"S", 100, 200_300)]
    symbols, _ = scan(scanner, msgs, tmp_path)
    assert scanned(symbols, "AAA", "eng")["n"] == 2 == engine_measure(msgs, 1)["n_fills"]


def test_halt_and_its_resume_instant_are_outside(scanner, tmp_path):
    t = OPEN + 10 * S
    msgs = _base() + [H(1, t, b"H"), E(1, t + 1, 1, 100), H(1, t + 10 * S, b"T"), E(1, t + 10 * S, 3, 100),
                      E(1, t + 11 * S, 2, 100), A(1, t + 200 * S, 9, b"B", 100, 199_800)]
    symbols, _ = scan(scanner, msgs, tmp_path)
    assert scanned(symbols, "AAA", "eng")["n"] == 1 == engine_measure(msgs, 1)["n_fills"]


def test_eligibility_counts_blocks_and_test_issues(scanner, tmp_path):
    msgs = [R(1, S, "AAA"), R(2, S, "ZTST", auth=b"T"),
            A(1, OPEN - 2 * S, 1, b"B", 500, 200_000), A(1, OPEN - 2 * S, 2, b"S", 500, 200_100),
            Q(1, OPEN, 0, 0),
            E(1, OPEN + 299 * S, 1, 100),                     # block 0
            C(1, OPEN + 300 * S, 1, 100, 200_000, b"N"),      # block 1; not counted for eligibility
            C(1, OPEN + 301 * S, 2, 100, 200_100),            # block 1; counted
            A(1, OPEN + 500 * S, 9, b"B", 100, 199_800)]
    symbols, blocks = scan(scanner, msgs, tmp_path)
    s = symbols.set_index("symbol")
    assert s.at["AAA", "n_displayed_rth"] == 2
    assert s.at["AAA", "mean_price"] == pytest.approx((20.00 + 20.01) / 2)
    assert s.at["ZTST", "authenticity"] == "T"
    b = blocks[(blocks["symbol"] == "AAA") & (blocks["variant"] == "eng")].set_index("block")
    assert b.at[0, "n"] == 1 and b.at[1, "n"] == 2


# ---------------------------------------------------------------- tests: selection rules
def _day(rows):
    return pd.DataFrame(rows, columns=["symbol", "authenticity", "n_displayed_rth", "mean_price", "disp_volume",
                                       "disp_sum_v_real_bps"])


def test_eligible_needs_every_day():
    d1 = _day([("A", "P", 1000, 5.0, 10, 1), ("B", "P", 999, 50, 10, 1), ("C", "T", 5000, 50, 10, 1),
               ("D", "P", 5000, 4.99, 10, 1), ("E", "P", 5000, 50, 10, 1)])
    d2 = _day([("A", "P", 1200, 6.0, 10, 1), ("B", "P", 5000, 50, 10, 1), ("C", "P", 5000, 50, 10, 1),
               ("D", "P", 5000, 50, 10, 1)])
    assert stage9.eligible({"d1": d1, "d2": d2}) == ["A"]


def test_medians_and_selection_order():
    days = {"d1": _day([("A", "P", 1, 1, 10, 30), ("B", "P", 1, 1, 10, -10), ("C", "P", 1, 1, 10, 20)]),
            "d2": _day([("A", "P", 1, 1, 10, 10), ("B", "P", 1, 1, 10, 40), ("C", "P", 1, 1, 10, 20)]),
            "d3": _day([("A", "P", 1, 1, 10, 50), ("B", "P", 1, 1, 10, 20), ("C", "P", 1, 1, 10, 20)])}
    t = stage9.medians(days, ["A", "B", "C"])
    assert t.loc["A", "median"] == pytest.approx(3.0) and t.loc["B", "median"] == pytest.approx(2.0)
    intervals = {"A": (3, 0.5, 5), "B": (2, -0.1, 4), "C": (2, 1.0, 3)}
    assert stage9.select(t, intervals, k=30) == ["A", "C"]  # B's interval reaches below 0
    assert stage9.select(t, intervals, k=1) == ["A"]
    assert stage9.ranked_qualifiers(t, intervals) == ["A", "C"]


def test_block_interval_is_deterministic_and_centred():
    rng = np.random.default_rng(5)
    days = [np.column_stack([rng.integers(1, 100, 78).astype(float), rng.normal(0.5, 1, 78) * 50]) for _ in range(6)]
    a = stage9.block_interval(days)
    b = stage9.block_interval(days)
    assert a == b
    point = np.mean([d[:, 1].sum() / d[:, 0].sum() for d in days])
    assert a[0] == pytest.approx(point) and a[1] < point < a[2]


def test_describe_counts_above_one_bp():
    t = pd.DataFrame({"median": [-2.0, 0.5, 1.0, 1.5, 3.0]}, index=list("ABCDE"))
    d = stage9.describe_medians(t)
    assert d["eligible"] == 5 and d["median_above_0"] == 4 and d["median_above_1bp"] == 2


def test_gate_table_difference_in_bps():
    saved = pd.DataFrame([{"day": "d", "symbol": "A", "open_mid": 100.0, "saved_real_usd": -0.01,
                           "saved_n": 3, "saved_volume": 300.0}])
    symbols = pd.DataFrame([{"symbol": "A", "eng_n": 3, "eng_volume": 300.0, "eng_sum_v_real_usd": -3.0003}])
    g = stage9.gate_table(saved, symbols)
    assert g.at[0, "diff_bps"] == pytest.approx(0.000001 / 100 * 1e4)
    assert bool(g.at[0, "passes"])
