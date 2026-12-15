"""Old against new: the 2019-20 numbers that moved when VXXB was mapped to
VXX on 2019-03-27 (a rename of the same note; docs/02, user decision
2026-12-15, taken from the record, not from results).

    .venv/Scripts/python -X utf8 scripts/robustness/mapping_change.py --old REV

Reads each summary as committed at git revision REV (before the mapping) and
as it is on disk now, and writes outputs/robustness/mapping_change/summary.md:
the headline numbers the report quotes, old → new, then every line of the
summaries that changed. Nothing typed in by hand.
"""
from __future__ import annotations

import argparse
import difflib
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT = REPO_ROOT / "outputs" / "robustness" / "mapping_change"
BLOCK = "## Block: 2019-20 main venue"
ALL = "all but the stress case"

# (what, summary path, section start or None for the whole file)
SOURCES = {
    "universe": ("universe summary, 2019-20 block", "outputs/robustness/universe/summary.md", BLOCK),
    "informedness": ("informedness map", "outputs/informedness/summary.md", None),
    "stage8": ("Stage 8 design data", "outputs/robustness/stage8_design/summary.md", None),
}

# The numbers the report and CLAUDE.md quote: (label, source, heading
# substring, leading cells of the row, column header).
HEADLINE = [
    ("stock-days run; excluded", "universe", "Block: 2019-20", None, r"Stock-days run: (\d+; excluded: \d+)"),
    ("stock-days (stocks), all but the stress case", "universe", "Block: 2019-20", (ALL,), "stock-days (stocks)"),
    ("key conclusion holds", "universe", "Block: 2019-20", (ALL,), "conclusion holds"),
    ("realized half-spread (bps)", "universe", "Block: 2019-20", (ALL,), "realized half-spread (bps of price)"),
    ("adverse selection / effective half-spread", "universe", "Block: 2019-20", (ALL,),
     "adverse selection / effective half-spread"),
    ("net PnL (bps of traded notional)", "universe", "Block: 2019-20", (ALL,), "net PnL (bps of traded notional)"),
    ("Stage 4: Δ realized (bps), primary", "universe", "Stage 4", (ALL, "primary spec (both sides)"),
     "Δ realized half-spread (bps of price)"),
    ("Stage 4: Δ net PnL (bps), primary", "universe", "Stage 4", (ALL, "primary spec (both sides)"),
     "Δ net PnL (bps of traded notional)"),
    ("Stage 4: timed − random, Δ adverse / effective", "universe", "Stage 4",
     (ALL, "timed (primary) − random timing (control)"), "Δ adverse selection / effective half-spread"),
    ("Stage 5: signal − placebo, fills", "universe", "Stage 5: the microprice skew",
     (ALL, "signal − placebo (the key comparison)"), "fills base → run"),
    ("Stage 5: signal − placebo, Δ adverse / effective", "universe", "Stage 5: the microprice skew",
     (ALL, "signal − placebo (the key comparison)"), "Δ adverse selection / effective half-spread"),
    ("Stage 5: signal − placebo, Δ realized (bps)", "universe", "Stage 5: the microprice skew",
     (ALL, "signal − placebo (the key comparison)"), "Δ realized half-spread (bps of price)"),
    ("Stage 6: out-of-sample stock-days (stocks)", "universe", "Stage 6", (ALL, "out-of-sample (previous day)"),
     None),
    ("Stage 6: OOS − IS, Δ realized (bps)", "universe", "Stage 6", (ALL, "out-of-sample (previous day)"),
     "Δ realized half-spread (bps of price)"),
    ("Stage 6: OOS − IS, Δ adverse / effective", "universe", "Stage 6", (ALL, "out-of-sample (previous day)"),
     "Δ adverse selection / effective half-spread"),
    ("Stage 6: OOS − IS, Δ net PnL (bps)", "universe", "Stage 6", (ALL, "out-of-sample (previous day)"),
     "Δ net PnL (bps of traded notional)"),
    ("Stage 6: conclusion holds, in → out of sample", "universe", "Stage 6", (ALL, "out-of-sample (previous day)"),
     "conclusion holds in → out"),
    ("Stage 6: small-tick OOS − IS, Δ adverse / effective", "universe", "Stage 6",
     ("small-tick", "out-of-sample (previous day)"), "Δ adverse selection / effective half-spread"),
    ("Stage 7: stock-days (stocks)", "universe", "Stage 7", (ALL,), "stock-days (stocks)"),
    ("Stage 7: linear charge matches its record", "universe", "Stage 7", None,
     r"linear charge equals .* on (\d+ of \d+) stock-days"),
    ("Stage 7: median final inventory ($)", "universe", "Stage 7", (ALL,), "median final inventory ($)"),
    ("Stage 7: Δ net PnL, square-root law Y = 1 (bps)", "universe", "Stage 7", (ALL,),
     "Δ net, square-root law, Y = 1 (primary) (bps)"),
    ("Stage 7: Δ net PnL, propagator (bps)", "universe", "Stage 7", (ALL,), "Δ net, propagator (bps)"),
    ("informedness: stock-days", "informedness", "The informedness map", None,
     r"universe on 8 days .*?: (\d+) stock-days"),
    ("informedness: comparisons surviving BH (of 20)", "informedness", "Reading", None, r"over all 20: (\d+) survive"),
    ("informedness: large-tick market orders, 60 s (bps)", "informedness", "large-tick", None,
     r"All market orders: .*60 s ([+-][\d.]+ \[[^\]]+\])"),
    ("informedness: small-tick market orders, 60 s (bps)", "informedness", "small-tick", None,
     r"All market orders: .*60 s ([+-][\d.]+ \[[^\]]+\])"),
    ("informedness: large-tick, VPIN ≥ 90% − < 50% (bps)", "informedness", "Reading",
     ("large-tick", "vpin:≥ 90% − < 50%"), "Δ 60 s markout (bps) [95% CI]"),
    ("informedness: Kyle's lambda vs our adverse (bps), rho", "informedness", "Per stock-day",
     (ALL, "lambda vs adverse_bps"), "rho [95% CI]"),
    ("informedness: Kyle's lambda vs our adverse / effective, rho", "informedness", "Per stock-day",
     (ALL, "lambda vs adverse_over_effective"), "rho [95% CI]"),
    ("Stage 8 step 1: 5 s hit rate", "stage8", "Step 1", ("5",), "hit rate"),
    ("Stage 8 step 1: 5 s placebo hit rate", "stage8", "Step 1", ("5",), "placebo hit rate"),
    ("Stage 8 step 1: 5 s hit − placebo", "stage8", "Step 1", ("5",), "hit − placebo"),
]


def git_text(rev: str, path: str) -> str:
    return subprocess.run(["git", "show", f"{rev}:{path}"], cwd=REPO_ROOT, check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout


def section(text: str, start: str | None) -> list[str]:
    """The lines of ``text`` from ``start`` to the next top-level block (the whole text without one)."""
    lines = text.splitlines()
    if start is None:
        return lines
    i = next((k for k, s in enumerate(lines) if s.startswith(start)), None)
    if i is None:
        return []
    j = next((k for k in range(i + 1, len(lines)) if lines[k].startswith("## Block:")), len(lines))
    return lines[i:j]


def cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def tables(lines: list[str]) -> list[tuple[str, list[str], list[list[str]]]]:
    """(heading, header cells, rows) of every markdown table, under its nearest heading."""
    out, heading, k = [], "", 0
    while k < len(lines):
        s = lines[k]
        if s.startswith("#"):
            heading = s.lstrip("#").strip()
        if s.startswith("|") and k + 1 < len(lines) and set(lines[k + 1].replace("|", "").strip()) <= set("-: "):
            head, rows, k = cells(s), [], k + 2
            while k < len(lines) and lines[k].startswith("|"):
                rows.append(cells(lines[k]))
                k += 1
            out.append((heading, head, rows))
            continue
        k += 1
    return out


def lookup(lines: list[str], heading: str, lead: tuple[str, ...], column: str | None) -> str | None:
    """The cell under ``column`` (None: the first cell after the leading ones)
    of the first row starting with ``lead``, in a table under a heading
    containing ``heading``."""
    for h, head, rows in tables(lines):
        if heading not in h:
            continue
        for r in rows:
            if tuple(r[:len(lead)]) != lead:
                continue
            if column is None:
                return r[len(lead)] if len(r) > len(lead) else None
            if column in head:
                return r[head.index(column)]
    return None


def line_lookup(lines: list[str], heading: str, pattern: str) -> str | None:
    """Group 1 of ``pattern``'s first match in the lines under the first
    heading containing ``heading`` (up to the next heading of its level or higher)."""
    start = next((k for k, s in enumerate(lines) if s.startswith("#") and heading in s), None)
    if start is None:
        return None
    level = len(lines[start]) - len(lines[start].lstrip("#"))
    for s in lines[start + 1:]:
        if s.startswith("#") and len(s) - len(s.lstrip("#")) <= level:
            break
        m = re.search(pattern, s)
        if m:
            return m.group(1)
    return None


def changed_lines(old: list[str], new: list[str]) -> list[tuple[str, list[str], list[str]]]:
    """(nearest heading, old lines, new lines) of every changed run of lines."""
    out = []
    sm = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        heading = next((s.lstrip("#").strip() for s in reversed(new[:j1]) if s.startswith("#")), "")
        out.append((heading, old[i1:i2], new[j1:j2]))
    return out


def report(rev: str, old: dict[str, list[str]], new: dict[str, list[str]]) -> list[str]:
    lines = [
        "# The VXXB → VXX mapping on 2019-03-27: old against new",
        "",
        "VXXB took the VXX ticker on 2019-05-02: the same Series B note, so under the ticker-map rule "
        "(docs/02, renames of the same security only) it is mapped to the list's VXX on 2019-03-27. "
        "Decided 2026-12-15 from the record, not from results. VXXB was converted from that day's "
        "raw file and run through the same checks, then added to every per-day test, Stage 6 "
        "(VXX now has a training day for 2019-07-30, and its expanding window gains 2019-03-27), "
        "Stage 8 step 1 and the informedness map. On 2019-01-30 VXX stays excluded: VXXB was not "
        "checked, because the raw file had been deleted before the mapping decision. "
        f"Old: the summaries committed at `{rev}`; new: after the reruns. Generated by "
        "`scripts/robustness/mapping_change.py`; nothing typed in by hand.",
        "",
        "## The headline numbers",
        "",
        "| number | old | new |",
        "|---|---|---|",
    ]
    for label, src, heading, lead, column in HEADLINE:
        if lead is None:  # a number in a line of text: ``column`` is a regex
            a, b = line_lookup(old[src], heading, column), line_lookup(new[src], heading, column)
        else:
            a, b = lookup(old[src], heading, lead, column), lookup(new[src], heading, lead, column)
        mark = "" if a == b else " **(changed)**"
        lines.append(f"| {label} | {a if a is not None else 'n/a'} | {b if b is not None else 'n/a'}{mark} |")
    lines += ["", "## Every changed line", ""]
    for src, (what, _, _) in SOURCES.items():
        diffs = changed_lines(old[src], new[src])
        lines += [f"### {what}: {len(diffs)} changed run{'s' if len(diffs) != 1 else ''}", ""]
        for heading, a, b in diffs:
            lines += [f"Under *{heading or '(top)'}*:", "", "```diff"]
            lines += [f"- {s}" for s in a] + [f"+ {s}" for s in b]
            lines += ["```", ""]
    return lines


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--old", required=True, help="git revision with the summaries before the mapping")
    args = p.parse_args(argv)
    old, new = {}, {}
    for src, (_, path, start) in SOURCES.items():
        old[src] = section(git_text(args.old, path), start)
        new[src] = section((REPO_ROOT / path).read_text(encoding="utf-8"), start)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.md").write_text("\n".join(report(args.old, old, new)) + "\n", encoding="utf-8")
    print(f"wrote {OUT / 'summary.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
