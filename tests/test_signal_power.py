"""Stage 5, step 1: the predictive-power statistics (scripts/robustness/signal_power.py)."""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

from mm_engine import synth

ROOT = Path(__file__).resolve().parents[1] / "scripts" / "robustness"


@pytest.fixture(scope="module")
def P():
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("signal_power_script", ROOT / "signal_power.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_regression_stats_recover_a_known_slope(P):
    rng = np.random.default_rng(0)
    T = np.arange(0.0, 6000.0)
    x = rng.normal(size=len(T))
    y = 2.0 * x + rng.normal(size=len(T))
    out = P.regression_stats(T, x, y, 0.0, 6000.0, 300.0, 500, 0, 0.95)
    assert out["slope"] == pytest.approx(2.0, abs=0.05)
    assert out["slope_ci"][0] < out["slope"] < out["slope_ci"][1] and out["slope_ci"][0] > 1.8
    assert out["corr"] == pytest.approx(np.corrcoef(x, y)[0, 1])
    assert out["hit"] > 0.8 and out["n"] == len(T)
    # an unrelated series: the slope's interval holds 0
    z = rng.normal(size=len(T))
    null = P.regression_stats(T, z, y, 0.0, 6000.0, 300.0, 500, 0, 0.95)
    assert null["slope_ci"][0] < 0 < null["slope_ci"][1]


def test_regression_stats_by_hand_and_with_missing_points(P):
    T = np.array([0.0, 1.0, 2.0, 3.0, 4.0, 5.0])
    x = np.array([1.0, -1.0, 0.0, 2.0, np.nan, -2.0])
    y = np.array([1.0, 1.0, 5.0, 2.0, 9.0, -1.0])
    out = P.regression_stats(T, x, y, 0.0, 5.0, 1.0, 50, 0, 0.95)
    xs, ys = x[[0, 1, 2, 3, 5]], y[[0, 1, 2, 3, 5]]
    assert out["n"] == 5
    assert out["slope"] == pytest.approx(np.polyfit(xs, ys, 1)[0])
    # hits: both non-zero and the same sign: (1,1) yes, (-1,1) no, (2,2) yes, (-2,-1) yes
    assert out["n_hit"] == 4 and out["hit"] == pytest.approx(3 / 4)


def test_next_move_hits_by_hand(P):
    time = np.arange(7.0)
    mid = np.array([10.0, 10.0, 10.01, 10.01, 10.0, 10.0, 10.0])
    s = np.array([0.003, -0.002, 0.0, -0.001, 0.004, 0.002, 0.0])
    _, hit, el = P.next_move_hits(time, mid, s)
    # rows 0, 1 -> next change at row 2 (up); row 3 -> row 4 (down); rows 4-6: no later change
    assert list(el) == [1, 1, 0, 1, 0, 0, 0]
    assert list(hit) == [1, 0, 0, 1, 0, 0, 0]


def test_power_on_a_synthetic_day(P):
    df = synth.generate(n=20000, seed=3, sigma=0.01, info_strength=0.3, mo_rate=2.0)
    cfg = {"robustness": {"block_seconds": 300, "bootstrap_reps": 200, "bootstrap_seed": 0, "ci_level": 0.95,
                          "signal": {"horizons": [1, 10], "grid_seconds": 1.0, "placebo_lag": 600,
                                     "variant_threshold": 0.5}}}
    out = P.power(df, cfg)
    assert [h["horizon"] for h in out["horizons"]] == [1.0, 10.0]
    for h in out["horizons"]:
        assert h["placebo"]["n"] < h["signal"]["n"]
    assert out["placebo_lag"] == 600.0 and -1.0 <= out["autocorr_at_lag"] <= 1.0
    assert 0.0 < out["share_nonzero"] <= 1.0
    assert out["event"]["placebo"]["n"] < out["event"]["signal"]["n"]
