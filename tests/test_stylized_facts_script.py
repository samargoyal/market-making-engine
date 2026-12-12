"""scripts/stylized_facts.py end to end, on synthetic data and on LOBSTER-format files."""
import importlib.util
import re
from pathlib import Path

import pytest
import yaml

from lobster_fixture import random_day, write_lobster
from mm_engine.config import load_config

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_script():
    path = REPO_ROOT / "scripts" / "stylized_facts.py"
    spec = importlib.util.spec_from_file_location("stylized_facts_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_config(tmp_path, cfg):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path


@pytest.fixture
def cfg():
    return load_config(REPO_ROOT / "config.yaml.example")


@pytest.fixture
def lobster_cfg(cfg, tmp_path):
    msg_path, ob_path = write_lobster(tmp_path, *random_day(11, n_messages=3000))
    cfg["data"]["source"] = "lobster"
    cfg["data"]["lobster"].update(
        message_path=str(msg_path), orderbook_path=str(ob_path), levels=3
    )
    return cfg


def test_synthetic_run_is_labelled_and_plots(cfg, tmp_path, capsys):
    cfg["data"]["synth"]["n"] = 5000
    cfg["quoter"]["horizon"] = 60.0
    plot = tmp_path / "facts.png"
    code = load_script().main(["--config", str(write_config(tmp_path, cfg)), "--plot", str(plot)])
    out = capsys.readouterr().out
    assert code == 0
    assert "SYNTHETIC" in out and "describe the generator, not a market" in out
    assert "sigma  : quoter.sigma 0.01 vs data mid vol at the 60-step horizon" in out
    assert "Volatility signature (clock time; sigma per sqrt(step)" in out
    assert plot.stat().st_size > 10_000


def test_lobster_run_passes_the_alignment_audit(lobster_cfg, tmp_path, capsys):
    code = load_script().main(["--config", str(write_config(tmp_path, lobster_cfg)), "--no-plot"])
    out = capsys.readouterr().out
    assert code == 0
    assert "LOBSTER TEST_message_3.csv" in out
    assert "Row-alignment audit" in out
    assert re.search(r"^\s+violations\s+0$", out, flags=re.MULTILINE)


def test_mis_scaled_sigma_is_flagged_with_the_data_estimate(lobster_cfg, tmp_path, capsys):
    lobster_cfg["quoter"]["sigma"] = 5.0  # absurd for a $100 stock
    lobster_cfg["quoter"]["horizon"] = 0.5  # the fixture day spans ~10 s
    lobster_cfg["calibration"]["enabled"] = False
    load_script().main(["--config", str(write_config(tmp_path, lobster_cfg)), "--no-plot"])
    assert "WARNING: quoter.sigma=5" in capsys.readouterr().out


def test_alignment_violation_fails_the_run(lobster_cfg, tmp_path, monkeypatch, capsys):
    script = load_script()
    monkeypatch.setattr(
        script.lob,
        "touch_consistency",
        lambda df: {"eligible_steps": 10, "violations": 1, "hidden_execution_steps": 0,
                    "share_consistent": 0.9},
    )
    code = script.main(["--config", str(write_config(tmp_path, lobster_cfg)), "--no-plot"])
    assert code == 1
    assert "FAIL: depth accounting broken" in capsys.readouterr().out


def test_missing_lobster_files_give_an_actionable_error(cfg, tmp_path):
    cfg["data"]["source"] = "lobster"  # template paths point at SYMBOL_* placeholders
    with pytest.raises(FileNotFoundError, match="data/raw/lobster"):
        load_script().main(["--config", str(write_config(tmp_path, cfg)), "--no-plot"])


def test_data_shorter_than_the_horizon_is_reported_not_fatal(lobster_cfg, tmp_path, capsys):
    lobster_cfg["quoter"]["horizon"] = 60.0  # the fixture day spans ~10 s
    code = load_script().main(["--config", str(write_config(tmp_path, lobster_cfg)), "--no-plot"])
    assert code == 0
    assert "sigma  : no data mid vol at the 60-s horizon" in capsys.readouterr().out
