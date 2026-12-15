"""scripts/robustness/stage8b.py: none reproduces Stage 8, the stay-out
conditions only remove quoting, the placebo reads everything 10 minutes
earlier, and the pool (the engine pieces: tests/test_hawkes_stay_out.py)."""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from mm_engine import cross_asset as X

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def B():
    sys.path.insert(0, str(ROOT / "scripts" / "robustness"))
    spec = importlib.util.spec_from_file_location("stage8b_script", ROOT / "scripts" / "robustness" / "stage8b.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeStayOut:
    """Out on the decisions whose clock second is a multiple of 7 (hawkes) or 11 (shock)."""

    def out(self, at, mode):
        sec = np.floor(np.where(np.isfinite(at), at, -1.0))
        h = (sec % 7 == 0) if mode in ("hawkes", "both") else np.zeros(len(at), bool)
        s = (sec % 11 == 0) if mode in ("shock", "both") else np.zeros(len(at), bool)
        return (h | s) & np.isfinite(at)


def day(seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(9.5 * 3600, 16 * 3600, 0.5)
    mid = 50 * np.exp(np.cumsum(rng.normal(0, 1e-4, len(t))))
    df = pd.DataFrame({"time": t, "mid": mid, "best_bid": mid - 0.005, "best_ask": mid + 0.005})
    e = np.cumsum(rng.normal(0, 2e-4, len(t)))
    return SimpleNamespace(df=df), {"SPY": (t, 400 * np.exp(e)), "QQQ": (t, 300 * np.exp(e))}


def test_stay_out_mode_defaults_to_none_and_refuses_others(B):
    assert B.stay_out_mode({}) == "none" and B.stay_out_mode({"sim": {"stay_out": "both"}}) == "both"
    with pytest.raises(ValueError):
        B.stay_out_mode({"sim": {"stay_out": "vpin"}})


def test_none_is_stage8_and_the_conditions_only_remove_quoting(B):
    st, etfs = day()
    so = FakeStayOut()
    s8 = B.S8.inputs(st, "AAPL", etfs, 0.6, 2.0, 0.0)
    none = B.inputs(st, "AAPL", etfs, 0.6, 2.0, so, 0.0, "none")
    for k in ("shift", "active", "widening"):
        np.testing.assert_array_equal(none[k], s8[k])
    T = X.decision_times(st.df.time.to_numpy())
    for mode in ("hawkes", "shock", "both"):
        inp = B.inputs(st, "AAPL", etfs, 0.6, 2.0, so, 0.0, mode)
        np.testing.assert_array_equal(inp["active"], s8["active"] & ~so.out(T, mode))
        np.testing.assert_array_equal(inp["shift"], s8["shift"])          # the fair value is Stage 8's
        np.testing.assert_array_equal(inp["widening"], s8["widening"])
        assert not (inp["active"] & ~s8["active"]).any()                  # never quotes where Stage 8 does not
    with pytest.raises(ValueError):
        B.inputs(st, "AAPL", etfs, 0.6, 2.0, so, 0.0, "all")


def test_the_placebo_reads_every_input_ten_minutes_earlier(B):
    st, etfs = day(1)
    so = FakeStayOut()
    lag = X.PLACEBO_LAG
    plc = B.inputs(st, "AAPL", etfs, 0.6, 1.0, so, lag, "both")
    s8_lag = B.S8.inputs(st, "AAPL", etfs, 0.6, 1.0, lag)
    T = X.decision_times(st.df.time.to_numpy())
    np.testing.assert_array_equal(plc["active"], s8_lag["active"] & ~so.out(T - lag, "both"))
    np.testing.assert_array_equal(plc["shift"], s8_lag["shift"])
    assert not plc["active"][T < X.STAY_OUT_UNTIL].any()


def test_out_shares_are_among_the_decisions_where_stage8_quotes(B):
    st, etfs = day(2)
    so = FakeStayOut()
    sh = B.out_shares(st, "AAPL", etfs, 0.6, 1.0, so)
    base = B.S8.inputs(st, "AAPL", etfs, 0.6, 1.0, 0.0)["active"]
    T = X.decision_times(st.df.time.to_numpy())
    assert sh["out_share_hawkes"] == pytest.approx((so.out(T, "hawkes") & base).sum() / base.sum())
    assert sh["out_share_both"] >= max(sh["out_share_hawkes"], sh["out_share_shock"])


def full_run(pnl, fills=100):
    return {"n_fills": fills, "pnl_bps_of_notional": pnl, "pnl_net": pnl * 10, "traded_notional": 1e5,
            "pnl_bps_reps": None, "realized_bps": -0.5, "adverse_over_half_spread": 1.5, "quoting_share": 0.4,
            "max_drawdown": 100.0, "pnl_bps_sqrt": pnl - 0.01, "reconciled": True, "cap_holds": True,
            "out_before_1010": True, "fills_before_1010": 0.0}


def test_pool_reports_the_pass_rule_and_the_two_conditions(B, monkeypatch, tmp_path):
    out_dir = tmp_path / "day"
    rows8b, rows8 = [], []
    for i in range(11):
        base = {"symbol": f"S{i}", "ticker": f"S{i}", "stress": False, "tick_type": "small-tick",
                "date": "2025-12-08"}
        rows8b.append({**base, "prior": {"source": "2020-01-30"}, "widen_factor": 2.0,
                       "stay_out": {"alpha_p10": 0.2, "alpha_median": 0.5, "alpha_p90": 0.7, "nan_share": 0.1,
                                    "shocked_share": 0.05, "out_share_hawkes": 0.08, "out_share_shock": 0.2,
                                    "out_share_both": 0.25},
                       "stage8b": full_run((-1) ** i * 0.2), "placebo": full_run(-0.3),
                       "hawkes": full_run(0.0), "shock": full_run(0.1)})
        rows8.append({**base, "off": full_run(-1.0), "stage8": full_run(0.0), "placebo": full_run(-0.3)})
    for sub, rows in (("stage8b", rows8b), ("stage8", rows8)):
        (out_dir / sub).mkdir(parents=True)
        (out_dir / sub / "results.json").write_text(json.dumps({"stocks": rows}), encoding="utf-8")
    cfg = {"robustness": {"out_dir": str(out_dir), "bootstrap_reps": 300, "bootstrap_seed": 0, "ci_level": 0.95}}
    monkeypatch.setattr(B.A8, "load_config", lambda p: cfg)
    res = B.pool([Path("cfg.yaml")], tmp_path / "out", "December 2025, preliminary")
    g = res["groups"]["small-tick stocks"]
    assert not g["stage8b"]["passes"] and g["verdict"] == "does not pass" and g["stage8b"]["p_one_sided"] > 0.05
    assert res["stay_out"]["small-tick stocks"]["out_share_shock"] == pytest.approx(0.2)
    assert res["mechanics"]["runs"] == 44
    text = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    assert text.startswith("# Stage 8b: stay out when order flow is self-exciting or the book is shocked "
                           "(December 2025, preliminary (1 day))")
    assert "## The two conditions" in text and "Stage 8b − stage8" in text and "`hawkes`, `shock` reported only" in text
