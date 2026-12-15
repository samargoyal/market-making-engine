"""scripts/prereg_timeline.py: the checks and the table, on a fake git (no repo history needed)."""
import importlib.util
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def T():
    spec = importlib.util.spec_from_file_location("prereg_timeline", REPO_ROOT / "scripts" / "prereg_timeline.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# a linear history s1 -> r1 -> s2 -> r2; s1 and s2 change docs/02, r1 does not
ORDER = ["s1", "r1", "s2", "r2"]
FILES = {"s1": ["docs/02-architecture.md"], "r1": ["outputs/x.md"], "s2": ["docs/02-architecture.md", "a.py"],
         "r2": ["outputs/y.md"]}


def fake_git(*args):
    if args[0] == "log":
        rev = args[-1]
        return f"{rev}abc\t2026-12-1{ORDER.index(rev)} 10:00\n"
    if args[0] == "show":
        return "\n".join(FILES[args[-1]]) + "\n"
    if args[0] == "merge-base":
        a, b = args[-2], args[-1]
        if ORDER.index(a) <= ORDER.index(b):
            return ""
        raise subprocess.CalledProcessError(1, "git")
    raise AssertionError(args)


def test_the_checks_pass_on_a_good_entry_and_pending_results(T):
    rows, failures = T.check((("A", ("s1",), ("r1",), "note"), ("B", ("s2",), (None,), "")), run=fake_git)
    assert failures == []
    assert rows[0]["specs"][0]["short"] == "s1abc" and rows[0]["results"][0]["date"] == "2026-12-11 10:00"
    text = "\n".join(T.report(rows, failures))
    assert "| A | `s1abc` 2026-12-10 10:00 | `r1abc` 2026-12-11 10:00 | note |" in text
    assert "| B | `s2abc` 2026-12-12 10:00 | pending |  |" in text and "(all pass)" in text


def test_a_spec_after_its_results_or_outside_docs02_fails(T):
    rows, failures = T.check((("late", ("s2",), ("r1",), ""), ("not a spec", ("r1",), ("r2",), "")), run=fake_git)
    assert any("s2abc is not before results commit r1abc" in f for f in failures)
    assert any("r1abc does not change docs/02-architecture.md" in f for f in failures)
    text = "\n".join(T.report(rows, failures))
    assert "**Failed checks:**" in text and "2 FAIL" in text


def test_the_declared_entries_are_well_formed(T):
    for item, specs, results, note in T.ENTRIES:
        assert item and specs and results and isinstance(note, str)
        assert all(isinstance(s, str) and len(s) >= 7 for s in specs)
        assert all(r is None or (isinstance(r, str) and len(r) >= 7) for r in results)
