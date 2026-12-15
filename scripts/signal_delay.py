"""Stage 5 signal delay (docs/02, pre-registered 2026-12-15, before any run;
added after the Stage 5 results; descriptive, report only).

How much of the microprice signal's predictive power is left when it is acted
on 0, 1, 10 or 100 ms after the book changes? Per stock-day of the 2019–20
top-50 universe (records ``ok``): at each timestamp where the signal changes,
the hit rate and slope for the next mid change and for the mid change over
1 s and 5 s, measured from the mid in effect at the action time; the placebo
is step 1's 10-min lagged signal. Reads the converted files only: no backtest.
No strategy, quoting rule or parameter changes on its result.

    .venv/Scripts/python -X utf8 scripts/signal_delay.py [--days 2019-01-30,...] [--aggregate-only] [--force]

Per day: outputs/signal_delay/days/<date>.json (a finished day is not redone
without --force). Then outputs/signal_delay/results.json and summary.md.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time as _time
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "robustness"))
import common as C  # noqa: E402
from mm_engine import signal_delay as sd  # noqa: E402
from mm_engine.config import load_config  # noqa: E402
from mm_engine.informedness import cluster_bootstrap  # noqa: E402
from mm_engine.signals import signal_series  # noqa: E402

OUT = REPO_ROOT / "outputs" / "signal_delay"
DAYS = ("2019-01-30", "2019-03-27", "2019-07-30", "2019-08-30", "2019-10-18", "2019-10-30", "2019-12-30",
        "2020-01-30")
DELAYS_MS = (0, 1, 10, 100)
HORIZONS = (1.0, 5.0)
TARGETS = (sd.NEXT,) + tuple(f"{h:g} s" for h in HORIZONS)
GROUPS = ("large-tick", "small-tick", "all but the stress case", "stress case (BYND)")
REPS, SEED, LEVEL = 2000, 0, 0.95


def stock_day(cfg: dict, symbol: str, stress: bool) -> dict:
    rec = C.universe_record(cfg, symbol)
    df, _ = C.load_frame(cfg, symbol)
    lag = float(cfg["robustness"]["signal"]["placebo_lag"])
    out = sd.stock_day(df["time"].to_numpy(dtype=float), df["mid"].to_numpy(dtype=float), signal_series(df),
                       [d / 1000.0 for d in DELAYS_MS], HORIZONS, lag)
    # the fixed-list name (renames mapped, universe.ticker_map), so the cluster
    # bootstrap keeps one stock across days; the day's ticker beside it
    name = {str(k): str(v) for k, v in (cfg["universe"].get("ticker_map") or {}).items()}.get(symbol, symbol)
    return {"symbol": name, "ticker": symbol, "date": str(cfg["universe"]["date"]), "stress": stress,
            "tick_type": rec.get("tick_type"), "placebo_lag": lag, **out}


def run_day(date: str, force: bool = False) -> Path | None:
    path = OUT / "days" / f"{date}.json"
    if path.is_file() and not force:
        print(f"{date}: done before, skipped (use --force)")
        return path
    cfg = load_config(REPO_ROOT / "configs" / "top50" / f"{date}.yaml")
    stocks = [(s, stress) for s, stress, reason in C.universe_symbols(cfg) if not reason]
    if not stocks:
        print(f"{date}: no universe results yet, skipped")
        return None
    rows = []
    for symbol, stress in stocks:
        clock = _time.perf_counter()
        rows.append(stock_day(cfg, symbol, stress))
        print(f"{date} {symbol:<6} {rows[-1]['n_points']:>9,} decision points  "
              f"{_time.perf_counter() - clock:6.1f} s", flush=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    C.write_json(path, {"date": date, "delays_ms": list(DELAYS_MS), "stocks": C.jsonable(rows)})
    return path


# --- aggregation -------------------------------------------------------------------------

def in_group(r: dict, g: str) -> bool:
    if g == "stress case (BYND)":
        return bool(r["stress"])
    if r["stress"]:
        return False
    return g == "all but the stress case" or (g == "large-tick") == (r["tick_type"] == "large-tick")


def _num(x) -> float:
    """A saved value (JSON stores NaN as null) as a float."""
    return math.nan if x is None else float(x)


def cell(r: dict, i: int, target: str, run: str, key: str) -> float:
    return _num(r["delays"][i]["targets"][target][run][key])


def measures(r: dict, i: int, target: str) -> dict[str, float]:
    """One stock-day's numbers at delay index ``i``: the signal (every decision
    point), the placebo, the edge (signal − placebo on the placebo's points)
    and the change from 0 ms (index 0)."""
    out = {}
    for key in ("hit", "slope"):
        sig = cell(r, i, target, "signal", key)
        out[f"signal_{key}"] = sig
        out[f"placebo_{key}"] = cell(r, i, target, "placebo", key)
        out[f"edge_{key}"] = cell(r, i, target, "signal_common", key) - out[f"placebo_{key}"]
        out[f"change_{key}"] = sig - cell(r, 0, target, "signal", key)
    return out


KEYS = ("signal_hit", "signal_slope", "placebo_hit", "placebo_slope", "edge_hit", "edge_slope",
        "change_hit", "change_slope")


def aggregate(rows: list[dict]) -> dict:
    out = {"n_stock_days": len(rows), "delays_ms": list(DELAYS_MS), "targets": list(TARGETS), "groups": {}}
    for g in GROUPS:
        rs = [r for r in rows if in_group(r, g)]
        if not rs:
            continue
        syms = [r["symbol"] for r in rs]

        def pooled(values):
            return cluster_bootstrap(syms, values, REPS, SEED, LEVEL)
        gd = {"stock_days": len(rs), "stocks": len(set(syms)),
              "decision_points": int(sum(r["n_points"] for r in rs)),
              "median_wait": pooled([_num(r["median_wait"]) for r in rs]),
              "moved_before_action": [pooled([_num(r["delays"][i]["moved_before_action"]) for r in rs])
                                      for i in range(len(DELAYS_MS))],
              "targets": {}}
        for t in TARGETS:
            per_delay = []
            for i in range(len(DELAYS_MS)):
                m = [measures(r, i, t) for r in rs]
                per_delay.append({k: pooled([x[k] for x in m]) for k in KEYS})
            e0 = per_delay[0]["edge_hit"]["mean"]
            for i, x in enumerate(per_delay):
                e = x["edge_hit"]["mean"]
                x["edge_left"] = e / e0 if e0 and math.isfinite(e0) and math.isfinite(e) else math.nan
            gd["targets"][t] = per_delay
        out["groups"][g] = gd
    out["reading"] = reading(out)
    return out


def _side(c: dict) -> str:
    lo, hi = c["ci"]
    if lo is None or hi is None or not (math.isfinite(lo) and math.isfinite(hi)):
        return "n/a"
    return "above 0" if lo > 0 else "below 0" if hi < 0 else "includes 0"


def reading(res: dict) -> list[dict]:
    """The pre-declared reading (docs/02): per group (stress case apart),
    target and delay, whether the signal still predicts (hit-rate edge above
    0) and whether the delay costs predictive power (hit(d) − hit(0) below 0)."""
    out = []
    for g in GROUPS[:3]:
        gd = res["groups"].get(g)
        if not gd:
            continue
        for t in TARGETS:
            for i, d in enumerate(DELAYS_MS):
                x = gd["targets"][t][i]
                out.append({"group": g, "target": t, "delay_ms": d,
                            "still_predicts": _side(x["edge_hit"]) == "above 0",
                            "edge_hit": x["edge_hit"], "edge_left": x["edge_left"],
                            "costs": None if i == 0 else _side(x["change_hit"]) == "below 0",
                            "change_hit": x["change_hit"]})
    return out


# --- the report ----------------------------------------------------------------------

def _ci(c: dict, spec: str = "+.3f", scale: float = 1.0) -> str:
    m, (lo, hi) = _num(c["mean"]), c["ci"]
    if not math.isfinite(m):
        return "n/a"
    lo, hi = _num(lo), _num(hi)
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return format(m * scale, spec)
    return f"{format(m * scale, spec)} [{format(lo * scale, spec)}, {format(hi * scale, spec)}]"


def _pct(x: float) -> str:
    return f"{x:.0%}" if math.isfinite(x) else "n/a"


def report(res: dict, days: list[str]) -> list[str]:
    lines = [
        "# Stage 5 signal delay: the microprice signal acted on late (descriptive; report only)", "",
        "Pre-registered in docs/02 on 2026-12-15, before any run, and added after the Stage 5 results. The "
        f"2019–20 top-50 universe on {len(days)} days ({', '.join(days)}): {res['n_stock_days']} stock-days. "
        "A decision point is a timestamp at which the signal (microprice − mid) changes, taken after the whole "
        "same-timestamp batch. The participant acts d later on the signal it saw. Each target is measured from "
        "the mid in effect at the action time, using only later events: the next mid change, and the mid change "
        "over 1 s and 5 s. Hit rate = share of points where the target has the signal's sign (both non-zero); "
        "slope = OLS slope of the target on the signal. Placebo = the signal 10 min earlier; edge = signal − "
        "placebo on the placebo's points. Each stock-day counts equally; 95% cluster-bootstrap intervals over "
        f"stocks ({REPS} reps, seed {SEED}).", "",
        "**No strategy, quoting rule or parameter changes on this result.** The engine's default latency "
        "stays zero.", "",
        "## Reading (fixed in docs/02)", "",
        "At delay d the signal **still predicts** a target if the interval of the hit-rate edge lies above 0. "
        "The delay **costs predictive power** if the interval of hit(d) − hit(0) lies below 0. 'Edge left' = "
        "mean edge(d) / mean edge(0), a point value. Many intervals are read at the 95% level, so a few may "
        "cross by chance; the pattern across delays is what is read.", "",
        "| group | target | delay | hit-rate edge [95% CI] | still predicts | edge left "
        "| hit(d) − hit(0) [95% CI] | delay costs |",
        "|---|---|---|---|---|---|---|---|"]
    for r in res["reading"]:
        costs = "" if r["costs"] is None else ("yes" if r["costs"] else "no")
        change = "" if r["costs"] is None else _ci(r["change_hit"])
        lines.append(f"| {r['group']} | {r['target']} | {r['delay_ms']} ms | {_ci(r['edge_hit'])} "
                     f"| {'yes' if r['still_predicts'] else 'no'} | {_pct(_num(r['edge_left']))} "
                     f"| {change} | {costs} |")
    lines += ["", "## The mid had already changed during the delay (reported only; not part of any reading)", "",
              "Share of decision points whose first mid change after u came in (u, u + d]: the move happened "
              "before the participant could act (counted even if the mid moved back by u + d; 0 at 0 ms by "
              "construction). Means over stock-days with 95% cluster-bootstrap intervals over stocks. Added at "
              "spec approval (docs/02).", "",
              "| group | stock-days | " + " | ".join(f"{d} ms" for d in DELAYS_MS) + " |",
              "|---|---|" + "---|" * len(DELAYS_MS)]
    for g, gd in res["groups"].items():
        lines.append(f"| {g} | {gd['stock_days']} | "
                     + " | ".join(_ci(c, '.1%') for c in gd["moved_before_action"]) + " |")
    lines.append("")
    for g, gd in res["groups"].items():
        lines += [f"## {g}", "",
                  f"{gd['stock_days']} stock-days of {gd['stocks']} stocks, {gd['decision_points']:,} decision "
                  f"points. Median time from a decision point to the next mid change: "
                  f"{_ci(gd['median_wait'], '.3f')} s (mean of the stock-days' medians).", ""]
        for t in TARGETS:
            lines += [f"**{t}**", "",
                      "| delay | hit rate [95% CI] | slope [95% CI] | placebo hit rate | placebo slope "
                      "| hit-rate edge [95% CI] | slope edge [95% CI] | hit(d) − hit(0) [95% CI] "
                      "| slope(d) − slope(0) [95% CI] |",
                      "|---|---|---|---|---|---|---|---|---|"]
            for d, x in zip(DELAYS_MS, gd["targets"][t]):
                first = d == DELAYS_MS[0]
                lines.append(
                    f"| {d} ms | {_ci(x['signal_hit'], '.3f')} | {_ci(x['signal_slope'], '.3f')} "
                    f"| {_ci(x['placebo_hit'], '.3f')} | {_ci(x['placebo_slope'], '.3f')} "
                    f"| {_ci(x['edge_hit'])} | {_ci(x['edge_slope'])} "
                    f"| {'' if first else _ci(x['change_hit'])} | {'' if first else _ci(x['change_slope'])} |")
            lines.append("")
    return lines


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--days", help="comma-separated (default: every 2019–20 day)")
    p.add_argument("--aggregate-only", action="store_true", help="rebuild results.json and summary.md only")
    p.add_argument("--force", action="store_true", help="redo days already done")
    args = p.parse_args(argv)
    days = [d.strip() for d in args.days.split(",")] if args.days else list(DAYS)
    unknown = [d for d in days if d not in DAYS]
    if unknown:
        p.error(f"not a 2019–20 day: {unknown}")
    if not args.aggregate_only:
        for d in days:
            run_day(d, args.force)
    done = [d for d in days if (OUT / "days" / f"{d}.json").is_file()]
    rows = [r for d in done for r in json.loads((OUT / "days" / f"{d}.json").read_text(encoding="utf-8"))["stocks"]]
    if not rows:
        print("no days done yet")
        return 1
    res = aggregate(rows)
    res["days"] = done
    C.write_json(OUT / "results.json", res)
    (OUT / "summary.md").write_text("\n".join(report(res, done)) + "\n", encoding="utf-8")
    print(f"wrote {OUT / 'summary.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
