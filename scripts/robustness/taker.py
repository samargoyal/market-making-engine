"""The taker on extreme imbalance (docs/02, "Taker on extreme imbalance"): a
separate strategy, not market making. It crosses the spread at |I| >= 0.8,
holds 5 s and crosses back, paying the full spread both ways; no rebates or
fees. Inputs: ``mm_engine.taker``. It never quotes, and it uses neither the
simulator nor the queue model.

Modes:

* default: per stock of one day config, the taker, its placebo (the signal
  10 minutes earlier) and the variant (exit at the first mid change).
* ``--pool CFG [CFG ...]``: the pass rule per tick group (with its one-sided
  p for the December Benjamini–Hochberg family), taker − placebo, the hit
  rates and the mechanics checks.

    .venv/Scripts/python scripts/robustness/taker.py --config configs/top50/2025-12-08.yaml
    .venv/Scripts/python scripts/robustness/taker.py --pool configs/top50/2025-12-08.yaml ... --out outputs/robustness/taker
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time as _time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
from mm_engine import multiple_testing as M  # noqa: E402
from mm_engine import taker as K  # noqa: E402
from mm_engine.config import load_config  # noqa: E402

NAME = "taker"
MIN_TRIPS = 30
RUNS = {"taker": (0.0, "hold"), "placebo": (K.PLACEBO_LAG, "hold"), "first_change": (0.0, "first_change")}
GROUPS = ("large-tick stocks", "small-tick stocks", "stress case")
DIFF_KEYS = (("pnl_bps", "net PnL (bps of notional)", "+.3f"), ("move_bps", "mid move (bps)", "+.3f"),
             ("spread_bps", "spread paid (bps)", "+.3f"), ("n_trips", "round trips", "+,.0f"))


def group_of(r: dict) -> str:
    if r["stress"]:
        return "stress case"
    return "large-tick stocks" if r["tick_type"] == "large-tick" else "small-tick stocks"


def _finite(x) -> bool:
    return x is not None and isinstance(x, (int, float)) and math.isfinite(x)


def per_stock(cfg: dict, symbol: str) -> dict:
    df, _ = C.load_frame(cfg, symbol)
    out = {}
    for run, (lag, exit_rule) in RUNS.items():
        out[run] = K.summarize(K.round_trips(df, lag=lag, exit_rule=exit_rule))
    return out


def runs(cfg: dict, symbols_arg: str | None = None) -> list[dict]:
    stocks, excluded = C.selected(cfg, symbols_arg)
    date = str(cfg["universe"]["date"])
    m = {str(k): str(v) for k, v in (cfg["universe"].get("ticker_map") or {}).items()}
    rows = []
    for symbol, stress in stocks:
        clock = _time.perf_counter()
        rec = C.universe_record(cfg, symbol)
        rows.append({"symbol": m.get(symbol, symbol), "ticker": symbol, "stress": stress, "date": date,
                     "tick_type": rec.get("tick_type"), **per_stock(cfg, symbol)})
        print(f"{symbol:<6} taker {_time.perf_counter() - clock:6.1f} s", flush=True)
    C.write_json(C.out_dir(cfg, NAME) / "results.json", {"date": date, "excluded": excluded, "stocks": rows})
    return rows


def pass_rule(rs: list[dict], run: str, reps: int, seed: int, level: float) -> dict:
    """Mean net PnL per traded notional over stock-days with >= 30 round trips,
    its cluster-bootstrap interval and one-sided p (mean above 0)."""
    from universe_report import cluster_bootstrap  # noqa: E402 (same folder)
    ok = [{"symbol": r["symbol"], "v": r[run]["pnl_bps"]} for r in rs
          if r[run]["n_trips"] >= MIN_TRIPS and _finite(r[run]["pnl_bps"])]
    b = cluster_bootstrap(ok, "v", reps=reps, seed=seed, level=level)
    p = M.one_sided_p(M.cluster_replicates(ok, "v", reps, seed), "above")
    passes = bool(b["n"] > 0 and _finite(b["mean"]) and b["mean"] > 0 and _finite(b["ci"][0]) and b["ci"][0] > 0)
    few = [f"{r['date']} {r['symbol']} ({r[run]['n_trips']} round trips)" for r in rs if r[run]["n_trips"] < MIN_TRIPS]
    return {**b, "passes": passes, "p_one_sided": p, "few_trips": few}


def _mci(b: dict, spec: str = "+.3f") -> str:
    if not b.get("n"):
        return "n/a"
    return f"{C.num(b['mean'], spec)} [{C.num(b['ci'][0], spec)}, {C.num(b['ci'][1], spec)}]"


def pool(cfgs: list[Path], out: Path, label: str) -> dict:
    from universe_report import cluster_bootstrap  # noqa: E402 (same folder)
    rows = []
    for p in cfgs:
        f = C.REPO_ROOT / load_config(p)["robustness"]["out_dir"] / NAME / "results.json"
        if f.is_file():
            rows += json.loads(f.read_text(encoding="utf-8"))["stocks"]
    rb = load_config(cfgs[0])["robustness"]
    reps, seed, level = int(rb["bootstrap_reps"]), int(rb["bootstrap_seed"]), float(rb["ci_level"])
    days = sorted({r["date"] for r in rows})
    res = {"label": label, "days": days, "groups": {}}
    nd = f"{len(days)} day{'s' if len(days) != 1 else ''}"
    lines = [f"# Taker on extreme imbalance ({label} ({nd}))", "",
             "Pre-registered in docs/02 (\"Taker on extreme imbalance\"); `scripts/robustness/taker.py`. A separate "
             "strategy, not market making: when flat and |I| ≥ 0.8 at a decision from 10:10 to 15:50, cross at the "
             "touch ($20,000, capped at the displayed size), hold 5 s, cross back; the full spread both ways, zero "
             "latency, no rebates or fees. The placebo takes the entry and its direction from I 10 minutes earlier. "
             f"Days: {', '.join(days) or 'none'}.", "",
             "## Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)", "",
             "| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 round trips [95% CI] | passes | "
             "one-sided p |", "|---|---|---|---|---|---|"]
    for g in GROUPS:
        rs = [r for r in rows if group_of(r) == g]
        if not rs:
            continue
        gs = res["groups"].setdefault(g, {"stock_days": len(rs), "stocks": len({r["symbol"] for r in rs})})
        for run in RUNS:
            pr = pass_rule(rs, run, reps, seed, level)
            gs[run] = pr
            lines.append(f"| {g} | {gs['stock_days']} ({gs['stocks']}) | {run} | {_mci(pr)} | "
                         f"{'PASSES' if pr['passes'] else 'no'} | {C.num(pr['p_one_sided'], '.4f')} |")
        plc = gs["placebo"]
        gs["placebo_above_zero"] = bool(_finite(plc["ci"][0]) and plc["ci"][0] > 0)
        gs["verdict"] = ("PASSES" + (" (but the placebo's interval is also above 0: the profit does not come from "
                                     "the timing of the signal)" if gs["placebo_above_zero"] else "")) \
            if gs["taker"]["passes"] else "does not pass"
    lines += ["", "**Verdicts (raw; the Benjamini–Hochberg correction over the December family is applied once, "
              "at the freeze):** " + "; ".join(f"{g}: {gs['verdict']}" for g, gs in res["groups"].items())
              + ". The first-change exit is reported only.", "",
              "## Taker − placebo (paired per stock-day; cluster bootstrap over stocks)", "",
              "| group | " + " | ".join(lbl for _, lbl, _ in DIFF_KEYS) + " |", "|---|" + "---|" * len(DIFF_KEYS)]
    for g in GROUPS:
        rs = [r for r in rows if group_of(r) == g]
        if not rs:
            continue
        cells = []
        for k, _, spec in DIFF_KEYS:
            d = [{"symbol": r["symbol"], "v": r["taker"][k] - r["placebo"][k]
                  if _finite(r["taker"][k]) and _finite(r["placebo"][k]) else None} for r in rs]
            b = cluster_bootstrap(d, "v", reps=reps, seed=seed, level=level)
            res["groups"][g][f"d_placebo_{k}"] = b
            cells.append(_mci(b, spec))
        lines.append(f"| {g} | " + " | ".join(cells) + " |")
    lines += ["", "## Beside the pass rule", "",
              "| group | run | round trips | hit rate (mean) | mid move (bps, mean) | spread paid (bps, mean) | "
              "dollar PnL (sum) |", "|---|---|---|---|---|---|---|"]
    for g in GROUPS:
        rs = [r for r in rows if group_of(r) == g]
        for run in RUNS if rs else ():
            xs = [r[run] for r in rs]
            mean = lambda k: float(np.nanmean([x[k] if _finite(x[k]) else np.nan for x in xs]))  # noqa: E731
            lines.append(f"| {g} | {run} | {sum(x['n_trips'] for x in xs):,} | {C.num(mean('hit_rate'), '.3f')} | "
                         f"{C.num(mean('move_bps'), '+.3f')} | {C.num(mean('spread_bps'), '.3f')} | "
                         f"{C.num(sum(x['pnl'] for x in xs), '+,.0f')} |")
    rec = sum(bool(r[k]["reconciles"]) for r in rows for k in RUNS)
    res["mechanics"] = {"runs": len(rows) * len(RUNS), "reconciled": rec}
    few = sorted({x for gs in res["groups"].values() for x in gs["taker"]["few_trips"]})
    lines += ["", "## Mechanics checks", "",
              f"PnL equals the mid move minus the spread paid in {rec} of {len(rows) * len(RUNS)} runs. Stock-days "
              "with fewer than 30 round trips (left out of the mean): " + ("; ".join(few) or "none") + ".", ""]
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    C.write_json(out / "results.json", res)
    print(f"wrote {out / 'summary.md'}")
    return res


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--config", default=str(C.DEFAULT_CONFIG))
    p.add_argument("--symbols")
    p.add_argument("--pool", nargs="+", help="day configs to pool for the pass rule")
    p.add_argument("--label", default="December 2025, preliminary")
    p.add_argument("--out", default=str(C.REPO_ROOT / "outputs" / "robustness" / NAME))
    args = p.parse_args(argv)
    if args.pool:
        pool([Path(x) if Path(x).is_absolute() else C.REPO_ROOT / x for x in args.pool], Path(args.out), args.label)
        return 0
    runs(load_config(args.config), args.symbols)
    return 0


if __name__ == "__main__":
    sys.exit(main())
