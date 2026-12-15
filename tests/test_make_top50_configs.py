"""scripts/make_top50_configs.py: generated configs keep every ticker a string."""
import importlib.util
from pathlib import Path

import pytest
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
                 + list((uni.get("retired") or {}).keys())
                 + list((uni.get("exclusion_notes") or {}).keys()))
        assert all(isinstance(s, str) for s in names), (path, [s for s in names if not isinstance(s, str)])


def test_committed_configs_equal_the_generator_output(tmp_path, monkeypatch):
    """Every fixed-list and own-list config is what the generator writes now
    (renames, exclusion notes and retired names included)."""
    m = load()
    if not m.TABLE.is_file():  # trade counts scanned from the licensed ITCH file: local only
        pytest.skip(f"outputs/{m.TABLE.name} (scanned from the licensed ITCH file) not present locally")
    monkeypatch.setattr(m, "OUT", tmp_path / "top50")
    m.main([])
    for path in sorted((tmp_path).glob("*/*.yaml")):
        committed = ROOT / "configs" / path.parent.name / path.name
        assert path.read_text(encoding="utf-8") == committed.read_text(encoding="utf-8"), committed


def test_day_renames_map_only_the_same_security_on_its_day():
    """VXXB took the VXX ticker on 2019-05-02 (the same Series B note): on
    2019-03-27 the list's VXX runs as VXXB and keeps its fixed-list name."""
    m = load()
    assert m.DAY_RENAMES == {"2019-03-27": {"VXX": "VXXB"}}
    for date in m.DAYS:
        uni = yaml.safe_load((ROOT / "configs" / "top50" / f"{date}.yaml").read_text(encoding="utf-8"))["universe"]
        if date == "2019-03-27":
            assert "VXXB" in uni["symbols"] and "VXX" not in uni["symbols"]
            assert uni["ticker_map"] == {"VXXB": "VXX"}
        else:
            assert "VXX" in uni["symbols"] and "VXXB" not in uni["symbols"]
            assert not uni.get("ticker_map")
    notes = yaml.safe_load((ROOT / "configs" / "top50" / "2019-01-30.yaml").read_text(encoding="utf-8"))[
        "universe"]["exclusion_notes"]
    assert list(notes) == ["VXX"] and "raw file was deleted before the mapping decision" in notes["VXX"]


def test_universe_keys_insert_only_what_is_given_and_refuse_quotes():
    m = load()
    text = "universe:\n  archive_parquet: true\n"
    assert m.universe_keys(text, {}) == text
    out = yaml.safe_load(m.universe_keys(text, {"META": "FB"}, retired={"WP": "acquired"},
                                         notes={"VXX": "a reason"}))["universe"]
    assert out == {"ticker_map": {"META": "FB"}, "retired": {"WP": "acquired"},
                   "exclusion_notes": {"VXX": "a reason"}, "archive_parquet": True}
    import pytest
    with pytest.raises(ValueError):
        m.universe_keys(text, {}, notes={"VXX": 'say "no"'})
