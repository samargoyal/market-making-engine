"""scripts/make_report.py: the generated blocks of README.md and report.md."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def M():
    spec = importlib.util.spec_from_file_location("make_report", ROOT / "scripts" / "make_report.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_fill_replaces_only_the_block_bodies_and_is_idempotent(M):
    text = "prose 1\n<!-- AUTO:a -->\nold\n<!-- /AUTO:a -->\nprose 2\n<!-- AUTO:b -->\n<!-- /AUTO:b -->\n"
    gen = {"a": ["| x |", "| 1 |"], "b": ["two"]}
    out = M.fill(text, gen)
    assert out == ("prose 1\n<!-- AUTO:a -->\n| x |\n| 1 |\n<!-- /AUTO:a -->\nprose 2\n"
                   "<!-- AUTO:b -->\ntwo\n<!-- /AUTO:b -->\n")
    assert M.fill(out, gen) == out


def test_fill_refuses_an_unknown_block(M):
    with pytest.raises(KeyError):
        M.fill("<!-- AUTO:nope -->\n<!-- /AUTO:nope -->\n", {})


def test_section_stops_at_the_next_heading_of_the_same_level(M, tmp_path):
    p = tmp_path / "s.md"
    p.write_text("# T\n\n## A\n\nline 1\n### sub\nline 2\n\n## B\nline 3\n", encoding="utf-8")
    assert M.section(p, "## A") == ["line 1", "### sub", "line 2"]
    assert M.section(p, "## missing") == []


def test_every_block_in_the_targets_is_generated(M):
    names = set(M.blocks())
    for path in M.TARGETS:
        found = set(M.PATTERN.findall(path.read_text(encoding="utf-8")) and
                    [m.group("name") for m in M.PATTERN.finditer(path.read_text(encoding="utf-8"))])
        assert found <= names, (path, found - names)


def test_demote_moves_only_headings(M):
    assert M._demote(["## A", "text #1", "### B"], 2) == ["#### A", "text #1", "##### B"]


def test_as3_hours_pool_the_non_stress_stocks(M):
    def stock(sym, stress, inf_fills, fin_fills, inf_std, fin_std, inf_pnl, fin_pnl):
        hour = {"span": [34200.0, 37800.0]}
        return {"symbol": sym, "stress": stress,
                "infinite": {"hours": [{**hour, "n_fills": inf_fills, "inventory_std": inf_std,
                                        "pnl_bps_of_notional": inf_pnl}]},
                "finite": {"hours": [{**hour, "n_fills": fin_fills, "inventory_std": fin_std,
                                      "pnl_bps_of_notional": fin_pnl}]}}
    rows = [stock("A", False, 10, 12, 100.0, 50.0, -1.0, -0.5), stock("B", False, 5, 4, 10.0, 10.0, -2.0, -2.0),
            stock("Z", True, 999, 0, 1.0, 9.0, 0.0, 9.0)]
    out = M._as3_hours(rows)
    # fills summed over A and B; inventory std ratio median of 0.5 and 1.0; Δ PnL median of +0.5 and 0
    assert out[-1] == "| 9:30-10:30 | 15 | 16 | 0.75 | +0.25 |"


def test_universe_summary_section_by_prefix_keeps_its_heading(M, tmp_path, monkeypatch):
    (tmp_path / "universe").mkdir()
    (tmp_path / "universe" / "summary.md").write_text(
        "## Block: A\n\n### Queue-priority (preliminary (1 day))\n\nbody A\n\n### Next\n\nx\n"
        "## Block: B\n\n### Queue-priority (preliminary (2 days))\n\nbody B\n", encoding="utf-8")
    monkeypatch.setattr(M, "ROB", tmp_path)
    assert M._from_universe_summary("### Queue-priority", "B", prefix=True) == [
        "**Queue-priority (preliminary (2 days))**", "", "body B"]
    assert M._from_universe_summary("### Queue-priority", "A", prefix=True)[-1] == "body A"
    assert M._from_universe_summary("### Queue-priority", "A") == []  # exact match only by default
