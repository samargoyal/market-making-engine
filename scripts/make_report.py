"""Fill the generated blocks of README.md and outputs/robustness/report.md.

The prose of both files is written by hand. Every NUMBER in them sits inside a
generated block:

    <!-- AUTO:name -->
    ... replaced on every run ...
    <!-- /AUTO:name -->

This script rebuilds each block from the saved results (it runs no backtest):
- ``outputs/robustness/universe/results.json`` (scripts/robustness/universe_report.py):
  the top-50 days, per block of days;
- ``outputs/robustness/<test>/summary.md`` and ``results.json``: the seven tests
  on the 13-stock headline basket (2019-07-30).
Blocks whose results do not exist yet say so ("pending").

    .venv/Scripts/python scripts/make_report.py [--check]
``--check`` exits 1 if a file would change (the generated blocks are stale).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ROB = REPO_ROOT / "outputs" / "robustness"
TARGETS = (REPO_ROOT / "README.md", ROB / "report.md")
TESTS = ("bootstrap", "sensitivity", "baselines", "realism", "time_of_day", "queue_mode", "out_of_sample")
TEST_NAMES = {
    "bootstrap": "Block-bootstrap intervals",
    "sensitivity": "Parameter sensitivity (×0.5, +50%, ×2)",
    "baselines": "Baselines (join-the-touch, random placebo)",
    "realism": "Latency, requotes, post-only, hidden fills, fees",
    "time_of_day": "Time of day (and first/last 15 min trimmed)",
    "queue_mode": "Queue position: order ids vs proportional",
    "out_of_sample": "Out of sample (2019-07-30 parameters on 2019-08-30)",
}
MAIN = "2019-20 main venue"
SELECTION = "Selection check: the day's own top 50"
RECENT = "Recent era (December 2025)"
PATTERN = re.compile(r"(<!-- AUTO:(?P<name>[a-z_0-9]+) -->\n)(?P<body>.*?)(<!-- /AUTO:(?P=name) -->)",
                     re.S)


# --- reading saved results ----------------------------------------------------

def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def section(path: Path, heading: str) -> list[str]:
    """The lines of a generated summary from ``heading`` (exact line) to the
    next heading of the same or a higher level; [] if absent."""
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    try:
        i = lines.index(heading)
    except ValueError:
        return []
    level = len(heading) - len(heading.lstrip("#"))
    out = []
    for line in lines[i + 1:]:
        m = re.match(r"^(#+) ", line)
        if m and len(m.group(1)) <= level:
            break
        out.append(line)
    while out and not out[-1].strip():
        out.pop()
    while out and not out[0].strip():
        out.pop(0)
    return out


def result_line(test: str) -> str | None:
    path = ROB / test / "summary.md"
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("**Result:**"):
            return line[len("**Result:**"):].strip()
    return None


def _f(x, spec: str) -> str:
    return "n/a" if x is None or not math.isfinite(x) else format(x, spec)


def _mci(s: dict, spec: str = "+.2f") -> str:
    if not s or not s.get("n"):
        return "n/a"
    lo, hi = s["ci"]
    return f"{_f(s['mean'], spec)} [{_f(lo, spec)}, {_f(hi, spec)}]"


# --- the generated blocks -----------------------------------------------------

def _universe():
    return _json(ROB / "universe" / "results.json") or {}


def _days_in(block: dict) -> tuple[list[str], int]:
    days = block.get("days", [])
    return [d["date"] for d in days if d.get("has_results")], len(days)


def block_headline(u: dict) -> list[str]:
    b = u.get(MAIN)
    if not b or not b.get("rows"):
        return ["_Pending: no top-50 day has results yet._"]
    ran, total = _days_in(b)
    g = b["groups"].get("all but the stress case", {})
    st = b["groups"].get("stress case (BYND)", {})
    lines = [f"Nasdaq main venue, the fixed top-50 list, {len(ran)} of {total} sample days "
             f"({', '.join(ran)}): **{g.get('stock_days', 0)} stock-days** of "
             f"{g.get('stocks', 0)} stocks, plus the BYND stress case reported apart.", "",
             "| | all stocks but BYND |", "|---|---|",
             f"| key conclusion holds (per stock-day) | {g['holds']} of {g['evaluated']} |",
             f"| inconclusive (an interval includes 0) | {g['inconclusive']} |",
             f"| contradicted (significantly against) | {g['contradicted']} |",
             f"| adverse selection > 0 (point estimate) | {g['adverse_positive']} of {g['stock_days']} |",
             f"| realized half-spread, bps of price | {_mci(g['realized_bps'])} |",
             f"| adverse selection / effective half-spread | {_mci(g['adverse_over_half_spread'])} |",
             f"| net PnL, bps of traded notional | {_mci(g['pnl_bps_of_notional'])} |",
             f"| stock-days with realized or net PnL significantly > 0 | "
             f"{g['realized_positive_significant']} / {g['pnl_positive_significant']} |"]
    if st:
        lines += ["", f"BYND (stress case): the conclusion holds on {st['holds']} of {st['evaluated']} days."]
    lines += ["", "Means across stock-days, with 95% intervals from a cluster bootstrap over stocks "
              "(2000 replicates, seed 0). Per stock-day, 'holds' means realized ≤ 0 and the lower end "
              "of the adverse-selection interval (that day's own block bootstrap) above 0."]
    return lines


def block_intensity(u: dict) -> list[str]:
    """The same stock-days under IntensityFill (a fill whenever a market order
    reaches our price, as if first in line) against the queue model."""
    b = u.get(MAIN)
    rows = [r for r in (b or {}).get("rows", []) if not r["stress"] and r.get("intensity")]
    if not rows:
        return ["_Pending._"]

    def med(vals):
        vals = [v for v in vals if v is not None and math.isfinite(v)]
        return statistics.median(vals) if vals else math.nan

    q_fills = [r["n_fills"] for r in rows]
    i_rows = [r["intensity"] for r in rows]
    return ["| same stock-days (all but BYND) | queue model (true queue position) | IntensityFill (flow-blind) |",
            "|---|---|---|",
            f"| stock-days | {len(rows)} | {len(rows)} |",
            f"| key conclusion holds | {sum(1 for r in rows if r['conclusion_holds'])} | "
            f"{sum(1 for r in i_rows if r['conclusion_holds'])} |",
            f"| net PnL > 0 | {sum(1 for r in rows if (r['pnl_net'] or 0) > 0)} | "
            f"{sum(1 for r in i_rows if (r['pnl_net'] or 0) > 0)} |",
            f"| median fills per stock-day | {_f(med(q_fills), ',.0f')} | "
            f"{_f(med([r['n_fills'] for r in i_rows]), ',.0f')} |",
            f"| median adverse selection / half-spread | {_f(med([r['adverse_over_half_spread'] for r in rows]), '.2f')} | "
            f"{_f(med([r['adverse_over_half_spread'] for r in i_rows]), '.2f')} |",
            f"| median net PnL, bps of traded notional | {_f(med([r['pnl_bps_of_notional'] for r in rows]), '+.2f')} | "
            f"{_f(med([r['pnl_bps_of_notional'] for r in i_rows]), '+.2f')} |"]


def block_groups(u: dict, name: str = MAIN) -> list[str]:
    b = u.get(name)
    if not b or not b.get("rows"):
        return ["_Pending._"]
    out = ["| group | stock-days (stocks) | holds | inconclusive | contradicted | realized (bps of price) | "
           "adverse / half-spread | net PnL (bps of notional) | join-the-touch holds | placebo holds | "
           "time-of-day windows hold |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for g, s in b["groups"].items():
        out.append(f"| {g} | {s['stock_days']} ({s['stocks']}) | {s['holds']} / {s['evaluated']} | "
                   f"{s['inconclusive']} | {s['contradicted']} | {_mci(s['realized_bps'])} | "
                   f"{_mci(s['adverse_over_half_spread'])} | {_mci(s['pnl_bps_of_notional'])} | "
                   f"{s['join_touch_holds'][0]} / {s['join_touch_holds'][1]} | "
                   f"{s['placebo_holds'][0]} / {s['placebo_holds'][1]} | "
                   f"{s['time_of_day_holds'][0]} / {s['time_of_day_holds'][1]} |")
    return out


def _from_universe_summary(heading: str, block: str = MAIN, prefix: bool = False) -> list[str]:
    """A section of one block in universe/summary.md (``prefix``: the first
    heading starting with ``heading``, e.g. one that carries a day count)."""
    path = ROB / "universe" / "summary.md"
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    try:
        start = lines.index(f"## Block: {block}")
    except ValueError:
        return []
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    tmp = lines[start:end]
    hits = [k for k, x in enumerate(tmp) if x == heading or (prefix and x.startswith(heading))]
    if not hits:
        return []
    i = hits[0]
    out = []
    for line in tmp[i + 1:]:
        if line.startswith("### "):
            break
        out.append(line)
    if not [x for x in out if x.strip()]:
        return []
    head = [f"**{tmp[i].lstrip('#').strip()}**", ""] if prefix else []
    return head + _trim(out)


def _trim(lines: list[str]) -> list[str]:
    while lines and not lines[0].strip():
        lines = lines[1:]
    while lines and not lines[-1].strip():
        lines = lines[:-1]
    return lines


def block_robustness13() -> list[str]:
    rows = [(t, result_line(t)) for t in TESTS]
    if not any(r for _, r in rows):
        return ["_Pending._"]
    out = ["| test | result (13 stocks, 2019-07-30) | details |", "|---|---|---|"]
    for t, r in rows:
        out.append(f"| {TEST_NAMES[t]} | {r or 'pending'} | `outputs/robustness/{t}/summary.md` |")
    return out


def block_selection(u: dict) -> list[str]:
    b = u.get(SELECTION)
    if not b or not b.get("rows"):
        return ["_Pending: runs once the 2019-03-27 file is downloaded and scanned._"]
    main = u.get(MAIN, {})
    own_days, _ = _days_in(b)
    out = ["| list | day | stock-days | holds | inconclusive | contradicted | realized (bps) | "
           "adverse / half-spread | net PnL (bps) |", "|---|---|---|---|---|---|---|---|---|"]
    for day in own_days:
        for label, blk in (("fixed top 50 (chosen on 2019-07-30)", main), ("that day's own top 50", b)):
            rows = [r for r in blk.get("rows", []) if r["date"] == day and not r["stress"]]
            if not rows:
                out.append(f"| {label} | {day} | pending | | | | | | |")
                continue
            sys.path.insert(0, str(REPO_ROOT / "scripts" / "robustness"))
            import universe_report as U  # noqa: E402
            s = U.group_stats(rows)
            out.append(f"| {label} | {day} | {s['stock_days']} | {s['holds']} / {s['evaluated']} | "
                       f"{s['inconclusive']} | {s['contradicted']} | {_mci(s['realized_bps'])} | "
                       f"{_mci(s['adverse_over_half_spread'])} | {_mci(s['pnl_bps_of_notional'])} |")
    own = {r["symbol"] for r in b["rows"]}
    fixed = {r["symbol"] for r in main.get("rows", []) if r["date"] in own_days}
    out += ["", f"Names in that day's own top 50 but not in the fixed list: {len(own - fixed)}."]
    return out


def block_recent(u: dict) -> list[str]:
    b = u.get(RECENT)
    if not b or not b.get("rows"):
        return ["_Not run._"]
    n = len({r["date"] for r in b["rows"]})
    return [f"**Preliminary ({n} day{'s' if n != 1 else ''}).** Never pooled with 2019–20.", ""] \
        + block_groups(u, RECENT)


def block_lifted(path: Path, heading: str) -> list[str]:
    lines = section(path, heading)
    return lines or ["_Pending._"]


def blocks() -> dict[str, list[str]]:
    u = _universe()
    return {
        "headline": block_headline(u),
        "groups": block_groups(u),
        "intensity": block_intensity(u),
        "per_day": _from_universe_summary("### Per day") or ["_Pending._"],
        "not_confirmed": _from_universe_summary("### Stock-days where the conclusion is not confirmed")
        or ["_Pending._"],
        "excluded": _from_universe_summary("### Excluded stock-days") or ["_Pending._"],
        "selection": block_selection(u),
        "recent": block_recent(u),
        "robustness13": block_robustness13(),
        "realism_direction": _realism_direction(),
        "wider_quotes": block_lifted(ROB / "sensitivity" / "summary.md",
                                     "## Wider quotes: kappa × 0.5 on every stock"),
        "sensitivity_misses": block_lifted(ROB / "sensitivity" / "summary.md", "## Why each miss misses"),
        "placebo": block_lifted(ROB / "baselines" / "summary.md",
                                "## The placebo: what a pass means, and the misses"),
        "stage4_13": block_stage4_13(),
        "stage4_universe": _from_universe_summary("### Stage 4: toxicity-aware quoting, ON − OFF")
        or ["_Pending._"],
        "stage5_power_13": block_lead(ROB / "signal_power" / "summary.md", "**Pre-registered in docs/02"),
        "stage5_power_universe": _from_universe_summary(
            "### Stage 5, step 1: the microprice signal's predictive power") or ["_Pending._"],
        "stage5_13": block_lead(ROB / "microprice" / "summary.md", "**Primary spec (pre-registered"),
        "stage5_universe": _from_universe_summary("### Stage 5: the microprice skew") or ["_Pending._"],
        "stage5_queue": _from_universe_summary("### Stage 5 diagnostic: the queue position of our fills")
        or ["_Pending._"],
        "stage6_universe": _from_universe_summary("### Stage 6: walk-forward") or ["_Pending._"],
        "stage7_universe": _from_universe_summary("### Stage 7: the unwind cost") or ["_Pending._"],
        "as1_paper": block_as1_paper(),
        "as1_real": _from_universe_summary("### AS-1: the paper's assumptions on real data") or ["_Pending._"],
        "as2_world": block_as2_world(),
        "as2_basket": block_as_basket("as_exact"),
        "as3_basket": block_as_basket("as_finite"),
        "informedness_reading": block_informedness_reading(),
        "informedness_groups": block_informedness_groups(),
        "informedness_per_stock_day": block_informedness_per_stock_day(),
        "qprio_design": block_qprio_design(),
        "stage8_design": block_stage8(ROB / "stage8_design" / "summary.md"),
        "stage6_december": _from_universe_summary("### Stage 6: walk-forward", RECENT) or ["_Pending._"],
        "stage7_december": _from_universe_summary("### Stage 7: the unwind cost", RECENT) or ["_Pending._"],
        "qprio_december": _from_universe_summary("### Queue-priority-aware quoting", RECENT, prefix=True)
        or ["_Pending._"],
        "stage8_december": block_stage8(ROB / "stage8_december" / "summary.md"),
        "bh_family": block_summary(ROB / "december_family" / "summary.md"),
        **{f"{name}_{part}": block_summary(ROB / f"{name}_{part}" / "summary.md")
           for name in ("stage8a", "stage8b", "taker", "book_rules") for part in ("design", "december")},
        "cem_training": block_summary(ROB / "cem_maker_training" / "summary.md"),
        "cem_december": block_summary(ROB / "cem_maker_december" / "summary.md"),
        "signal_delay": block_summary(REPO_ROOT / "outputs" / "signal_delay" / "summary.md"),
        "stage5_december": block_summary(ROB / "stage5_december_secondary" / "summary.md"),
        "mapping_change": block_lifted(ROB / "mapping_change" / "summary.md", "## The headline numbers"),
        "prereg_timeline": block_lifted(ROB / "prereg_timeline" / "summary.md", "## Timeline"),
    }


QPRIO = ROB / "queue_priority" / "results.json"
QPRIO_KEYS = (("n_fills", "fills", ",.0f"), ("adverse_over_half_spread", "adverse / effective", ".2f"),
              ("realized_bps", "realized (bps)", "+.2f"), ("pnl_bps_of_notional", "net PnL (bps)", "+.2f"),
              ("kept_share", "kept where OFF moved", ".3f"), ("time_at_touch", "time at the touch", ".3f"))


def block_qprio_design() -> list[str]:
    """The queue-priority design runs (2019-07-30 basket): per tick group, the
    stocks' mean of each measure by run, and the mechanics checks."""
    if not QPRIO.is_file():
        return ["_Pending._"]
    rows = json.loads(QPRIO.read_text(encoding="utf-8"))["stocks"]
    out = ["| group | run | " + " | ".join(lbl for _, lbl, _ in QPRIO_KEYS) + " |",
           "|---|---|" + "---|" * len(QPRIO_KEYS)]
    for g, rs in (("large-tick", [r for r in rows if not r["stress"] and r["tick_type"] == "large-tick"]),
                  ("small-tick", [r for r in rows if not r["stress"] and r["tick_type"] != "large-tick"])):
        for run in ("off", "sticky", "placebo"):
            cells = []
            for k, _, spec in QPRIO_KEYS:
                v = [r[run][k] for r in rs if r[run].get(k) is not None]
                cells.append(format(statistics.mean(v), spec) if v and not (k == "kept_share" and run == "off")
                             else "")
            out.append(f"| {g} ({len(rs)} stocks, mean) | {run} | " + " | ".join(cells) + " |")
    check = [x for x in (ROB / "queue_priority" / "summary.md").read_text(encoding="utf-8").splitlines()
             if x.startswith("**Mechanics checks:**")]
    return out + [""] + check + ["", "Per stock: `outputs/robustness/queue_priority/summary.md`."]


def block_stage8(path: Path) -> list[str]:
    """A Stage 8 pool: step 1, the pass rule, the paired comparisons, the
    mechanics checks."""
    if not path.is_file():
        return ["_Pending._"]
    out = []
    for heading in ("## Step 1: does sign(beta_prior · x) predict the mid?",
                    "## Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)",
                    "## Stage 8 − OFF and Stage 8 − placebo (paired per stock-day; cluster bootstrap over stocks)",
                    "## Mechanics checks"):
        body = section(path, heading)
        if body:
            out += [f"**{heading.lstrip('#').strip()}**", ""] + body + [""]
    rel = path.relative_to(REPO_ROOT).as_posix()
    return _trim(out) + ["", f"Full tables: `{rel}`."] if out else ["_Pending._"]


def block_summary(path: Path) -> list[str]:
    """A whole generated summary below its title, its headings demoted two
    levels to sit under the report's own section; pending until it exists."""
    if not path.is_file():
        return ["_Pending._"]
    lines = path.read_text(encoding="utf-8").splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    lines = _trim(lines)
    if not lines:
        return ["_Pending._"]
    rel = path.relative_to(REPO_ROOT).as_posix()
    return _demote(lines, 2) + ["", f"Full tables: `{rel}`."]


AS_PAPER = ROB / "as_paper" / "summary.md"


def _demote(lines: list[str], by: int = 1) -> list[str]:
    """Headings ``by`` levels down, to sit under the report's own headings."""
    return ["#" * by + x if re.match(r"^#+ ", x) else x for x in lines]


def block_as1_paper() -> list[str]:
    """AS-1's table against the paper's (the inventory distributions stay in the summary)."""
    lines = section(AS_PAPER, "## AS-1: our engine in the paper's own world")
    if not lines:
        return ["_Pending._"]
    cut = next((i for i, x in enumerate(lines) if x.startswith("Final inventory distribution")), len(lines))
    return _trim(lines[:cut]) + ["", "The final-inventory distributions: `outputs/robustness/as_paper/summary.md`."]


def block_as2_world() -> list[str]:
    lines = section(AS_PAPER, "## AS-2 (simulated half): exact quotes with an inventory limit against our "
                              "closed form")
    return _demote(lines, 2) or ["_Pending._"]


def _pair(a: dict, b: dict, key: str, spec: str) -> str:
    return f"{_f(a.get(key), spec)} / {_f(b.get(key), spec)}"


def _as3_hours(rows: list[dict]) -> list[str]:
    """AS-3 pooled by hour over the non-stress stocks: fills summed, and the
    median finite ÷ infinite inventory std (unitless, so it pools)."""
    hours: dict[tuple, dict] = {}
    for r in rows:
        if r["stress"]:
            continue
        fin = {tuple(h["span"]): h for h in r["finite"]["hours"]}
        for h in r["infinite"]["hours"]:
            f = fin.get(tuple(h["span"]))
            if f is None:
                continue
            d = hours.setdefault(tuple(h["span"]), {"inf": 0, "fin": 0, "std": [], "pnl": []})
            d["inf"] += h["n_fills"]
            d["fin"] += f["n_fills"]
            if h.get("inventory_std") and f.get("inventory_std") is not None:
                d["std"].append(f["inventory_std"] / h["inventory_std"])
            if h.get("pnl_bps_of_notional") is not None and f.get("pnl_bps_of_notional") is not None:
                d["pnl"].append(f["pnl_bps_of_notional"] - h["pnl_bps_of_notional"])

    def hhmm(sec):
        return f"{int(sec // 3600):d}:{int(sec % 3600 // 60):02d}"

    def med(v, spec):
        v = [x for x in v if x is not None and math.isfinite(x)]
        return _f(statistics.median(v), spec) if v else "n/a"
    out = ["By hour, pooled over the non-stress stocks (fills summed; the other two columns are medians "
           "over stocks):", "",
           "| hour (ET) | fills, infinite | fills, finite | inventory std, finite ÷ "
           "infinite | Δ net PnL, finite − infinite (bps of notional) |", "|---|---|---|---|---|"]
    for span in sorted(hours):
        d = hours[span]
        out.append(f"| {hhmm(span[0])}-{hhmm(span[1])} | {d['inf']:,} | {d['fin']:,} | {med(d['std'], '.2f')} | "
                   f"{med(d['pnl'], '+.2f')} |")
    return out


def block_as_basket(name: str) -> list[str]:
    """AS-2's basket half (as_exact) or AS-3 (as_finite): the pre-declared
    reading, then one compact row per stock."""
    saved = _json(ROB / name / "results.json")
    lead = lead_section(ROB / name / "summary.md", "**Reading (fixed in docs/02):**")
    if not saved or not lead:
        return ["_Pending._"]
    rows = saved["stocks"]
    tick = {r["symbol"]: ("stress" if r["stress"] else r["tick_type"]) for r in rows}
    if name == "as_exact":
        a, b = "approx", "exact"
        out = ["| stock | tick | posted quotes differ | fills (closed form / exact) | adverse / effective | "
               "net PnL, bps of notional | inventory std, share of cap |", "|---|---|---|---|---|---|---|"]
        for r in rows:
            d = r["decisions"]
            out.append(f"| {r['symbol']} | {tick[r['symbol']]} | {100 * d['share_differ']:.1f}% | "
                       f"{r[a]['n_fills']:,} / {r[b]['n_fills']:,} | "
                       f"{_pair(r[a], r[b], 'adverse_over_half_spread', '.2f')} | "
                       f"{_pair(r[a], r[b], 'pnl_bps_of_notional', '+.2f')} | "
                       f"{_pair(r[a], r[b], 'inventory_std_of_cap', '.3f')} |")
    else:
        a, b = "infinite", "finite"
        out = ["| stock | tick | fills (infinite / finite) | adverse / effective | net PnL, bps of notional | "
               "inventory std, share of cap | |q_T| notional ($) |", "|---|---|---|---|---|---|---|"]
        for r in rows:
            out.append(f"| {r['symbol']} | {tick[r['symbol']]} | {r[a]['n_fills']:,} / {r[b]['n_fills']:,} | "
                       f"{_pair(r[a], r[b], 'adverse_over_half_spread', '.2f')} | "
                       f"{_pair(r[a], r[b], 'pnl_bps_of_notional', '+.2f')} | "
                       f"{_pair(r[a], r[b], 'inventory_std_of_cap', '.3f')} | "
                       f"{_pair(r[a], r[b], 'abs_q_T_notional', ',.0f')} |")
        out += [""] + _as3_hours(rows)
    rel = (ROB / name / "summary.md").relative_to(REPO_ROOT).as_posix()
    return lead + [""] + out + ["", f"Per stock, with inventory half-lives and the exact inputs: `{rel}`."]


INFORMEDNESS = REPO_ROOT / "outputs" / "informedness" / "summary.md"


def block_informedness_reading() -> list[str]:
    """The informedness map's scope paragraph and its pre-declared reading (raw and BH)."""
    lead = lead_section(INFORMEDNESS, "Pre-registered in docs/02 before any run")
    reading = section(INFORMEDNESS, "## Reading (fixed in docs/02)")
    return lead + [""] + reading if lead and reading else ["_Pending._"]


def block_informedness_groups() -> list[str]:
    """Per tick group: every market order's markout, and the trade types ranked."""
    if not INFORMEDNESS.is_file():
        return ["_Pending._"]
    lines = INFORMEDNESS.read_text(encoding="utf-8").splitlines()
    out = []
    for x in lines:
        m = re.match(r"^## (.+)$", x)
        if not m or m.group(1).startswith(("Reading", "Per stock-day")):
            continue
        body = section(INFORMEDNESS, x)
        keep = [y for y in body if y.startswith(("All market orders:", "Trade types ranked"))]
        head = body[0] if body else ""
        out += [f"**{m.group(1)}.** {head}", ""] + [f"- {y}" for y in keep] + [""]
    out.append("Every bucket at 1, 5 and 60 s, with volume-weighted means: `outputs/informedness/summary.md`.")
    return out if len(out) > 1 else ["_Pending._"]


def block_informedness_per_stock_day() -> list[str]:
    return section(INFORMEDNESS, "## Per stock-day: Kyle's lambda and PIN") or ["_Pending._"]


def lead_section(path: Path, prefix: str) -> list[str]:
    """From the first line starting with ``prefix`` up to the next heading."""
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.startswith(prefix):
            out = [line]
            for x in lines[i + 1:]:
                if x.startswith("#"):
                    break
                out.append(x)
            return _trim(out)
    return []


def block_stage4_13() -> list[str]:
    path = ROB / "toxicity" / "summary.md"
    out = lead_section(path, "**Primary spec (pre-registered")
    return out + ["", "Per stock: `outputs/robustness/toxicity/summary.md`."] if out else ["_Pending._"]


def block_lead(path: Path, prefix: str) -> list[str]:
    """A 13-stock summary's lead section, or Pending."""
    out = lead_section(path, prefix)
    rel = path.relative_to(REPO_ROOT).as_posix() if out else ""
    return out + ["", f"Per stock: `{rel}`."] if out else ["_Pending._"]


def _realism_direction() -> list[str]:
    path = ROB / "realism" / "summary.md"
    if not path.is_file():
        return ["_Pending._"]
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.startswith("**Which way each option moves the result**"):
            out = [line]
            for x in lines[i + 1:]:
                if x.startswith("#"):
                    break
                out.append(x)
            return _trim(out)
    return ["_Pending._"]


# --- filling the files --------------------------------------------------------

def fill(text: str, generated: dict[str, list[str]]) -> str:
    """Replace the body of every AUTO block whose name is known; unknown names
    raise (a typo would otherwise leave a stale block)."""
    def repl(m: re.Match) -> str:
        name = m.group("name")
        if name not in generated:
            raise KeyError(f"unknown generated block {name!r}")
        body = "\n".join(generated[name]).rstrip() + "\n"
        return m.group(1) + body + m.group(4)
    return PATTERN.sub(repl, text)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--check", action="store_true", help="exit 1 if a generated block is stale")
    args = p.parse_args(argv)
    generated = blocks()
    stale = []
    for path in TARGETS:
        if not path.is_file():
            continue
        old = path.read_text(encoding="utf-8")
        new = fill(old, generated)
        if new != old:
            stale.append(path)
            if not args.check:
                path.write_text(new, encoding="utf-8")
    for path in stale:
        print(("stale: " if args.check else "updated: ") + str(path.relative_to(REPO_ROOT)))
    return 1 if (args.check and stale) else 0


if __name__ == "__main__":
    sys.exit(main())
