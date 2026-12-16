"""The secondary Stage 5 summary on the December block (added after the
2025-12-08 results): the ratio of sums and its interval, the primary equal to
the universe report's mean of per-stock-day ratios, and the largest
contributor."""
import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "robustness"))
import stage5_secondary as R  # noqa: E402
from universe_report import cluster_bootstrap  # noqa: E402


def result(stocks):
    """A microprice results.json with one stock-day per (symbol, adverse and
    effective per run, in dollars at an open mid of $100)."""
    out = []
    for sym, tick, vals in stocks:
        ev = {run: {"adverse": a, "effective": e, "adverse_over_half_spread": a / e if e else math.nan}
              for run, (a, e) in vals.items()}
        out.append({"symbol": sym, "date": "2025-12-08", "stress": False, "tick_type": tick, "open_mid": 100.0,
                    "off": ev["off"], "runs": {k: v for k, v in ev.items() if k != "off"}})
    return {"stocks": out}


def test_ratio_of_sums_by_hand_and_robust_to_a_near_zero_denominator():
    rows = R.stock_day_rows(result([
        ("A", "large-tick", {"off": (0.02, 0.01), "signal": (0.03, 0.01), "placebo": (0.02, 0.01)}),
        ("B", "small-tick", {"off": (0.04, 0.02), "signal": (0.04, 0.00001), "placebo": (0.04, 0.02)}),
        ("C", "small-tick", {"off": (0.06, 0.03), "signal": (0.06, 0.03), "placebo": (0.06, 0.03)}),
    ]))
    sec = R.ratio_of_sums_difference(rows, "signal", "placebo", 500, 0, 0.95)
    # bps of a $100 mid: x 100; sums: signal 13 / 4.001, placebo 12 / 6
    assert sec["run"] == pytest.approx(13 / 4.001) and sec["base"] == pytest.approx(2.0)
    assert sec["mean"] == pytest.approx(13 / 4.001 - 2.0)
    assert sec["ci"][0] <= sec["mean"] + 1e-12 and sec["n_stocks"] == 3
    prim = cluster_bootstrap(rows, "d_signal_placebo", reps=500, seed=0)
    assert prim["mean"] > 1000  # one near-zero denominator dominates the mean of ratios
    assert abs(sec["mean"]) < 2


def test_primary_is_the_mean_of_per_stock_day_ratio_differences():
    rows = R.stock_day_rows(result([
        ("A", "large-tick", {"off": (0.02, 0.01), "signal": (0.03, 0.01), "placebo": (0.025, 0.01)}),
        ("B", "large-tick", {"off": (0.02, 0.01), "signal": (0.01, 0.01), "placebo": (0.02, 0.01)}),
    ]))
    lines, res = R.summarise(rows, ["2025-12-08"], 200, 0, 0.95)
    prim = res["groups"]["large-tick"]["signal_vs_placebo"]["primary"]
    assert prim["mean"] == pytest.approx(np.mean([3.0 - 2.5, 1.0 - 2.0]))
    assert any("secondary (added after the results)" in line for line in lines)


def test_largest_contributor_and_the_mean_of_the_others():
    rows = [{"symbol": s, "k": v} for s, v in (("A", 1.0), ("B", 2.0), ("C", -50.0), ("D", 1.0))]
    lc = R.largest_contributor(rows, "k")
    assert lc["row"]["symbol"] == "C"
    assert lc["mean_others"] == pytest.approx(4.0 / 3.0) and lc["mean_all"] == pytest.approx(-46.0 / 4)
    assert R.largest_contributor(rows[:1], "k") is None


def test_renamed_stock_takes_its_list_name():
    rows = R.stock_day_rows(result([("META", "large-tick", {"off": (0.02, 0.01), "signal": (0.02, 0.01),
                                                             "placebo": (0.02, 0.01)})]), {"META": "FB"})
    assert rows[0]["symbol"] == "FB"
