"""Robustness 1: block-bootstrap confidence intervals, per stock.

Intervals for net PnL, adverse selection and the realized half-spread of the
headline run, from 5-minute clock blocks (outputs/robustness/bootstrap/). It
also compares standard errors of the adverse selection: the old plain i.i.d.
formula (unweighted, the pre-Phase-2 number), a volume-weighted i.i.d. one,
and the block bootstrap at several block lengths.

    .venv/Scripts/python scripts/robustness/bootstrap_ci.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

NAME = "bootstrap"
TITLE = "Robustness 1: block-bootstrap confidence intervals"
WHAT = ("Here: the headline run of every stock, with intervals for its net PnL, adverse "
        "selection and realized half-spread, and the adverse-selection standard error "
        "under four estimators.")


def se_comparison(results, cfg: dict, horizon: float) -> dict:
    rb = cfg["robustness"]
    m = C.fill_markouts(results, horizon)
    w, x = m["volume"], m["effective"] - m["realized"]
    n = len(x)
    xbar = float(w @ x / w.sum())
    out = {
        "iid_unweighted": float(np.std(x, ddof=1) / math.sqrt(n)),  # the pre-Phase-2 formula
        "iid_weighted": float(math.sqrt(np.sum(w**2 * (x - xbar) ** 2)) / w.sum()),
    }
    t0 = float(results["time"].iloc[0])
    for b in rb["se_blocks"]:
        reps = C.block_bootstrap(m["time"], w * x, w, max(float(b), horizon), int(rb["bootstrap_reps"]),
                                 int(rb["bootstrap_seed"]), t0)
        out[f"block_{b:g}s"] = float(np.std(reps, ddof=1))
    return out


def per_stock(st: C.Stock, cfg: dict) -> dict:
    res, _ = C.run(st)
    horizon = float(cfg["eval"]["markout_horizon"])
    e = C.evaluate(st, res, cfg)
    se = se_comparison(res, cfg, horizon)
    del res
    return {"eval": e, "se": se}


def report(rows: list[dict], cfg: dict) -> list[str]:
    rb = cfg["robustness"]
    h, sep = C.metric_header()
    lines = [f"**Result:** the key conclusion {C.tally([r['eval'] for r in rows])}.", ""]
    for group, rs in C.split_groups(rows):
        lines += [f"## {group}", "", f"| stock | {h} |", f"|---|{sep}|"]
        lines += [f"| {r['symbol']} | {C.metric_cells(r['eval'])} |" for r in rs]
        lines.append("")
    blocks = [f"block_{b:g}s" for b in rb["se_blocks"]]
    lines += [
        "## Standard error of the adverse selection, four ways (¢)",
        "",
        "The pre-Phase-2 s.e. was the plain i.i.d. formula on UNWEIGHTED fills, while the "
        "mean is volume-weighted. The weighted i.i.d. s.e. fixes the weights. The block "
        "bootstrap also keeps the correlation inside a block (one sweep's several fills share "
        "a markout). A block s.e. that keeps growing with the block length would mean "
        "correlation longer than the block.",
        "",
        "| stock | old: i.i.d. unweighted | i.i.d. weighted | " + " | ".join(
            f"block {b:g} s" for b in rb["se_blocks"]) + " | block 300 s / old |",
        "|---|---|---|" + "---|" * len(blocks) + "---|",
    ]
    for r in rows:
        se = r["se"]
        old, new = se.get("iid_unweighted"), se.get("block_300s")
        ratio = new / old if old and new is not None else math.nan
        lines.append(f"| {r['symbol']} | {C.num(old, '.3f', 100)} | {C.num(se['iid_weighted'], '.3f', 100)} | "
                     + " | ".join(C.num(se[b], ".3f", 100) for b in blocks) + f" | {C.num(ratio, '.2f')} |")
    lines += [
        "",
        "PnL intervals resample the per-step equity changes in the same clock blocks; the exit "
        "cost on the final inventory is added to every replicate.",
    ]
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
