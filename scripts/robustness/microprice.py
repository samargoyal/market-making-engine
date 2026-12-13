"""Stage 5, step 2: the microprice skew's trading ablation
(outputs/<robustness>/microprice/).

What runs is PRE-REGISTERED in docs/02 ("Stage 5 PRIMARY SPEC"), committed
before any result, and never switched on results. Each stock-day, the same
calibration and the same queue fills as the headline (``C.run``):
- ``off``: the headline (Stage 3);
- ``signal``: the primary spec: the reservation price centred on the
  microprice (``sim.use_signal``, ``quoter.signal_coef`` 1);
- ``placebo``: the primary spec fed the signal of the book in effect 10 min
  earlier (``sim.signal_lag``; unskewed for the first 10 min);
- ``threshold``: the pre-declared variant, the signal zeroed while
  ``|imbalance| < 0.5``;
- ``toxicity``: the Stage 4 primary spec alone (for pairing);
- ``signal_toxicity``: both primary specs together;
- where the config has ``robustness.signal_sensitivity`` (the 13-stock
  basket): ``signal_coef`` 0 / 0.5 / 1.5 against OFF, coefficient 1 reusing
  the primary run, and coefficient 0 checked to quote exactly as OFF.

The comparisons, fixed in advance: signal − OFF, placebo − OFF, signal −
placebo (the key one), threshold − OFF, signal + toxicity − toxicity, and
signal + toxicity − OFF; each with paired block-bootstrap intervals (both runs
on the same resampled clock blocks). Also reported, outside the reading:
each side's presence at the touch (at / inside / behind / not quoted) and the
fill counts of both runs next to every adverse-selection number.

    .venv/Scripts/python scripts/robustness/microprice.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
import toxicity as T  # noqa: E402
from mm_engine.attribution import attribute, metrics  # noqa: E402

NAME = "microprice"
TITLE = "Stage 5 ablation: the microprice skew vs OFF, the placebo and toxicity"
WHAT = ("Here: the headline (signal OFF) against the pre-registered primary spec (docs/02: the "
        "reservation price centred on the microprice, coefficient 1), the 10-min lagged placebo, the "
        "pre-declared thresholded variant (|imbalance| >= 0.5), and the signal with and without the "
        "Stage 4 toxicity rule. Measured, not gated. Differences carry paired block-bootstrap "
        "intervals; 'significant' means that interval excludes 0. Fill counts of both runs sit next "
        "to every adverse-selection number.")
RUNS = ("signal", "placebo", "threshold", "toxicity", "signal_toxicity")
COMPARISONS = (  # key, run, base, label
    ("signal_vs_off", "signal", "off", "signal − OFF"),
    ("placebo_vs_off", "placebo", "off", "placebo − OFF"),
    ("signal_vs_placebo", "signal", "placebo", "signal − placebo (the key comparison)"),
    ("threshold_vs_off", "threshold", "off", "thresholded (|I| ≥ 0.5) − OFF"),
    ("signal_toxicity_vs_toxicity", "signal_toxicity", "toxicity", "signal + toxicity − toxicity"),
    ("signal_toxicity_vs_off", "signal_toxicity", "off", "signal + toxicity − OFF"),
)
PRESENCE_RUNS = (("off", "OFF"), ("signal", "signal"), ("placebo", "placebo"), ("threshold", "thresholded"))
SLIM = ("time", "mid", "bid", "ask", "fill_buy", "fill_sell", "equity")
_EPS = 1e-6  # $: a quote within this of the touch is at the touch (ticks are >= $0.0001)


def run_settings(cfg: dict) -> dict[str, dict]:
    """The simulator overrides of each run (docs/02)."""
    s = cfg["robustness"]["signal"]
    signal = {"use_signal": True, "signal_threshold": 0.0, "signal_lag": 0.0}
    tox = T.primary_settings(cfg)
    return {
        "signal": signal,
        "placebo": {**signal, "signal_lag": float(s["placebo_lag"])},
        "threshold": {**signal, "signal_threshold": float(s["variant_threshold"])},
        "toxicity": tox,
        "signal_toxicity": {**tox, **signal},
    }


def coef_grid(cfg: dict) -> list[float]:
    return [float(c) for c in (cfg.get("robustness") or {}).get("signal_sensitivity") or []]


def presence(results, df, start: float) -> dict:
    """Per side, the share of steps from ``start`` on (the open hold over) on
    which our quote is at the touch, inside it, behind it, or not quoted.
    The touch is the step's pre-state book, the one the quote was set on."""
    t = results["time"].to_numpy(dtype=float) >= start
    out = {}
    for side, col, touch, better in (("bid", "bid", "best_bid", 1.0), ("ask", "ask", "best_ask", -1.0)):
        px = results[col].to_numpy(dtype=float)[t]
        tp = df[touch].to_numpy(dtype=float)[t]
        n = len(px)
        quoted = np.isfinite(px)
        gap = better * (px - tp)  # > 0: more aggressive than the touch
        with np.errstate(invalid="ignore"):
            inside = quoted & (gap > _EPS)
            behind = quoted & (gap < -_EPS)
        at = quoted & ~inside & ~behind
        out[side] = {k: float(v.sum() / n) if n else math.nan for k, v in
                     (("at_touch", at), ("inside", inside), ("behind", behind), ("not_quoted", ~quoted))}
    return out


def measure(st: C.Stock, res, cfg: dict) -> dict:
    """``C.evaluate`` plus drawdown, the PnL split, mean |inventory| and presence."""
    e = C.evaluate(st, res, cfg)
    e["max_drawdown"] = metrics(res)["max_drawdown"]
    a = attribute(res, **C.attribution_kwargs(cfg))
    e["spread_capture"], e["inventory_holding_pnl"] = a["spread_capture"], a["inventory_holding_pnl"]
    time = res["time"].to_numpy(dtype=float)
    dt = np.diff(time, append=time[-1])
    q = np.abs(res["q"].to_numpy(dtype=float))
    e["mean_abs_inventory"] = float(q @ dt / dt.sum()) if dt.sum() > 0 else float(q.mean())
    start = float(time[0]) + float(st.sim.get("open_hold") or 0.0)
    e["presence"] = presence(res, st.df, start)
    return e


def pair(base, run, e_base: dict, e_run: dict, cfg: dict) -> dict:
    """run − base: the Stage 4 paired intervals (adverse selection, realized,
    net PnL), plus the changes in adverse selection / effective half-spread,
    the PnL split and mean |inventory|, and both fill counts."""
    d = T.paired_differences(base, run, e_base, e_run, cfg)

    def diff(k):
        a, b = e_run.get(k), e_base.get(k)
        ok = a is not None and b is not None and math.isfinite(a) and math.isfinite(b)
        return a - b if ok else math.nan

    for k in ("adverse_over_half_spread", "pnl_bps_of_notional", "spread_capture", "inventory_holding_pnl",
              "mean_abs_inventory", "max_drawdown"):
        d[k] = diff(k)
    d["fills_base_run"] = [e_base["n_fills"], e_run["n_fills"]]
    return d


def _slim(res):
    return res[list(SLIM)].copy()


def per_stock(st: C.Stock, cfg: dict) -> dict:
    sets = run_settings(cfg)
    off, _ = C.run(st)
    e_off = measure(st, off, cfg)
    ev, frames, comps = {"off": e_off}, {"off": _slim(off)}, {}
    del off

    def go(name):
        res, _ = C.run(st, sim=sets[name])
        ev[name] = measure(st, res, cfg)
        frames[name] = _slim(res)

    def compare(key, run, base):
        comps[key] = pair(frames[base], frames[run], ev[base], ev[run], cfg)

    go("signal")
    compare("signal_vs_off", "signal", "off")
    go("placebo")
    compare("placebo_vs_off", "placebo", "off")
    compare("signal_vs_placebo", "signal", "placebo")
    frames.pop("placebo")
    frames.pop("signal")
    go("threshold")
    compare("threshold_vs_off", "threshold", "off")
    frames.pop("threshold")
    go("toxicity")
    go("signal_toxicity")
    compare("signal_toxicity_vs_toxicity", "signal_toxicity", "toxicity")
    compare("signal_toxicity_vs_off", "signal_toxicity", "off")
    frames.pop("toxicity")
    frames.pop("signal_toxicity")

    primary_coef = float(st.cfg["quoter"]["signal_coef"])
    grid = []
    for coef in coef_grid(cfg):
        if coef == primary_coef:
            grid.append({"coef": coef, "eval": ev["signal"], "diff": comps["signal_vs_off"],
                         "reused": "signal"})
            continue
        c = {**st.cfg, "quoter": {**st.cfg["quoter"], "signal_coef": coef}}
        res, _ = C.run(st, sim=sets["signal"], c=c)
        e = measure(st, res, cfg)
        cell = {"coef": coef, "eval": e, "diff": pair(frames["off"], _slim(res), e_off, e, cfg)}
        if coef == 0.0:  # must quote exactly as OFF (the signal column aside)
            o = frames["off"]
            cell["equals_off"] = bool(all(np.array_equal(o[k].to_numpy(), res[k].to_numpy(), equal_nan=True)
                                          for k in SLIM))
        del res
        grid.append(cell)
    del frames
    return {"settings": {**sets, "signal_coef": primary_coef}, "off": e_off,
            "runs": {k: ev[k] for k in RUNS}, "comparisons": comps, "coef_grid": grid}


# --- the report --------------------------------------------------------------------

def _evals(r: dict) -> dict:
    return {"off": r["off"], **r["runs"]}


def _count(ds: list[dict], key: str) -> str:
    c = [T.sign_of(d[key], d[f"{key}_ci"]) for d in ds]
    return f"{c.count('lower')} / {c.count('higher')}"


def summary_row(label: str, rows: list[dict], key: str, run: str, base: str) -> str:
    ds = [r["comparisons"][key] for r in rows]
    fb = sum(d["fills_base_run"][0] for d in ds)
    fr = sum(d["fills_base_run"][1] for d in ds)
    dd = sum(1 for r in rows if _evals(r)[run]["max_drawdown"] < _evals(r)[base]["max_drawdown"])
    return (f"| {label} | {_count(ds, 'adverse')} | {fb:,} → {fr:,} | {_count(ds, 'realized')} "
            f"| {_count(ds, 'pnl_net')} | {dd} of {len(rows)} "
            f"| {C.tally([_evals(r)[run] for r in rows])} |")


SUMMARY_HEAD = ["| comparison (run − base) | adverse sel. lower / higher | fills base → run (total) "
                "| realized lower / higher | net PnL lower / higher | max drawdown lower | conclusion (run) |",
                "|---|---|---|---|---|---|---|"]


def _pres(p: dict) -> str:
    return " / ".join(f"{p[k]:.1%}" if p[k] is not None and math.isfinite(p[k]) else "n/a"
                      for k in ("at_touch", "inside", "behind", "not_quoted"))


def presence_median(rows: list[dict], run: str, side: str) -> dict:
    return {k: float(np.median([_evals(r)[run]["presence"][side][k] for r in rows]))
            for k in ("at_touch", "inside", "behind", "not_quoted")}


def report(rows: list[dict], cfg: dict) -> list[str]:
    sets = run_settings(cfg)
    base = [r for r in rows if not r["stress"]]
    n = len(base)
    coef = base[0]["settings"]["signal_coef"] if base else math.nan
    lines = [
        f"**Primary spec (pre-registered in docs/02 before any result):** reservation price = mid − "
        f"k·q + {coef:g} × (microprice − mid), the book the quoter sees; then the Stage 3 pipeline "
        f"unchanged. Placebo: the signal lagged {sets['placebo']['signal_lag']:g} s. Pre-declared "
        f"variant: the signal zeroed while |imbalance| < {sets['threshold']['signal_threshold']:g}. "
        "Toxicity = the Stage 4 primary spec.",
        "",
        f"**Result ({n} stocks, stress case apart):** counted per stock ('lower / higher' = the "
        "paired 95% interval excludes 0 that way); fills are totals over the stocks.",
        "",
    ] + SUMMARY_HEAD + [summary_row(label, base, key, run, b) for key, run, b, label in COMPARISONS] + [
        "",
        "**Quoting presence** (reported, not part of the reading): median share of steps after the "
        "open hold on which each side is at the touch / inside it / behind it / not quoted.",
        "",
        "| run | bid: at / inside / behind / not quoted | ask: at / inside / behind / not quoted |",
        "|---|---|---|",
    ]
    for run, label in PRESENCE_RUNS:
        if base:
            lines.append(f"| {label} | {_pres(presence_median(base, run, 'bid'))} "
                         f"| {_pres(presence_median(base, run, 'ask'))} |")
    lines.append("")
    if base and base[0].get("coef_grid"):
        lines += ["## Sensitivity: the signal coefficient (signal alone, against OFF)", "",
                  "Pre-registered (docs/02). Coefficient 1 is the primary run. On a one-tick stock any "
                  "coefficient > 0 gives the same quotes at zero inventory, so the coefficients differ "
                  "mainly on multi-tick spreads; coefficient 0 must quote exactly as OFF.", "",
                  SUMMARY_HEAD[0].replace("| comparison (run − base) |", "| coefficient |")
                  + " quotes exactly as OFF |", SUMMARY_HEAD[1] + "---|"]
        for i, g in enumerate(base[0]["coef_grid"]):
            cells = [r["coef_grid"][i] for r in base]
            ds = [c["diff"] for c in cells]
            fb, fr = sum(d["fills_base_run"][0] for d in ds), sum(d["fills_base_run"][1] for d in ds)
            dd = sum(1 for r, c in zip(base, cells) if c["eval"]["max_drawdown"] < r["off"]["max_drawdown"])
            eq = [c.get("equals_off") for c in cells]
            same = f"{sum(1 for e in eq if e)} of {len(eq)}" if eq[0] is not None else "—"
            lines.append(f"| {g['coef']:g}{' (primary)' if g.get('reused') else ''} | {_count(ds, 'adverse')} "
                         f"| {fb:,} → {fr:,} | {_count(ds, 'realized')} | {_count(ds, 'pnl_net')} "
                         f"| {dd} of {len(base)} | {C.tally([c['eval'] for c in cells])} | {same} |")
        lines.append("")
    h, sep = C.metric_header()
    for group, rs in C.split_groups(rows):
        lines += [f"## {group}", ""]
        for key, run, b, label in COMPARISONS:
            lines += [f"**{label}**", "",
                      "| stock | fills base → run | Δ adverse sel. (¢) [95% CI] | Δ adverse / effective "
                      "| Δ realized (¢) [95% CI] | Δ net PnL [95% CI] | Δ spread capture | Δ inventory PnL "
                      "| max drawdown base → run |",
                      "|---|---|---|---|---|---|---|---|---|"]
            for r in rs:
                d, ev = r["comparisons"][key], _evals(r)
                lines.append(
                    f"| {r['symbol']} | {d['fills_base_run'][0]:,} → {d['fills_base_run'][1]:,} "
                    f"| {C.cents(d['adverse'])} {C.cents_ci(d['adverse_ci'])} "
                    f"| {C.num(d['adverse_over_half_spread'], '+.3f')} "
                    f"| {C.cents(d['realized'])} {C.cents_ci(d['realized_ci'])} "
                    f"| {C.usd(d['pnl_net'])} {C.usd_ci(d['pnl_net_ci'])} "
                    f"| {C.usd(d['spread_capture'])} | {C.usd(d['inventory_holding_pnl'])} "
                    f"| {C.usd(ev[b]['max_drawdown'])} → {C.usd(ev[run]['max_drawdown'])} |")
            lines.append("")
        lines += ["| stock | run | bid: at / inside / behind / not quoted | ask: at / inside / behind / "
                  "not quoted | mean |inventory| |", "|---|---|---|---|---|"]
        for r in rs:
            for run, label in PRESENCE_RUNS:
                e = _evals(r)[run]
                lines.append(f"| {r['symbol']} | {label} | {_pres(e['presence']['bid'])} "
                             f"| {_pres(e['presence']['ask'])} | {C.num(e['mean_abs_inventory'], '.2f')} |")
        lines += ["", f"| stock | run | {h} |", f"|---|---|{sep}|"]
        for r in rs:
            lines.append(f"| {r['symbol']} | OFF (headline) | {C.metric_cells(r['off'])} |")
            for run in RUNS:
                lines.append(f"| {r['symbol']} | {run.replace('_', ' + ')} | {C.metric_cells(r['runs'][run])} |")
        lines.append("")
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
