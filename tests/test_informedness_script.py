"""scripts/informedness.py end to end on fixture stock-days (no real data)."""
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from mm_engine import impact, informedness as inf

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def day(tmp_path_factory):
    from test_run_universe import load_script, universe_config, write_symbol

    ru = load_script()
    tmp = tmp_path_factory.mktemp("informed")
    lobster_dir = tmp / "lobster"
    for symbol, seed in (("AAA", 4), ("SPY", 5), ("QQQ", 6)):
        write_symbol(lobster_dir, symbol, seed=seed)
    cfg, _ = universe_config(tmp, lobster_dir, ["AAA", "SPY", "QQQ"])
    (tmp / "out").mkdir()
    for symbol in ("AAA", "SPY", "QQQ"):
        rec = ru.worker(symbol, cfg, tmp / "out")
        assert rec["status"] == "ok", rec.get("skip_reason")
        (tmp / "out" / f"{symbol}.json").write_text(json.dumps(ru._jsonable(rec)))
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("informedness_script", REPO_ROOT / "scripts" / "informedness.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, cfg, tmp


def test_a_stock_day_counts_every_order_once(day):
    mod, cfg, _ = day
    frames = {}
    for s in ("SPY", "QQQ"):
        df, _ = mod.load_day_frame(cfg, s)
        frames[s] = (df["time"].to_numpy(dtype=float), df["mid"].to_numpy(dtype=float))
    r = mod.stock_day(cfg, "AAA", False, frames)
    df, visible = mod.load_day_frame(cfg, "AAA")
    signs, _, sizes = impact.trades_from_frame(df["time"].to_numpy(), df["mid"].to_numpy(),
                                               df["mo_buy_vol"].to_numpy(), df["mo_sell_vol"].to_numpy())
    assert r["n_orders"] == signs.size > 0
    j1 = 0  # the 1 s horizon: nearly every order has a markout
    for cut, stats in r["cuts"].items():
        known = sum(n[j1] for n in stats["n"])
        if cut == "index":  # orders whose index move is unknown (the first seconds) are in no bucket
            assert known <= r["all"]["n"][0][j1]
        else:
            assert known == r["all"]["n"][0][j1]
    assert r["index_inputs"] == ["SPY", "QQQ"] and 0 < r["index_known_share"] <= 1
    assert mod.index_inputs("SPY", frames) == [frames["QQQ"]] and mod.index_inputs("QQQ", frames) == [frames["SPY"]]
    assert 0.0 <= r["hidden_volume_share"] < 1.0
    assert np.isfinite(r["lambda"]["slope"]) and r["lambda"]["n"] > 0
    assert len(r["pin_counts"]["B"]) == 26
    assert r["maker"]["adverse_over_effective"] is not None


def test_run_day_aggregate_and_report(day, monkeypatch):
    mod, cfg, tmp = day
    monkeypatch.setattr(mod, "OUT", tmp / "informedness")
    monkeypatch.setattr(mod, "load_config", lambda path: cfg)
    path = mod.run_day(str(cfg["universe"]["date"]))
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert [r["symbol"] for r in saved["stocks"]] == ["AAA", "SPY", "QQQ"] and saved["index_available"] == ["QQQ", "SPY"]
    rows = saved["stocks"]
    res = mod.aggregate(rows)
    n_cmp = sum(len(inf.CUTS[c]) - 1 - len(inf.NOT_COMPARED.get(c, ())) for c in inf.REFERENCE)
    assert n_cmp == 10  # per tick group, as docs/02 counts them
    assert res["n_comparisons"] == n_cmp * len({mod.group_of(r) for r in rows} & set(mod.GROUPS))
    assert len(res["reading"]) == res["n_comparisons"]
    text = "\n".join(mod.report(res, [saved["date"]]))
    assert "Benjamini–Hochberg" in text and "No quoting rule may use any of this" in text
    assert mod.run_day(str(cfg["universe"]["date"])) == path  # a finished day is not redone


def test_a_renamed_ticker_is_clustered_under_its_fixed_list_name(day):
    """universe.ticker_map: the row's symbol is the fixed-list name (one
    stock across days in the cluster bootstrap), with the day's ticker."""
    mod, cfg, _ = day
    frames = {}
    for s in ("SPY", "QQQ"):
        df, _ = mod.load_day_frame(cfg, s)
        frames[s] = (df["time"].to_numpy(dtype=float), df["mid"].to_numpy(dtype=float))
    renamed = {**cfg, "universe": {**cfg["universe"], "ticker_map": {"AAA": "BBB"}}}
    r = mod.stock_day(renamed, "AAA", False, frames)
    assert r["symbol"] == "BBB" and r["ticker"] == "AAA"
    assert mod.stock_day(cfg, "AAA", False, frames)["symbol"] == "AAA"
