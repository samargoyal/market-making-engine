"""scripts/robustness/stage8.py: the pass rule, step 1, the per-step inputs and
the training-day fallback (the engine pieces: tests/test_cross_asset.py)."""
import importlib.util
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from mm_engine import cross_asset as X

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def S():
    sys.path.insert(0, str(ROOT / "scripts" / "robustness"))
    spec = importlib.util.spec_from_file_location("stage8_script", ROOT / "scripts" / "robustness" / "stage8.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_row(sym, pnl_bps, fills=100, stress=False, tick="large-tick", reps=None, date="2025-12-08"):
    e = {"n_fills": fills, "pnl_bps_of_notional": pnl_bps, "pnl_net": pnl_bps, "traded_notional": 1e4,
         "pnl_bps_reps": reps}
    return {"symbol": sym, "stress": stress, "tick_type": tick, "date": date, "stage8": e}


def test_groups(S):
    assert S.group_of({"symbol": "IWM", "stress": False, "tick_type": "small-tick"}) == "ETFs (SPY, QQQ, IWM)"
    assert S.group_of({"symbol": "AAPL", "stress": False, "tick_type": "large-tick"}) == "large-tick stocks"
    assert S.group_of({"symbol": "TXN", "stress": False, "tick_type": "small-tick"}) == "small-tick stocks"
    assert S.group_of({"symbol": "BYND", "stress": True, "tick_type": "small-tick"}) == "stress case"


def test_pass_rule_cluster_bootstrap_with_ten_or_more_stocks(S):
    rs = [run_row(f"S{i}", 1.0 + 0.1 * i) for i in range(12)] + [run_row("LOW", -50.0, fills=10)]
    pr = S.pass_rule(rs, "stage8", reps=500, seed=0, level=0.95)
    assert pr["how"] == "cluster bootstrap over stocks" and pr["n"] == 12   # the 10-fill day left out
    assert pr["mean"] == pytest.approx(np.mean([1.0 + 0.1 * i for i in range(12)]))
    assert pr["passes"] and pr["few_fills"] == ["2025-12-08 LOW (10 fills)"]
    # the ratio of sums keeps the low-fill stock-day
    assert pr["ratio_of_sums"] == pytest.approx(1e4 * (sum(1.0 + 0.1 * i for i in range(12)) - 50.0) / (13 * 1e4))
    rs = [run_row(f"S{i}", (-1) ** i * 1.0) for i in range(12)]
    assert not S.pass_rule(rs, "stage8", reps=500, seed=0, level=0.95)["passes"]


def test_pass_rule_etf_group_averages_the_stock_days_block_replicates(S):
    rng = np.random.default_rng(0)
    rs = [run_row(e, 2.0, reps=list(2.0 + rng.normal(0, 0.5, 400))) for e in ("SPY", "QQQ", "IWM")]
    pr = S.pass_rule(rs, "stage8", reps=400, seed=0, level=0.95)
    assert pr["how"] == "300-s blocks within each stock-day" and pr["passes"]
    assert pr["ci"][0] > 1.0 and pr["ci"][1] < 3.0
    rs = [run_row(e, 0.1, reps=list(0.1 + rng.normal(0, 0.5, 400))) for e in ("SPY", "QQQ", "IWM")]
    assert not S.pass_rule(rs, "stage8", reps=400, seed=0, level=0.95)["passes"]


def lead_lag(seed=0, beta=0.8):
    """An ETF pair and a stock following the ETF move with a 5-s lag."""
    rng = np.random.default_rng(seed)
    t = np.arange(9.5 * 3600, 16 * 3600, 0.5)
    e = np.cumsum(rng.normal(0, 2e-4, len(t)))
    lag = 10
    s = np.concatenate((np.zeros(lag), beta * e[:-lag])) + np.cumsum(rng.normal(0, 5e-5, len(t)))
    etfs = {"SPY": (t, 400 * np.exp(e)), "QQQ": (t, 300 * np.exp(e))}
    return t, 100 * np.exp(s), etfs


def test_step1_hits_with_the_right_beta_and_the_placebo_does_not(S):
    t, mid, etfs = lead_lag()
    out = S.step1("AAPL", {"time": t, "mid": mid}, etfs, beta_prior=0.8)
    h5 = out["horizons"]["5"]
    assert h5["slope"] == pytest.approx(0.8, abs=0.1)
    assert h5["hit"] > 0.8 and abs(h5["placebo_hit"] - 0.5) < 0.05
    wrong = S.step1("AAPL", {"time": t, "mid": mid}, etfs, beta_prior=-0.8)["horizons"]["5"]
    assert wrong["hit"] < 0.2
    none = S.step1("AAPL", {"time": t, "mid": mid}, etfs, beta_prior=None)["horizons"]["5"]
    assert none["hit"] is None and none["hit_n"] == 0


def test_inputs_shift_mask_widening_and_placebo(S):
    t, mid, etfs = lead_lag(1)
    df = pd.DataFrame({"time": t, "mid": mid, "best_bid": mid - 0.01, "best_ask": mid + 0.01})
    st = SimpleNamespace(df=df)
    inp = S.inputs(st, "AAPL", etfs, beta=0.5, factor=2.0)
    T = X.decision_times(t)
    x = X.etf_x("AAPL", {e: X.log_move(*etfs[e], T) for e in ("SPY", "QQQ")})
    np.testing.assert_allclose(inp["shift"], np.nan_to_num(0.5 * x * mid, nan=0.0))
    assert not inp["active"][T < X.STAY_OUT_UNTIL].any() and inp["active"].any()
    assert (inp["widening"] == 1.0).all()
    assert S.inputs(st, "AAPL", etfs, beta=0.5, factor=1.0)["widening"] is None
    plc = S.inputs(st, "AAPL", etfs, beta=0.5, factor=2.0, lag=X.PLACEBO_LAG)
    xl = X.etf_x("AAPL", {e: X.log_move(*etfs[e], T - X.PLACEBO_LAG) for e in ("SPY", "QQQ")})
    np.testing.assert_allclose(plc["shift"], np.nan_to_num(0.5 * xl * mid, nan=0.0))
    assert not plc["active"][T < X.STAY_OUT_UNTIL].any()


def test_prior_previous_day_else_median_of_earlier_days(S, monkeypatch):
    days = {d: Path(d) for d in ("2019-01-30", "2019-03-27", "2019-07-30", "2025-12-08")}
    tables = {"2019-01-30": {"stocks": {"AAPL": {"beta": 0.2, "spread_ticks": 1.0},
                                        "BYND": {"beta": None, "spread_ticks": None}}},
              "2019-03-27": {"stocks": {"AAPL": {"beta": 0.4, "spread_ticks": 1.2},
                                        "TXN": {"beta": 0.9, "spread_ticks": 4.0}}},
              "2019-07-30": {"stocks": {"AAPL": {"beta": 0.6, "spread_ticks": 1.1}}}}
    monkeypatch.setattr(S, "sample_days", lambda: days)
    monkeypatch.setattr(S, "read_table", lambda d: tables.get(d))
    p = S.prior("2025-12-08", "AAPL")
    assert (p["beta"], p["source"]) == (0.6, "2019-07-30")
    p = S.prior("2025-12-08", "TXN")   # missing on 2019-07-30: median of its earlier days
    assert p["beta"] == 0.9 and p["spread_ticks"] == 4.0 and p["source"] == "median of 1 earlier days"
    assert S.prior("2025-12-08", "BYND")["beta"] is None
    assert S.prior("2019-03-27", "AAPL")["beta"] == 0.2   # never a later day
    assert S.training_day("2019-01-30") is None


def test_quoting_share_is_clock_weighted(S):
    st = SimpleNamespace(df=pd.DataFrame({"time": [0.0, 1.0, 4.0, 5.0]}))
    res = pd.DataFrame({"bid": [1.0, np.nan, np.nan, 1.0], "ask": [np.nan, np.nan, 2.0, 2.0]})
    assert S.quoting_share(st, res) == pytest.approx((1 + 1) / 5)


def test_the_pool_title_counts_run_days_and_step1_days():
    """December: runs and step 1 on the same days, 'N days'. Design data: the
    runs on the basket day and step 1 on every 2019-20 day, both stated."""
    import importlib.util
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    import sys
    sys.path.insert(0, str(root / "scripts" / "robustness"))
    spec = importlib.util.spec_from_file_location("stage8_title", root / "scripts" / "robustness" / "stage8.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.day_count(["2025-12-08"], ["2025-12-08"]) == "1 day"
    assert m.day_count(["2025-12-08", "2025-12-09"], []) == "2 days"
    assert m.day_count(["2019-07-30"], ["2019-01-30", "2019-03-27"]) == "runs on 1 day, step 1 on 2 days"
