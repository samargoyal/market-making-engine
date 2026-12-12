"""End-to-end smoke test: config -> synthetic data -> backtest -> attribution.

Short and offline (docs/06 Level 3). Uses the committed config.yaml.example so
a fresh clone is what gets tested, shrunk to a few thousand steps.
"""
import copy
import importlib.util
from pathlib import Path

import pandas as pd
import pytest
import yaml

from mm_engine import simulator
from mm_engine.attribution import attribute, metrics, reconciles
from mm_engine.config import (
    flows_observed,
    load_config,
    load_market_data,
    make_fill_model,
    make_quoter,
    sim_config,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_CONFIG = REPO_ROOT / "config.yaml.example"
SMOKE_STEPS = 3000


@pytest.fixture
def cfg():
    c = load_config(EXAMPLE_CONFIG)
    c["data"]["synth"]["n"] = SMOKE_STEPS
    return c


def backtest(cfg):
    df = load_market_data(cfg["data"])
    fill_model = make_fill_model(cfg["fill"], observed=flows_observed(df))
    results = simulator.run(df, make_quoter(cfg["quoter"]), fill_model, sim_config(cfg))
    return df, results


def test_example_config_runs_end_to_end_and_reconciles(cfg):
    df, res = backtest(cfg)
    attr = attribute(res, terminal_impact_bps=cfg["sim"]["terminal_impact_bps"])
    m = metrics(res)

    assert len(res) == SMOKE_STEPS
    assert m["n_buy_fills"] > 0 and m["n_sell_fills"] > 0
    assert reconciles(attr), attr
    assert res["q"].abs().max() <= cfg["sim"]["max_inventory"]
    for value in (*attr.values(), *m.values()):
        assert pd.notna(value)


def test_tight_cap_is_respected_end_to_end(cfg):
    tight = copy.deepcopy(cfg)
    tight["sim"]["max_inventory"] = 2
    tight["quoter"]["gamma"] = 1e-6  # no skew: inventory would wander past 2
    _, res = backtest(tight)
    assert res["q"].abs().max() <= 2
    assert reconciles(attribute(res))


def test_end_to_end_is_deterministic(cfg):
    _, a = backtest(cfg)
    _, b = backtest(copy.deepcopy(cfg))
    pd.testing.assert_frame_equal(a, b)


def _load_script():
    path = REPO_ROOT / "scripts" / "run_backtest.py"
    spec = importlib.util.spec_from_file_location("run_backtest", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_run_backtest_script_exits_zero_and_writes_results(cfg, tmp_path, capsys):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    out_path = tmp_path / "results.csv"

    code = _load_script().main(["--config", str(config_path), "--out", str(out_path)])

    assert code == 0
    printed = capsys.readouterr().out
    assert "SYNTHETIC" in printed
    assert "OK: total == spread_capture + inventory_holding_pnl" in printed
    assert "Calibration (in-sample; time unit = step)" in printed
    stage2, stage3 = printed.split("Stage 2 bar (quoter and accounting)")[1].split("Stage 3 acceptance")
    assert "PASS  pnl reconciles" in stage2 and "FAIL" not in stage2
    assert "inferred from net size changes" in printed  # synthetic: no add/cancel volumes
    # 3000 steps resolve the fill-rate drop; the adverse-selection gap needs
    # more fills (tests/test_fill_queue.py runs that regression).
    assert "PASS  fill rate below IntensityFill's" in stage3
    assert "adverse selection above IntensityFill's" in stage3
    assert len(pd.read_csv(out_path)) == SMOKE_STEPS
