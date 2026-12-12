"""scripts/tour.py: its re-derivations equal the engine's, and it runs end to end.

The tour is read-only: it re-derives the quote, each filled order's queue and
the PnL paths, and stops if any disagrees with the engine. These tests check
those re-derivations on fixture days from the FIFO reference exchange (no
market data in tests), and that each check actually fires.
"""
import importlib.util
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from lobster_fixture import write_lobster
from mm_engine import lob, simulator
from mm_engine.adverse_selection import markout_curve
from mm_engine.attribution import attribute
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.config import load_config
from mm_engine.fill_model import QueueCarryFill
from order_book_fixture import random_order_day

REPO_ROOT = Path(__file__).resolve().parents[1]
SIM = dict(quote_size=100.0, max_inventory=1000, use_signal=False, use_toxicity=False,
           tick_size=0.01, freeze_within_timestamp=True)
QUOTER = dict(gamma=0.05, kappa=250.0, sigma=0.01, horizon=1.0)  # quotes at or near the touch


def load_script():
    path = REPO_ROOT / "scripts" / "tour.py"
    spec = importlib.util.spec_from_file_location("tour_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parse(day):
    messages = pd.DataFrame(day.messages, columns=list(lob.MESSAGE_COLUMNS)).astype(
        {c: "int64" for c in lob.MESSAGE_COLUMNS[1:]}
    )
    book = np.asarray(day.rows, dtype=np.int64)
    book_l1 = pd.DataFrame(book[:, :4], columns=list(lob.BOOK_L1_COLUMNS))
    return lob.market_state_from_lobster(messages, book_l1), lob.order_flow_from_lobster(messages, book)


@pytest.fixture(scope="module")
def tour():
    return load_script()


def fixture_run(tour, seed):
    frame, flow = parse(random_order_day(seed, n_messages=3000))
    rec = tour.RecordingFill(QueueCarryFill(order_flow=flow), len(frame))
    quoter = ASQuoter(**QUOTER)
    results = simulator.run(frame, quoter, rec, SIM)
    return frame, flow, rec, quoter, results


@pytest.mark.parametrize("seed", range(3))
def test_replayed_queue_equals_the_engine_for_every_filled_order(tour, seed):
    frame, flow, rec, _, results = fixture_run(tour, seed)
    orders = tour.filled_orders(rec, results, flow)
    tour.replay_orders(orders, flow, rec, results, SIM["quote_size"])  # raises on any mismatch
    assert len(orders) >= 5
    assert sum(o["filled"] for o in orders) == results["fill_buy"].sum() + results["fill_sell"].sum()
    assert any(o["n_cancel"] + o["n_exec"] for o in orders)  # some orders really queued
    for o in orders:
        if o["full"]:  # nothing can fill us while shares are still ahead
            assert o["cancelled_ahead"] + o["executed_ahead"] == o["ahead0"]


def test_replay_exercises_both_kinds_of_queue_move(tour):
    kinds = set()
    for seed in range(3):
        _, flow, rec, _, results = fixture_run(tour, seed)
        orders = tour.filled_orders(rec, results, flow)
        tour.replay_orders(orders, flow, rec, results, SIM["quote_size"])
        kinds |= {k for o in orders for k, n in (("cancel", o["n_cancel"]), ("exec", o["n_exec"])) if n}
    assert kinds == {"cancel", "exec"}


def test_queue_check_fires_on_a_corrupted_engine_state(tour):
    frame, flow, rec, _, results = fixture_run(tour, 0)
    orders = tour.filled_orders(rec, results, flow)
    tour.replay_orders(orders, flow, rec, results, SIM["quote_size"])
    o = next(o for o in orders if o["ahead0"] > 0)
    rec.ahead[o["t0"], o["j"]] += 1.0
    with pytest.raises(RuntimeError, match="shares ahead"):
        tour.replay_orders([o], flow, rec, results, SIM["quote_size"])


def test_pick_order_prefers_a_typical_queued_order_and_honours_fill_step(tour):
    frame, flow, rec, _, results = fixture_run(tour, 1)
    orders = tour.filled_orders(rec, results, flow)
    tour.replay_orders(orders, flow, rec, results, SIM["quote_size"])
    order, rule = tour.pick_order(orders)
    assert order["full"] and order["ahead0"] > 0 and order["t0"] > 0
    assert "closest to the median" in rule
    other = orders[-1]
    step = int(other["fill_steps"][0])
    assert tour.pick_order(orders, step)[0] is other
    with pytest.raises(ValueError, match="no fill of ours"):
        tour.pick_order(orders, -5)


def test_pnl_paths_reconcile_at_every_step_and_end_at_the_attribution(tour):
    _, _, _, _, results = fixture_run(tour, 2)
    paths = tour.pnl_paths(results)
    attr = attribute(results)
    assert paths["spread_capture"][-1] == pytest.approx(attr["spread_capture"], abs=1e-9)
    assert paths["inventory_holding"][-1] == pytest.approx(attr["inventory_holding_pnl"], abs=1e-9)
    assert paths["total"][-1] == pytest.approx(attr["total_pnl_gross"], abs=1e-9)
    broken = results.copy()
    broken.loc[len(broken) // 2, "equity"] += 0.01
    with pytest.raises(RuntimeError, match="do not reconcile"):
        tour.pnl_paths(broken)


def test_explain_quote_reproduces_the_posted_quote(tour):
    frame, _, _, quoter, results = fixture_run(tour, 0)
    for t in range(1, len(frame), 97):
        got = tour.explain_quote(quoter, frame, results, SIM, t)
        assert got["reservation"] == pytest.approx(got["mid"] - got["skew"])
        assert got["half_spread"] == pytest.approx(max(got["risk_term"] + got["liquidity_term"], 0.0))
    time = frame["time"].to_numpy()
    fresh = results["bid"].notna().to_numpy() & np.r_[False, time[1:] != time[:-1]]
    t = int(np.flatnonzero(fresh)[10])  # a step where the quoter really quoted
    broken = results.copy()
    broken.loc[t, "bid"] -= 0.01
    with pytest.raises(RuntimeError, match="recomputed quote"):
        tour.explain_quote(quoter, frame, broken, SIM, t)


def test_realized_curve_matches_the_engine_markouts(tour):
    frame, _, _, _, results = fixture_run(tour, 0)
    horizons = [0.05, 0.5, 2.0]
    engine = markout_curve(frame, results, horizons)
    ours = tour.realized_curve(*tour.ours_columns(results), horizons)
    market = tour.realized_curve(*tour.market_columns(frame), horizons)
    tour.check_curve(ours, [r["ours"] for r in engine], "our")
    tour.check_curve(market, [r["market"] for r in engine], "market")
    assert all(r["realized_se"] > 0 for r in ours if r["n"] > 1)
    ours[0]["realized"] += 1e-6
    with pytest.raises(RuntimeError, match="realized"):
        tour.check_curve(ours, [r["ours"] for r in engine], "our")


def test_clock_formats_and_rounds_up_to_the_next_second(tour):
    assert tour.clock(34200.0) == "09:30:00"
    assert tour.clock(34200.1234567, 3) == "09:30:00.123"
    assert tour.clock(34259.9996, 3) == "09:31:00.000"


def write_config(tmp_path, cfg):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path


def test_tour_runs_end_to_end_on_a_lobster_format_day(tour, tmp_path, capsys):
    day = random_order_day(5, n_messages=3000)
    msg_path, ob_path = write_lobster(tmp_path, day.messages, day.rows)
    cfg = load_config(REPO_ROOT / "config.yaml.example")
    cfg["data"]["source"] = "lobster"
    cfg["data"]["lobster"].update(message_path=str(msg_path), orderbook_path=str(ob_path), levels=5)
    cfg["calibration"]["enabled"] = False  # the fixture day spans seconds
    cfg["quoter"].update(QUOTER)
    cfg["eval"]["markout_curve"] = [0.05, 0.5, 2.0]
    out = tmp_path / "tour"
    code = tour.main(["--config", str(write_config(tmp_path, cfg)), "--out-dir", str(out),
                      "--window", "3", "--walk-horizons", "0.05,0.5,60"])
    printed = capsys.readouterr().out
    assert code == 0
    for name in ("1_book", "2_queue_life", "3_inventory", "4_pnl", "5_markout", "6_queue_vs_intensity"):
        assert (out / f"{name}.png").stat().st_size > 20_000
    text = (out / "walkthrough.txt").read_text(encoding="utf-8")
    assert text in printed
    for section in ("1. The book when we quoted", "2. Our quote and why", "3. Queue position",
                    "4. Life in the queue", "5. How it filled", "6. What the mid did next"):
        assert section in text
    assert "[check] the engine posted exactly these prices" in text
    assert "+60 s: past the end of the data" in text  # the fixture day is ~10 s long
    assert "priority anomalies 0" in printed


def test_tour_refuses_synthetic_data(tour, tmp_path, capsys):
    cfg = load_config(REPO_ROOT / "config.yaml.example")
    cfg["data"]["source"] = "synth"
    code = tour.main(["--config", str(write_config(tmp_path, cfg)), "--out-dir", str(tmp_path / "x")])
    assert code == 2
    assert "does not run on synthetic data" in capsys.readouterr().out
    assert not (tmp_path / "x").exists()
