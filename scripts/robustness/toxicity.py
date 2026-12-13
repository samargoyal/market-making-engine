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
  the primary spec reuses the primary run;
- ``random``: the random-timing CONTROL, added after the Stage 4 results
  (docs/02, "Stage 4 random-timing control"; labelled post-hoc wherever it
  is reported): the primary run's widening episodes and gaps shuffled in
  time (``shuffled_schedule``), so the same amount of widening lands at
  moments unrelated to the flow. Compared with OFF and with the primary
  (timed - random).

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
import zlib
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
CONTROLS = (("random", "random timing − OFF (control)"), ("timed_vs_random", "timed (primary) − random timing"))
CONTROL_NOTE = ("**Random-timing control (added after the Stage 4 results; not pre-registered).** Its design "
                "and reading were fixed in docs/02 before it ran: the primary run's widening episodes and "
                "the gaps between them are shuffled in time (seeded, one draw per stock-day), so the same "
                "amount of widening lands at moments unrelated to the flow. 'timed − random' asks whether "
                "the detector's timing matters beyond widening as often.")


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


def warmup_step(df, window: int, min_values: int) -> int | None:
    """First step on which the trigger could fire: the one after the trade
    that completes the warm-up (``warmup_seconds``); None if never."""
    trades = np.flatnonzero((df["mo_buy_vol"] + df["mo_sell_vol"]).to_numpy() > 0)
    k = window + max(min_values, 1) - 1
    return int(trades[k - 1]) + 1 if len(trades) >= k else None


def shuffled_schedule(widening: np.ndarray, start: int | None, rng: np.random.Generator) -> np.ndarray:
    """The random-timing control's ``(n, 2)`` schedule (both sides) from a
    timed run's per-step widening ``widening`` (>= 0, symmetric).

    From ``start`` on, the widened episodes (maximal runs of steps > 0, each
    keeping its own values) and the gaps between them (the leading and
    trailing ones included, possibly empty) are shuffled independently and
    laid out again as gap, episode, gap, ..., gap. Before ``start`` nothing is
    widened. Same widened steps, episode lengths and sizes; new placement."""
    w = np.asarray(widening, dtype=float)
    if (w < 0).any():
        raise ValueError("a symmetric widening series is >= 0")
    out = np.zeros(len(w))
    if start is not None and start < len(w):
        seg = w[start:]
        on = seg > 0
        edges = np.flatnonzero(np.diff(np.concatenate(([0], on.astype(np.int8), [0]))))
        starts, ends = edges[0::2], edges[1::2]
        episodes = [seg[a:b] for a, b in zip(starts, ends)]
        gaps = np.diff(np.concatenate(([0], np.ravel(np.column_stack((starts, ends))), [len(seg)])))[0::2]
        order_e = rng.permutation(len(episodes))
        order_g = rng.permutation(len(gaps))
        parts = [np.zeros(int(gaps[order_g[0]]))]
        for i, j in enumerate(order_e):
            parts += [episodes[j], np.zeros(int(gaps[order_g[i + 1]]))]
        out[start:] = np.concatenate(parts)
    return np.column_stack((out, out))


def control_seed(cfg: dict, symbol: str, date) -> int:
    """The control's seed: ``bootstrap_seed`` + crc32 of "SYMBOL DATE"."""
    return int(cfg["robustness"]["bootstrap_seed"]) + zlib.crc32(f"{symbol} {date}".encode())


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


SLIM = ("time", "mid", "bid", "ask", "fill_buy", "fill_sell", "equity", "toxicity")


def compare(st: C.Stock, off, e_off: dict, settings: dict, cfg: dict, widening=None,
            keep: bool = False):
    """One ON run against OFF. With ``keep``: (result, the run's columns that
    later pairings need)."""
    on, _ = C.run(st, sim=settings, widening=widening)
    e_on = C.evaluate(st, on, cfg)
    e_on["max_drawdown"] = metrics(on)["max_drawdown"]
    steps, clock = widened_shares(on)
    d = paired_differences(off, on, e_off, e_on, cfg)
    out = {"settings": settings, "eval": e_on, "diff": d,
           "widened_share_steps": steps, "widened_share_time": clock}
    if keep:
        return out, on[list(SLIM)].copy()
    del on
    return out


def random_control(st: C.Stock, off, e_off: dict, primary: dict, prim, cfg: dict) -> tuple[dict, dict]:
    """The random-timing control (docs/02): (random vs OFF, timed - random)."""
    p = primary_settings(cfg)
    seed = control_seed(cfg, st.symbol, st.date)
    start = warmup_step(st.df, p["toxicity_window"], p["toxicity_min_values"])
    schedule = shuffled_schedule(prim["toxicity"].to_numpy(dtype=float), start, np.random.default_rng(seed))
    settings = {"control": "random_timing", "seed": seed, "use_toxicity": False}
    rnd, rnd_frame = compare(st, off, e_off, settings, cfg, widening=schedule, keep=True)
    timed = {"settings": {"control": "timed_minus_random"}, "eval": primary["eval"],
             "base_eval": rnd["eval"],
             "diff": paired_differences(rnd_frame, prim, rnd["eval"], primary["eval"], cfg),
             "widened_share_steps": primary["widened_share_steps"],
             "widened_share_time": primary["widened_share_time"]}
    return rnd, timed


def per_stock(st: C.Stock, cfg: dict) -> dict:
    off, _ = C.run(st)
    e_off = C.evaluate(st, off, cfg)
    e_off["max_drawdown"] = metrics(off)["max_drawdown"]
    p = primary_settings(cfg)
    out = {"off": e_off, "variants": {},
           "warmup_seconds": warmup_seconds(st.df, p["toxicity_window"], p["toxicity_min_values"])}
    prim = None
    for name, settings in variant_settings(cfg).items():
        if name == "primary":
            out["variants"][name], prim = compare(st, off, e_off, settings, cfg, keep=True)
        else:
            out["variants"][name] = compare(st, off, e_off, settings, cfg)
    out["variants"]["random"], out["variants"]["timed_vs_random"] = random_control(
        st, off, e_off, out["variants"]["primary"], prim, cfg)
    del prim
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
    conclusion under ON, median widened share. A run with a ``base_eval``
    (timed - random) is compared with that, not with OFF."""
    n = len(runs)
    dd = sum(r["eval"]["max_drawdown"] < r.get("base_eval", o)["max_drawdown"] for r, o in zip(runs, offs))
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
    if base and all("random" in r["variants"] for r in base):
        lines += [CONTROL_NOTE, "", SUMMARY_HEAD[0].replace("max drawdown lower", "max drawdown lower than "
                                                              "the base"), SUMMARY_HEAD[1]]
        lines += [summary_row(label, [r["variants"][name] for r in base], offs) for name, label in CONTROLS]
        lines.append("")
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
        shown = VARIANTS + tuple(c for c in CONTROLS if all(c[0] in r["variants"] for r in rs))
        for name, label in shown:
            lines += [f"**{label}**" + (" (added after the results)" if name in dict(CONTROLS) else ""), "",
                      "| stock | widened (quoted time) | fills base → run | Δ adverse sel. (¢) [95% CI] "
                      "| Δ realized (¢) [95% CI] | Δ net PnL [95% CI] | max drawdown base → run "
                      "| conclusion (run) |",
                      "|---|---|---|---|---|---|---|---|"]
            for r in rs:
                v, d = r["variants"][name], r["variants"][name]["diff"]
                b = v.get("base_eval", r["off"])
                lines.append(
                    f"| {r['symbol']} | {C.num(v['widened_share_time'], '.1%')} "
                    f"| {b['n_fills']:,} → {v['eval']['n_fills']:,} "
                    f"| {C.cents(d['adverse'])} {C.cents_ci(d['adverse_ci'])} "
                    f"| {C.cents(d['realized'])} {C.cents_ci(d['realized_ci'])} "
                    f"| {C.usd(d['pnl_net'])} {C.usd_ci(d['pnl_net_ci'])} "
                    f"| {C.usd(b['max_drawdown'])} → {C.usd(v['eval']['max_drawdown'])} "
                    f"| {C.verdict(v['eval']['conclusion_holds'])} |")
            lines.append("")
        lines += [f"| stock | run | {h} |", f"|---|---|{sep}|"]
        for r in rs:
            lines.append(f"| {r['symbol']} | OFF (headline) | {C.metric_cells(r['off'])} |")
            for name, label in VARIANTS:
                lines.append(f"| {r['symbol']} | {label} | {C.metric_cells(r['variants'][name]['eval'])} |")
            if "random" in r["variants"]:
                lines.append(f"| {r['symbol']} | random timing (control) "
                             f"| {C.metric_cells(r['variants']['random']['eval'])} |")
        lines.append("")
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
