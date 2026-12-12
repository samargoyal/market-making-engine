"""Convert, check and backtest a basket of stocks from one Nasdaq ITCH day.

    python scripts/run_universe.py [--config PATH] [--symbols A,B] [--stress C]
        [--only A,B] [--itch-python EXE] [--skip-convert] [--summary-only]
        [--probe-batch A,B]

Real data only. Per stock, 9:30-16:00, settings in the config's ``universe``:

1. convert: one ``itch2parquet lobster`` pass per stock (the third-party
   itch-book tool, from its own venv) into ``universe.lobster_dir``. Its wall
   time and peak memory are recorded, and so is the files' size on disk.
2. export checks, independent of the engine (numpy/pandas only):
   - the format;
   - the book's shape;
   - a replay of every message against the book rows;
   - order-id consistency;
   - where visible executions print.
   Any failure skips the stock, and the reasons are reported.
3. the engine's depth audit (``lob.touch_consistency``, exact in event time).
   Any violation skips the stock.
4. stylized facts and their figure.
5. sizing in dollars at the opening mid: a quote of ``quote_notional`` and an
   inventory cap of ``inventory_cap_notional``, both in whole shares.
6. calibration (in-sample, as run_backtest.py does) and the Stage 3 backtest:
   - the queue model on order ids, at ``tau_start``;
   - then tau = that run's mean holding time, recalibrated and rerun. The
     quotes should not change, because under the skew-target gamma they don't
     depend on tau; the run records whether they did;
   - the IntensityFill baseline, at that tau.

Steps 2-6 run in a child process per stock (``--worker``), one stock at a
time. Results go to ``universe.out_dir``:
- one JSON and one figure per stock;
- summary.md, with tables grouped by tick type (stress cases apart), plus the
  checks, gates, timings, disk use and the extrapolation to the top N stocks
  by trades;
- summary.csv.
The engine is the same for every stock: only calibration and the dollar
sizing change per stock.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import inspect
import json
import math
import shutil
import subprocess
import sys
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from mm_engine import lob, simulator  # noqa: E402
from mm_engine.adverse_selection import (  # noqa: E402
    market_spread_decomposition,
    markout_curve,
    spread_decomposition,
)
from mm_engine.attribution import (  # noqa: E402
    attribute,
    holding_times,
    inventory_dynamics,
    metrics,
    reconciles,
)
from mm_engine.calibration import apply_calibration, calibrate, volatility_signature  # noqa: E402
from mm_engine.config import (  # noqa: E402
    attribution_kwargs,
    flows_observed,
    load_config,
    make_fill_model,
    make_quoter,
    resolve_config_path,
)
from mm_engine.stylized_facts import stylized_facts  # noqa: E402
from mm_engine.validation import stage2_acceptance, stage3_acceptance  # noqa: E402

# LOBSTER conventions, restated here so the export checks do not lean on the
# engine's own loader (lob.py) that they are checking the input for.
PRICE_SCALE = 10_000
DUMMY_ASK, DUMMY_BID = 9_999_999_999, -9_999_999_999
ADD, CANCEL, DELETE, EXEC, HIDDEN, CROSS, HALT = 1, 2, 3, 4, 5, 6, 7
BID, ASK = 1, -1
GB = 1024 ** 3


# --- running a child process, with its peak memory ---------------------------

PEAK_TAG = "RUN_UNIVERSE_PEAK_BYTES="


def peak_memory_bytes() -> int | None:
    """This process's peak committed memory in bytes (Windows: peak private
    bytes; elsewhere: peak resident set). Self-contained: its source also runs
    inside the itch-book venv (``ITCH_RUNNER``)."""
    import sys

    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in (
                    "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                    "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                    "PagefileUsage", "PeakPagefileUsage")]

        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        if not k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return None
        return int(counters.PeakPagefileUsage)
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak) * (1 if sys.platform == "darwin" else 1024)


# Run itch-book's CLI (``itch2parquet``) inside its own venv's interpreter and
# report that process's peak memory. Calling the console script instead would
# measure only a launcher: venv and console-script launchers start the real
# interpreter as another process.
ITCH_RUNNER = "\n".join([
    inspect.getsource(peak_memory_bytes),
    "import sys",
    "from itch_book.cli import main",
    "code = main(sys.argv[1:])",
    f"print({PEAK_TAG!r} + str(peak_memory_bytes()), file=sys.stderr)",
    "sys.exit(code)",
])


def run_measured(cmd: list[str]) -> dict:
    """Run ``cmd``: exit code, wall seconds, output tails, and the peak memory
    the child reported on stderr (``PEAK_TAG``), if it did."""
    start = time.perf_counter()
    done = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    seconds = time.perf_counter() - start
    peak = None
    for line in done.stderr.splitlines():
        if line.startswith(PEAK_TAG) and line[len(PEAK_TAG):].strip().isdigit():
            peak = int(line[len(PEAK_TAG):])
    return {
        "returncode": done.returncode,
        "seconds": seconds,
        "peak_bytes": peak,
        "stdout_tail": done.stdout[-2000:],
        "stderr_tail": done.stderr[-2000:],
    }


# --- files -------------------------------------------------------------------

def lobster_paths(lobster_dir: Path, symbol: str, date: str, window, levels: int,
                  csv: bool = False) -> tuple[Path, Path]:
    """The itch-book export's file names: SYM_DATE_STARTMS_ENDMS_{message,orderbook}_L.csv,
    or the Parquet archive of the pair (``.parquet``, ``archive_pair``) when both
    archived files exist, unless ``csv``."""
    stem = f"{symbol}_{date}_{int(round(window[0] * 1000))}_{int(round(window[1] * 1000))}"
    pair = lobster_dir / f"{stem}_message_{levels}.csv", lobster_dir / f"{stem}_orderbook_{levels}.csv"
    archived = tuple(p.with_suffix(".parquet") for p in pair)
    if not csv and all(p.is_file() for p in archived):
        return archived
    return pair


def archive_pair(msg_path: Path, ob_path: Path) -> tuple[Path, Path]:
    """Replace a converted CSV pair by its verified Parquet archive (derived
    files only: the raw ITCH file is never touched here)."""
    if msg_path.suffix == ".parquet":
        return msg_path, ob_path
    archived = lob.lobster_to_parquet(msg_path, ob_path)
    msg_path.unlink()
    ob_path.unlink()
    return archived


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 23), b""):
            digest.update(block)
    return digest.hexdigest()


def convert(itch_python: str, itch: Path, out_dir: Path, symbols: list[str], levels: int,
            date: str) -> dict:
    """One ``itch2parquet lobster`` pass writing the LOBSTER pair of every
    symbol in ``symbols``, run by ``itch_python`` (the itch-book venv)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    args = ["lobster", str(itch), str(out_dir), "--symbols", ",".join(symbols),
            "--levels", str(levels), "--date", date]
    return {"command": "itch2parquet " + " ".join(args),
            **run_measured([itch_python, "-I", "-c", ITCH_RUNNER, *args])}


# --- export checks (independent of mm_engine) --------------------------------

def read_export(msg_path: Path, ob_path: Path, levels: int):
    """The two CSVs as arrays: (message columns, orderbook array, format failures).
    A Parquet archive was checked as CSV before it was written; it is read as is."""
    names = ("time", "type", "order_id", "size", "price", "direction")
    if msg_path.suffix == ".parquet":
        msg = pd.read_parquet(msg_path)
        book = pd.read_parquet(ob_path).to_numpy(dtype=np.int64)
        failures = [] if book.shape[1] == 4 * levels else [f"orderbook has {book.shape[1]} columns, not 4 x {levels}"]
        if len(book) != len(msg):
            failures.append(f"{len(msg)} message rows but {len(book)} orderbook rows")
        if failures:
            return None, None, failures
        cols = {name: msg[c].to_numpy(dtype=float if i == 0 else np.int64)
                for i, (name, c) in enumerate(zip(names, msg.columns))}
        return cols, book, []
    with open(msg_path, encoding="ascii", errors="replace") as fh:
        first = fh.readline().strip()
    try:
        float(first.split(",")[0])
    except ValueError:
        return None, None, [f"message file starts with a header or non-number: {first[:40]!r}"]
    msg = pd.read_csv(msg_path, header=None)
    if msg.shape[1] != 6:
        return None, None, [f"message file has {msg.shape[1]} columns, not 6"]
    failures = [f"message column {c + 1} is not integer ({msg[c].dtype})"
                for c in range(1, 6) if msg[c].dtype.kind != "i"]
    try:
        book = pd.read_csv(ob_path, header=None, dtype=np.int64).to_numpy()
    except (ValueError, TypeError) as exc:
        return None, None, failures + [f"orderbook is not all integers ({exc})"]
    if book.shape[1] != 4 * levels:
        failures.append(f"orderbook has {book.shape[1]} columns, not 4 x {levels}")
    if len(book) != len(msg):
        failures.append(f"{len(msg)} message rows but {len(book)} orderbook rows")
    if failures:
        return None, None, failures
    names = ("time", "type", "order_id", "size", "price", "direction")
    cols = {name: msg[i].to_numpy(dtype=float if i == 0 else np.int64) for i, name in enumerate(names)}
    return cols, book, []


def _size_at(px: np.ndarray, sz: np.ndarray, rows: np.ndarray, p: np.ndarray) -> np.ndarray:
    return np.where(px[rows] == p[:, None], sz[rows], 0).sum(axis=1)


def _in_view(px: np.ndarray, rows: np.ndarray, p: np.ndarray, side: int) -> np.ndarray:
    """Price ``p`` lies within the visible levels (or the side shows all it has)."""
    last = px[rows, -1]
    full = last != (DUMMY_BID if side == BID else DUMMY_ASK)
    return ~full | ((p >= last) if side == BID else (p <= last))


def export_checks(cols: dict, book: np.ndarray, levels: int, window, tick: int) -> dict:
    """Is this export a faithful LOBSTER day? Counts, plus ``failures`` (empty = pass).

    ``tick`` is in LOBSTER price units (0.01 USD = 100). Orderbook row ``k``
    is the book after message ``k``; message 0 only seeds the book. A replace
    is a delete then an add with one timestamp and side, both rows carrying
    the post-replace book.
    """
    t, typ, oid = cols["time"], cols["type"], cols["order_id"]
    size, price, d = cols["size"], cols["price"], cols["direction"]
    n = len(typ)
    idx = np.arange(n)
    stats: dict = {"rows": n}
    failures: list[str] = []

    def check(name: str, count, what: str) -> None:
        stats[name] = int(count)
        if count:
            failures.append(f"{what}: {int(count):,}")

    values, counts = np.unique(typ, return_counts=True)
    stats["type_counts"] = {str(int(v)): int(c) for v, c in zip(values, counts)}

    # Messages.
    lo, hi = window
    check("time_backwards", np.sum(np.diff(t) < 0), "message times going backwards")
    check("outside_window", np.sum((t < lo) | (t >= hi)), f"messages outside {lo:g}-{hi:g} s")
    check("unknown_type", np.sum(~np.isin(typ, np.arange(1, 8))), "message types outside 1-7")
    check("bad_direction", np.sum(~np.isin(d, (BID, ASK))), "directions other than +1/-1")
    sized = np.isin(typ, (ADD, CANCEL, DELETE, EXEC, HIDDEN))
    check("nonpositive_size", np.sum(sized & (size <= 0)), "book or trade messages with size <= 0")
    # Reg NMS rule 612: whole cents from $1.00 up; sub-penny is allowed below
    # $1 (deep stub bids, e.g. $0.0050, sit far below any listed stock here).
    displayed = np.isin(typ, (ADD, CANCEL, DELETE, EXEC))
    dollar_plus = price >= PRICE_SCALE
    # The exception: a visible execution may PRINT at a non-display price
    # (ITCH "C"). The one seen in this data prints at exactly the midpoint of
    # the touch before it, a half tick on a one-tick spread; the rule bars
    # sub-penny quotes, not midpoint trades. Executions are never replace
    # halves, so the book before message k is row k - 1.
    pre_ask, pre_bid = book[np.maximum(idx - 1, 0), 0], book[np.maximum(idx - 1, 0), 2]
    two_sided = (pre_ask != DUMMY_ASK) & (pre_bid != DUMMY_BID) & (idx >= 1)
    exec_at_mid = (typ == EXEC) & two_sided & (2 * price == pre_ask + pre_bid)
    off_grid = displayed & dollar_plus & (price % tick != 0)
    stats["executions_at_midpoint_off_grid"] = int(np.sum(off_grid & exec_at_mid))
    check("displayed_off_grid", np.sum(off_grid & ~exec_at_mid),
          "displayed-book message prices of $1 or more off the tick grid (not a midpoint execution)")
    check("displayed_nonpositive_price", np.sum(displayed & (price <= 0)),
          "displayed-book message prices <= 0")
    stats["displayed_below_one_dollar"] = int(np.sum(displayed & ~dollar_plus & (price > 0)))

    # Book shape.
    ask_px, ask_sz, bid_px, bid_sz = (book[:, j::4] for j in range(4))
    for name, px, sz, dummy, rising in (("ask", ask_px, ask_sz, DUMMY_ASK, 1),
                                        ("bid", bid_px, bid_sz, DUMMY_BID, -1)):
        empty = px == dummy
        check(f"{name}_empty_with_size", np.sum(empty & (sz != 0)), f"{name} empty levels with size")
        check(f"{name}_level_without_size", np.sum(~empty & (sz <= 0)), f"{name} levels with size <= 0")
        check(f"{name}_level_off_grid",
              np.sum(~empty & (((px >= PRICE_SCALE) & (px % tick != 0)) | (px <= 0))),
              f"{name} level prices of $1 or more off the tick grid, or <= 0")
        check(f"{name}_gap", np.sum(empty[:, :-1] & ~empty[:, 1:]), f"{name} levels below an empty level")
        both = ~empty[:, :-1] & ~empty[:, 1:]
        check(f"{name}_misordered", np.sum(both & (rising * np.diff(px, axis=1) <= 0)),
              f"{name} levels out of price order")
        stats[f"{name}_empty_touch_rows"] = int(empty[:, 0].sum())

    # Halts (type 7: price -1 halt or pause, 0 quoting only, 1 trading resumes).
    state = np.full(n, np.nan)
    halts = typ == HALT
    state[halts] = price[halts] != 1
    halted = pd.Series(state).ffill().fillna(0.0).to_numpy().astype(bool)
    # A reopening clears the halted book in the resume's instant (its cross and
    # executions share the timestamp), so that instant still counts as the halt.
    halted |= np.isin(t, t[halts & (price == 1)])
    stats["halt_messages"] = int(halts.sum())
    stats["halted_rows"] = int(halted.sum())
    two_sided = (ask_px[:, 0] != DUMMY_ASK) & (bid_px[:, 0] != DUMMY_BID)
    locked = two_sided & (ask_px[:, 0] <= bid_px[:, 0])
    stats["locked_or_crossed_rows_in_halts"] = int((locked & halted).sum())
    check("locked_or_crossed_rows", np.sum(locked & ~halted), "locked or crossed rows outside a halt")

    # Order ids: unique adds; later messages refer back to them (or to orders
    # resting before the file); an order never loses more than was added,
    # and a delete removes exactly what is left.
    adds = np.flatnonzero(typ == ADD)
    order = np.argsort(oid[adds], kind="stable")
    sorted_ids = oid[adds][order]
    check("duplicate_add_ids", np.sum(sorted_ids[1:] == sorted_ids[:-1]), "order ids added twice")
    refs = np.flatnonzero(np.isin(typ, (CANCEL, DELETE, EXEC)))
    if len(sorted_ids):
        pos = np.minimum(np.searchsorted(sorted_ids, oid[refs]), len(sorted_ids) - 1)
        known = sorted_ids[pos] == oid[refs]
        add_row = adds[order][pos]
    else:
        known, add_row = np.zeros(len(refs), dtype=bool), refs
    check("refers_to_later_add", np.sum(known & (add_row > refs)), "messages referring to a later add")
    known &= add_row < refs
    stats["messages_on_prefile_orders"] = int((~known).sum())
    kr, ka = refs[known], add_row[known]
    check("side_differs_from_add", np.sum(d[kr] != d[ka]), "messages on another side than their add")
    cancel_like = np.isin(typ[kr], (CANCEL, DELETE))
    check("cancel_price_differs_from_add", np.sum(cancel_like & (price[kr] != price[ka])),
          "cancels or deletes at another price than their add")
    slot = np.searchsorted(adds, ka)
    removed = np.bincount(slot, weights=size[kr], minlength=len(adds))
    added = size[adds].astype(float)
    check("overdrawn_orders", np.sum(removed > added), "orders losing more shares than were added")
    deleted = np.zeros(len(adds), dtype=bool)
    deleted[slot[typ[kr] == DELETE]] = True
    check("delete_not_remainder", np.sum(deleted & (removed != added)),
          "deletes not removing exactly an order's remaining shares")

    # Replay: each single book message changes its own side by exactly its
    # size, at its order's displayed price, and never touches the other side.
    # Where each message's shares rest: an in-file order at its add's price; a
    # pre-file order at the message's price, except an execution printing off
    # every visible level (price-to-comply: displayed at the touch, ranked a
    # tick better), which drained the touch.
    drained = price.copy()
    drained[kr] = price[ka]
    known_row = np.zeros(n, dtype=bool)
    known_row[kr] = True
    pre_exec = np.flatnonzero((typ == EXEC) & (idx >= 1) & ~known_row)
    side_px = np.where(d[pre_exec, None] == BID, bid_px[pre_exec - 1], ask_px[pre_exec - 1])
    off_book = ~(side_px == price[pre_exec, None]).any(axis=1)
    drained[pre_exec[off_book]] = side_px[off_book, 0]
    stats["prefile_executions_off_book"] = int(off_book.sum())
    # A pre-file order executed in a cross's instant prints at the cross
    # price, not at its displayed price (the auction fills a bid displayed
    # above the cross price at the cross price). Its shares come off the one
    # visible level of its side whose size fell by exactly the executed size.
    cross_rows = np.flatnonzero(typ == CROSS)
    located = 0
    if len(cross_rows) and len(pre_exec):
        j = np.minimum(np.searchsorted(t[cross_rows], t[pre_exec]), len(cross_rows) - 1)
        in_auction = (t[cross_rows][j] == t[pre_exec]) & (price[cross_rows][j] == price[pre_exec])
        for k in pre_exec[in_auction]:
            px_all, sz_all = (bid_px, bid_sz) if d[k] == BID else (ask_px, ask_sz)
            dummy = DUMMY_BID if d[k] == BID else DUMMY_ASK
            hits = [p for p in px_all[k - 1][px_all[k - 1] != dummy]
                    if _size_at(px_all, sz_all, np.array([k]), np.array([p]))[0]
                    == _size_at(px_all, sz_all, np.array([k - 1]), np.array([p]))[0] - size[k]]
            if len(hits) == 1:
                drained[k] = hits[0]
                located += 1
    stats["prefile_cross_executions_located"] = located
    # A delete then an add with one timestamp and side is a replace (ITCH U)
    # when both rows carry the post-replace book; when they differ, they are
    # two separate messages that share an instant, replayed one by one.
    pair = np.zeros(n, dtype=bool)
    pair[1:] = (typ[1:] == ADD) & (typ[:-1] == DELETE) & (t[1:] == t[:-1]) & (d[1:] == d[:-1])
    paired = np.flatnonzero(pair)
    split = paired[np.any(book[paired] != book[paired - 1], axis=1)]
    follower = pair.copy()
    follower[split] = False
    stats["same_instant_delete_add"] = int(len(split))
    leader = np.append(follower[1:], False)
    single = (idx >= 1) & displayed & ~follower & ~leader
    sign = np.where(typ == ADD, 1, -1)
    sides = {BID: ((bid_px, bid_sz), (ask_px, ask_sz)), ASK: ((ask_px, ask_sz), (bid_px, bid_sz))}
    mismatch = out_of_view = other_side = 0
    for side, ((px, sz), (opx, osz)) in sides.items():
        ks = np.flatnonzero(single & (d == side))
        loc = drained[ks]
        view = _in_view(px, ks - 1, loc, side) & _in_view(px, ks, loc, side)
        delta = _size_at(px, sz, ks, loc) - _size_at(px, sz, ks - 1, loc)
        mismatch += int(np.sum(view & (delta != sign[ks] * size[ks])))
        out_of_view += int(np.sum(~view))
        other_side += int(np.sum(np.any((opx[ks] != opx[ks - 1]) | (osz[ks] != osz[ks - 1]), axis=1)))
    stats["replayed_messages"] = int(single.sum()) - out_of_view
    stats["messages_beyond_visible_levels"] = out_of_view
    check("replay_mismatch", mismatch, "book messages not changing their level by exactly their size")
    check("replay_other_side", other_side, "book messages changing the other side of the book")

    # Replace pairs: both rows carry the post-replace book, and the pair moves
    # the book by exactly the deletion and the submission.
    pairs = np.flatnonzero(follower)
    stats["replace_pairs"] = int(len(pairs))
    bad_pairs = 0
    for side, ((px, sz), (opx, osz)) in sides.items():
        f = pairs[(pairs >= 2) & (d[pairs] == side)]
        p_del, p_add = price[f - 1], price[f]
        view = (_in_view(px, f - 2, p_del, side) & _in_view(px, f, p_del, side)
                & _in_view(px, f - 2, p_add, side) & _in_view(px, f, p_add, side))
        d_del = _size_at(px, sz, f, p_del) - _size_at(px, sz, f - 2, p_del)
        d_add = _size_at(px, sz, f, p_add) - _size_at(px, sz, f - 2, p_add)
        ok = np.where(p_del == p_add, d_add == size[f] - size[f - 1],
                      (d_del == -size[f - 1]) & (d_add == size[f]))
        moved_other = np.any((opx[f] != opx[f - 2]) | (osz[f] != osz[f - 2]), axis=1)
        bad_pairs += int(np.sum((view & ~ok) | moved_other))
    check("replace_mismatch", bad_pairs, "replace pairs not moving the book by exactly their sizes")

    # Hidden executions, crosses and halts leave the visible book alone.
    quiet = np.flatnonzero(np.isin(typ, (HIDDEN, CROSS, HALT)) & (idx >= 1))
    check("quiet_rows_change_book", np.sum(np.any(book[quiet] != book[quiet - 1], axis=1)),
          "hidden-execution, cross or halt rows that change the visible book")

    # Where visible executions print, against the touch before them: at it, or
    # one tick through it (price-to-comply orders: displayed at p, ranked a
    # tick better), or at a cross's price in that cross's instant, or at the
    # touch's midpoint (a non-display-price execution, ITCH "C"; see above).
    ex = np.flatnonzero((typ == EXEC) & (idx >= 1))
    touch = np.where(d[ex] == BID, bid_px[ex - 1, 0], ask_px[ex - 1, 0])
    at_touch = price[ex] == touch
    through = price[ex] == touch + d[ex] * tick
    crosses = np.flatnonzero(typ == CROSS)
    if len(crosses):
        j = np.minimum(np.searchsorted(t[crosses], t[ex]), len(crosses) - 1)
        in_cross = (t[crosses][j] == t[ex]) & (price[crosses][j] == price[ex]) & ~at_touch & ~through
    else:
        in_cross = np.zeros(len(ex), dtype=bool)
    stats["executions_at_touch"] = int(at_touch.sum())
    stats["executions_one_tick_through"] = int(through.sum())
    stats["executions_at_cross_price"] = int(in_cross.sum())
    at_mid = exec_at_mid[ex] & ~at_touch & ~through & ~in_cross
    stats["executions_at_midpoint"] = int(at_mid.sum())
    stats["executions_draining_below_touch"] = int(np.sum(drained[ex] != touch))
    check("executions_elsewhere", np.sum(~at_touch & ~through & ~in_cross & ~at_mid),
          "visible executions printing away from the touch (not one tick through, not a cross, "
          "not the midpoint)")

    # Hidden executions against the quotes before them (reported).
    hx = np.flatnonzero((typ == HIDDEN) & (idx >= 1))
    pb, pa, p = bid_px[hx - 1, 0], ask_px[hx - 1, 0], price[hx]
    ok_quotes = (pb != DUMMY_BID) & (pa != DUMMY_ASK)
    stats["hidden_inside_or_at_quotes"] = int(np.sum(ok_quotes & (p >= pb) & (p <= pa)))
    stats["hidden_outside_quotes"] = int(np.sum(ok_quotes & ((p < pb) | (p > pa))))
    stats["hidden_sub_penny"] = int(np.sum(p % tick != 0))
    stats["failures"] = failures
    return stats


# --- sizing, classification, day context -------------------------------------

def _round_half_up(x: float) -> int:
    return int(math.floor(x + 0.5))


def dollar_sizing(open_mid: float, quote_notional: float, cap_notional: float) -> dict:
    """Quote size and inventory cap in whole shares, from dollars at the opening mid.

    The cap is a whole number of quotes (``cap_notional / quote_notional``),
    so every stock can hold the same number of full quotes and its gamma
    (scaled to half the cap) sees the same structure. Uses only the open.
    """
    if open_mid <= 0 or quote_notional <= 0:
        raise ValueError("open mid and quote notional must be positive")
    n_quotes = cap_notional / quote_notional
    if n_quotes < 1 or abs(n_quotes - round(n_quotes)) > 1e-9:
        raise ValueError("inventory_cap_notional must be a whole multiple of quote_notional")
    quote = max(1, _round_half_up(quote_notional / open_mid))
    cap = quote * int(round(n_quotes))
    return {
        "open_mid": float(open_mid),
        "quote_size": quote,
        "max_inventory": cap,
        "cap_quotes": int(round(n_quotes)),
        "quote_notional_at_open": quote * float(open_mid),
        "cap_notional_at_open": cap * float(open_mid),
    }


def tick_type(median_spread_ticks: float, large_tick_max_median: float) -> str:
    """Large-tick: the spread is pinned at (or near) one tick most of the time."""
    return "large-tick" if median_spread_ticks <= large_tick_max_median else "small-tick"


def day_context(df: pd.DataFrame) -> dict:
    mid = df["mid"].to_numpy()
    return {
        "open_mid": float(mid[0]),
        "close_mid": float(mid[-1]),
        "low_mid": float(mid.min()),
        "high_mid": float(mid.max()),
        "median_mid": float(np.median(mid)),
        "open_to_close": float(mid[-1] / mid[0] - 1.0),
        "range_over_open": float((mid.max() - mid.min()) / mid[0]),
        "n_steps": int(len(df)),
        "span_seconds": float(df["time"].iloc[-1] - df["time"].iloc[0]),
    }


# --- the engine run (the worker) ---------------------------------------------

def _activity(df: pd.DataFrame, results: pd.DataFrame) -> dict:
    span = float(df["time"].iloc[-1] - df["time"].iloc[0])
    ours = int((results["fill_buy"] > 0).sum() + (results["fill_sell"] > 0).sum())
    hits = int((df["mo_sell_vol"] > 0).sum() + (df["mo_buy_vol"] > 0).sum())
    return {
        "fills_per_minute": 60.0 * ours / span,
        "market_touch_hit_steps_per_minute": 60.0 * hits / span,
        "fills_per_market_hit_step": ours / hits if hits else math.nan,
    }


def _same_run(a: pd.DataFrame, b: pd.DataFrame) -> bool:
    return all(np.array_equal(a[c].to_numpy(dtype=float), b[c].to_numpy(dtype=float), equal_nan=True)
               for c in ("bid", "ask", "fill_buy", "fill_sell"))


def backtest(df: pd.DataFrame, flow, cfg: dict, sizing: dict, tick: float, timings: dict) -> dict:
    """run_backtest.py's Stage 3 run at the stock's dollar sizing.

    The run, in order:
    - calibrate in-sample;
    - run the queue model on order ids, at ``universe.tau_start``;
    - set tau to that run's mean holding time, recalibrate and rerun;
    - run the IntensityFill baseline at the final tau.
    """
    uni, acceptance = cfg["universe"], cfg["eval"]["acceptance"]
    cap = sizing["max_inventory"]
    sim_cfg = {**cfg["sim"], "quote_size": float(sizing["quote_size"]), "max_inventory": cap,
               "tick_size": tick}
    observed = flows_observed(df)
    clock = time.perf_counter()

    def lap(name: str) -> None:
        nonlocal clock
        now = time.perf_counter()
        timings[name] = now - clock
        clock = now

    def calibrated(tau: float) -> tuple[dict, dict]:
        params = calibrate(df, tau=tau, max_inventory=cap,
                           skew_spreads_at_half_cap=cfg["calibration"]["skew_spreads_at_half_cap"],
                           dt=cfg["fill"]["dt"])
        return params, apply_calibration({**cfg, "quoter": {**cfg["quoter"], "horizon": tau}}, params)

    def queue_run(c: dict):
        model = make_fill_model({**c["fill"], "fill_model": "queue"}, flow, observed)
        return simulator.run(df, make_quoter(c["quoter"]), model, sim_cfg), model

    tau_start = float(uni["tau_start"])
    first_params, c = calibrated(tau_start)
    first, _ = queue_run(c)
    first_holding = holding_times(first)
    held = first_holding["mean_holding_time"]
    tau = float(held) if math.isfinite(held) and held > 0 else tau_start
    lap("queue_run_at_tau_start")
    params, c = calibrated(tau)
    results, model = queue_run(c)
    invariant = _same_run(first, results)
    del first
    lap("queue_run_at_holding_time")
    base = simulator.run(df, make_quoter(c["quoter"]),
                         make_fill_model({**c["fill"], "fill_model": "intensity"}), sim_cfg)
    lap("intensity_run")

    horizon = cfg["eval"]["markout_horizon"]
    horizons = sorted(set(cfg["eval"]["markout_curve"]) | set(uni["table_markouts"]))
    costs = attribution_kwargs(cfg)
    attr, base_attr = attribute(results, **costs), attribute(base, **costs)
    risk, base_risk = metrics(results), metrics(base)
    ours, base_ours = spread_decomposition(results, horizon), spread_decomposition(base, horizon)
    holding, base_holding = holding_times(results), holding_times(base)
    market = market_spread_decomposition(df, horizon)
    inventory = inventory_dynamics(results, interval=tau, max_inventory=cap,
                                   quote_size=float(sizing["quote_size"]))
    curve = markout_curve(df, results, horizons)
    base_curve = markout_curve(df, base, horizons)
    anomalies = getattr(model, "priority_anomalies", None)
    stage2 = stage2_acceptance(attr, risk, inventory, holding, ours, market, curve, tau, acceptance, cap)
    stage3 = stage3_acceptance(
        {"fill_rate": risk["fill_rate"], "ours": ours, "holding": holding,
         "priority_anomalies": anomalies},
        {"fill_rate": base_risk["fill_rate"], "ours": base_ours, "holding": base_holding},
        curve,
        acceptance,
    )
    z = (ours["adverse_selection"] - base_ours["adverse_selection"]) / math.hypot(
        ours["adverse_selection_se"], base_ours["adverse_selection_se"])
    lap("metrics")
    return {
        "sizing": sizing,
        "tau_start": tau_start,
        "tau": tau,
        "calibration_at_tau_start": first_params,
        "holding_at_tau_start": first_holding,
        "calibration": params,
        "quotes_invariant_to_tau": invariant,
        "queue": {
            "attribution": attr, "risk": risk, "ours": ours, "holding": holding,
            "inventory": inventory, "activity": _activity(df, results),
            "curve": [row["ours"] for row in curve], "priority_anomalies": anomalies,
            "prefile_executions_off_book": int(flow.n_prefile_exec_off_book),
        },
        "intensity": {
            "attribution": base_attr, "risk": base_risk, "ours": base_ours, "holding": base_holding,
            "activity": _activity(df, base), "curve": [row["ours"] for row in base_curve],
        },
        "market": {"ours_horizon": market, "curve": [row["market"] for row in curve]},
        "adverse_selection_z_vs_intensity": z,
        "stage2": stage2,
        "stage3": stage3,
        "reconciled": bool(reconciles(attr) and reconciles(base_attr)),
    }


def _jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items() if not isinstance(v, np.ndarray)}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        return float(obj)
    return obj


def _load_facts_plotter():
    """``plot_facts`` from scripts/stylized_facts.py (a script, not a package)."""
    import importlib.util

    path = REPO_ROOT / "scripts" / "stylized_facts.py"
    spec = importlib.util.spec_from_file_location("stylized_facts_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.plot_facts


def worker(symbol: str, cfg: dict, out_dir: Path) -> dict:
    """Steps 2-6 for one stock (see the module docstring). Skips are results:
    ``status`` is ``skipped`` with ``skip_reason`` and the evidence."""
    uni, lob_cfg, sf_cfg = cfg["universe"], cfg["data"]["lobster"], cfg["stylized_facts"]
    levels, tick = int(lob_cfg["levels"]), float(lob_cfg["tick_size"])
    msg_path, ob_path = lobster_paths(REPO_ROOT / uni["lobster_dir"], symbol, str(uni["date"]),
                                      uni["window"], levels)
    rec = {"symbol": symbol, "status": "ok", "skip_reason": None, "timings": {},
           "files": {"message": str(msg_path), "orderbook": str(ob_path)}}
    clock = time.perf_counter()

    def lap(name: str) -> None:
        nonlocal clock
        now = time.perf_counter()
        rec["timings"][name] = now - clock
        clock = now

    def skip(reason: str, details: list[str]) -> dict:
        rec["status"], rec["skip_reason"], rec["skip_details"] = "skipped", reason, details
        return rec

    cols, book, failures = read_export(msg_path, ob_path, levels)
    if not failures:
        checks = export_checks(cols, book, levels, uni["window"], _round_half_up(tick * PRICE_SCALE))
        failures = checks["failures"]
        rec["export_checks"] = checks
    del cols, book
    gc.collect()
    lap("export_checks")
    if failures:
        return skip("export checks failed", failures)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        df = lob.load_lobster(msg_path, ob_path, levels=levels, bin_events=1, tick_size=tick)
    rec["load_warnings"] = [str(w.message) for w in caught]
    audit = lob.touch_consistency(df)
    rec["depth_audit"] = audit
    lap("load_and_depth_audit")
    if audit["violations"]:
        return skip("depth audit failed",
                    [f"{audit['violations']:,} of {audit['eligible_steps']:,} eligible steps break "
                     "the exact touch accounting"])

    facts = stylized_facts(df, tick_size=tick, max_lag=sf_cfg["max_lag"],
                           fit_lag_min=sf_cfg["fit_lag_min"], fit_lag_max=sf_cfg["fit_lag_max"])
    rec["facts"] = _jsonable(facts)
    rec["volatility_signature"] = _jsonable(volatility_signature(df, sf_cfg["signature_intervals"]))
    rec["tick_type"] = tick_type(facts["spread"]["median_ticks"], uni["large_tick_max_median_spread"])
    rec["day"] = day_context(df)
    label = (f"{symbol} {uni['date']}, Nasdaq main venue 9:30-16:00 (real data, itch-book LOBSTER "
             f"export); {len(df):,} steps")
    plot = out_dir / f"{symbol}_facts.png"
    _load_facts_plotter()(df, facts, tick, "lobster", label, plot)
    rec["facts_plot"] = str(plot)
    lap("stylized_facts")

    sizing = dollar_sizing(float(df["mid"].iloc[0]), uni["quote_notional"], uni["inventory_cap_notional"])
    flow = lob.load_lobster_order_flow(msg_path, ob_path, levels=levels, bin_events=1)
    lap("order_flow")
    rec["backtest"] = _jsonable(backtest(df, flow, cfg, sizing, tick, rec["timings"]))
    if not rec["backtest"]["reconciled"]:
        rec["status"] = "error"
        rec["skip_reason"] = "PnL attribution does not reconcile: an accounting bug, not a market fact"
    return rec


# --- summary -------------------------------------------------------------------

def _cents(x: float, signed: bool = True) -> str:
    if x is None or not math.isfinite(x):
        return "n/a"
    return f"{100 * x:+.2f}" if signed else f"{100 * x:.2f}"


def _usd(x: float) -> str:
    return f"-${-x:,.0f}" if x < 0 else f"${x:,.0f}"


def _curve_at(curve: list[dict], horizon: float) -> dict | None:
    for row in curve:
        if abs(row["horizon"] - horizon) < 1e-9:
            return row
    return None


def table_row(rec: dict, markouts) -> dict:
    """The summary row of one stock that ran (numbers, not formatted)."""
    facts, bt = rec["facts"], rec["backtest"]
    q = bt["queue"]
    depth = 0.5 * (facts["depth"]["bid_median"] + facts["depth"]["ask_median"])
    price = rec["day"]["median_mid"]
    cap = bt["sizing"]["max_inventory"]
    row = {
        "symbol": rec["symbol"],
        "tick_type": rec["tick_type"],
        "price": price,
        "median_spread_ticks": facts["spread"]["median_ticks"],
        "touch_depth_shares": depth,
        "touch_depth_usd": depth * price,
        "quote_shares": bt["sizing"]["quote_size"],
        "cap_shares": cap,
        "fills_per_minute": q["activity"]["fills_per_minute"],
        "fill_rate": q["risk"]["fill_rate"],
        "adverse_selection": q["ours"]["adverse_selection"],
        "adverse_selection_se": q["ours"]["adverse_selection_se"],
        "net_pnl": q["attribution"]["total_pnl_net"],
        "inventory_min": q["risk"]["inventory_min"],
        "inventory_max": q["risk"]["inventory_max"],
        "share_steps_at_cap": q["inventory"]["share_steps_at_cap"],
        "n_fills": q["risk"]["n_buy_fills"] + q["risk"]["n_sell_fills"],
        # half-tick flags: visible executions printing at a one-tick spread's
        # midpoint, and hidden prints off the penny grid (export_checks)
        "midpoint_prints": rec.get("export_checks", {}).get("executions_at_midpoint", 0),
        "hidden_sub_penny_prints": rec.get("export_checks", {}).get("hidden_sub_penny", 0),
    }
    for h in markouts:
        point = _curve_at(q["curve"], h)
        row[f"realized_{h:g}s"] = point["realized_half_spread"] if point else math.nan
    return row


def _format_rows(rows: list[dict], markouts) -> list[str]:
    head = ("| stock | price | median spread (ticks) | touch depth (sh / $k) | quote / cap (sh) | "
            "fills/min | fill rate | adverse sel. ± s.e. (¢, 60 s) | "
            + " | ".join(f"realized {h:g} s (¢)" for h in markouts)
            + " | net PnL | inventory range (sh; × cap) | ½-tick prints (visible / hidden) |")
    out = [head, "|" + "---|" * (head.count("|") - 1)]
    for r in rows:
        cap = r["cap_shares"]
        out.append(
            f"| {r['symbol']} | ${r['price']:,.2f} | {r['median_spread_ticks']:g} | "
            f"{r['touch_depth_shares']:,.0f} / {r['touch_depth_usd'] / 1e3:,.0f} | "
            f"{r['quote_shares']:,} / {cap:,} | {r['fills_per_minute']:.1f} | {r['fill_rate']:.4f} | "
            f"{_cents(r['adverse_selection'])} ± {_cents(r['adverse_selection_se'], signed=False)} | "
            + " | ".join(_cents(r[f"realized_{h:g}s"]) for h in markouts)
            + f" | {_usd(r['net_pnl'])} | {r['inventory_min']:+,.0f} to {r['inventory_max']:+,.0f} "
            f"({r['inventory_min'] / cap:+.2f} to {r['inventory_max'] / cap:+.2f}) | "
            f"{r.get('midpoint_prints', 0):,} / {r.get('hidden_sub_penny_prints', 0):,} |"
        )
    return out


def fit_line(x, y) -> dict:
    """Least squares y = intercept + slope * x, with its fit quality."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    slope, intercept = np.polyfit(x, y, 1)
    pred = intercept + slope * x
    ss_tot = float(((y - y.mean()) ** 2).sum())
    return {
        "intercept": float(intercept),
        "slope": float(slope),
        "r2": 1.0 - float(((y - pred) ** 2).sum()) / ss_tot if ss_tot > 0 else math.nan,
        "max_abs_residual": float(np.max(np.abs(y - pred))),
        "n": int(len(x)),
    }


def top_by_trades(table: pd.DataFrame, n: int) -> pd.DataFrame:
    return table.sort_values(["trades", "symbol"], ascending=[False, True]).head(n)


def pack_passes(rows: np.ndarray, capacity: float) -> int:
    """Conversion passes needed when one pass holds at most ``capacity`` rows
    (first-fit decreasing; a stock bigger than the capacity gets its own pass)."""
    bins: list[float] = []
    for r in sorted((float(v) for v in rows), reverse=True):
        for i, load in enumerate(bins):
            if load + r <= capacity:
                bins[i] += r
                break
        else:
            bins.append(r)
    return len(bins)


def extrapolate(measured: pd.DataFrame, table: pd.DataFrame, tops, memory_budgets_bytes) -> dict:
    """Time, disk and memory for the top N stocks by trades, from the measured ones.

    Conversion time per pass is linear in the pass's whole-day rows (each
    pass reads the whole ITCH file, then replays its symbols' messages). The
    backtest time is linear in regular-hours rows, and disk is proportional
    to them. ``measured`` has one row per stock: rth_rows, day_rows,
    convert_s, convert_peak_bytes, backtest_s, disk_bytes. Batched
    conversion packs stocks into passes that fit each RAM budget in
    ``memory_budgets_bytes``, by the measured memory per row.
    """
    conv = fit_line(measured["day_rows"], measured["convert_s"])
    work = fit_line(measured["rth_rows"], measured["backtest_s"])
    bytes_per_row = float(measured["disk_bytes"].sum() / measured["rth_rows"].sum())
    out = {"convert_fit": conv, "backtest_fit": work, "disk_bytes_per_rth_row": bytes_per_row,
           "disk_bytes_per_row_range": [float((measured["disk_bytes"] / measured["rth_rows"]).min()),
                                        float((measured["disk_bytes"] / measured["rth_rows"]).max())],
           "tops": []}
    mem = None
    if measured["convert_peak_bytes"].notna().sum() >= 2:
        m = measured.dropna(subset=["convert_peak_bytes"])
        mem = fit_line(m["day_rows"], m["convert_peak_bytes"])
        out["convert_memory_fit"] = mem
    for n in tops:
        top = top_by_trades(table, n)
        rth, day = float(top["rth_rows"].sum()), float(top["day_rows"].sum())
        row = {
            "n": int(n),
            "n_listed": int(len(top)),
            "last_symbol": str(top["symbol"].iloc[-1]),
            "last_trades": int(top["trades"].iloc[-1]),
            "rth_rows": rth,
            "day_rows": day,
            "convert_s_one_pass_per_stock": n * conv["intercept"] + conv["slope"] * day,
            "backtest_s": n * work["intercept"] + work["slope"] * rth,
            "disk_bytes": bytes_per_row * rth,
        }
        row["batched"] = []
        for budget in memory_budgets_bytes:
            if mem is None or mem["slope"] <= 0 or budget <= mem["intercept"]:
                continue
            capacity = (budget - mem["intercept"]) / mem["slope"]
            passes = pack_passes(top["day_rows"].to_numpy(), capacity)
            row["batched"].append({
                "budget_bytes": float(budget),
                "rows_per_pass": capacity,
                "passes": passes,
                "convert_s": passes * conv["intercept"] + conv["slope"] * day,
            })
        out["tops"].append(row)
    return out


def _hms(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m {s:02d}s"


def _gb(x) -> str:
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x / GB:.2f}"


def summarize(records: dict, runs: dict, cfg: dict, symbols: list[str], stress: list[str],
              table: pd.DataFrame | None, probe: dict | None) -> tuple[str, pd.DataFrame]:
    """summary.md text and the per-stock CSV frame."""
    uni = cfg["universe"]
    markouts = [float(h) for h in uni["table_markouts"]]
    lines = [
        f"# Universe run: Nasdaq main venue, {uni['date']}, 9:30-16:00",
        "",
        "Real data: Nasdaq's TotalView-ITCH 5.0 sample day, converted to LOBSTER format by "
        "itch-book, one stock per pass. Every number below was computed by "
        "`scripts/run_universe.py` from those files; nothing is typed in by hand.",
        "",
        "How each stock was run:",
        "- **Calibration** is in-sample and per stock: sigma at the holding time; kappa from "
        "the median touch half-spread; gamma for a one-spread skew at half the cap.",
        f"- **Sizing** is in dollars at the opening mid: a quote of ${uni['quote_notional']:,.0f} "
        f"and an inventory cap of ${uni['inventory_cap_notional']:,.0f} (whole shares, "
        f"{uni['inventory_cap_notional'] / uni['quote_notional']:g} quotes).",
        "- **Fills** come from the queue model on order ids (true queue position).",
        "- **tau** is the stock's own mean holding time.",
        "",
        "Half-spreads are in cents per share. Adverse selection is measured at the "
        f"{cfg['eval']['markout_horizon']:g} s markout. The fill rate is per quoted side-step, "
        "and steps are events. PnL is net of a "
        f"{cfg['sim']['terminal_impact_bps']:g} bp exit cost on the final inventory.",
        "",
    ]
    ran = {s: r for s, r in records.items() if r.get("status") == "ok"}
    rows = {s: table_row(r, markouts) for s, r in ran.items()}
    groups = [("Large-tick: median spread of one tick",
               [s for s in symbols if s in rows and rows[s]["tick_type"] == "large-tick"]),
              ("Small-tick: median spread of two ticks or more",
               [s for s in symbols if s in rows and rows[s]["tick_type"] == "small-tick"]),
              ("Stress case, reported separately", [s for s in stress if s in rows])]
    lines.append("## Results by tick type")
    for title, members in groups:
        if not members:
            continue
        lines += ["", f"### {title}", ""]
        lines += _format_rows([rows[s] for s in members], markouts)
    not_run = [s for s in symbols + stress if s not in ran]
    if not_run:
        lines += ["", "## Not run", ""]
        for s in not_run:
            r = records.get(s) or {}
            reason = r.get("skip_reason") or runs.get(s, {}).get("error") or "no result"
            details = "; ".join(r.get("skip_details", []))
            lines.append(f"- **{s}**: {reason}{': ' + details if details else ''}")

    lines += ["", "## Calibration and gates", "",
              "| stock | tau (s) | sigma ($/sqrt s) | gamma | kappa (/$) | quotes same at tau_start | "
              "fill rate vs IntensityFill | adverse sel. vs IntensityFill (z) | Stage 3 | "
              "Stage 2 gates failed | priority anomalies | IntensityFill net PnL |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for s in symbols + stress:
        if s not in ran:
            continue
        bt = ran[s]["backtest"]
        cal = bt["calibration"]
        s3 = {v["check"].split(" IntensityFill")[0]: v["status"] for v in bt["stage3"]}
        gated3 = [v for v in bt["stage3"] if v["status"] != "INFO"]
        s3_status = "PASS" if all(v["status"] == "PASS" for v in gated3) else "FAIL"
        failed2 = [v["check"] for v in bt["stage2"] if v["status"] == "FAIL"]
        ratio = bt["queue"]["risk"]["fill_rate"] / bt["intensity"]["risk"]["fill_rate"]
        lines.append(
            f"| {s} | {bt['tau']:.2f} | {cal['sigma']:.4g} | {cal['gamma']:.4g} | {cal['kappa']:.4g} | "
            f"{'yes' if bt['quotes_invariant_to_tau'] else 'NO'} | {ratio:.2f}x "
            f"({s3.get('fill rate below', '?')}) | "
            f"{bt['adverse_selection_z_vs_intensity']:.1f} "
            f"({s3.get('adverse selection above', '?')}) | {s3_status} | "
            f"{', '.join(failed2) if failed2 else 'none'} | {bt['queue']['priority_anomalies']} | "
            f"{_usd(bt['intensity']['attribution']['total_pnl_net'])} |"
        )

    lines += ["", "## Data checks", "",
              "| stock | rows | export checks | depth audit (violations / eligible) | dropped steps | "
              "halted rows | executions: at touch / 1 tick through / cross | hidden: sub-penny |",
              "|---|---|---|---|---|---|---|---|"]
    for s in symbols + stress:
        r = records.get(s)
        if not r or "export_checks" not in r:
            continue
        c = r["export_checks"]
        audit = r.get("depth_audit")
        audit_text = f"{audit['violations']:,} / {audit['eligible_steps']:,}" if audit else "not run"
        dropped = "; ".join(r.get("load_warnings", [])) or "0"
        lines.append(
            f"| {s} | {c['rows']:,} | {'pass' if not c['failures'] else 'FAIL'} | {audit_text} | "
            f"{dropped} | {c['halted_rows']:,} | {c['executions_at_touch']:,} / "
            f"{c['executions_one_tick_through']:,} / {c['executions_at_cross_price']:,} | "
            f"{c['hidden_sub_penny']:,} |"
        )

    lines += ["", "## Day context", "",
              "| stock | open mid | close mid | open to close | day range / open |",
              "|---|---|---|---|---|"]
    for s in symbols + stress:
        if s in ran:
            day = ran[s]["day"]
            lines.append(f"| {s} | ${day['open_mid']:,.2f} | ${day['close_mid']:,.2f} | "
                         f"{100 * day['open_to_close']:+.2f}% | {100 * day['range_over_open']:.2f}% |")

    # Time, disk, memory.
    lines += ["", "## Time, disk and memory per stock", "",
              "| stock | rows 9:30-16:00 | rows whole day | convert (s) | convert peak (GB) | "
              "checks + backtest (s) | backtest peak (GB) | total (s) | disk (MB) |",
              "|---|---|---|---|---|---|---|---|---|"]
    measured = []
    for s in symbols + stress:
        run = runs.get(s, {})
        conv, work = run.get("convert"), run.get("worker")
        if not conv or not work:
            continue
        rth = day_rows = math.nan
        if table is not None and s in set(table["symbol"]):
            hit = table[table["symbol"] == s].iloc[0]
            rth, day_rows = float(hit["rth_rows"]), float(hit["day_rows"])
        disk = run.get("disk_bytes", math.nan)
        lines.append(
            f"| {s} | {rth:,.0f} | {day_rows:,.0f} | {conv['seconds']:.1f} | "
            f"{_gb(conv.get('peak_bytes'))} | {work['seconds']:.1f} | "
            f"{_gb(work.get('peak_bytes'))} | {conv['seconds'] + work['seconds']:.1f} | "
            f"{disk / 1e6:,.0f} |"
        )
        if records.get(s, {}).get("status") == "ok":
            measured.append({"symbol": s, "rth_rows": rth, "day_rows": day_rows,
                             "convert_s": conv["seconds"],
                             "convert_peak_bytes": conv.get("peak_bytes"),
                             "backtest_s": work["seconds"], "disk_bytes": disk})
    if measured:
        m = pd.DataFrame(measured)
        lines += ["", f"Totals over {len(m)} stocks: conversion {_hms(m['convert_s'].sum())}, "
                  f"checks + backtest {_hms(m['backtest_s'].sum())}, disk "
                  f"{m['disk_bytes'].sum() / 1e9:.2f} GB."]

    est = None
    if table is not None and len(measured) >= 3:
        m = pd.DataFrame(measured).dropna(subset=["rth_rows", "day_rows"])
        budgets = [float(b) for b in uni["convert_memory_budget_gb"]]
        est = extrapolate(m, table, uni["extrapolate_top"], [b * GB for b in budgets])
        cf, bf = est["convert_fit"], est["backtest_fit"]
        lines += ["", "## Extrapolation to the top stocks by trades", "",
                  "Method:",
                  "- **Inputs:** the fits below, over the stocks measured above. The row counts "
                  "come from a one-pass scan of the ITCH file, which counts LOBSTER rows per "
                  "symbol; it matches the exported files exactly. Stocks are ranked by trades "
                  "over the whole day.",
                  f"- **Conversion:** each pass costs {cf['intercept']:.1f} s fixed (it reads the "
                  f"whole 8.7 GB feed) + {cf['slope'] * 1e6:.2f} s per million whole-day rows "
                  f"(R² {cf['r2']:.3f}, worst miss {cf['max_abs_residual']:.1f} s).",
                  f"- **Checks + backtest:** {bf['intercept']:.1f} s + {bf['slope'] * 1e6:.2f} s per "
                  f"million regular-hours rows (R² {bf['r2']:.3f}, worst miss "
                  f"{bf['max_abs_residual']:.1f} s).",
                  f"- **Disk:** {est['disk_bytes_per_rth_row']:.0f} bytes per row (measured range "
                  f"{est['disk_bytes_per_row_range'][0]:.0f}-{est['disk_bytes_per_row_range'][1]:.0f}).",
                  ""]
        if "convert_memory_fit" in est:
            mf = est["convert_memory_fit"]
            lines += [f"- **Conversion memory:** a pass holds its symbols' whole-day messages and "
                      f"book snapshots in RAM: {mf['intercept'] / GB:.2f} GB + "
                      f"{mf['slope'] * 1e6 / GB:.3f} GB per million whole-day rows "
                      f"(R² {mf['r2']:.3f}). Batched passes are packed to fit a RAM budget "
                      f"of {' or '.join(f'{b:g}' for b in budgets)} GB.", ""]
        budget_heads = "".join(f" convert, batched at {b:g} GB |" for b in budgets)
        head = ("| top N by trades | smallest stock (trades) | rows 9:30-16:00 | rows whole day | "
                "convert, one pass per stock |" + budget_heads + " checks + backtest | disk |")
        lines += [head, "|" + "---|" * (head.count("|") - 1)]
        for t in est["tops"]:
            by_budget = {round(b["budget_bytes"] / GB, 6): b for b in t["batched"]}
            cells = "".join(
                f" {_hms(by_budget[b]['convert_s'])} ({by_budget[b]['passes']} passes) |"
                if b in by_budget else " n/a |" for b in (round(x, 6) for x in budgets))
            lines.append(
                f"| {t['n']} | {t['last_symbol']} ({t['last_trades']:,}) | {t['rth_rows'] / 1e6:,.1f}M | "
                f"{t['day_rows'] / 1e6:,.1f}M | {_hms(t['convert_s_one_pass_per_stock'])} |{cells} "
                f"{_hms(t['backtest_s'])} | {t['disk_bytes'] / 1e9:,.1f} GB |"
            )

    if probe:
        lines += ["", "## One batched conversion pass, measured", "",
                  f"`{probe['command']}`: {probe['seconds']:.1f} s and a peak of "
                  f"{_gb(probe.get('peak_bytes'))} GB for {len(probe['symbols'])} stocks "
                  f"({probe['day_rows']:,.0f} whole-day rows). Its files are byte-identical to the "
                  f"one-stock passes: {'yes' if probe['identical'] else 'NO'}."]
        if est and math.isfinite(probe["day_rows"]):
            cf = est["convert_fit"]
            predicted = cf["intercept"] + cf["slope"] * probe["day_rows"]
            text = f"The fits above predict {predicted:.1f} s"
            if "convert_memory_fit" in est:
                mf = est["convert_memory_fit"]
                text += f" and {(mf['intercept'] + mf['slope'] * probe['day_rows']) / GB:.2f} GB"
            lines += ["", text + " for that pass."]

    # day-specific notes (e.g. an earnings release) come from the day's config
    lines += ["", "## Notes", ""] + [f"- {n}" for n in uni.get("notes") or []]
    if stress:
        lines.append(f"- {', '.join(stress)} {'is the stress case' if len(stress) == 1 else 'are stress cases'}"
                     ", kept out of the tick-type groups.")
    lines += ["- IntensityFill is the flow-blind baseline. Its PnL is not evidence of edge, "
              "because its fills carry no adverse selection by construction.",
              "- Calibration is in-sample, one day per stock. This is a cross-section; the "
              "out-of-sample check is `scripts/robustness/out_of_sample.py`."]
    csv_rows = []
    for s in symbols + stress:
        if s in rows:
            bt = ran[s]["backtest"]
            csv_rows.append({**rows[s], "stress": s in stress, "tau": bt["tau"],
                             "gamma": bt["calibration"]["gamma"], "kappa": bt["calibration"]["kappa"],
                             "sigma": bt["calibration"]["sigma"],
                             "intensity_net_pnl": bt["intensity"]["attribution"]["total_pnl_net"],
                             "as_z_vs_intensity": bt["adverse_selection_z_vs_intensity"]})
    return "\n".join(lines) + "\n", pd.DataFrame(csv_rows), est


# --- main ----------------------------------------------------------------------

def _symbols(text: str | None, default) -> list[str]:
    if text is None:
        return [str(s).upper() for s in default]
    return [s.strip().upper() for s in text.split(",") if s.strip()]


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _write_json(path: Path, obj) -> None:
    path.write_text(json.dumps(_jsonable(obj), indent=1), encoding="utf-8")


def _symbol_table(path: Path) -> pd.DataFrame | None:
    if not path.is_file():
        return None
    table = pd.read_csv(path)
    needed = {"symbol", "trades", "rth_rows", "day_rows"}
    return table if needed <= set(table.columns) else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", help="config YAML (default: config.yaml)")
    parser.add_argument("--symbols", help="comma-separated basket (default: universe.symbols)")
    parser.add_argument("--stress", help="comma-separated stress cases (default: universe.stress_symbols)")
    parser.add_argument("--only", help="run only these symbols of the basket; summarize all")
    parser.add_argument("--itch-python", help="python of the venv where itch-book is installed")
    parser.add_argument("--skip-convert", action="store_true", help="reuse converted files")
    parser.add_argument("--summary-only", action="store_true", help="rebuild summary from saved results")
    parser.add_argument("--probe-batch", help="also convert these symbols in ONE pass, to time it")
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # a cp1252 console cannot print every symbol

    config_path = resolve_config_path(args.config, REPO_ROOT)
    cfg = load_config(config_path)
    if "universe" not in cfg:
        print(f"{config_path} has no universe section (see config.yaml.example)")
        return 2
    uni = cfg["universe"]
    out_dir = REPO_ROOT / uni["out_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.worker:
        rec = worker(args.worker.upper(), cfg, out_dir)
        _write_json(out_dir / f"{rec['symbol']}.json", rec)
        print(f"{PEAK_TAG}{peak_memory_bytes()}", file=sys.stderr)
        return 1 if rec["status"] == "error" else 0

    symbols, stress = _symbols(args.symbols, uni["symbols"]), _symbols(args.stress, uni["stress_symbols"])
    todo = [s for s in symbols + stress if args.only is None or s in _symbols(args.only, [])]
    levels = int(cfg["data"]["lobster"]["levels"])
    date = str(uni["date"])
    lobster_dir = REPO_ROOT / uni["lobster_dir"]
    itch = REPO_ROOT / uni["itch_path"]
    exe = args.itch_python
    status = 0

    if not args.summary_only:
        if not args.skip_convert and not (exe and Path(exe).is_file() and itch.is_file()):
            print(f"converting needs --itch-python (the itch-book venv's python) and {itch}")
            return 2
        for symbol in todo:
            run = {"symbol": symbol}
            msg_path, ob_path = lobster_paths(lobster_dir, symbol, date, uni["window"], levels)
            if msg_path.suffix == ".parquet":  # archived by an earlier run: resume
                run["convert"] = (_read_json(out_dir / f"{symbol}.run.json") or {}).get("convert")
            elif args.skip_convert:
                run["convert"] = (_read_json(out_dir / f"{symbol}.run.json") or {}).get("convert")
            else:
                run["convert"] = convert(exe, itch, lobster_dir, [symbol], levels, date)
            if not (msg_path.is_file() and ob_path.is_file()):
                run["error"] = "conversion wrote no files (is the symbol in this ITCH file?)"
                _write_json(out_dir / f"{symbol}.run.json", run)
                _write_json(out_dir / f"{symbol}.json", {"symbol": symbol, "status": "skipped",
                                                         "skip_reason": run["error"]})
                print(f"{symbol:<6} skipped: {run['error']}")
                continue
            run["disk_bytes"] = msg_path.stat().st_size + ob_path.stat().st_size
            reference = REPO_ROOT / uni["reference_lobster_dir"]
            ref_msg, ref_ob = reference / msg_path.name, reference / ob_path.name
            if ref_msg.is_file() and ref_ob.is_file():
                run["identical_to_reference"] = (sha256(msg_path) == sha256(ref_msg)
                                                 and sha256(ob_path) == sha256(ref_ob))
            cmd = [sys.executable, "-I", str(Path(__file__).resolve()), "--worker", symbol,
                   "--config", str(config_path)]
            run["worker"] = run_measured(cmd)
            if run["worker"]["returncode"] != 0:
                run["error"] = (f"worker exited {run['worker']['returncode']}: "
                                f"{run['worker']['stderr_tail'][-400:]}")
                status = 1
            if uni.get("archive_parquet") and run["worker"]["returncode"] == 0:
                msg_path, ob_path = archive_pair(msg_path, ob_path)
                run["archive_bytes"] = msg_path.stat().st_size + ob_path.stat().st_size
            _write_json(out_dir / f"{symbol}.run.json", run)
            rec = _read_json(out_dir / f"{symbol}.json") or {}
            conv_s = run["convert"]["seconds"] if run.get("convert") else math.nan
            print(f"{symbol:<6} {rec.get('status', 'error'):<8} convert {conv_s:6.1f} s, checks + "
                  f"backtest {run['worker']['seconds']:6.1f} s, {run['disk_bytes'] / 1e6:6.0f} MB"
                  + (f"  [{rec.get('skip_reason')}]" if rec.get("skip_reason") else ""))

    if args.probe_batch:
        if not (exe and Path(exe).is_file() and itch.is_file()):
            print(f"the probe needs --itch-python (the itch-book venv's python) and {itch}")
            return 2
        batch = _symbols(args.probe_batch, [])
        probe_dir = lobster_dir / "_batch_probe"
        res = convert(exe, itch, probe_dir, batch, levels, date)
        identical = True
        for s in batch:
            for a in lobster_paths(probe_dir, s, date, uni["window"], levels):
                b = lobster_dir / a.name
                identical &= a.is_file() and b.is_file() and sha256(a) == sha256(b)
        shutil.rmtree(probe_dir, ignore_errors=True)
        table = _symbol_table(REPO_ROOT / uni["symbol_table"])
        day_rows = (float(table[table["symbol"].isin(batch)]["day_rows"].sum())
                    if table is not None else math.nan)
        _write_json(out_dir / "batch_probe.json",
                    {**res, "symbols": batch, "identical": identical, "day_rows": day_rows})
        print(f"probe  one pass over {len(batch)} stocks: {res['seconds']:.1f} s, identical files: "
              f"{identical}")

    records = {s: _read_json(out_dir / f"{s}.json") for s in symbols + stress}
    records = {s: r for s, r in records.items() if r}
    runs = {s: _read_json(out_dir / f"{s}.run.json") or {} for s in symbols + stress}
    table = _symbol_table(REPO_ROOT / uni["symbol_table"])
    probe = _read_json(out_dir / "batch_probe.json")
    text, frame, est = summarize(records, runs, cfg, symbols, stress, table, probe)
    (out_dir / "summary.md").write_text(text, encoding="utf-8")
    frame.to_csv(out_dir / "summary.csv", index=False)
    if est:
        _write_json(out_dir / "extrapolation.json", est)
    print()
    print(text)
    if any(r.get("status") == "error" for r in records.values()):
        status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())
