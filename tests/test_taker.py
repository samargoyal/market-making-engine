"""mm_engine/taker.py: the taker on extreme imbalance (docs/02): entries,
prices from the state in effect at u and u + 5 s, the size cap, one position
at a time, the placebo, the variant exit, PnL = move - spread, no look-ahead."""
import numpy as np
import pandas as pd
import pytest

from mm_engine import taker as K


def book(rows):
    t, b, a, qb, qa = (np.array(c, dtype=float) for c in zip(*rows))
    return pd.DataFrame({"time": t, "best_bid": b, "best_ask": a, "bid_sz": qb, "ask_sz": qa, "mid": (b + a) / 2})


ROWS = [  # time, bid, ask, bid size, ask size
    (1.0, 10.00, 10.01, 100, 100),   # 0
    (2.0, 10.00, 10.01, 900, 100),   # 1: I = 0.8, the state at u = 1.0 -> buy 100 at 10.01 (capped by the ask)
    (2.0, 10.00, 10.01, 975, 25),    # 2: inside the timestamp 2.0: never a decision's state
    (3.0, 10.01, 10.02, 300, 300),   # 3: the state at u = 2.0
    (7.5, 10.02, 10.03, 500, 500),   # 4: the state at 6.0 (the buy's exit: bid 10.02)
    (8.0, 10.02, 10.03, 100, 900),   # 5: I = -0.8, the state at u = 7.5 -> sell 100 at 10.02
    (20.0, 10.00, 10.01, 100, 100),  # 6: the state at 12.5 (the sell's exit: ask 10.01)
    (30.0, 10.00, 10.01, 400, 100),  # 7: I = 0.6: no entry at u = 20
    (31.0, 10.00, 10.01, 990, 10),   # 8: I = 0.98 at u = 30, but its exit (35 s) is past the last step
]
KW = {"start": 0.0, "end": 100.0}


def test_imbalance_and_invalid_books():
    valid = np.array([True, True, False])
    np.testing.assert_allclose(K.imbalance([900, 100, 5], [100, 900, 5], valid)[:2], [0.8, -0.8])
    assert np.isnan(K.imbalance([900, 100, 5], [100, 900, 5], valid)[2])


def test_entries_prices_size_cap_and_one_position_at_a_time():
    tr = K.round_trips(book(ROWS), **KW)
    assert tr[["t_entry", "t_exit", "side", "shares"]].values.tolist() == [[1.0, 6.0, 1, 100], [7.5, 12.5, -1, 100]]
    assert tr["p_in"].tolist() == [10.01, 10.02] and tr["p_out"].tolist() == [10.02, 10.01]
    np.testing.assert_allclose(tr["pnl"], [1.0, 1.0])
    s = K.summarize(tr)
    assert s["n_trips"] == 2 and s["reconciles"] and s["hit_rate"] == 1.0
    assert s["pnl_bps"] == pytest.approx(1e4 * 2.0 / (100 * 10.01 + 100 * 10.02))
    # one position at a time: while long from 1.0 to 6.0, u = 2.0 and 3.0 are skipped (none qualifies anyway)
    # the window: starting at 1.5 skips the first entry; the state at u = 2.0 is row 3, not row 2
    tr2 = K.round_trips(book(ROWS), start=1.5, end=100.0)
    assert tr2["t_entry"].tolist() == [7.5]


def test_the_size_is_twenty_thousand_dollars_unless_the_touch_is_smaller():
    rows = [(1.0, 10.00, 10.01, 100, 100), (2.0, 49.99, 50.01, 9000, 1000), (9.0, 50.00, 50.02, 500, 500),
            (10.0, 50.0, 50.02, 500, 500)]
    tr = K.round_trips(book(rows), **KW)
    assert tr["shares"].tolist() == [int(20000 // 50.00)]          # 400 shares, under the 1000 displayed


def test_an_exit_on_an_invalid_book_waits_for_the_next_valid_one():
    rows = [r for r in ROWS]
    rows[4] = (7.5, 10.02, 10.03, 500, 0)                          # the state at 6.0 has an empty ask
    tr = K.round_trips(book(rows), **KW)
    assert tr.iloc[0]["p_out"] == 10.02 and tr.iloc[0]["mid_out"] == pytest.approx(10.025)   # row 5's bid


def test_the_placebo_reads_the_imbalance_ten_minutes_earlier():
    # lag 1 s here: the signal at u = 2.0 is the state at 1.0 (row 1, I = 0.8): buy at row 3's ask
    tr = K.round_trips(book(ROWS), lag=1.0, start=1.5, end=100.0)
    first = tr.iloc[0]
    assert (first["t_entry"], first["side"], first["p_in"], first["signal"]) == (2.0, 1, 10.02, pytest.approx(0.8))
    assert K.PLACEBO_LAG == 600.0


def test_the_variant_exits_at_the_first_mid_change():
    tr = K.round_trips(book(ROWS), exit_rule="first_change", **KW)
    first = tr.iloc[0]
    # the mid first changes in row 3, which appears when row 2's step happens (2.0)
    assert first["t_exit"] == 2.0 and first["p_out"] == 10.01
    assert first["move"] == pytest.approx(100 * 0.01) and first["spread_paid"] == pytest.approx(100 * 0.01)
    assert first["pnl"] == pytest.approx(0.0)
    with pytest.raises(ValueError):
        K.round_trips(book(ROWS), exit_rule="never", **KW)


def test_pnl_is_the_mid_move_minus_the_half_spreads():
    rng = np.random.default_rng(0)
    n = 4000
    t = np.sort(rng.uniform(36000, 57000, n))
    mid = 20 + np.cumsum(rng.choice([-0.005, 0, 0.005], n))
    rows = list(zip(t, mid - 0.005, mid + 0.005, rng.integers(1, 1000, n), rng.integers(1, 1000, n)))
    tr = K.round_trips(book(rows))
    assert len(tr) > 30
    np.testing.assert_allclose(tr["pnl"], tr["move"] - tr["spread_paid"], atol=1e-9)
    assert K.summarize(tr)["reconciles"]
    assert (tr["t_entry"].to_numpy()[1:] > tr["t_exit"].to_numpy()[:-1]).all()     # never two positions


def test_no_look_ahead_in_the_entry_decision():
    base = K.round_trips(book(ROWS), **KW)
    later = [r for r in ROWS]
    later[2] = (2.0, 10.00, 10.01, 5, 995)    # inside the timestamp: unseen
    later[3] = (3.0, 10.01, 10.02, 1, 999)    # after the entry at 1.0
    tr = K.round_trips(book(later), **KW)
    assert tr.iloc[0][["t_entry", "side", "p_in", "shares"]].tolist() == \
        base.iloc[0][["t_entry", "side", "p_in", "shares"]].tolist()
    assert K.summarize(K.round_trips(book(ROWS[:1]), **KW))["n_trips"] == 0


def test_the_taker_pool_pass_rule_p_and_placebo_difference(monkeypatch, tmp_path):
    import importlib.util
    import json
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts" / "robustness"))
    spec = importlib.util.spec_from_file_location("taker_script", root / "scripts" / "robustness" / "taker.py")
    T = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(T)

    def run(bps, trips=100):
        return {"n_trips": trips, "pnl": bps, "notional": 1e4, "pnl_bps": bps, "move_bps": bps + 2.0,
                "spread_bps": 2.0, "hit_rate": 0.55, "reconciles": True}
    rows = [{"symbol": f"S{i}", "ticker": f"S{i}", "stress": False, "date": "2025-12-08",
             "tick_type": "large-tick" if i < 12 else "small-tick",
             "taker": run(-1.0 - 0.01 * i), "placebo": run(-2.0), "first_change": run(-0.5)} for i in range(24)]
    rows[0]["taker"]["n_trips"] = 5
    out_dir = tmp_path / "day" / "taker"
    out_dir.mkdir(parents=True)
    (out_dir / "results.json").write_text(json.dumps({"stocks": rows}), encoding="utf-8")
    cfg = {"robustness": {"out_dir": str(tmp_path / "day"), "bootstrap_reps": 300, "bootstrap_seed": 0,
                          "ci_level": 0.95}}
    monkeypatch.setattr(T, "load_config", lambda p: cfg)
    res = T.pool([Path("cfg.yaml")], tmp_path / "out", "December 2025, preliminary")
    g = res["groups"]["large-tick stocks"]
    assert g["taker"]["n"] == 11 and g["taker"]["few_trips"] == ["2025-12-08 S0 (5 round trips)"]
    assert not g["taker"]["passes"] and g["taker"]["p_one_sided"] == pytest.approx(1.0)   # every replicate below 0
    assert g["d_placebo_pnl_bps"]["mean"] == pytest.approx(np.mean([1.0 - 0.01 * i for i in range(12)]))
    assert g["verdict"] == "does not pass" and res["mechanics"] == {"runs": 72, "reconciled": 72}
    text = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    assert text.startswith("# Taker on extreme imbalance (December 2025, preliminary (1 day))")
