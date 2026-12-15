"""scripts/robustness/mapping_change.py: old-against-new lookups in generated summaries."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

OLD = """# Phase 3
## Block: 2019-20 main venue

Stock-days run: 386; excluded: 14 (listed below).

| group | stock-days (stocks) | net PnL (bps) |
|---|---|---|
| large-tick | 183 (31) | -1.54 [-2.37, -0.94] |
| all but the stress case | 380 (49) | -1.69 [-2.13, -1.32] |

### Stage 7: the unwind cost

The record's linear charge equals |q_T| × mid_T × 1 bp on 386 of 386 stock-days.

## Block: Recent era (December 2025)

| group | stock-days (stocks) | net PnL (bps) |
|---|---|---|
| all but the stress case | 41 (41) | -2.00 [-3.00, -1.00] |
"""
NEW = (OLD.replace("386; excluded: 14", "387; excluded: 13").replace("380 (49) | -1.69", "381 (49) | -1.70")
       .replace("386 of 386", "387 of 387"))


@pytest.fixture(scope="module")
def M():
    spec = importlib.util.spec_from_file_location("mapping_change",
                                                  ROOT / "scripts" / "robustness" / "mapping_change.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_section_is_the_2019_20_block_only(M):
    lines = M.section(OLD, M.BLOCK)
    assert lines[0] == M.BLOCK and not any("December" in s for s in lines)
    assert M.section(OLD, None) == OLD.splitlines() and M.section(OLD, "## Block: none") == []


def test_table_and_line_lookups(M):
    lines = M.section(OLD, M.BLOCK)
    assert M.lookup(lines, "Block: 2019-20", (M.ALL,), "net PnL (bps)") == "-1.69 [-2.13, -1.32]"
    assert M.lookup(lines, "Block: 2019-20", (M.ALL,), None) == "380 (49)"
    assert M.lookup(lines, "Block: 2019-20", ("small-tick",), "net PnL (bps)") is None
    assert M.line_lookup(lines, "Block: 2019-20", r"Stock-days run: (\d+; excluded: \d+)") == "386; excluded: 14"
    assert M.line_lookup(lines, "Stage 7", r"on (\d+ of \d+) stock-days") == "386 of 386"
    # a line lookup stops at the next heading of its level
    assert M.line_lookup(lines, "Stage 7", r"Stock-days run: (\d+)") is None


def test_every_changed_line_is_listed_under_its_heading(M):
    old, new = M.section(OLD, M.BLOCK), M.section(NEW, M.BLOCK)
    diffs = M.changed_lines(old, new)
    assert [h for h, _, _ in diffs] == ["Block: 2019-20 main venue", "Block: 2019-20 main venue",
                                        "Stage 7: the unwind cost"]
    assert diffs[1][1] == ["| all but the stress case | 380 (49) | -1.69 [-2.13, -1.32] |"]
    assert diffs[1][2] == ["| all but the stress case | 381 (49) | -1.70 [-2.13, -1.32] |"]
    assert M.changed_lines(old, old) == []


def test_the_report_marks_what_changed(M):
    src = {s: M.section(OLD, M.BLOCK) for s in M.SOURCES}
    out = M.report("abc1234", src, {s: M.section(NEW, M.BLOCK) for s in M.SOURCES})
    row = next(s for s in out if s.startswith("| stock-days run; excluded |"))
    assert row == "| stock-days run; excluded | 386; excluded: 14 | 387; excluded: 13 **(changed)** |"
    row = next(s for s in out if s.startswith("| net PnL (bps of traded notional) |"))
    assert "n/a" in row  # this fixture has no such column: shown as n/a, never guessed
    assert "`abc1234`" in out[2]
