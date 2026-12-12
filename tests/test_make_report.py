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
