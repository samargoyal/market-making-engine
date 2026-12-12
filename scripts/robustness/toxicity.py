"""Stage 4 ablation: toxicity-aware quoting vs OFF (outputs/<robustness>/toxicity/).

OFF is the headline (Stage 3, ``sim.use_toxicity: false``). Each ON run is the
same stock-day, the same calibration, the same queue fills, with one change:
toxicity-aware quoting (``adverse_selection.ToxicityEstimator``; the
estimator sees trades up to the step before the quote).

What runs is PRE-REGISTERED in docs/02 ("Stage 4 PRIMARY SPEC"), committed
before any result, and never switched on results:
- ``primary``: the primary spec, from the config's ``sim.toxicity_*`` keys
  with ``toxicity_side: both`` (top 10% of the day so far, half-spread x
  (1 + toxicity), 1,000-value warm-up);
- ``one_sided``: the pre-declared variant, the same with only the side the
  toxic flow hits widened;
- the sensitivity grid ``robustness.toxicity_sensitivity`` (triggers x
  scales), where the config has one (the 13-stock basket). Its cell equal to
  the primary spec reuses the primary run.

Every number is measured, not gated: no direction is required of ON. Per
stock, each run carries its own block-bootstrap intervals, and each ON - OFF
difference carries a PAIRED interval: both runs resampled on the same clock
blocks (``common.paired_bootstrap``). No Sharpe ratio: one day of event-time
PnL has no meaningful one (``attribution.metrics``); max drawdown instead.

    .venv/Scripts/python scripts/robustness/toxicity.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
from mm_engine.attribution import metrics  # noqa: E402

NAME = "toxicity"
TITLE = "Stage 4 ablation: toxicity-aware quoting vs OFF"
WHAT = ("Here: the headline (toxicity OFF) against the pre-registered primary spec (docs/02: widen "
        "both sides by 1 + toxicity while the VPIN-style imbalance of the last 50 trades is in the "
        "day's top 10% so far, after a 1,000-value warm-up), the pre-declared one-sided variant, and "
        "where configured the sensitivity grid. Measured, not gated. Differences are ON − OFF with "
        "paired block-bootstrap intervals (both runs on the same resampled clock blocks); "
        "'significant' means that interval excludes 0.")
VARIANTS = (("primary", "primary spec (both sides)"), ("one_sided", "one-sided (the side being hit)"))


def primary_settings(cfg: dict) -> dict:
    sim = cfg["sim"]
    warm = sim.get("toxicity_min_values")
    return {"use_toxicity": True,
            "toxicity_window": int(sim.get("toxicity_window") or 50),
            "toxicity_trigger": float(sim.get("toxicity_trigger") or 0.9),
            "toxicity_min_values": 1000 if warm is None else int(warm),
            "toxicity_scale": float(sim.get("toxicity_scale") or 1.0),
            "toxicity_side": "both"}


def variant_settings(cfg: dict) -> dict[str, dict]:
    p = primary_settings(cfg)
    return {"primary": p, "one_sided": {**p, "toxicity_side": "hit"}}


def grid_settings(cfg: dict) -> list[dict]:
    g = (cfg.get("robustness") or {}).get("toxicity_sensitivity")
    if not g:
        return []
    p = primary_settings(cfg)
    return [{**p, "toxicity_trigger": float(t), "toxicity_scale": float(s)}
            for t in g["triggers"] for s in g["scales"]]


def warmup_seconds(df, window: int, min_values: int) -> float | None:
    """Clock time from the day's first event to the trade that completes the
    warm-up (``min_values`` values, the first once ``window`` trades exist);
    None if the day never gets there."""
    trades = np.flatnonzero((df["mo_buy_vol"] + df["mo_sell_vol"]).to_numpy() > 0)
    k = window + max(min_values, 1) - 1  # trades needed
    if len(trades) < k:
        return None
    time = df["time"].to_numpy(dtype=float)
    return float(time[trades[k - 1]] - time[0])


def widened_shares(results) -> tuple[float, float]:
    """Share of quoted steps, and of quoted clock time, with any widening. A
    step's clock time runs to the next step's."""
    quoted = (results["bid"].notna() | results["ask"].notna()).to_numpy()
    wide = (results["toxicity"] != 0).to_numpy()
    time = results["time"].to_numpy(dtype=float)
    dt = np.diff(time, append=time[-1])
    steps = float(wide[quoted].mean()) if quoted.any() else math.nan
    clock = float(dt[quoted & wide].sum() / dt[quoted].sum()) if dt[quoted].sum() > 0 else math.nan
    return steps, clock


def paired_differences(off, on, e_off: dict, e_on: dict, cfg: dict) -> dict:
    """ON - OFF for adverse selection, realized half-spread and net PnL, with
    paired block-bootstrap intervals."""
    rb = cfg["robustness"]
    horizon = float(cfg["eval"]["markout_horizon"])
    block = max(float(rb["block_seconds"]), horizon)
    reps, seed, level = int(rb["bootstrap_reps"]), int(rb["bootstrap_seed"]), float(rb["ci_level"])
    time = off["time"].to_numpy(dtype=float)
    t0, t_end = float(time[0]), float(time[-1])
    m_off, m_on = C.fill_markouts(off, horizon), C.fill_markouts(on, horizon)

    def split(m):
        w = m["volume"]
        return [(m["time"], w * (m["effective"] - m["realized"]), w), (m["time"], w * m["realized"], w)]

    def dpnl(res):
        return np.diff(np.concatenate(([0.0], res["equity"].to_numpy(dtype=float))))

    series = split(m_off) + split(m_on) + [(time, dpnl(off), None), (time, dpnl(on), None)]
    a_off, r_off, a_on, r_on, p_off, p_on = C.paired_bootstrap(series, t0, t_end, block, reps, seed)
    extra = (e_on["pnl_net"] - e_on["pnl_gross"]) - (e_off["pnl_net"] - e_off["pnl_gross"])

    def diff(key):
        a, b = e_on[key], e_off[key]
        return a - b if a is not None and b is not None and math.isfinite(a) and math.isfinite(b) else math.nan

    return {
        "adverse": diff("adverse"), "adverse_ci": C.ci_of(a_on - a_off, level),
        "realized": diff("realized"), "realized_ci": C.ci_of(r_on - r_off, level),
        "pnl_net": diff("pnl_net"), "pnl_net_ci": C.ci_of(p_on - p_off + extra, level),
        "fills": e_on["n_fills"] - e_off["n_fills"],
    }


def compare(st: C.Stock, off, e_off: dict, settings: dict, cfg: dict) -> dict:
    on, _ = C.run(st, sim=settings)
    e_on = C.evaluate(st, on, cfg)
    e_on["max_drawdown"] = metrics(on)["max_drawdown"]
    steps, clock = widened_shares(on)
    d = paired_differences(off, on, e_off, e_on, cfg)
    del on
    return {"settings": settings, "eval": e_on, "diff": d,
            "widened_share_steps": steps, "widened_share_time": clock}


def per_stock(st: C.Stock, cfg: dict) -> dict:
    off, _ = C.run(st)
    e_off = C.evaluate(st, off, cfg)
    e_off["max_drawdown"] = metrics(off)["max_drawdown"]
    p = primary_settings(cfg)
    out = {"off": e_off, "variants": {},
           "warmup_seconds": warmup_seconds(st.df, p["toxicity_window"], p["toxicity_min_values"])}
    for name, settings in variant_settings(cfg).items():
        out["variants"][name] = compare(st, off, e_off, settings, cfg)
    out["grid"] = []
    for settings in grid_settings(cfg):
        if settings == p:
            out["grid"].append({**out["variants"]["primary"], "reused": "primary"})
        else:
            out["grid"].append(compare(st, off, e_off, settings, cfg))
    del off
    return out


# --- the report --------------------------------------------------------------------

def sign_of(value, ci) -> str:
    """'lower' / 'higher' when the interval excludes 0, else 'n.s.'."""
    if value is None or ci is None or any(v is None or not math.isfinite(v) for v in ci):
        return "n/a"
    return "lower" if ci[1] < 0 else "higher" if ci[0] > 0 else "n.s."


def counts(runs: list[dict], key: str) -> dict:
    """Over ON runs (each with a ``diff``): significant and point directions."""
    out = {"lower": 0, "higher": 0, "n.s.": 0, "n/a": 0, "point_lower": 0, "point_higher": 0}
    for r in runs:
        d = r["diff"]
        out[sign_of(d[key], d[f"{key}_ci"])] += 1
        v = d[key]
        if v is not None and math.isfinite(v) and v != 0:
            out["point_lower" if v < 0 else "point_higher"] += 1
    return out


def _sig(c: dict) -> str:
    return f"{c['lower']} / {c['higher']}"


def summary_row(label: str, runs: list[dict], offs: list[dict]) -> str:
    """One row: significant lower / higher for each metric, drawdown, the
    conclusion under ON, median widened share."""
    n = len(runs)
    dd = sum(r["eval"]["max_drawdown"] < o["max_drawdown"] for r, o in zip(runs, offs))
    share = [r["widened_share_time"] for r in runs if r["widened_share_time"] is not None]
    return (f"| {label} | {_sig(counts(runs, 'adverse'))} | {_sig(counts(runs, 'realized'))} "
            f"| {_sig(counts(runs, 'pnl_net'))} | {dd} of {n} | {C.tally([r['eval'] for r in runs])} "
            f"| {C.num(float(np.median(share)) if share else math.nan, '.1%')} |")


SUMMARY_HEAD = ["| run | adverse sel. lower / higher | realized lower / higher | net PnL lower / higher "
                "| max drawdown lower | conclusion under ON | widened (median share of quoted time) |",
                "|---|---|---|---|---|---|---|"]


def report(rows: list[dict], cfg: dict) -> list[str]:
    p = primary_settings(cfg)
    base = [r for r in rows if not r["stress"]]
    n = len(base)
    offs = [r["off"] for r in base]
    warm = [r["warmup_seconds"] for r in base]
    reached = [w for w in warm if w is not None]
    lines = [
        f"**Primary spec (pre-registered in docs/02 before any result):** window "
        f"{p['toxicity_window']} trades; trigger: the day's top "
        f"{100 * (1 - p['toxicity_trigger']):g}% so far; warm-up {p['toxicity_min_values']:,} values; "
        f"half-spread × (1 + {p['toxicity_scale']:g} × toxicity), both sides. Pre-declared variant: "
        "one-sided (only the side the flow hits).",
        "",
        f"**Warm-up:** reached on {len(reached)} of {n} stocks"
        + (f", a median {np.median(reached) / 60:.1f} min after the open "
           f"(longest {max(reached) / 60:.1f} min)." if reached else "."),
        "",
        f"**Result ({n} stocks, stress case apart):** the key conclusion {C.tally(offs)} with toxicity "
        "OFF. ON − OFF, counted per stock ('lower / higher' = the paired 95% interval excludes 0 "
        "that way):",
        "",
    ] + SUMMARY_HEAD + [
        summary_row(label, [r["variants"][name] for r in base], offs) for name, label in VARIANTS
    ] + [""]
    if base and base[0].get("grid"):
        lines += ["## Sensitivity: threshold × widening size (symmetric)", "",
                  "Pre-registered grid (docs/02). The top-10% × 1.0 row is the primary spec (the same "
                  "runs). On a one-tick stock any triggered widening moves the quote one tick back "
                  "unless scale × toxicity exceeds 1, so sizes differ mainly on small-tick stocks.", ""]
        lines += [SUMMARY_HEAD[0].replace("| run |", "| threshold × size |"), SUMMARY_HEAD[1]]
        for i, g in enumerate(base[0]["grid"]):
            s = g["settings"]
            label = (f"top {100 * (1 - s['toxicity_trigger']):g}% × {s['toxicity_scale']:g}"
                     + (" (primary)" if g.get("reused") else ""))
            lines.append(summary_row(label, [r["grid"][i] for r in base], offs))
        lines.append("")
    h, sep = C.metric_header()
    for group, rs in C.split_groups(rows):
        lines += [f"## {group}", ""]
        for name, label in VARIANTS:
            lines += [f"**{label}**", "",
                      "| stock | widened (quoted time) | fills OFF → ON | Δ adverse sel. (¢) [95% CI] "
                      "| Δ realized (¢) [95% CI] | Δ net PnL [95% CI] | max drawdown OFF → ON | conclusion ON |",
                      "|---|---|---|---|---|---|---|---|"]
            for r in rs:
                v, d = r["variants"][name], r["variants"][name]["diff"]
                lines.append(
                    f"| {r['symbol']} | {C.num(v['widened_share_time'], '.1%')} "
                    f"| {r['off']['n_fills']:,} → {v['eval']['n_fills']:,} "
                    f"| {C.cents(d['adverse'])} {C.cents_ci(d['adverse_ci'])} "
                    f"| {C.cents(d['realized'])} {C.cents_ci(d['realized_ci'])} "
                    f"| {C.usd(d['pnl_net'])} {C.usd_ci(d['pnl_net_ci'])} "
                    f"| {C.usd(r['off']['max_drawdown'])} → {C.usd(v['eval']['max_drawdown'])} "
                    f"| {C.verdict(v['eval']['conclusion_holds'])} |")
            lines.append("")
        lines += [f"| stock | run | {h} |", f"|---|---|{sep}|"]
        for r in rs:
            lines.append(f"| {r['symbol']} | OFF (headline) | {C.metric_cells(r['off'])} |")
            for name, label in VARIANTS:
                lines.append(f"| {r['symbol']} | {label} | {C.metric_cells(r['variants'][name]['eval'])} |")
        lines.append("")
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
