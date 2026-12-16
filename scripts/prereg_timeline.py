"""The pre-registration timeline (report appendix): for each pre-registered
stage or test, the commits that fixed its spec in docs/02 and the commits that
first recorded its results, with their dates, read from git.

The commit list below is declared by hand. Everything else comes from git,
and two checks run on it:
- every spec commit changes docs/02-architecture.md;
- every spec commit is an ancestor of every results commit of its row.
Git shows when a spec and a result were COMMITTED. It cannot show when a run
happened; the report says so.

    .venv/Scripts/python -X utf8 scripts/prereg_timeline.py

Writes outputs/robustness/prereg_timeline/summary.md (exit 1 if a check fails).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT = REPO_ROOT / "outputs" / "robustness" / "prereg_timeline" / "summary.md"
SPEC_DOC = "docs/02-architecture.md"

# (item, spec commits, results commits, note). A results entry of None is pending.
ENTRIES = (
    ("Stage 4: toxicity-aware quoting (primary, one-sided variant, grid)", ("3b6e819",), ("b5f8ddd",),
     "first results: the basket and 239 stock-days; later days added as they were converted"),
    ("Stage 4: random-timing control (added after the Stage 4 results, labelled post-hoc)", ("ed29e35",),
     ("508782a",), ""),
    ("Stage 5: microprice skew (step 1 predictive power, step 2 trading ablation)", ("ed29e35", "9c9242b"),
     ("ee88657", "58ecabb"), "9c9242b: presence shares and fill counts added at approval; results: step 1, "
     "then step 2"),
    ("Stage 5 diagnostic: queue position of our fills (after the Stage 5 results; descriptive)", ("a43299f",),
     ("25c2e07",), ""),
    ("Stage 6: walk-forward", ("be84180", "3e905ed", "5427276"), ("29f2654", "eeba520"),
     "3e905ed: stocks with no previous calibration; 5427276: 2020-01-30 released as a test day; results: "
     "6 test days, then the 7th"),
    ("Stage 7: square-root-law and propagator unwind cost", ("0727eee", "795d39b", "706ba14"),
     ("f3274a1", "eeba520"), "795d39b: approval; 706ba14: clarifications; results: 7 days, then 8"),
    ("A–S paper checks AS-1 to AS-3", ("706ba14", "9129fb8"), ("cb27e5f",),
     "9129fb8: the paper's parameter list quoted"),
    ("Informedness map (descriptive)", ("83cae5d", "9129fb8"), ("eeba520",),
     "9129fb8: Benjamini–Hochberg added; e7b3a84 added a post-hoc PIN check after a first run had stopped "
     "part-way"),
    ("Queue-priority-aware quoting (evaluated on December 2025 only)", ("0727eee", "795d39b"), ("7b0ce03",),
     "design data on 2019 (bc709e7) checks the mechanics only; first December results: 2025-12-08"),
    ("Stage 8: profitability attempt (evaluated on December 2025 only)", ("c4b0b62", "795d39b"), ("7b0ce03",),
     "design data on 2019–20 (aafaef0) checks the mechanics only; first December results: 2025-12-08"),
    ("December 2025 block (preliminary)", ("0727eee", "795d39b"), ("7b0ce03",),
     "first results: 2025-12-08; later days added as they are converted"),
    ("Data rule: VXXB mapped to VXX on 2019-03-27", ("29ff692", "9891e34"), ("f8b3fd4",),
     "29ff692: the rule (VXXB first not mapped); 9891e34: the mapping decision, before any rerun"),
    ("Stage 5 signal delay (after the Stage 5 results; descriptive)", ("8ef631e", "2d3935e"), ("4b73949",),
     "2d3935e: approval; the share moved during the delay shown as its own table (reported only)"),
    ("December strategy tests: one Benjamini–Hochberg correction over every December pass comparison",
     ("64978d6",), (None,),
     "before any December result; covers queue priority, Stage 8 and each new December strategy; "
     "computed once at the freeze (end of 2026-12-18)"),
    ("Stage 8a: order-flow imbalance (OFI) as the fair value (evaluated on December 2025 only)", ("143578e",),
     (None,), "code 399d6f9; design data on 2019–20 checks the mechanics only"),
    ("Stage 8b: Hawkes and book-shock stay-out (evaluated on December 2025 only)", ("db8a2c1",), (None,),
     "code 622b2ea; design data on 2019–20 checks the mechanics only"),
    ("Taker on extreme imbalance, a separate strategy (evaluated on December 2025 only)", ("3d3752a",), (None,),
     "code 7dc5433; not market making"),
    ("Imbalance-timed cancels and joining newly formed levels (evaluated on December 2025 only)", ("3d3752a",),
     (None,), "our exploratory data against both, stated in the spec before any run"),
    ("Cross-entropy policy-search maker, not deep RL (trained on 2019–20; evaluated on December 2025 only)",
     ("d1546e6",), (None,), "code 87216bf; the learned policy is committed before any December run"),
)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True,
                          check=True).stdout


def commit_info(rev: str, run=git) -> dict:
    """Short hash, date (author date; equal to the committer date throughout
    this history) and the files the commit changes."""
    head = run("log", "-1", "--date=format:%Y-%m-%d %H:%M", "--format=%h%x09%ad", rev).strip()
    short, date = head.split("\t")
    files = [x for x in run("show", "--name-only", "--format=", rev).splitlines() if x.strip()]
    return {"rev": rev, "short": short, "date": date, "files": files}


def is_ancestor(a: str, b: str, run=git) -> bool:
    try:
        run("merge-base", "--is-ancestor", a, b)
        return True
    except subprocess.CalledProcessError:
        return False


def check(entries=ENTRIES, run=git) -> tuple[list[dict], list[str]]:
    """Each entry with its commits resolved, and the failed checks."""
    rows, failures = [], []
    for item, specs, results, note in entries:
        si = [commit_info(s, run) for s in specs]
        ri = [commit_info(r, run) if r else None for r in results]
        for s in si:
            if SPEC_DOC not in s["files"]:
                failures.append(f"{item}: spec commit {s['short']} does not change {SPEC_DOC}")
            for r in ri:
                if r and not is_ancestor(s["rev"], r["rev"], run):
                    failures.append(f"{item}: spec commit {s['short']} is not before results commit {r['short']}")
        rows.append({"item": item, "specs": si, "results": ri, "note": note})
    return rows, failures


def _cell(infos) -> str:
    return "; ".join("pending" if c is None else f"`{c['short']}` {c['date']}" for c in infos)


def report(rows: list[dict], failures: list[str]) -> list[str]:
    lines = [
        "# Pre-registration timeline", "",
        "Generated by `scripts/prereg_timeline.py` from git. The commit list is declared in the script; the "
        "hashes, dates and checks come from git.", "",
        "## Timeline", "",
        "For each pre-registered stage or test: the commits that fixed its spec in docs/02, and the commits "
        "that first recorded its results. Dates are commit times in 2026, UTC+05:30. Checked: every spec "
        "commit changes docs/02, and every spec commit comes before every results commit of its row "
        f"({'all pass' if not failures else f'{len(failures)} FAIL'}). Git shows when a spec and a result were "
        "committed, not when a run happened. Stages 0–3 and the first robustness tests are in the first "
        "commit of the published history (`a775b61`, 2026-12-13 01:46), whose earlier history was squashed, "
        "so they have no row here.", "",
        "| stage or test | spec commits | results commits | note |", "|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['item']} | {_cell(r['specs'])} | {_cell(r['results'])} | {r['note']} |")
    if failures:
        lines += ["", "**Failed checks:**", ""] + [f"- {f}" for f in failures]
    return lines


def main() -> int:
    rows, failures = check()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(report(rows, failures)) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(REPO_ROOT).as_posix()}")
    for f in failures:
        print("FAIL:", f)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
