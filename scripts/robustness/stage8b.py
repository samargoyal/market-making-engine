"""Stage 8b (docs/02, "Stage 8b"): Stage 8 plus two stay-out conditions, a
Hawkes branching ratio of market-order arrivals in the day's top 10% so far,
and a book shock in the last 30 s. No rebates, no fees. Inputs:
``mm_engine.stay_out``; everything else is Stage 8's
(``scripts/robustness/stage8.py``, imported, never changed by this runner).

``sim.stay_out`` (OFF = ``none``): ``both`` is Stage 8b; ``hawkes`` and
``shock`` are the one-condition variants (reported only, not in the December
Benjamini–Hochberg family).

Modes (one day config each, except ``--pool``):

* default: per stock, Stage 8b, its time-shifted placebo (every input 10
  minutes earlier) and the two variants, with Stage 8's beta, widening,
  calibration and queue fills. OFF and Stage 8 are Stage 8's runs.
* ``--pool CFG [CFG ...]``: the pass rule per group, the paired comparisons
  with the placebo, Stage 8 and OFF, the branching-ratio distribution and the
  stay-out shares, the mechanics checks.

    .venv/Scripts/python scripts/robustness/stage8b.py --config configs/top50/2025-12-08.yaml
    .venv/Scripts/python scripts/robustness/stage8b.py --pool configs/top50/2025-12-08.yaml ... --out outputs/robustness/stage8b
"""
from __future__ import annotations

import argparse
import math
import sys
import time as _time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
import stage8 as S8  # noqa: E402
import stage8a as A8  # noqa: E402
from mm_engine import cross_asset as X  # noqa: E402
from mm_engine import stay_out as SO  # noqa: E402
from mm_engine.config import load_config  # noqa: E402

NAME = "stage8b"
# run name -> (stay-out mode, lag): Stage 8b, its placebo, the two variants
RUNS = {"stage8b": ("both", 0.0), "placebo": ("both", X.PLACEBO_LAG), "hawkes": ("hawkes", 0.0),
        "shock": ("shock", 0.0)}


def stay_out_mode(cfg: dict) -> str:
    """``sim.stay_out`` (default ``none``: Stage 8's conditions only)."""
    mode = str((cfg.get("sim") or {}).get("stay_out", "none"))
    if mode not in SO.MODES:
        raise ValueError(f"sim.stay_out must be one of {SO.MODES}, not {mode!r}")
    return mode


def inputs(st: C.Stock, name: str, etfs: dict, beta: float, factor: float, so, lag: float = 0.0,
           mode: str = "both") -> dict:
    """Stage 8's shift, mask and widening (``stage8.inputs``), with the maker
    also out wherever ``mode``'s conditions hold at the (lagged) decision time."""
    base = S8.inputs(st, name, etfs, beta, factor, lag)
    if mode == "none":
        return base
    if mode not in SO.MODES:
        raise ValueError(f"mode must be one of {SO.MODES}, not {mode!r}")
    Tq = X.decision_times(st.df["time"].to_numpy(dtype=float)) - lag
    out = so.out(Tq, mode)
    active = base["active"] & ~out
    return {**base, "active": active, "active_share": float(active.mean())}


def out_shares(st: C.Stock, name: str, etfs: dict, beta: float, factor: float, so) -> dict:
    """Of the decisions where Stage 8 quotes, the share each condition keeps out."""
    base = S8.inputs(st, name, etfs, beta, factor, 0.0)["active"]
    T = X.decision_times(st.df["time"].to_numpy(dtype=float))
    n = max(int(base.sum()), 1)
    return {f"out_share_{m}": float((so.out(T, m) & base).sum() / n) for m in ("hawkes", "shock", "both")}


def per_stock(st: C.Stock, cfg: dict, name: str, etfs: dict) -> dict:
    p = S8.prior(st.date, name)
    if p["beta"] is None:
        return {"skipped": p["source"]}
    factor = X.widen_factor(p["spread_ticks"] if p["spread_ticks"] is not None else math.nan, name,
                            S8.STAGE8["widen_factor"])
    clock = _time.perf_counter()
    so = SO.StayOut(st.df)
    out = {"prior": p, "widen_factor": factor,
           "stay_out": {**so.summary(), "build_seconds": _time.perf_counter() - clock,
                        **out_shares(st, name, etfs, p["beta"], factor, so)}}
    for run, (mode, lag) in RUNS.items():
        inp = inputs(st, name, etfs, p["beta"], factor, so, lag, mode)
        res, _ = C.run(st, widening=inp["widening"], shift=inp["shift"], active=inp["active"])
        out[run] = {**S8.evaluate(st, res, cfg, True), "x_nonzero_share": inp["x_nonzero_share"],
                    "active_share": inp["active_share"]}
        del res, inp
    return out


def runs(cfg: dict, symbols_arg: str | None = None) -> list[dict]:
    names = S8.fixed_names(cfg)
    etfs = S8.etf_series(cfg)
    stocks, excluded = C.selected(cfg, symbols_arg)
    rows = []
    for symbol, stress in stocks:
        clock = _time.perf_counter()
        C.universe_record_cache[symbol] = C.universe_record(cfg, symbol)
        st = C.prepare(cfg, symbol, stress)
        rows.append({**C.stock_label(st), "symbol": names.get(symbol, symbol), "ticker": symbol,
                     **per_stock(st, cfg, names.get(symbol, symbol), etfs)})
        del st
        print(f"{symbol:<6} stage 8b runs {_time.perf_counter() - clock:6.1f} s", flush=True)
    C.write_json(C.out_dir(cfg, NAME) / "results.json",
                 {"date": str(cfg["universe"]["date"]), "excluded": excluded, "stocks": C.jsonable(rows)})
    return rows


def stay_out_lines(rows: list[dict], res: dict) -> list[str]:
    """The branching-ratio distribution and the stay-out shares, per group (means over stock-days)."""
    lines = ["", "## The two conditions", "",
             "Per stock-day: the fitted branching ratio's 10th percentile, median and 90th percentile over the "
             "day's fits (every whole minute from 9:35, last 300 s), the share of fits that are NaN (fewer than 50 "
             "events or no convergence), the share of seconds shocked, and, of the decisions where Stage 8 quotes, "
             "the share each condition keeps out. Means over stock-days.", "",
             "| group | stock-days | alpha p10 | alpha median | alpha p90 | NaN fits | shocked seconds | "
             "out: Hawkes | out: shock | out: both |", "|---|---|---|---|---|---|---|---|---|---|"]
    res["stay_out"] = {}
    for g in A8.ORDER:
        so = [r["stay_out"] for r in rows if S8.group_of(r) == g and r.get("stay_out")]
        if not so:
            continue
        cell = {k: float(np.nanmean([x[k] if x.get(k) is not None else np.nan for x in so]))
                for k in ("alpha_p10", "alpha_median", "alpha_p90", "nan_share", "shocked_share",
                          "out_share_hawkes", "out_share_shock", "out_share_both")}
        res["stay_out"][g] = {"stock_days": len(so), **cell}
        lines.append(f"| {g} | {len(so)} | " + " | ".join(
            C.num(cell[k], ".3f") for k in ("alpha_p10", "alpha_median", "alpha_p90", "nan_share",
                                            "shocked_share", "out_share_hawkes", "out_share_shock",
                                            "out_share_both")) + " |")
    return lines


VARIANT = {
    "name": NAME, "primary": "stage8b", "label": "Stage 8b", "placebo": "placebo", "variants": ("hawkes", "shock"),
    "title": "Stage 8b: stay out when order flow is self-exciting or the book is shocked",
    "intro": "Pre-registered in docs/02 (\"Stage 8b\"); `scripts/robustness/stage8b.py`. Stage 8b = Stage 8 + "
             "out while the Hawkes branching ratio of market-order arrivals is in the day's top 10% so far, or "
             "within 30 s of a book shock (spread ≥ 2× or depth ≤ 0.5× its trailing 5-min median); the placebo "
             "takes every input 10 minutes earlier. No rebates or fees.",
    "timing": "the timing of the conditions",
    "step1": None, "step1_heading": None, "extra": stay_out_lines,
}


def pool(cfgs: list[Path], out: Path, label: str) -> dict:
    return A8.pool(cfgs, out, label, VARIANT)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--config", default=str(C.DEFAULT_CONFIG))
    p.add_argument("--symbols")
    p.add_argument("--pool", nargs="+", help="day configs to pool for the pass rule")
    p.add_argument("--label", default="December 2025, preliminary")
    p.add_argument("--out", default=str(C.REPO_ROOT / "outputs" / "robustness" / "stage8b"))
    args = p.parse_args(argv)
    if args.pool:
        pool([Path(x) if Path(x).is_absolute() else C.REPO_ROOT / x for x in args.pool], Path(args.out), args.label)
        return 0
    runs(load_config(args.config), args.symbols)
    return 0


if __name__ == "__main__":
    sys.exit(main())
