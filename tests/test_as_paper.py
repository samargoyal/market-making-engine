"""AS-1 (docs/02): the Avellaneda–Stoikov paper's own world."""
import importlib.util
import math
from pathlib import Path

import numpy as np
import pytest

from mm_engine.fill_model import IntensityFill
from mm_engine.synth import as_paper_paths

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def AP():
    spec = importlib.util.spec_from_file_location("as_paper", ROOT / "scripts" / "as_paper.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_linear_intensity_is_the_papers_lambda_dt():
    f = IntensityFill(A=140.0, kappa=1.5, dt=0.005, probability="linear")
    assert f.fill_probability(0.7) == pytest.approx(140 * math.exp(-1.5 * 0.7) * 0.005)
    assert f.fill_probability(-10.0) == 1.0  # capped at 1
    poisson = IntensityFill(A=140.0, kappa=1.5, dt=0.005)
    assert poisson.fill_probability(0.7) == pytest.approx(-math.expm1(-140 * math.exp(-1.05) * 0.005))
    with pytest.raises(ValueError):
        IntensityFill(A=1.0, kappa=1.0, probability="cubic")


def test_paper_paths_take_binomial_steps():
    steps = []
    for seed in range(50):
        df, s_T = as_paper_paths(seed=seed)
        assert len(df) == 200 and df["time"].iloc[-1] == pytest.approx(0.995) and df["mid"].iloc[0] == 100.0
        steps.append(np.diff(np.append(df["mid"].to_numpy(), s_T)))
    steps = np.concatenate(steps)
    assert np.allclose(np.abs(steps), 2 * math.sqrt(0.005))
    assert abs(np.mean(steps > 0) - 0.5) < 0.02
    a, _ = as_paper_paths(seed=3)
    b, _ = as_paper_paths(seed=3)
    assert a.equals(b)


def test_average_spread_is_the_papers(AP):
    # The spread does not depend on q. Over continuous time its average is
    # gamma sigma^2 T / 2 + (2/gamma) ln(1 + gamma/k): the paper's 1.49 / 1.35 / 3.02.
    # The 200-step grid adds half a step and our clock lags by at most one more,
    # so ours is within 1.5 gamma sigma^2 dt of it.
    w = AP.WORLD
    for gamma, paper in ((0.1, 1.49), (0.01, 1.35), (1.0, 3.02)):
        continuous = gamma * w["sigma"] ** 2 * w["T"] / 2 + 2 / gamma * math.log(1 + gamma / w["k"])
        assert round(continuous, 2) == paper
        assert abs(AP.average_spread(gamma) - continuous) <= 1.5 * gamma * w["sigma"] ** 2 * w["dt"]


def test_symmetric_quoter_is_centred_and_constant(AP):
    s = AP.SymmetricQuoter(1.49)
    assert s.quotes(100.0, 5.0, 0.3) == pytest.approx((99.255, 100.745))
    assert s.quotes(100.0, -5.0, 0.9) == pytest.approx((99.255, 100.745))


def test_paths_are_reproducible_and_pnl_marks_at_the_terminal_price(AP):
    q = AP.inventory_quoter(0.1)
    a, b = AP.run_path(7, q), AP.run_path(7, q)
    assert a["pnl"] == b["pnl"] and a["q_T"] == b["q_T"] and a["n_fills"] > 0
    s = AP.summarize([AP.run_path(seed, q) for seed in range(5)])
    assert s["n_paths"] == 5 and sum(s["q_T_distribution"].values()) == 5


def test_match_rule(AP):
    paper = (1.49, 65.0, 6.6, 0.08, 2.9)
    tol = 3 * math.sqrt(2) * 6.6 / math.sqrt(1000)
    ok = AP.matches({"pnl_mean": 65.0 + 0.9 * tol, "pnl_std": 6.6 * 1.09, "q_mean": 0.0, "q_std": 2.9}, paper, 1000)
    assert ok["pnl_mean"] and ok["pnl_std"] and ok["q_mean"] and ok["q_std"]
    bad = AP.matches({"pnl_mean": 65.0 + 1.1 * tol, "pnl_std": 6.6 * 1.11, "q_mean": 0.0, "q_std": 2.9}, paper, 1000)
    assert not bad["pnl_mean"] and not bad["pnl_std"]


def test_as2_tables_pull_at_the_limit_and_agree_at_zero_inventory_scale(AP):
    t = AP.quote_tables(0.1, 5)
    rows = {r["q"]: r for r in t["0"]}
    assert rows[5]["approx_bid"] is None and rows[5]["exact_bid"] is None
    assert rows[-5]["approx_ask"] is None and rows[-5]["exact_ask"] is None
    assert rows[0]["approx_bid"] == pytest.approx(rows[0]["approx_ask"])
    assert rows[0]["exact_bid"] == pytest.approx(rows[0]["exact_ask"])  # symmetric at q = 0
    assert rows[2]["exact_bid"] > rows[0]["exact_bid"] > rows[-2]["exact_bid"]


def test_main_writes_both_checks(AP, tmp_path, monkeypatch):
    monkeypatch.setattr(AP, "OUT", tmp_path)
    assert AP.main(["--paths", "3"]) == 0
    text = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "## AS-1" in text and "## AS-2 (simulated half)" in text and "pulled" in text
    assert {p.name for p in tmp_path.iterdir()} == {"summary.md", "results_as1.json", "results_as2.json"}
