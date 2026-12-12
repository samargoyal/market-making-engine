"""scripts/run_universe.py: the basket runner.

What these tests cover:
- the export checks pass on faithful LOBSTER days, from the FIFO reference
  exchange and from a hand-written halt;
- each kind of corruption trips its own check;
- the dollar sizing, tick-type rule and extrapolation are right by hand;
- the worker runs the whole pipeline end to end on a fixture day;
- the parent runs the worker in a child process and writes the summary.
No market data and no network.
"""
import importlib.util
import inspect
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from lobster_fixture import ASK, BID, TICK, build_orderbook, write_lobster
from mm_engine.config import load_config
from order_book_fixture import random_order_day

REPO_ROOT = Path(__file__).resolve().parents[1]
WINDOW = (34200.0, 57600.0)
DATE = "2019-07-30"


def load_script():
    path = REPO_ROOT / "scripts" / "run_universe.py"
    spec = importlib.util.spec_from_file_location("run_universe_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def ru():
    return load_script()


def arrays(messages, rows):
    names = ("time", "type", "order_id", "size", "price", "direction")
    cols = {name: np.array([m[i] for m in messages], dtype=float if i == 0 else np.int64)
            for i, name in enumerate(names)}
    return cols, np.asarray(rows, dtype=np.int64)


def checks(ru, cols, book, levels=5):
    return ru.export_checks(cols, book, levels, WINDOW, TICK)


# --- the export checks on faithful days ---------------------------------------

@pytest.mark.parametrize("seed", range(5))
def test_faithful_fifo_days_pass_every_check(ru, seed):
    day = random_order_day(seed, n_messages=2000)
    out = checks(ru, *arrays(day.messages, day.rows))
    assert out["failures"] == []
    assert out["replace_pairs"] > 0 and out["replayed_messages"] > 1000
    assert out["executions_at_touch"] > 0 and out["messages_on_prefile_orders"] > 0


def test_faithful_days_exercise_every_branch(ru):
    """Across seeds: price-to-comply prints, same-instant delete + add pairs
    that are not replaces, and orders beyond the visible levels all occur."""
    total = {}
    for seed in range(5):
        day = random_order_day(seed, n_messages=2000)
        out = checks(ru, *arrays(day.messages, day.rows))
        for key in ("executions_one_tick_through", "same_instant_delete_add",
                    "messages_beyond_visible_levels", "hidden_inside_or_at_quotes"):
            total[key] = total.get(key, 0) + out[key]
    assert all(v > 0 for v in total.values()), total


def test_read_export_round_trips_the_files(ru, tmp_path):
    day = random_order_day(0, n_messages=800)
    msg_path, ob_path = write_lobster(tmp_path, day.messages, day.rows)
    cols, book, failures = ru.read_export(msg_path, ob_path, 5)
    assert failures == []
    ref_cols, ref_book = arrays(day.messages, day.rows)
    assert np.array_equal(book, ref_book)
    for name, values in ref_cols.items():
        assert np.allclose(cols[name], values, rtol=0, atol=1e-9)
    assert checks(ru, cols, book)["failures"] == []


# A hand-written halt: the book locks while halted and the reopening (in the
# resume's instant) clears it.
HALT_BIDS, HALT_ASKS = {1_000_000: 300}, {1_000_100: 300}
HALT_DAY = [
    (34200.0, 1, 1, 100, 999_900, BID),     # seed
    (34201.0, 7, 0, 0, -1, ASK),            # halt
    (34202.0, 1, 2, 100, 1_000_000, ASK),   # an ask at the bid: the halted book locks
    (34203.0, 7, 0, 0, 1, ASK),             # trading resumes ...
    (34203.0, 4, 2, 100, 1_000_000, ASK),   # ... and the reopening clears the lock, same instant
    (34204.0, 1, 3, 100, 999_900, BID),
]


def test_a_locked_book_inside_a_halt_passes(ru):
    rows = build_orderbook(HALT_DAY, HALT_BIDS, HALT_ASKS, levels=2)
    out = checks(ru, *arrays(HALT_DAY, rows), levels=2)
    assert out["failures"] == []
    assert out["locked_or_crossed_rows_in_halts"] == 2 and out["halt_messages"] == 2


def test_a_locked_book_after_the_halt_fails(ru):
    day = HALT_DAY[:4] + HALT_DAY[5:]  # nothing clears the lock
    rows = build_orderbook(day, HALT_BIDS, HALT_ASKS, levels=2)
    out = checks(ru, *arrays(day, rows), levels=2)
    assert out["locked_or_crossed_rows"] == 1
    assert any("locked or crossed" in f for f in out["failures"])


# --- each corruption trips its own check ----------------------------------------

def _first(cols, mask, start=50):
    return int(np.flatnonzero(mask & (np.arange(len(mask)) >= start))[0])


def _lonely(cols):
    """Messages alone in their instant: never half of a delete + add pair."""
    t = cols["time"]
    lonely = np.ones(len(t), dtype=bool)
    lonely[1:] &= t[1:] != t[:-1]
    lonely[:-1] &= t[:-1] != t[1:]
    return lonely


def _single_add(cols, side=None):
    mask = (cols["type"] == 1) & _lonely(cols)
    if side is not None:
        mask &= cols["direction"] == side
    return _first(cols, mask)


def _cancel_of_known_order(cols):
    typ, oid = cols["type"], cols["order_id"]
    added = set()
    for k in range(len(typ)):
        if typ[k] == 1:
            added.add(int(oid[k]))
        elif typ[k] == 2 and k >= 50 and int(oid[k]) in added:
            return k
    raise AssertionError("fixture day has no partial cancel of an in-file order")


def _replace_add(cols, book):
    typ, t, d = cols["type"], cols["time"], cols["direction"]
    pair = np.zeros(len(typ), dtype=bool)
    pair[1:] = (typ[1:] == 1) & (typ[:-1] == 3) & (t[1:] == t[:-1]) & (d[1:] == d[:-1])
    same = np.zeros(len(typ), dtype=bool)
    same[1:] = np.all(book[1:] == book[:-1], axis=1)
    return _first(cols, pair & same)


def corrupt_time_backwards(cols, book):
    k = 500
    cols["time"][k] = cols["time"][k - 1] - 1.0


def corrupt_outside_window(cols, book):
    cols["time"][-1] = WINDOW[1]


def corrupt_unknown_type(cols, book):
    cols["type"][_first(cols, cols["type"] == 5)] = 8


def corrupt_bad_direction(cols, book):
    cols["direction"][_first(cols, cols["type"] == 5)] = 0


def corrupt_off_grid(cols, book):
    cols["price"][_single_add(cols)] += 1


def corrupt_locked(cols, book):
    k = 400
    book[k, 0] = book[k, 2]


def corrupt_gap(cols, book):
    k = 400
    book[k, 4:6] = (9_999_999_999, 0)  # empty ask level 2 with levels 3+ still real


def corrupt_replay(cols, book):
    cols["size"][_single_add(cols)] += 100


def corrupt_other_side(cols, book):
    k = _single_add(cols, side=ASK)
    book[k, 3 + 4 * 3] += 1  # bid level 4 size, on an ask message's row


def corrupt_replace(cols, book):
    cols["size"][_replace_add(cols, book)] += 100


def corrupt_duplicate_id(cols, book):
    adds = np.flatnonzero(cols["type"] == 1)
    cols["order_id"][adds[200]] = cols["order_id"][adds[100]]


def corrupt_later_add(cols, book):
    k = _first(cols, cols["type"] == 2)
    later = np.flatnonzero((cols["type"] == 1) & (np.arange(len(cols["type"])) > k + 10))[0]
    cols["order_id"][k] = cols["order_id"][later]


def corrupt_overdrawn(cols, book):
    cols["size"][_cancel_of_known_order(cols)] += 10_000


def corrupt_execution_price(cols, book):
    k = _first(cols, cols["type"] == 4)
    cols["price"][k] -= 2 * TICK * cols["direction"][k]


def corrupt_hidden_row(cols, book):
    k = _first(cols, cols["type"] == 5)
    book[k, 1 + 4 * 2] += 1


CORRUPTIONS = {
    "time_backwards": corrupt_time_backwards,
    "outside_window": corrupt_outside_window,
    "unknown_type": corrupt_unknown_type,
    "bad_direction": corrupt_bad_direction,
    "displayed_off_grid": corrupt_off_grid,
    "locked_or_crossed_rows": corrupt_locked,
    "ask_gap": corrupt_gap,
    "replay_mismatch": corrupt_replay,
    "replay_other_side": corrupt_other_side,
    "replace_mismatch": corrupt_replace,
    "duplicate_add_ids": corrupt_duplicate_id,
    "refers_to_later_add": corrupt_later_add,
    "overdrawn_orders": corrupt_overdrawn,
    "executions_elsewhere": corrupt_execution_price,
    "quiet_rows_change_book": corrupt_hidden_row,
}


@pytest.mark.parametrize("name", list(CORRUPTIONS))
def test_each_corruption_trips_its_check(ru, name):
    day = random_order_day(3, n_messages=2000)
    cols, book = arrays(day.messages, day.rows)
    assert checks(ru, cols, book)["failures"] == []
    CORRUPTIONS[name](cols, book)
    out = checks(ru, cols, book)
    assert out[name] > 0, (name, out["failures"])
    assert out["failures"]


def test_sub_penny_prices_below_one_dollar_are_legal(ru):
    """Reg NMS rule 612: a deep stub bid at $0.0050 is not an export error."""
    day = random_order_day(1, n_messages=800)
    messages = list(day.messages)
    t = messages[-1][0] + 0.001
    messages += [(t, 1, 10**9, 100, 50, BID), (t + 0.001, 3, 10**9, 100, 50, BID)]
    last = list(day.rows[-1])
    with_stub = list(last)
    bid_prices = last[2::4]
    if -9_999_999_999 in bid_prices:  # a free visible level shows the stub; else it is beyond them
        i = bid_prices.index(-9_999_999_999)
        with_stub[4 * i + 2: 4 * i + 4] = [50, 100]
    rows = list(day.rows) + [with_stub, last]
    out = checks(ru, *arrays(messages, rows))
    assert out["failures"] == [] and out["displayed_below_one_dollar"] == 2


@pytest.mark.parametrize("problem", ["header", "columns", "float_book", "row_count"])
def test_format_problems_are_reported(ru, tmp_path, problem):
    day = random_order_day(0, n_messages=300)
    msg_path, ob_path = write_lobster(tmp_path, day.messages, day.rows)
    msg_lines = msg_path.read_text().splitlines()
    ob_lines = ob_path.read_text().splitlines()
    if problem == "header":
        msg_lines.insert(0, "time,type,order_id,size,price,direction")
    elif problem == "columns":
        msg_lines = [line.rsplit(",", 1)[0] for line in msg_lines]
    elif problem == "float_book":
        ob_lines[5] = ob_lines[5].replace(",", ".5,", 1)
    else:
        ob_lines = ob_lines[:-1]
    msg_path.write_text("\n".join(msg_lines) + "\n")
    ob_path.write_text("\n".join(ob_lines) + "\n")
    cols, book, failures = ru.read_export(msg_path, ob_path, 5)
    assert cols is None and book is None and failures


# --- sizing, classification, extrapolation by hand ------------------------------

def test_dollar_sizing_by_hand(ru):
    aapl = ru.dollar_sizing(208.66, 20_000, 200_000)
    assert (aapl["quote_size"], aapl["max_inventory"], aapl["cap_quotes"]) == (96, 960, 10)
    amzn = ru.dollar_sizing(1898.6, 20_000, 200_000)  # 10.53 shares rounds to 11
    assert (amzn["quote_size"], amzn["max_inventory"]) == (11, 110)
    assert ru.dollar_sizing(40.0, 20_000, 200_000)["quote_size"] == 500
    assert ru.dollar_sizing(50_000.0, 20_000, 200_000)["quote_size"] == 1  # never zero shares
    with pytest.raises(ValueError):
        ru.dollar_sizing(100.0, 20_000, 150_000)  # the cap must be whole quotes
    with pytest.raises(ValueError):
        ru.dollar_sizing(0.0, 20_000, 200_000)


def test_tick_type_rule(ru):
    assert ru.tick_type(1.0, 1) == "large-tick"
    assert ru.tick_type(1.5, 1) == "small-tick"
    assert ru.tick_type(4.0, 1) == "small-tick"


def test_fit_line_and_pass_packing(ru):
    fit = ru.fit_line([1, 2, 3, 4], [5, 7, 9, 11])
    assert fit["intercept"] == pytest.approx(3) and fit["slope"] == pytest.approx(2)
    assert fit["r2"] == pytest.approx(1)
    assert ru.pack_passes(np.array([5, 4, 3, 2, 1]), 6) == 3  # {5,1} {4,2} {3}
    assert ru.pack_passes(np.array([9, 1]), 6) == 2  # too big for a pass: its own


def test_extrapolation_is_exact_on_linear_costs(ru):
    measured = pd.DataFrame({
        "rth_rows": [1e6, 2e6, 4e5],
        "day_rows": [1.1e6, 2.4e6, 5e5],
    })
    measured["convert_s"] = 60 + 1e-5 * measured["day_rows"]
    measured["backtest_s"] = 2 + 2e-5 * measured["rth_rows"]
    measured["disk_bytes"] = 300 * measured["rth_rows"]
    measured["convert_peak_bytes"] = 0.5e9 + 400 * measured["day_rows"]
    table = pd.DataFrame({
        "symbol": list("ABCDE"),
        "trades": [50, 40, 30, 20, 10],
        "rth_rows": [3e6, 2e6, 1e6, 5e5, 1e5],
        "day_rows": [3.2e6, 2.1e6, 1.2e6, 6e5, 2e5],
    })
    est = ru.extrapolate(measured, table, [2, 5], memory_budgets_bytes=[0.4e9, 1.5e9])
    two, five = est["tops"]
    assert two["last_symbol"] == "B" and five["n_listed"] == 5
    assert two["convert_s_one_pass_per_stock"] == pytest.approx(2 * 60 + 1e-5 * 5.3e6)
    assert five["backtest_s"] == pytest.approx(5 * 2 + 2e-5 * 6.6e6)
    assert five["disk_bytes"] == pytest.approx(300 * 6.6e6)
    assert est["convert_memory_fit"]["intercept"] == pytest.approx(0.5e9)
    # 0.4 GB is below the fixed memory of a pass: no batching estimate for it
    [batched] = five["batched"]
    capacity = (1.5e9 - 0.5e9) / 400  # 2.5M whole-day rows per pass
    assert batched["rows_per_pass"] == pytest.approx(capacity)
    # first-fit decreasing: {3.2M} (bigger than a pass), {2.1M, 0.2M}, {1.2M, 0.6M}
    assert batched["passes"] == ru.pack_passes(table["day_rows"].to_numpy(), capacity) == 3
    assert batched["convert_s"] == pytest.approx(3 * 60 + 1e-5 * 7.3e6)


def test_run_measured_reports_the_childs_peak_memory(ru):
    code = "\n".join([
        inspect.getsource(ru.peak_memory_bytes),
        "import sys",
        "x = bytearray(200_000_000)",
        "print('ok')",
        f"print({ru.PEAK_TAG!r} + str(peak_memory_bytes()), file=sys.stderr)",
    ])
    out = ru.run_measured([sys.executable, "-I", "-c", code])
    assert out["returncode"] == 0 and "ok" in out["stdout_tail"]
    assert out["peak_bytes"] >= 200_000_000


def test_itch_runner_calls_the_cli_and_reports_its_memory(ru, tmp_path, monkeypatch):
    """The conversion runs itch-book's CLI entry point in-process (a stand-in
    package here), passes the arguments through and keeps its exit code."""
    package = tmp_path / "itch_book"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "cli.py").write_text("def main(argv):\n    print('argv', argv)\n    return 3\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    out = ru.run_measured([sys.executable, "-c", ru.ITCH_RUNNER, "lobster", "day.gz", "out"])
    assert out["returncode"] == 3
    assert "argv ['lobster', 'day.gz', 'out']" in out["stdout_tail"]
    assert out["peak_bytes"] > 0


# --- end to end on a fixture day -------------------------------------------------

def stretched_day(seed: int, n_messages: int, scale: float):
    """A FIFO-exchange day with its clock stretched, so the day spans minutes
    (markouts, sigma at the holding time and the signature need clock time)."""
    day = random_order_day(seed, n_messages=n_messages)
    t0 = day.messages[0][0]
    messages = [(t0 + (m[0] - t0) * scale, *m[1:]) for m in day.messages]
    return messages, day.rows


def universe_config(tmp_path: Path, lobster_dir: Path, symbols, stress=()):
    cfg = load_config(REPO_ROOT / "config.yaml.example")
    cfg["data"]["lobster"]["levels"] = 5
    cfg["universe"].update(
        symbols=list(symbols), stress_symbols=list(stress), lobster_dir=str(lobster_dir),
        reference_lobster_dir=str(tmp_path / "no_reference"), out_dir=str(tmp_path / "out"),
        symbol_table=str(tmp_path / "no_table.csv"), quote_notional=10_000,
        inventory_cap_notional=100_000, tau_start=1.0, table_markouts=[1, 5, 60],
    )
    cfg["eval"]["markout_curve"] = [1, 5, 60]
    cfg["stylized_facts"].update(max_lag=50, fit_lag_min=2, fit_lag_max=20, signature_intervals=[1, 10])
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg))
    return cfg, path


def write_symbol(lobster_dir: Path, symbol: str, seed: int = 4):
    lobster_dir.mkdir(parents=True, exist_ok=True)
    messages, rows = stretched_day(seed, n_messages=4000, scale=30.0)
    return write_lobster(lobster_dir, messages, rows, stem=f"{symbol}_{DATE}_34200000_57600000")


def test_worker_runs_the_pipeline_on_a_fixture_day(ru, tmp_path):
    lobster_dir = tmp_path / "lobster"
    write_symbol(lobster_dir, "TEST")
    cfg, _ = universe_config(tmp_path, lobster_dir, ["TEST"])
    out = tmp_path / "out"
    out.mkdir()
    rec = ru.worker("TEST", cfg, out)
    assert rec["status"] == "ok", rec.get("skip_reason")
    assert rec["export_checks"]["failures"] == [] and rec["depth_audit"]["violations"] == 0
    bt = rec["backtest"]
    assert bt["reconciled"] and bt["queue"]["priority_anomalies"] == 0
    assert bt["sizing"]["quote_size"] == 100 and bt["sizing"]["max_inventory"] == 1000
    assert bt["queue"]["risk"]["n_buy_fills"] + bt["queue"]["risk"]["n_sell_fills"] > 0
    assert abs(bt["queue"]["risk"]["inventory_max"]) <= 1000
    assert abs(bt["queue"]["risk"]["inventory_min"]) <= 1000
    assert bt["tau"] == pytest.approx(bt["holding_at_tau_start"]["mean_holding_time"])
    if bt["quotes_invariant_to_tau"]:
        assert bt["tau"] == pytest.approx(bt["queue"]["holding"]["mean_holding_time"])
    assert isinstance(bt["quotes_invariant_to_tau"], bool)
    assert {v["check"] for v in bt["stage3"]} >= {"fill rate below IntensityFill's",
                                                  "adverse selection above IntensityFill's"}
    assert (out / "TEST_facts.png").stat().st_size > 20_000
    json.dumps(ru._jsonable(rec))  # the record serializes
    row = ru.table_row(rec, [1.0, 5.0, 60.0])
    assert row["cap_shares"] == 1000 and math.isfinite(row["realized_1s"])


def test_worker_skips_a_stock_that_fails_the_export_checks(ru, tmp_path):
    lobster_dir = tmp_path / "lobster"
    msg_path, _ = write_symbol(lobster_dir, "BAD")
    lines = msg_path.read_text().splitlines()
    lines[10], lines[11] = lines[11], lines[10]
    t10, t11 = (float(line.split(",")[0]) for line in lines[10:12])
    assume_backwards = t10 > t11
    msg_path.write_text("\n".join(lines) + "\n")
    cfg, _ = universe_config(tmp_path, lobster_dir, ["BAD"])
    (tmp_path / "out").mkdir()
    rec = ru.worker("BAD", cfg, tmp_path / "out")
    assert rec["status"] == "skipped" and rec["skip_reason"] == "export checks failed"
    assert rec["skip_details"]
    if assume_backwards:
        assert any("backwards" in d for d in rec["skip_details"])
    assert "backtest" not in rec


def test_parent_runs_workers_and_writes_the_summary(ru, tmp_path):
    """The parent: child worker per stock, a missing stock reported, summary files."""
    lobster_dir = tmp_path / "lobster"
    write_symbol(lobster_dir, "TEST")
    _, config_path = universe_config(tmp_path, lobster_dir, ["TEST", "MISSING"], stress=["STRS"])
    write_symbol(lobster_dir, "STRS", seed=2)
    code = ru.main(["--config", str(config_path), "--skip-convert"])
    assert code == 0
    out = tmp_path / "out"
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "| TEST |" in summary and "| STRS |" in summary
    assert "Stress case, reported separately" in summary
    assert "**MISSING**: conversion wrote no files" in summary
    assert "AAPL reported earnings after the close" in summary
    run = json.loads((out / "TEST.run.json").read_text())
    assert run["worker"]["returncode"] == 0 and run["disk_bytes"] > 0
    frame = pd.read_csv(out / "summary.csv")
    assert list(frame["symbol"]) == ["TEST", "STRS"] and list(frame["stress"]) == [False, True]


MID_BIDS, MID_ASKS = {999_900: 300}, {1_000_100: 300}


def midpoint_day(print_price: int):
    """A bid joins the touch ($100.00 / $100.01) and executes at ``print_price``,
    with a hidden print of the same trade (as itch-book writes an ITCH "C")."""
    day = [
        (34200.0, 1, 1, 100, 999_800, BID),             # seed
        (34201.0, 1, 5, 100, 1_000_000, BID),           # joins: one-tick spread
        (34202.0, 4, 5, 100, 1_000_000, BID),           # (built at its displayed price ...)
        (34202.0, 5, 0, 100, print_price, BID),
        (34203.0, 1, 6, 100, 1_000_200, ASK),
    ]
    rows = build_orderbook(day, MID_BIDS, MID_ASKS, levels=2)
    day[2] = (34202.0, 4, 5, 100, print_price, BID)    # (... but printed here)
    return day, rows


def test_a_midpoint_execution_passes_the_export_checks(ru):
    # Regression (AAPL, MSFT, MU 2019-08-30; PFE 2019-07-30): a displayed bid
    # executed at the midpoint of a one-tick spread prints a half cent. Rule
    # 612 bars sub-penny QUOTES, not midpoint trades: not an export error.
    out = checks(ru, *arrays(*midpoint_day(1_000_050)), levels=2)
    assert out["failures"] == []
    assert out["executions_at_midpoint"] == 1 and out["executions_at_midpoint_off_grid"] == 1


def test_an_off_grid_print_away_from_the_midpoint_still_fails(ru):
    out = checks(ru, *arrays(*midpoint_day(1_000_030)), levels=2)
    assert out["displayed_off_grid"] == 1 and out["executions_elsewhere"] == 1
    assert out["executions_at_midpoint"] == 0 and len(out["failures"]) == 2


def test_a_prefile_order_executed_in_the_opening_cross_passes(ru):
    # Regression (audit R4, AMD 2019-07-30): a pre-file bid displayed at
    # $100.01 executes IN the opening cross at the cross price $100.00. Its
    # shares come off $100.01, so replaying them at the printed $100.00 used
    # to fail the export as a replay mismatch.
    bids, asks = {1_000_100: 400, 1_000_000: 300}, {1_000_300: 300}
    day = [
        (34200.0, 1, 1, 100, 999_900, BID),      # seed
        (34200.5, 6, 0, 5000, 1_000_000, ASK),   # the opening cross at $100.00
        (34200.5, 4, 77, 100, 1_000_100, BID),   # (built at its displayed price ...)
        (34201.0, 1, 2, 100, 1_000_300, ASK),
    ]
    rows = build_orderbook(day, bids, asks, levels=2)
    day[2] = (34200.5, 4, 77, 100, 1_000_000, BID)  # (... but it printed at the cross price)
    out = checks(ru, *arrays(day, rows), levels=2)
    assert out["failures"] == []
    assert out["prefile_cross_executions_located"] == 1
    assert out["executions_at_cross_price"] == 1


def test_archived_pair_is_found_and_reads_like_the_csvs(ru, tmp_path):
    day = random_order_day(1, n_messages=600)
    msg_csv, ob_csv = write_lobster(tmp_path, day.messages, day.rows)
    cols, book, _ = ru.read_export(msg_csv, ob_csv, 5)
    # lobster_paths names the CSVs until the archive exists, then the archive
    stem_args = (tmp_path, "XMPL", "2019-07-30", (34200.0, 57600.0), 5)
    csv_pair = ru.lobster_paths(*stem_args)
    assert all(p.suffix == ".csv" for p in csv_pair)
    for src, dst in zip((msg_csv, ob_csv), csv_pair):
        Path(src).rename(dst)
    msg_pq, ob_pq = ru.archive_pair(*csv_pair)
    assert not any(p.exists() for p in csv_pair)          # derived CSVs replaced
    assert ru.lobster_paths(*stem_args) == (msg_pq, ob_pq)
    assert ru.lobster_paths(*stem_args, csv=True) == csv_pair
    assert ru.archive_pair(msg_pq, ob_pq) == (msg_pq, ob_pq)  # idempotent
    pq_cols, pq_book, failures = ru.read_export(msg_pq, ob_pq, 5)
    assert failures == []
    assert np.array_equal(pq_book, book)
    for name, values in cols.items():
        assert pq_cols[name].dtype == values.dtype and np.array_equal(pq_cols[name], values)
    assert ru.read_export(msg_pq, ob_pq, 4)[2] != []        # width still checked
