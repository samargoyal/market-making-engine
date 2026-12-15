"""scripts/robustness/stage8a.py: the fair-value switch (etf reproduces Stage 8),
the OFI inputs, step 1, the training-day fallback, the pass rule's p-value
from its own replicates, and the pool (the engine pieces: tests/test_ofi.py)."""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from mm_engine import cross_asset as X
from mm_engine import ofi as O

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def A():
    sys.path.insert(0, str(ROOT / "scripts" / "robustness"))
    spec = importlib.util.spec_from_file_location("stage8a_script", ROOT / "scripts" / "robustness" / "stage8a.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def day(seed=0, dt=0.5):
    """A stock-day frame with touch sizes, and an ETF pair."""
    rng = np.random.default_rng(seed)
    t = np.arange(9.5 * 3600, 16 * 3600, dt)
    n = len(t)
    mid = 50 * np.exp(np.cumsum(rng.normal(0, 1e-4, n)))
    df = pd.DataFrame({"time": t, "mid": mid, "best_bid": mid - 0.005, "best_ask": mid + 0.005,
                       "bid_sz": rng.integers(100, 900, n).astype(float),
                       "ask_sz": rng.integers(100, 900, n).astype(float)})
    e = np.cumsum(rng.normal(0, 2e-4, n))
    etfs = {"SPY": (t, 400 * np.exp(e)), "QQQ": (t, 300 * np.exp(e))}
    return df, etfs


def test_fair_value_mode_defaults_to_stage8s_input_and_refuses_others(A):
    assert A.fair_value_mode({}) == "etf" and A.fair_value_mode({"sim": {}}) == "etf"
    assert A.fair_value_mode({"sim": {"fair_value": "ofi"}}) == "ofi"
    with pytest.raises(ValueError):
        A.fair_value_mode({"sim": {"fair_value": "microprice"}})


def test_etf_mode_is_stage8_exactly_and_ofi_keeps_stage8s_mask_and_widening(A):
    df, etfs = day()
    st = SimpleNamespace(df=df)
    flow = O.Flow.from_frame(df)
    s8 = A.S8.inputs(st, "AAPL", etfs, 0.7, 2.0, 0.0)
    same = A.inputs(st, "AAPL", flow, etfs, {"beta_etf": 0.7}, 2.0, 0.0, "etf")
    for k in ("shift", "active", "widening"):
        np.testing.assert_array_equal(same[k], s8[k])
    o = A.inputs(st, "AAPL", flow, etfs, {"beta": 2e-4}, 2.0, 0.0, "ofi")
    np.testing.assert_array_equal(o["active"], s8["active"])
    np.testing.assert_array_equal(o["widening"], s8["widening"])
    T = X.decision_times(df.time.to_numpy())
    want = np.nan_to_num(2e-4 * flow.x(T) * df.mid.to_numpy(), nan=0.0)
    np.testing.assert_allclose(o["shift"], want)
    assert np.any(o["shift"] != 0) and o["shift"][0] == 0.0      # the first decision has no history


def test_the_placebo_reads_x_and_the_conditions_ten_minutes_earlier(A):
    df, etfs = day(1)
    st = SimpleNamespace(df=df)
    flow = O.Flow.from_frame(df)
    lag = X.PLACEBO_LAG
    plc = A.inputs(st, "AAPL", flow, etfs, {"beta": 2e-4}, 1.0, lag, "ofi")
    T = X.decision_times(df.time.to_numpy())
    np.testing.assert_allclose(plc["shift"], np.nan_to_num(2e-4 * flow.x(T - lag) * df.mid.to_numpy(), nan=0.0))
    np.testing.assert_array_equal(plc["active"], A.S8.inputs(st, "AAPL", etfs, 0.0, 1.0, lag)["active"])
    assert plc["widening"] is None
    assert not plc["active"][T < X.STAY_OUT_UNTIL].any()


def test_the_variant_adds_both_inputs_with_the_joint_betas(A):
    df, etfs = day(2)
    st = SimpleNamespace(df=df)
    flow = O.Flow.from_frame(df)
    b = {"joint_beta_etf": 0.4, "joint_beta_ofi": 1e-4}
    v = A.inputs(st, "MSFT", flow, etfs, b, 1.0, 0.0, "etf+ofi")
    T = X.decision_times(df.time.to_numpy())
    xe = X.etf_x("MSFT", {e: X.log_move(*etfs[e], T) for e in ("SPY", "QQQ")})
    m = df.mid.to_numpy()
    want = np.nan_to_num(0.4 * xe * m, nan=0.0) + np.nan_to_num(1e-4 * flow.x(T) * m, nan=0.0)
    np.testing.assert_allclose(v["shift"], want)
    with pytest.raises(ValueError):
        A.inputs(st, "MSFT", flow, etfs, b, 1.0, 0.0, "both")


def test_step1_hits_with_the_right_beta_and_the_placebo_does_not(A):
    df, _ = day(3, dt=0.25)
    flow = O.Flow.from_frame(df)
    # a stock whose log mid moves over the next 5 s by beta * x(T) at its own
    # decision times: rows at tau_k = k + 0.5 s, the decision at tau_k sees
    # row k + 1, and the state 5 s later is row k + 6
    rng = np.random.default_rng(3)
    tau = np.arange(int(9.5 * 3600), int(16 * 3600)) + 0.5
    xT = np.nan_to_num(flow.x(tau), nan=0.0)
    L = np.zeros(len(tau))
    for j in range(1, len(tau) - 5):
        L[j + 5] = L[j] + 3e-4 * xT[j - 1] + rng.normal(0, 1e-6)
    s = {"time": tau, "mid": 50 * np.exp(L)}
    h5 = A.step1(s, flow, 3e-4)["horizons"]["5"]
    assert h5["slope"] == pytest.approx(3e-4, rel=0.05)
    assert h5["hit"] > 0.8 and abs(h5["placebo_hit"] - 0.5) < 0.05
    assert A.step1(s, flow, -3e-4)["horizons"]["5"]["hit"] < 0.2
    none = A.step1(s, flow, None)["horizons"]["5"]
    assert none["hit"] is None and none["hit_n"] == 0


def test_prior_previous_day_else_median_of_earlier_days(A, monkeypatch):
    days = {d: Path(d) for d in ("2019-01-30", "2019-03-27", "2019-07-30", "2025-12-08")}
    tables = {"2019-01-30": {"stocks": {"AAPL": {"beta": 1.0, "joint_beta_etf": 0.1, "joint_beta_ofi": 0.9,
                                                 "spread_ticks": 1.0}}},
              "2019-03-27": {"stocks": {"AAPL": {"beta": 3.0, "joint_beta_etf": 0.3, "joint_beta_ofi": 2.9,
                                                 "spread_ticks": 1.2},
                                        "TXN": {"beta": 5.0, "joint_beta_etf": None, "joint_beta_ofi": None,
                                                "spread_ticks": 4.0}}},
              "2019-07-30": {"stocks": {"AAPL": {"beta": 2.0, "joint_beta_etf": 0.2, "joint_beta_ofi": 1.9,
                                                 "spread_ticks": 1.1}}}}
    monkeypatch.setattr(A.S8, "sample_days", lambda: days)
    monkeypatch.setattr(A, "read_table", lambda d: tables.get(d))
    p = A.prior("2025-12-08", "AAPL")
    assert (p["beta"], p["joint_beta_ofi"], p["source"]) == (2.0, 1.9, "2019-07-30")
    p = A.prior("2025-12-08", "TXN")     # missing on 2019-07-30: the median of its earlier days
    assert p["beta"] == 5.0 and p["spread_ticks"] == 4.0 and p["joint_beta_etf"] is None
    assert p["source"] == "median of 1 earlier days"
    assert A.prior("2025-12-08", "ZZZ")["beta"] is None
    assert A.prior("2019-03-27", "AAPL")["beta"] == 1.0       # never a later day


def run_row(sym, pnl_bps, fills=100, stress=False, tick="large-tick", reps=None, date="2025-12-08", run="stage8a"):
    e = {"n_fills": fills, "pnl_bps_of_notional": pnl_bps, "pnl_net": pnl_bps, "traded_notional": 1e4,
         "pnl_bps_reps": reps}
    return {"symbol": sym, "stress": stress, "tick_type": tick, "date": date, run: e}


def test_pass_rule_p_comes_from_the_pass_rules_own_replicates(A):
    rs = [run_row(f"S{i}", 1.0 + 0.1 * i) for i in range(12)] + [run_row("LOW", -50.0, fills=10)]
    pr = A.S8.pass_rule(rs, "stage8a", reps=500, seed=0, level=0.95)
    ok = [r for r in rs if r["stage8a"]["n_fills"] >= 30]
    boot = A.M.cluster_replicates([{"symbol": r["symbol"], "v": r["stage8a"]["pnl_bps_of_notional"]} for r in ok],
                                  "v", 500, 0)
    np.testing.assert_allclose(np.quantile(boot, [0.025, 0.975]), pr["ci"], atol=1e-12)
    assert A.pass_rule_p(rs, "stage8a", 500, 0) == pytest.approx(1 / 501)   # every replicate above 0
    mixed = [run_row(f"S{i}", (-1) ** i * 1.0) for i in range(12)]
    assert A.pass_rule_p(mixed, "stage8a", 500, 0) > 0.2
    # fewer than 10 stocks: the stock-days' block replicates averaged (the ETF rule)
    rng = np.random.default_rng(0)
    etf = [run_row(e, 2.0, reps=list(2.0 + rng.normal(0, 0.5, 400))) for e in ("SPY", "QQQ", "IWM")]
    assert A.pass_rule_p(etf, "stage8a", 400, 0) == pytest.approx(1 / 401)
    assert np.isnan(A.pass_rule_p([run_row("SPY", 2.0)], "stage8a", 400, 0))   # no replicates saved


def full_run(pnl, fills=100, reps=None):
    return {"n_fills": fills, "pnl_bps_of_notional": pnl, "pnl_net": pnl * 10, "traded_notional": 1e5,
            "pnl_bps_reps": reps, "realized_bps": -0.5, "adverse_over_half_spread": 1.5, "quoting_share": 0.4,
            "max_drawdown": 100.0, "pnl_bps_sqrt": pnl - 0.01, "reconciled": True, "cap_holds": True,
            "out_before_1010": True, "fills_before_1010": 0.0}


def test_pool_joins_stage8s_runs_and_writes_the_pass_rule_with_p(A, monkeypatch, tmp_path):
    out_dir = tmp_path / "day"
    rows8a, rows8 = [], []
    for i in range(12):
        sym = f"S{i}"
        base = {"symbol": sym, "ticker": sym, "stress": False, "tick_type": "large-tick", "date": "2025-12-08"}
        rows8a.append({**base, "prior": {"source": "2020-01-30"}, "widen_factor": 1.0,
                       "stage8a": full_run(0.5 + 0.01 * i), "placebo": full_run(-0.2), "etf_ofi": None})
        rows8.append({**base, "off": full_run(-1.0), "stage8": full_run(0.1), "placebo": full_run(-0.3)})
    rows8a.append({"symbol": "BYND", "ticker": "BYND", "stress": True, "tick_type": "small-tick",
                   "date": "2025-12-08", "skipped": "none: no earlier day"})
    for sub, rows in (("stage8a", rows8a), ("stage8", rows8)):
        (out_dir / sub).mkdir(parents=True)
        (out_dir / sub / "results.json").write_text(json.dumps({"stocks": rows}), encoding="utf-8")
    cfg = {"robustness": {"out_dir": str(out_dir), "bootstrap_reps": 300, "bootstrap_seed": 0, "ci_level": 0.95}}
    monkeypatch.setattr(A, "load_config", lambda p: cfg)
    res = A.pool([Path("cfg.yaml")], tmp_path / "out", "December 2025, preliminary")
    g = res["groups"]["large-tick stocks"]
    assert g["stage8a"]["passes"] and g["verdict"] == "PASSES"
    assert g["stage8a"]["p_one_sided"] == pytest.approx(1 / 301)
    assert g["d_stage8_pnl_bps_of_notional"]["mean"] == pytest.approx(np.mean([0.4 + 0.01 * i for i in range(12)]))
    assert g["d_off_n_fills"]["mean"] == 0.0
    assert res["skipped"] == [["2025-12-08", "BYND", "none: no earlier day"]] or \
        res["skipped"] == [("2025-12-08", "BYND", "none: no earlier day")]
    assert res["mechanics"] == {"runs": 24, "reconciled": 24, "cap": 24, "out_1010": 24}
    text = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    assert "# Stage 8a: the order-flow imbalance as the fair value (December 2025, preliminary (1 day))" in text
    assert "Stage 8a − stage8" in text and "one-sided p" in text
