"""mm_engine/multiple_testing.py: the one Benjamini–Hochberg correction over the
December strategy tests (docs/02): one-sided replicate p-values, the same
replicates as the pass rules' intervals, adjusted p-values, verdicts."""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

from mm_engine import multiple_testing as M

ROOT = Path(__file__).resolve().parents[1]


def test_one_sided_p_counts_ties_at_zero_against():
    reps = [-1.0, 0.0, 1.0, 2.0, 3.0]
    assert M.one_sided_p(reps, "above") == pytest.approx((1 + 2) / 6)   # -1 and 0 are wrong
    assert M.one_sided_p(reps, "below") == pytest.approx((1 + 4) / 6)   # 0, 1, 2, 3 are wrong
    assert M.one_sided_p([1.0] * 2000, "above") == pytest.approx(1 / 2001)   # the floor
    assert M.one_sided_p([np.nan, 2.0, -1.0], "above") == pytest.approx(2 / 3)   # NaN dropped
    assert np.isnan(M.one_sided_p([], "above"))
    with pytest.raises(ValueError):
        M.one_sided_p(reps, "two-sided")


def test_bh_step_up_and_adjusted_p_by_hand():
    # all four rejected: the largest, 0.04, is under 4/4 * 0.05
    p = [0.01, 0.04, 0.03, 0.005]
    np.testing.assert_allclose(M.bh_adjusted(p), [0.02, 0.04, 0.04, 0.02])
    # step-up: 0.02 > 1/3 * 0.05 alone, but 0.03 <= 2/3 * 0.05 carries it
    p = [0.02, 0.03, 0.2]
    np.testing.assert_allclose(M.bh_adjusted(p), [0.045, 0.045, 0.2])
    out = M.correct([{"verdict": f"v{i}", "condition": "c", "p": x, "raw_pass": True} for i, x in enumerate(p)])
    assert [m["bh_reject"] for m in out["members"]] == [True, True, False] and out["m"] == 3


def test_adjusted_p_is_monotone_in_p_at_most_one_and_skips_nan():
    rng = np.random.default_rng(0)
    p = rng.uniform(0, 1, 40)
    p[[3, 9]] = p[5]                       # ties
    adj = M.bh_adjusted(p)
    order = np.argsort(p, kind="stable")
    assert np.all(np.diff(adj[order]) >= -1e-15) and np.all(adj <= 1.0) and np.all(adj >= p)
    assert adj[3] == adj[9] == adj[5]
    # rejected exactly where the adjusted p is at most q
    rej = M.benjamini_hochberg(p, 0.05)
    np.testing.assert_array_equal(rej, adj <= 0.05)
    with_nan = M.bh_adjusted([0.01, np.nan, 0.04])
    assert np.isnan(with_nan[1]) and with_nan[0] == pytest.approx(0.02) and with_nan[2] == pytest.approx(0.04)


def test_cluster_replicates_are_the_pass_rules_own_draws():
    sys.path.insert(0, str(ROOT / "scripts" / "robustness"))
    spec = importlib.util.spec_from_file_location("universe_report_mt", ROOT / "scripts" / "robustness" / "universe_report.py")
    U = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(U)
    rng = np.random.default_rng(1)
    rows = [{"symbol": f"S{i % 13}", "v": float(x)} for i, x in enumerate(rng.normal(0.2, 1.0, 39))]
    rows.append({"symbol": "S0", "v": None})
    b = U.cluster_bootstrap(rows, "v", reps=2000, seed=0, level=0.95)
    reps = M.cluster_replicates(rows, "v", reps=2000, seed=0)
    np.testing.assert_allclose(np.quantile(reps, [0.025, 0.975]), b["ci"], rtol=0, atol=1e-12)
    assert M.cluster_replicates(rows[:1], "v", 2000, 0).size == 0


def test_a_verdict_passes_after_correction_only_if_every_condition_passes_raw_and_survives():
    members = [
        {"verdict": "queue priority", "condition": "(a)", "p": 0.001, "raw_pass": True},
        {"verdict": "queue priority", "condition": "(b)", "p": 0.30, "raw_pass": False},
        {"verdict": "Stage 8, large-tick", "condition": "net PnL > 0", "p": 0.002, "raw_pass": True},
        # survives BH but its raw rule fails (e.g. the interval's other end): the correction never adds a pass
        {"verdict": "Stage 8, ETFs", "condition": "net PnL > 0", "p": 0.004, "raw_pass": False},
    ]
    out = M.correct(members)
    v = out["verdicts"]
    assert v["queue priority"] == {"passes_raw": False, "passes_after": False, "conditions": ["(a)", "(b)"]}
    assert v["Stage 8, large-tick"]["passes_raw"] and v["Stage 8, large-tick"]["passes_after"]
    assert not v["Stage 8, ETFs"]["passes_after"]
    # with many more members the same p no longer survives
    many = members[2:3] + [{"verdict": f"x{i}", "condition": "c", "p": 0.5, "raw_pass": False} for i in range(30)]
    assert not M.correct(many)["verdicts"]["Stage 8, large-tick"]["passes_after"]
