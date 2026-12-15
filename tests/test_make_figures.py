"""scripts/make_figures.py: both figures drawn from a hand-made results block,
the stress case and non-finite values left out of the flip count."""
import importlib.util
import math
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def F():
    spec = importlib.util.spec_from_file_location("make_figures", ROOT / "scripts" / "make_figures.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ci(mean):
    return {"mean": mean, "ci": [mean - 0.1, mean + 0.1], "n": 10, "n_stocks": 5}


def block():
    rows = [
        {"stress": False, "tick_type": "large-tick", "pnl_bps_of_notional": -1.0, "intensity": {"pnl_bps_of_notional": 2.0}},
        {"stress": False, "tick_type": "small-tick", "pnl_bps_of_notional": 0.5, "intensity": {"pnl_bps_of_notional": 1.0}},
        {"stress": False, "tick_type": "small-tick", "pnl_bps_of_notional": -2.0, "intensity": {"pnl_bps_of_notional": 3.0}},
        {"stress": True, "tick_type": "small-tick", "pnl_bps_of_notional": -9.0, "intensity": {"pnl_bps_of_notional": 9.0}},
        {"stress": False, "tick_type": "large-tick", "pnl_bps_of_notional": math.nan, "intensity": {"pnl_bps_of_notional": 1.0}},
    ]
    g = "all but the stress case"
    return {
        "rows": rows,
        "toxicity": {g: {"primary": {"d_adverse_over_half_spread": ci(0.0), "d_pnl_bps_of_notional": ci(0.01)},
                         "timed_vs_random": {"d_adverse_over_half_spread": ci(0.0), "d_pnl_bps_of_notional": ci(0.0)}}},
        "microprice": {g: {"signal_vs_placebo": {"d_adverse_over_half_spread": ci(0.3), "d_pnl_bps_of_notional": ci(-0.5)}}},
        "walk_forward": {g: {"primary_d_adverse_over_half_spread": ci(0.04), "primary_d_pnl_bps_of_notional": ci(-0.03)}},
        "unwind": {g: {"d_bps": {"sqrt_Y1": ci(-0.03)}}},
    }


def test_both_figures_are_drawn(F, tmp_path):
    flip = F.fig_flip(block(), tmp_path / "flip.png")
    assert flip == {"stock_days": 3, "intensity_pos_queue_neg": 2}
    rows = F.fig_effects(block(), tmp_path / "effects.png")
    assert [r["aseff"] is None for r in rows] == [False, False, False, False, True]
    assert rows[2]["pnl"]["mean"] == -0.5
    assert (tmp_path / "flip.png").stat().st_size > 1000 and (tmp_path / "effects.png").stat().st_size > 1000
