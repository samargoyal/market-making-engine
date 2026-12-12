"""Robustness 3: the A-S quoter against three baselines, on the same data.

(outputs/robustness/baselines/)
- (a) join-the-touch: always the best bid and best ask, no inventory skew
  (the cap still pulls a side);
- (b) a random-side placebo: one side at the touch, chosen at random in every
  tau-long clock block (seeds ``robustness.placebo_seeds``). It sits where the
  A-S quoter sits, but its direction carries no information;
- (c) IntensityFill with the A-S quoter: the flow-blind, known-biased reference.
(a) and (b) fill on true queue position, like the headline.

    .venv/Scripts/python scripts/robustness/baselines.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

NAME = "baselines"
TITLE = "Robustness 3: A-S against join-the-touch, a random-side placebo and IntensityFill"
WHAT = ("Here: the A-S headline against three baselines. If adverse selection is a property of "
        "resting at the touch on real order flow, join-the-touch and the placebo must show it "
        "too; IntensityFill cannot (its fills ignore the flow).")


def per_stock(st: C.Stock, cfg: dict) -> dict:
    out = {}
    res, _ = C.run(st)
    out["as"] = C.evaluate(st, res, cfg)
    res, _ = C.run(st, quoter=C.JoinTouchQuoter())
    out["join_touch"] = C.evaluate(st, res, cfg)
    out["placebo"] = []
    for seed in cfg["robustness"]["placebo_seeds"]:
        res, _ = C.run(st, quoter=C.RandomSideQuoter(interval=st.tau, seed=int(seed)))
        out["placebo"].append({**C.evaluate(st, res, cfg), "seed": int(seed)})
    res, _ = C.run(st, fill={"fill_model": "intensity"})
    out["intensity"] = C.evaluate(st, res, cfg)
    del res
    return out


def report(rows: list[dict], cfg: dict) -> list[str]:
    h, sep = C.metric_header()
    queue = [e for r in rows for e in [r["as"], r["join_touch"], *r["placebo"]]]
    lines = [
        f"**Result:** on true queue position (A-S, join-the-touch and every placebo seed) the key "
        f"conclusion {C.tally(queue)}. IntensityFill: {C.tally([r['intensity'] for r in rows])}.",
        "",
    ]
    for group, rs in C.split_groups(rows):
        lines += [f"## {group}", "", f"| stock | quoter | {h} | inventory range (sh) |", f"|---|---|{sep}|---|"]
        for r in rs:
            entries = [("A-S (headline)", r["as"]), ("join the touch", r["join_touch"])]
            entries += [(f"random-side placebo, seed {e['seed']}", e) for e in r["placebo"]]
            entries += [("IntensityFill (biased reference)", r["intensity"])]
            for label, e in entries:
                lines.append(f"| {r['symbol']} | {label} | {C.metric_cells(e)} "
                             f"| {e['inventory_min']:,.0f} to {e['inventory_max']:,.0f} |")
        lines.append("")
    return lines + placebo_misses(rows)


def placebo_misses(rows: list[dict]) -> list[str]:
    """What 'pass' means for the placebo, and why each miss misses."""
    runs = [(r["symbol"], e) for r in rows for e in r["placebo"]]
    pos = sum(1 for _, e in runs if e["adverse"] is not None and e["adverse"] > 0)
    fewer = sum(1 for r in rows for e in r["placebo"] if e["n_fills"] < r["as"]["n_fills"])
    out = ["## The placebo: what a pass means, and the misses", "",
           "A placebo run passes when the key conclusion holds for it, exactly as for A-S: "
           "realized ≤ 0 and the lower end of its adverse-selection interval > 0. The placebo "
           "rests one side at the touch, chosen at random for each tau-long block, so its "
           "direction carries no information. If adverse selection comes from resting at the "
           "touch on real order flow, and not from the A-S skew, the placebo must show it too.",
           "",
           f"Adverse selection is above 0 at the point estimate in {pos} of {len(runs)} placebo "
           f"runs. It fills fewer orders than A-S in {fewer} of {len(runs)} runs, and within a "
           "block all its fills are on one side, so their markouts move together: its "
           "block-bootstrap intervals are wide.", "",
           "| stock | seed | fills (A-S → placebo) | realized ¢ [95% CI] | adverse ¢ [95% CI] | z | "
           "fails because |", "|---|---|---|---|---|---|---|"]
    n = 0
    for r in rows:
        for e in r["placebo"]:
            if e["conclusion_holds"] is False:
                n += 1
                out.append(f"| {r['symbol']} | {e['seed']} | {r['as']['n_fills']:,} → {e['n_fills']:,} | "
                           f"{C.cents(e['realized'])} {C.cents_ci(e.get('realized_ci'))} | "
                           f"{C.cents(e['adverse'])} {C.cents_ci(e.get('adverse_ci'))} | "
                           f"{C.num(e.get('adverse_z'), '.1f')} | {C.miss_reason(e)} |")
    if not n:
        out.append("| none | | | | | | |")
    return out + [""]


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
