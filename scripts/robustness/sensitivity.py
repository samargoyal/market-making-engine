"""Robustness 2: parameter sensitivity of the key conclusion.

Each parameter of the headline run is scaled by each factor in
``robustness.sensitivity_factors`` (x0.5, +50%, x2), one at a time
(outputs/robustness/sensitivity/):
- S, the inventory target (``calibration.skew_spreads_at_half_cap``):
  gamma (and kappa's finite-gamma term) are recalibrated;
- kappa, after calibration (so the quotes move off the median half-spread);
- A, the IntensityFill intensity: it enters IntensityFill only, so these rows
  are the flow-blind reference, not the queue model;
- quote size (shares), the cap held;
- inventory cap (shares), with gamma recalibrated to the new cap (calibration
  scales the skew to half the cap);
- tau, recalibrated at the new horizon (under calibration the quotes should
  not change at all: the table says whether they are bit-identical);
- the markout horizon (evaluation only: the same run).

    .venv/Scripts/python scripts/robustness/sensitivity.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

NAME = "sensitivity"
TITLE = "Robustness 2: parameter sensitivity"
WHAT = ("Here: each parameter scaled by x0.5, +50% and x2, one at a time. The A rows are "
        "IntensityFill, the flow-blind reference: its fills carry no adverse selection by "
        "construction, so the conclusion is expected NOT to hold there.")

PARAMS = ("S", "kappa", "quote_size", "max_inventory", "tau", "markout", "A")
LABELS = {
    "S": "inventory target S (skew spreads at half the cap)",
    "kappa": "kappa (after calibration)",
    "quote_size": "quote size (shares; cap held)",
    "max_inventory": "inventory cap (shares; gamma recalibrated)",
    "tau": "tau (recalibrated)",
    "markout": "markout horizon (same run)",
    "A": "A (IntensityFill reference only)",
}


def per_stock(st: C.Stock, cfg: dict) -> dict:
    factors = [float(f) for f in cfg["robustness"]["sensitivity_factors"]]
    horizon = float(cfg["eval"]["markout_horizon"])
    out = {"base": None, "variants": {p: [] for p in PARAMS}}
    base, _ = C.run(st)
    out["base"] = C.evaluate(st, base, cfg)
    cap, qs = st.sizing["max_inventory"], st.sizing["quote_size"]
    s0 = float(cfg["calibration"]["skew_spreads_at_half_cap"])

    def add(param: str, f: float, value, results, note=None, **kw):
        e = C.evaluate(st, results, cfg, **kw)
        e.update({"factor": f, "value": value})
        if note is not None:
            e["note"] = note
        out["variants"][param].append(e)

    for f in factors:
        _, c = C.calibrated(cfg, st.df, st.tau, cap, s0 * f)
        res, _ = C.run(st, c=c)
        add("S", f, s0 * f, res)

        c = copy.deepcopy(st.cfg)
        c["quoter"]["kappa"] = st.cfg["quoter"]["kappa"] * f
        res, _ = C.run(st, c=c)
        add("kappa", f, c["quoter"]["kappa"], res)

        size = max(1, int(round(qs * f)))
        if size <= cap:
            res, _ = C.run(st, sim={"quote_size": float(size)})
            add("quote_size", f, size, res, sizing={"quote_size": size})

        new_cap = max(qs, int(round(cap * f)))
        _, c = C.calibrated(cfg, st.df, st.tau, new_cap)
        res, _ = C.run(st, c=c, sim={"max_inventory": new_cap})
        add("max_inventory", f, new_cap, res, sizing={"max_inventory": new_cap})

        _, c = C.calibrated(cfg, st.df, st.tau * f, cap)
        res, _ = C.run(st, c=c)
        add("tau", f, st.tau * f, res, note="quotes bit-identical" if C.ru._same_run(base, res)
            else "quotes differ")

        add("markout", f, horizon * f, base, horizon=horizon * f)
        del res

    ref, _ = C.run(st, fill={"fill_model": "intensity"})
    out["intensity_base"] = C.evaluate(st, ref, cfg)
    for f in factors:
        c = copy.deepcopy(st.cfg)
        c["fill"]["intensity_A"] = st.cfg["fill"]["intensity_A"] * f
        res, _ = C.run(st, fill={"fill_model": "intensity"}, c=c)
        add("A", f, c["fill"]["intensity_A"], res)
    del base, ref
    return out


def _cell(e: dict) -> str:
    mark = {True: "✓", False: "✗", None: "–"}[e["conclusion_holds"]]
    return f"{mark} {C.cents(e['realized'])} / {C.num(e['adverse_z'], '.1f')}"


def misses(rows: list[dict]) -> list[str]:
    """Every queue-model run where the conclusion fails, and why."""
    out = ["## Why each miss misses", "",
           "Queue-model runs only (the A rows are expected to miss). The rule: realized ≤ 0 and "
           "the lower end of the adverse-selection interval > 0.", "",
           "| stock | run | fills (headline → run) | realized ¢ [95% CI] | adverse ¢ [95% CI] | "
           "net PnL $ [95% CI] (bps of notional) | fails because |",
           "|---|---|---|---|---|---|---|"]
    n = 0
    for r in rows:
        for p in PARAMS:
            if p == "A":
                continue
            for e in r["variants"][p]:
                if e["conclusion_holds"] is False:
                    n += 1
                    out.append(
                        f"| {r['symbol']} | {p} × {e['factor']:g} | {r['base']['n_fills']:,} → "
                        f"{e['n_fills']:,} | {C.cents(e['realized'])} {C.cents_ci(e.get('realized_ci'))} | "
                        f"{C.cents(e['adverse'])} {C.cents_ci(e.get('adverse_ci'))} | {C.pnl_cell(e)} | "
                        f"{C.miss_reason(e)} |")
    if not n:
        out.append("| none | | | | | | |")
    return out + [""]


def wider_quotes(rows: list[dict]) -> list[str]:
    """kappa x 0.5 on every stock: the quotes sit a full median spread off
    the mid instead of a half, so they rest behind the touch."""
    out = ["## Wider quotes: kappa × 0.5 on every stock", "",
           "Halving kappa doubles the half-spread the quoter targets, so the quotes mostly rest "
           "a tick or more behind the touch and fill far less often.", "",
           "| stock | fills (headline → ×0.5) | realized ¢ headline | realized ¢ ×0.5 [95% CI] | "
           "net PnL headline (bps) | net PnL ×0.5 [95% CI] (bps) |",
           "|---|---|---|---|---|---|"]
    pos = sig = 0
    for r in rows:
        e = {v["factor"]: v for v in r["variants"]["kappa"]}.get(0.5)
        if e is None:
            continue
        b = r["base"]
        if e["realized"] is not None and e["realized"] > 0:
            pos += 1
            lo = (e.get("realized_ci") or [None])[0]
            sig += lo is not None and lo > 0
        out.append(f"| {r['symbol']} | {b['n_fills']:,} → {e['n_fills']:,} | {C.cents(b['realized'])} | "
                   f"{C.cents(e['realized'])} {C.cents_ci(e.get('realized_ci'))} | "
                   f"{C.num(b['pnl_net'], ',.0f')} ({C.num(b.get('pnl_bps_of_notional'), '+.2f')}) | "
                   f"{C.pnl_cell(e)} |")
    out += ["", f"With wider quotes our realized half-spread turns positive on {pos} of {len(rows)} "
            f"stocks, significantly (interval above 0) on {sig}.", ""]
    return out


def report(rows: list[dict], cfg: dict) -> list[str]:
    factors = [float(f) for f in cfg["robustness"]["sensitivity_factors"]]
    queue_evals = [r["base"] for r in rows] + [e for r in rows for p in PARAMS if p != "A"
                                               for e in r["variants"][p]]
    ref_evals = [e for r in rows for e in r["variants"]["A"]]
    lines = [
        f"**Result:** over the queue-model runs (the headline and every variation but A), the key "
        f"conclusion {C.tally(queue_evals)}. IntensityFill (the A rows): {C.tally(ref_evals)}, as "
        "expected of a flow-blind model.",
        "",
        "Each cell: ✓/✗ for the conclusion, then our realized half-spread (¢) / the z of our "
        "adverse selection (block bootstrap).",
        "",
    ]
    for p in PARAMS:
        lines += [f"## {LABELS[p]}", "",
                  "| stock | headline | " + " | ".join(f"× {f:g}" for f in factors) + " |",
                  "|---|---|" + "---|" * len(factors)]
        for r in rows:
            base = r["intensity_base"] if p == "A" else r["base"]
            by_f = {e["factor"]: e for e in r["variants"][p]}
            cells = [_cell(by_f[f]) if f in by_f else "n/a" for f in factors]
            lines.append(f"| {r['symbol']} | {_cell(base)} | " + " | ".join(cells) + " |")
        if p == "tau":
            notes = sorted({e.get("note", "") for r in rows for e in r["variants"]["tau"]})
            lines += ["", "Quotes across tau: " + "; ".join(notes) + "."]
        lines.append("")
    lines += misses(rows) + wider_quotes(rows)
    h, sep = C.metric_header()
    lines += ["## Detail", "", f"| stock | parameter | value | {h} |", f"|---|---|---|{sep}|"]
    for r in rows:
        lines.append(f"| {r['symbol']} | headline | | {C.metric_cells(r['base'])} |")
        for p in PARAMS:
            for e in r["variants"][p]:
                v = e["value"]
                lines.append(f"| {r['symbol']} | {p} × {e['factor']:g} | {v:.4g} | {C.metric_cells(e)} |")
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
