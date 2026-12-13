"""scripts/make_top50_configs.py: generated configs keep every ticker a string."""
import importlib.util
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load():
    spec = importlib.util.spec_from_file_location("make_top50_configs", ROOT / "scripts" / "make_top50_configs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_yaml_reserved_tickers_stay_strings():
    """ON (ON Semiconductor) once loaded as True, and ran as TRUE (TrueCar)."""
    m = load()
    tickers = ["ON", "NO", "Y", "OFF", "YES", "TRUE", "NULL", "AAPL"]
    text = m.config_text(m.TEMPLATE.read_text(encoding="utf-8"), "2019-08-30", "x.gz", None, tickers,
                         False, stress=["N"])
    uni = yaml.safe_load(text)["universe"]
    assert uni["symbols"] == tickers and uni["stress_symbols"] == ["N"]


def test_every_committed_config_lists_string_tickers():
    for path in sorted(ROOT.glob("configs/**/*.yaml")):
        uni = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("universe") or {}
        names = (list(uni.get("symbols") or []) + list(uni.get("stress_symbols") or [])
                 + list((uni.get("ticker_map") or {}).keys()) + list((uni.get("ticker_map") or {}).values())
                 + list((uni.get("retired") or {}).keys()))
        assert all(isinstance(s, str) for s in names), (path, [s for s in names if not isinstance(s, str)])
