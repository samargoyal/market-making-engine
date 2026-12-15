"""Stage 5 signal delay (docs/02, pre-registered 2026-12-15): mm_engine/signal_delay.py
and scripts/signal_delay.py on hand-made frames and fixture stock-days (no real data)."""
import importlib.util
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

from mm_engine import signal_delay as sd
from mm_engine.signals import signal_asof

REPO_ROOT = Path(__file__).resolve().parents[1]

# row k's book is the state BEFORE step k, which happens at time[k]
TIME = np.array([0.0, 1.0, 1.0005, 1.02, 1.5, 3.0, 9.0])
MID = np.array([10.00, 10.00, 10.00, 10.01, 10.01, 10.02, 10.00])


def test_decision_points_are_the_timestamps_where_the_signal_changes_after_the_batch():
    time = np.array([1.0, 2.0, 2.0, 3.0, 3.0, 5.0, 6.0])
    sig = np.array([0.1, 0.1, 0.2, 0.3, 0.3, 0.3, -0.1])
    u, rows = sd.decision_points(time, sig)
    # 1.0: 0.1 -> 0.1 (no); 2.0: 0.1 -> 0.3 after the whole batch (yes, row 3);
    # 3.0: 0.3 -> 0.3 (no); 5.0: 0.3 -> -0.1 (yes, row 6); 6.0: no row after it
    assert u.tolist() == [2.0, 5.0] and rows.tolist() == [3, 6]
    # a change inside a batch that is undone by its end is not a decision point
    u2, _ = sd.decision_points(np.array([1.0, 2.0, 2.0, 3.0]), np.array([0.1, 0.1, 0.5, 0.1]))
    assert u2.tolist() == []
    with pytest.raises(ValueError):
        sd.decision_points(np.array([2.0, 1.0]), np.array([0.0, 0.1]))


def test_targets_by_hand_at_each_delay_with_a_move_inside_the_delay():
    u = np.array([1.0, 3.5, 8.5])
    want = {  # delay: (m_a, next change, 1 s, 5 s) for u = 1.0
        0.0: (10.00, 0.01, 0.02, 0.00),
        0.001: (10.01, 0.01, 0.01, -0.01),  # the mid moved at 1.0005, inside the delay
        0.010: (10.01, 0.01, 0.01, -0.01),
        0.100: (10.01, 0.01, 0.01, -0.01),
    }
    for d, (m_a, y_next, y1, y5) in want.items():
        t = sd.targets(TIME, MID, u, d, (1.0, 5.0))
        assert t["m_a"][0] == pytest.approx(m_a)
        assert t[sd.NEXT][0] == pytest.approx(y_next)
        assert t["1 s"][0] == pytest.approx(y1, abs=1e-12)
        assert t["5 s"][0] == pytest.approx(y5, abs=1e-12)
        # 3.5: the mid never changes again (dropped); 1 s and 5 s are known
        assert math.isnan(t[sd.NEXT][1]) and t["1 s"][1] == pytest.approx(0.0)
        # 8.5: 8.5 + 1 s passes the last event (dropped)
        assert math.isnan(t["1 s"][2]) and math.isnan(t["5 s"][2])


def test_no_target_uses_an_event_at_or_before_the_action():
    rng = np.random.default_rng(3)
    time = np.sort(np.round(rng.uniform(0, 50, 400), 4))
    mid = 10 + 0.01 * np.cumsum(rng.integers(-1, 2, 400))
    u = np.unique(time)[:-1]
    for d in (0.0, 0.001, 0.01, 0.1):
        a = u + d
        ja = np.searchsorted(time, a, side="right")
        ok = ja < len(time)
        k = sd.next_change_rows(mid, ja[ok])
        moved = k >= 0
        # the step that moves the mid (k - 1) happens strictly after a
        assert np.all(time[k[moved] - 1] > a[ok][moved])
        t = sd.targets(time, mid, u, d, (1.0,))
        assert np.allclose(t["m_a"][ok], mid[ja[ok]])


def test_the_signal_at_u_does_not_see_later_rows():
    rng = np.random.default_rng(5)
    n = 300
    time = np.sort(np.round(rng.uniform(0, 30, n), 3))
    sig = rng.choice([-0.005, 0.0, 0.0025, 0.005], n)
    u, rows = sd.decision_points(time, sig)
    cut = n // 2
    later = sig.copy()
    later[cut + 1:] = rng.choice([-0.004, 0.003], n - cut - 1)
    u2, rows2 = sd.decision_points(time, later)
    keep, keep2 = rows <= cut, rows2 <= cut
    assert np.array_equal(u[keep], u2[keep2])
    assert np.array_equal(sig[rows[keep]], later[rows2[keep2]])


def test_stats_equal_step_1s_on_the_same_points():
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "robustness"))
    spec = importlib.util.spec_from_file_location("signal_power_script",
                                                  REPO_ROOT / "scripts" / "robustness" / "signal_power.py")
    P = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(P)
    rng = np.random.default_rng(7)
    x = rng.choice([-0.01, -0.005, 0.0, 0.005, 0.01], 2000)
    y = 0.4 * x + rng.choice([-0.01, 0.0, 0.01], 2000)
    y[::50] = np.nan
    got = sd.stats(x, y)
    keep = np.isfinite(y)
    ref = P._from_sums(P._sums(x[keep], y[keep]).sum(axis=0))
    for k in ("slope", "corr", "hit"):
        assert got[k] == pytest.approx(float(ref[k]), rel=1e-9)
    assert got["n"] == int(keep.sum())
    assert got["n_hit"] == int(((x != 0) & (y != 0) & keep).sum())
    empty = sd.stats(np.array([0.0, 0.0]), np.array([0.01, -0.01]))
    assert math.isnan(empty["slope"]) and math.isnan(empty["hit"])


def test_stock_day_placebo_wait_and_moved_before_action():
    time = np.array([0.0, 1.0, 1.0005, 1.02, 1.5, 3.0, 9.0, 12.0])
    mid = np.array([10.00, 10.00, 10.00, 10.01, 10.01, 10.02, 10.00, 10.00])
    sig = np.array([0.0, 0.0, 0.004, 0.004, -0.003, 0.002, 0.002, 0.001])
    lag = 2.0
    r = sd.stock_day(time, mid, sig, [0.0, 0.001, 0.1], (1.0,), lag)
    u, rows = sd.decision_points(time, sig)
    assert u.tolist() == [1.0, 1.02, 1.5, 9.0] and r["n_points"] == 4
    # placebo: u - 2 s at or after the first event (0.0): 1.0, 1.02 and 1.5 have none
    assert r["n_placebo_points"] == 1
    assert signal_asof(time, sig, np.array([7.0]))[0] == 0.002
    first = r["delays"][0]["targets"][sd.NEXT]
    assert first["placebo"]["n"] <= 1 and first["signal_common"]["n"] <= 1
    # waits from u to the step that next moves the mid: 1.0 -> 1.0005; 1.02 -> 1.5; 1.5 -> 3.0;
    # 9.0 -> none
    assert r["median_wait"] == pytest.approx(0.48)
    shares = [x["moved_before_action"] for x in r["delays"]]
    assert shares == pytest.approx([0.0, 1 / 3, 1 / 3])
    with pytest.raises(ValueError):
        sd.stock_day(time, mid, sig, [0.0], (1.0,), 0.0)


# --- the script, end to end on fixture stock-days -------------------------------------

@pytest.fixture(scope="module")
def day(tmp_path_factory):
    from test_run_universe import load_script, universe_config, write_symbol

    ru = load_script()
    tmp = tmp_path_factory.mktemp("delay")
    lobster_dir = tmp / "lobster"
    for symbol, seed in (("AAA", 4), ("BBB", 5)):
        write_symbol(lobster_dir, symbol, seed=seed)
    cfg, _ = universe_config(tmp, lobster_dir, ["AAA", "BBB"])
    (tmp / "out").mkdir()
    for symbol in ("AAA", "BBB"):
        rec = ru.worker(symbol, cfg, tmp / "out")
        assert rec["status"] == "ok", rec.get("skip_reason")
        (tmp / "out" / f"{symbol}.json").write_text(json.dumps(ru._jsonable(rec)))
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("signal_delay_script", REPO_ROOT / "scripts" / "signal_delay.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, cfg, tmp


def test_a_stock_day_record(day):
    mod, cfg, _ = day
    r = mod.stock_day(cfg, "AAA", False)
    assert r["symbol"] == r["ticker"] == "AAA" and r["n_points"] > 0
    assert [x["delay"] for x in r["delays"]] == [d / 1000 for d in mod.DELAYS_MS]
    assert set(r["delays"][0]["targets"]) == set(mod.TARGETS)
    nxt = r["delays"][0]["targets"][sd.NEXT]["signal"]
    assert nxt["n"] > 0 and 0.0 <= nxt["hit"] <= 1.0
    renamed = {**cfg, "universe": {**cfg["universe"], "ticker_map": {"AAA": "ZZZ"}}}
    assert mod.stock_day(renamed, "AAA", False)["symbol"] == "ZZZ"


def test_run_day_aggregate_and_report(day, monkeypatch):
    mod, cfg, tmp = day
    monkeypatch.setattr(mod, "OUT", tmp / "signal_delay")
    monkeypatch.setattr(mod, "load_config", lambda path: cfg)
    path = mod.run_day(str(cfg["universe"]["date"]))
    rows = json.loads(path.read_text(encoding="utf-8"))["stocks"]
    assert [r["symbol"] for r in rows] == ["AAA", "BBB"]
    res = mod.aggregate(rows)
    groups = [g for g in mod.GROUPS[:3] if g in res["groups"]]
    assert "all but the stress case" in groups
    assert len(res["reading"]) == len(groups) * len(mod.TARGETS) * len(mod.DELAYS_MS)
    zero = [x for x in res["reading"] if x["delay_ms"] == 0]
    assert all(x["costs"] is None for x in zero)
    for g in groups:
        for t in mod.TARGETS:
            first = res["groups"][g]["targets"][t][0]
            assert first["change_hit"]["mean"] == pytest.approx(0.0)  # d = 0 against itself
    text = "\n".join(mod.report(res, [str(cfg["universe"]["date"])]))
    assert "No strategy, quoting rule or parameter changes on this result" in text
    assert "still predicts" in text and "| next mid change | 100 ms |" in text
    # the share moved during the delay: its own table, one row per group, one column per delay
    head = "| group | stock-days | " + " | ".join(f"{d} ms" for d in mod.DELAYS_MS) + " |"
    assert "not part of any reading" in text and head in text
    for g in res["groups"]:
        gd = res["groups"][g]
        row = f"| {g} | {gd['stock_days']} | " + " | ".join(mod._ci(c, ".1%") for c in gd["moved_before_action"]) + " |"
        assert row in text
        assert gd["moved_before_action"][0]["mean"] == 0.0  # 0 ms: 0 by construction
        means = [c["mean"] for c in gd["moved_before_action"]]
        assert means == sorted(means)  # a longer delay can only add moves
    assert mod.run_day(str(cfg["universe"]["date"])) == path  # a finished day is not redone


def test_groups_keep_the_stress_case_apart():
    spec =importlib.util.spec_from_file_location("signal_delay_script2", REPO_ROOT / "scripts" / "signal_delay.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    large = {"stress": False, "tick_type": "large-tick"}
    small = {"stress": False, "tick_type": "small-tick"}
    stress = {"stress": True, "tick_type": "small-tick"}
    assert [mod.in_group(large, g) for g in mod.GROUPS] == [True, False, True, False]
    assert [mod.in_group(small, g) for g in mod.GROUPS] == [False, True, True, False]
    assert [mod.in_group(stress, g) for g in mod.GROUPS] == [False, False, False, True]
