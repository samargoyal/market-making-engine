"""Shared harness for the Phase 2 robustness tests (scripts/robustness/*.py).

Every test runs the headline setup of ``scripts/run_universe.py``, one stock
at a time:
- the stock's LOBSTER files from ``universe.lobster_dir`` (real data);
- dollar sizing at the opening mid;
- in-sample calibration, with tau = the queue run's mean holding time (two
  passes, from ``universe.tau_start``);
- queue fills on order ids (true queue position).

It then changes ONE thing per run and reports the same metrics with
block-bootstrap confidence intervals (``evaluate``). The key conclusion
under test, the same everywhere: with true queue position, our realized
half-spread is <= 0 and our adverse selection is significantly > 0 (the
lower end of its 95% block-bootstrap interval is above 0).

Only stocks whose universe run passed every check (``<universe.out_dir>/
<SYMBOL>.json`` with status ``ok``) are run. No numbers are typed in by
hand: every table is generated from the runs.
"""
from __future__ import annotations

import importlib.util
import json
import math
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from mm_engine import lob, simulator  # noqa: E402
from mm_engine.adverse_selection import spread_decomposition  # noqa: E402
from mm_engine.attribution import (  # noqa: E402
    attribute,
    holding_times,
    inventory_dynamics,
    metrics,
    reconciles,
)
from mm_engine.calibration import apply_calibration, calibrate  # noqa: E402
from mm_engine.config import (  # noqa: E402
    attribution_kwargs,
    flows_observed,
    load_config,
    make_fill_model,
    make_quoter,
)
from mm_engine.schema import mid_asof  # noqa: E402

DEFAULT_CONFIG = REPO_ROOT / "configs" / "nasdaq_2019-07-30.yaml"


def _load_script(name: str):
    path = REPO_ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"{name}_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ru = _load_script("run_universe")


# --- the stocks ----------------------------------------------------------------

@dataclass
class Stock:
    """One stock-day, prepared like the universe run's headline."""

    symbol: str
    date: str
    df: pd.DataFrame
    flow: lob.OrderFlow
    tick: float
    sizing: dict
    tau: float
    params: dict  # calibration at tau
    cfg: dict  # the config with the calibrated quoter and fill, horizon = tau
    sim: dict  # simulator cfg: sizing and tick applied
    stress: bool = False


def universe_symbols(cfg: dict, out_dir: str | None = None) -> list[tuple[str, bool, str | None]]:
    """(symbol, is_stress, skip_reason or None) for the universe basket, from
    the universe run's saved results (``out_dir`` overrides universe.out_dir)."""
    uni = cfg["universe"]
    base = REPO_ROOT / (out_dir or uni["out_dir"])
    rows = []
    for symbol, stress in [(s, False) for s in uni["symbols"]] + [(s, True) for s in uni["stress_symbols"]]:
        path = base / f"{symbol}.json"
        if not path.is_file():
            rows.append((symbol, stress, run_error(base / f"{symbol}.run.json")
                         or f"no universe result in {base}"))
            continue
        rec = json.loads(path.read_text(encoding="utf-8"))
        ok = rec.get("status") == "ok"
        rows.append((symbol, stress, None if ok else f"{rec.get('status')}: {rec.get('skip_reason')}"))
    return rows


def run_error(path: Path) -> str | None:
    """A failed worker's reason from its ``.run.json`` (no ``.json`` is written
    when the worker crashes): the last line of its error, e.g. a calibration
    that cannot run on a stock too thin that day."""
    if not path.is_file():
        return None
    err = json.loads(path.read_text(encoding="utf-8")).get("error")
    if not err:
        return None
    lines = [x.strip() for x in str(err).splitlines() if x.strip()]
    return "worker error: " + (lines[-1] if lines else str(err))


def _day_paths(cfg: dict, symbol: str, date: str | None, lobster_dir: str | None):
    uni, lob_cfg = cfg["universe"], cfg["data"]["lobster"]
    levels, tick = int(lob_cfg["levels"]), float(lob_cfg["tick_size"])
    msg, ob = ru.lobster_paths(REPO_ROOT / (lobster_dir or uni["lobster_dir"]), symbol,
                               str(date or uni["date"]), uni["window"], levels)
    return msg, ob, levels, tick


def load_frame(cfg: dict, symbol: str, date: str | None = None, lobster_dir: str | None = None):
    """The canonical frame and the tick for one stock-day (no order flow)."""
    msg, ob, levels, tick = _day_paths(cfg, symbol, date, lobster_dir)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # the universe run records the loader's warnings
        df = lob.load_lobster(msg, ob, levels=levels, bin_events=1, tick_size=tick)
    return df, tick


def load_day(cfg: dict, symbol: str, date: str | None = None, lobster_dir: str | None = None):
    """The canonical frame, the order flow and the tick for one stock-day."""
    df, tick = load_frame(cfg, symbol, date, lobster_dir)
    msg, ob, levels, _ = _day_paths(cfg, symbol, date, lobster_dir)
    flow = lob.load_lobster_order_flow(msg, ob, levels=levels, bin_events=1)
    return df, flow, tick


def calibrated(cfg: dict, df: pd.DataFrame, tau: float, cap: float,
               skew_spreads_at_half_cap: float | None = None) -> tuple[dict, dict]:
    """In-sample calibration at ``tau``: (params, config with them applied)."""
    s = cfg["calibration"]["skew_spreads_at_half_cap"] if skew_spreads_at_half_cap is None \
        else skew_spreads_at_half_cap
    params = calibrate(df, tau=tau, max_inventory=cap, skew_spreads_at_half_cap=s,
                       dt=cfg["fill"]["dt"])
    return params, apply_calibration({**cfg, "quoter": {**cfg["quoter"], "horizon": tau}}, params)


def sim_cfg(cfg: dict, sizing: dict, tick: float) -> dict:
    return {**cfg["sim"], "quote_size": float(sizing["quote_size"]),
            "max_inventory": sizing["max_inventory"], "tick_size": tick}


def prepare(cfg: dict, symbol: str, stress: bool = False, date: str | None = None,
            lobster_dir: str | None = None, frozen: Stock | None = None) -> Stock:
    """The headline setup for one stock-day.

    ``frozen``: a prepared Stock from ANOTHER day whose sizing (shares), tau
    and calibrated parameters are reused unchanged (out-of-sample). Without
    it: dollar sizing at this day's opening mid, and the universe run's two
    calibration passes.
    """
    uni = cfg["universe"]
    df, flow, tick = load_day(cfg, symbol, date, lobster_dir)
    date = str(date or uni["date"])
    if frozen is not None:
        return Stock(symbol, date, df, flow, tick, dict(frozen.sizing), frozen.tau,
                     dict(frozen.params), frozen.cfg, sim_cfg(frozen.cfg, frozen.sizing, tick), stress)
    sizing = ru.dollar_sizing(float(df["mid"].iloc[0]), uni["quote_notional"],
                              uni["inventory_cap_notional"])
    sim = sim_cfg(cfg, sizing, tick)
    tau_start = float(uni["tau_start"])
    _, c = calibrated(cfg, df, tau_start, sizing["max_inventory"])
    model = make_fill_model({**c["fill"], "fill_model": "queue"}, flow, flows_observed(df))
    first = simulator.run(df, make_quoter(c["quoter"]), model, sim)
    held = holding_times(first)["mean_holding_time"]
    tau = float(held) if math.isfinite(held) and held > 0 else tau_start
    params, c = calibrated(cfg, df, tau, sizing["max_inventory"])
    return Stock(symbol, date, df, flow, tick, sizing, tau, params, c, sim, stress)


def run(stock: Stock, quoter=None, fill: dict | None = None, sim: dict | None = None,
        c: dict | None = None, widening=None, shift=None, active=None):
    """One backtest of ``stock`` with overrides: (results, fill model).

    ``fill`` overrides the fill section (``fill_model``: queue by default;
    ``queue_mode: proportional`` drops the order ids). ``sim`` overrides the
    simulator cfg. ``c`` replaces the calibrated config (e.g. a recalibration).
    ``quoter`` replaces the calibrated A-S quoter. ``widening`` is a per-step
    widening schedule (``simulator.run``; controls only). ``shift`` and
    ``active`` are Stage 8's per-step fair-value shift and quoting mask
    (``simulator.run``).
    """
    c = c or stock.cfg
    fill_cfg = {**c["fill"], "fill_model": "queue", "queue_mode": "orders", **(fill or {})}
    flow = stock.flow if fill_cfg["fill_model"] == "queue" and fill_cfg["queue_mode"] != "proportional" \
        else None
    model = make_fill_model(fill_cfg, flow, flows_observed(stock.df))
    results = simulator.run(stock.df, quoter or make_quoter(c["quoter"]), model,
                            {**stock.sim, **(sim or {})}, widening=widening, shift=shift, active=active)
    return results, model


# --- the baseline quoters (simulator hook ``quotes_for_book``) -----------------

class JoinTouchQuoter:
    """Baseline (a): always join the best bid and the best ask; no skew. The
    inventory cap still pulls a side."""

    def quotes_for_book(self, book: dict, q: float, seen: float):
        return book["best_bid"], book["best_ask"]


class RandomSideQuoter:
    """Baseline (b), a placebo: ONE side at the touch, chosen at random (seeded)
    afresh in every clock block of ``interval`` (by the last seen event's
    time). It rests at the touch like the A-S quoter, but its direction
    carries no information about inventory or flow."""

    def __init__(self, interval: float, seed: int):
        if interval <= 0:
            raise ValueError("interval must be > 0")
        self.interval = float(interval)
        self.rng = np.random.default_rng(seed)
        self._block = None
        self._side = 0

    def quotes_for_book(self, book: dict, q: float, seen: float):
        block = math.floor(seen / self.interval) if math.isfinite(seen) else -1
        if block != self._block:
            self._block, self._side = block, int(self.rng.integers(2))
        return (book["best_bid"], math.nan) if self._side == 0 else (math.nan, book["best_ask"])


class WindowQuoter:
    """The calibrated A-S quoter, quoting only while the last seen event is in
    ``[start, end)`` (both sides pulled outside). Infinite-horizon mode only:
    there the quotes do not depend on the clock fraction."""

    def __init__(self, inner, start: float, end: float):
        if getattr(inner, "mode", "infinite") != "infinite":
            raise ValueError("WindowQuoter needs an infinite-horizon quoter")
        self.inner, self.start, self.end = inner, float(start), float(end)

    def quotes_for_book(self, book: dict, q: float, seen: float):
        if not (self.start <= seen < self.end):
            return math.nan, math.nan
        return self.inner.quotes(book["mid"], q, 0.0)


# --- evaluation ------------------------------------------------------------------

def fill_markouts(results: pd.DataFrame, horizon: float) -> dict:
    """Per fill (buys, then sells): time, effective and realized half-spread,
    volume, as ``adverse_selection.spread_decomposition`` computes them."""
    time = results["time"].to_numpy(dtype=float)
    mid = results["mid"].to_numpy(dtype=float)
    later = mid_asof(time, mid, time + horizon)
    known = np.isfinite(later)
    fb, fs = results["fill_buy"].to_numpy(dtype=float), results["fill_sell"].to_numpy(dtype=float)
    bid, ask = results["bid"].to_numpy(dtype=float), results["ask"].to_numpy(dtype=float)
    buy, sell = (fb > 0) & known, (fs > 0) & known
    return {
        "time": np.concatenate((time[buy], time[sell])),
        "effective": np.concatenate((mid[buy] - bid[buy], ask[sell] - mid[sell])),
        "realized": np.concatenate((later[buy] - bid[buy], ask[sell] - later[sell])),
        "volume": np.concatenate((fb[buy], fs[sell])),
    }


def block_ids(times: np.ndarray, block: float, t0: float) -> tuple[np.ndarray, int]:
    """Dense block index of each time, clock blocks of ``block`` from ``t0``."""
    ids = np.floor((np.asarray(times, dtype=float) - t0) / block).astype(np.int64)
    _, inverse = np.unique(ids, return_inverse=True)
    return inverse, (int(inverse.max()) + 1 if len(inverse) else 0)


def block_bootstrap(times: np.ndarray, num: np.ndarray, den: np.ndarray | None, block: float,
                    reps: int, seed: int, t0: float | None = None) -> np.ndarray:
    """Replicates of ``sum(num) / sum(den)`` (or ``sum(num)`` with ``den`` None),
    resampling whole clock blocks with replacement. Seeded, deterministic."""
    times = np.asarray(times, dtype=float)
    if len(times) == 0:
        return np.full(reps, np.nan)
    inverse, n = block_ids(times, block, times.min() if t0 is None else t0)
    if n < 2:
        return np.full(reps, np.nan)
    s_num = np.bincount(inverse, weights=np.asarray(num, dtype=float), minlength=n)
    draws = np.random.default_rng(seed).integers(0, n, size=(reps, n))
    if den is None:
        return s_num[draws].sum(axis=1)
    s_den = np.bincount(inverse, weights=np.asarray(den, dtype=float), minlength=n)
    return s_num[draws].sum(axis=1) / s_den[draws].sum(axis=1)


def paired_bootstrap(series: list[tuple[np.ndarray, np.ndarray, np.ndarray | None]], t0: float,
                     t_end: float, block: float, reps: int, seed: int) -> list[np.ndarray]:
    """Replicates of ``sum(num) / sum(den)`` (or ``sum(num)``) for SEVERAL runs
    of the same day on the SAME resampled clock blocks, so the difference of
    two runs' replicates is a paired bootstrap of their difference.

    ``series``: one ``(times, num, den or None)`` per run. Blocks are the
    fixed clock grid ``floor((time - t0) / block)`` up to ``t_end``, empty ones
    included (a block where one run has no fills still counts for the
    other). Seeded, deterministic; NaN replicates where a denominator is 0.
    """
    n = int(math.floor((t_end - t0) / block)) + 1
    if n < 2:
        return [np.full(reps, np.nan) for _ in series]
    draws = np.random.default_rng(seed).integers(0, n, size=(reps, n))
    out = []
    for times, num, den in series:
        ids = np.floor((np.asarray(times, dtype=float) - t0) / block).astype(np.int64)
        s_num = np.bincount(ids, weights=np.asarray(num, dtype=float), minlength=n)
        if den is None:
            out.append(s_num[draws].sum(axis=1))
            continue
        s_den = np.bincount(ids, weights=np.asarray(den, dtype=float), minlength=n)
        d = s_den[draws].sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            out.append(np.where(d > 0, s_num[draws].sum(axis=1) / np.where(d > 0, d, 1.0), np.nan))
    return out


def ci_of(reps: np.ndarray, level: float) -> list[float]:
    """Percentile interval; NaN if any replicate is NaN."""
    return _ci(reps, level)


def _ci(reps: np.ndarray, level: float) -> list[float]:
    if not np.isfinite(reps).all():
        return [math.nan, math.nan]
    a = 100 * (1 - level) / 2
    return [float(np.percentile(reps, a)), float(np.percentile(reps, 100 - a))]


def evaluate(stock: Stock, results: pd.DataFrame, cfg: dict, horizon: float | None = None,
             costs: dict | None = None, rows: slice | np.ndarray | None = None,
             sizing: dict | None = None) -> dict:
    """The metrics of one run, with block-bootstrap intervals.

    ``horizon``: the Harris markout (default ``eval.markout_horizon``).
    ``costs``: ``attribution.attribute`` keyword arguments (default from cfg).
    ``sizing``: quote_size / max_inventory of a run that changed them.
    ``rows``: evaluate on these rows only (a time window): fills inside them,
    whose markouts still read the mid after the window, and PnL = the equity
    change over the window, marked to the mid, before exit cost and fees.
    """
    rb = cfg["robustness"]
    horizon = float(horizon or cfg["eval"]["markout_horizon"])
    block = max(float(rb["block_seconds"]), horizon)
    reps, seed, level = int(rb["bootstrap_reps"]), int(rb["bootstrap_seed"]), float(rb["ci_level"])
    costs = attribution_kwargs(cfg) if costs is None else costs
    size = {**stock.sizing, **(sizing or {})}  # a run with other sizing says so

    full = results
    part = results if rows is None else results.iloc[rows] if isinstance(rows, slice) \
        else results[rows]
    m = fill_markouts(full, horizon)
    if rows is not None:
        t_lo, t_hi = part["time"].iloc[0], part["time"].iloc[-1]
        keep = (m["time"] >= t_lo) & (m["time"] <= t_hi)
        m = {k: v[keep] for k, v in m.items()}
    w = m["volume"]
    adverse = m["effective"] - m["realized"]
    vol = float(w.sum())
    point = {k: float(w @ m[k] / vol) if vol else math.nan for k in ("effective", "realized")}
    point["adverse"] = point["effective"] - point["realized"] if vol else math.nan
    if rows is None:  # the engine's own split must agree with ours
        engine = spread_decomposition(full, horizon)
        if vol and abs(engine["adverse_selection"] - point["adverse"]) > 1e-12:
            raise AssertionError("fill_markouts disagrees with spread_decomposition")

    t0 = float(full["time"].iloc[0])
    as_reps = block_bootstrap(m["time"], w * adverse, w, block, reps, seed, t0)
    re_reps = block_bootstrap(m["time"], w * m["realized"], w, block, reps, seed, t0)

    equity = np.concatenate(([0.0], part["equity"].to_numpy(dtype=float)))
    if rows is None:
        attr = attribute(part, **costs)
        extra = attr["total_pnl_net"] - attr["total_pnl_gross"]  # exit cost and fees, fixed
    else:
        attr, extra = None, 0.0
        equity -= _equity_before(results, part)
        equity[0] = 0.0
    dpnl = np.diff(equity)
    pnl_reps = block_bootstrap(part["time"].to_numpy(dtype=float), dpnl, None, block, reps,
                               seed, t0) + extra
    risk = metrics(part)
    gross = float(equity[-1])
    net = gross + extra
    span = float(part["time"].iloc[-1] - part["time"].iloc[0])
    n_fills = risk["n_buy_fills"] + risk["n_sell_fills"]
    as_se = float(np.std(as_reps, ddof=1)) if np.isfinite(as_reps).all() else math.nan
    as_ci, re_ci = _ci(as_reps, level), _ci(re_reps, level)
    return {
        "horizon": horizon,
        "block_seconds": block,
        "n_fills": int(n_fills),
        "fills_per_minute": 60.0 * n_fills / span if span > 0 else math.nan,
        "fill_rate": risk["fill_rate"],
        "filled_volume": risk["filled_volume"],
        "traded_notional": risk["traded_notional"],
        "effective": point["effective"],
        "realized": point["realized"],
        "realized_ci": re_ci,
        "adverse": point["adverse"],
        "adverse_se": as_se,
        "adverse_ci": as_ci,
        "adverse_z": point["adverse"] / as_se if as_se and math.isfinite(as_se) else math.nan,
        "adverse_over_half_spread": point["adverse"] / point["effective"]
        if point["effective"] else math.nan,
        "pnl_gross": gross,
        "pnl_net": net,
        "pnl_ci": _ci(pnl_reps, level),
        "fees": attr["fees"] if attr else 0.0,
        "pnl_bps_of_notional": 1e4 * net / risk["traded_notional"] if risk["traded_notional"] else math.nan,
        "share_steps_at_cap": inventory_dynamics(part, interval=stock.tau,
                                                 max_inventory=size["max_inventory"],
                                                 quote_size=float(size["quote_size"]))[
            "share_steps_at_cap"],
        "final_inventory": float(part["q"].iloc[-1]),
        "inventory_min": risk["inventory_min"],
        "inventory_max": risk["inventory_max"],
        "mean_holding_time": holding_times(part)["mean_holding_time"] if rows is None else None,
        "reconciled": bool(reconciles(attr)) if attr else None,
        "conclusion_holds": conclusion_holds(point["realized"], as_ci),
    }


def _equity_before(results: pd.DataFrame, part: pd.DataFrame) -> float:
    """Equity at the end of the row just before ``part`` (0 if it starts the day)."""
    first = results.index.get_loc(part.index[0])
    return float(results["equity"].iloc[first - 1]) if first > 0 else 0.0


def conclusion_holds(realized: float, adverse_ci: list[float]) -> bool | None:
    """The key conclusion: realized half-spread <= 0 and adverse selection
    significantly > 0 (its interval's lower end above 0). None without fills."""
    if not (math.isfinite(realized) and math.isfinite(adverse_ci[0])):
        return None
    return bool(realized <= 0.0 and adverse_ci[0] > 0.0)


# --- output ------------------------------------------------------------------------

def out_dir(cfg: dict, name: str) -> Path:
    path = REPO_ROOT / cfg["robustness"]["out_dir"] / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        return None if not math.isfinite(float(obj)) else float(obj)
    return obj


def write_json(path: Path, obj) -> None:
    path.write_text(json.dumps(jsonable(obj), indent=1), encoding="utf-8")


def cents(x, signed: bool = True) -> str:
    if x is None or not math.isfinite(x):
        return "n/a"
    return f"{100 * x:+.3f}" if signed else f"{100 * x:.3f}"


def cents_ci(ci) -> str:
    if ci is None or ci[0] is None or not all(math.isfinite(v) for v in ci):
        return "n/a"
    return f"[{100 * ci[0]:+.3f}, {100 * ci[1]:+.3f}]"


def num(x, spec: str, scale: float = 1.0) -> str:
    """format(scale * x, spec), or 'n/a' when x is missing or not finite (a
    no-fill run; JSON stores NaN as null)."""
    if x is None or not math.isfinite(x):
        return "n/a"
    return format(scale * x, spec)


def usd(x) -> str:
    if x is None or not math.isfinite(x):
        return "n/a"
    return f"-${-x:,.0f}" if x < 0 else f"${x:,.0f}"


def usd_ci(ci) -> str:
    if ci is None or not all(v is not None and math.isfinite(v) for v in ci):
        return "n/a"
    return f"[{usd(ci[0])}, {usd(ci[1])}]"


def verdict(v) -> str:
    return {True: "holds", False: "**fails**", None: "no fills"}[v]


def metric_header() -> tuple[str, str]:
    return ("fills | fill rate | adverse sel. (¢) [95% CI] | z | realized (¢) [95% CI] "
            "| AS / half-spread | net PnL [95% CI] | PnL (bps of notional) | conclusion",
            "---|---|---|---|---|---|---|---|---")


def metric_cells(e: dict) -> str:
    return (f"{e['n_fills']:,} | {num(e['fill_rate'], '.4f')} | {cents(e['adverse'])} {cents_ci(e['adverse_ci'])} "
            f"| {num(e['adverse_z'], '.1f')} | {cents(e['realized'])} {cents_ci(e['realized_ci'])} "
            f"| {num(e['adverse_over_half_spread'], '.2f')} | {usd(e['pnl_net'])} {usd_ci(e['pnl_ci'])} "
            f"| {num(e['pnl_bps_of_notional'], '+.2f')} | {verdict(e['conclusion_holds'])}")


def parse_args(description: str, argv=None):
    import argparse

    p = argparse.ArgumentParser(description=description)
    p.add_argument("--config", default=str(DEFAULT_CONFIG), help="config YAML (default: %(default)s)")
    p.add_argument("--symbols", help="comma-separated subset of the universe basket")
    p.add_argument("--summaries-only", action="store_true",
                   help="rewrite summary.md from the saved results.json; run nothing")
    p.add_argument("--merge", action="store_true",
                   help="fold the --symbols run into the saved results.json instead of replacing it")
    return p.parse_args(argv)


def selected(cfg: dict, symbols_arg: str | None) -> tuple[list[tuple[str, bool]], list[tuple[str, str]]]:
    """(stocks to run, excluded stocks with reasons)."""
    wanted = None if not symbols_arg else {s.strip().upper() for s in symbols_arg.split(",") if s.strip()}
    run_list, excluded = [], []
    for symbol, stress, reason in universe_symbols(cfg):
        if wanted is not None and symbol not in wanted:
            continue
        if reason:
            excluded.append((symbol, reason))
        else:
            run_list.append((symbol, stress))
    return run_list, excluded


def header_lines(title: str, cfg: dict, excluded: list[tuple[str, str]], what: str) -> list[str]:
    uni, rb = cfg["universe"], cfg["robustness"]
    lines = [
        f"# {title}",
        "",
        f"Real data: Nasdaq TotalView-ITCH sample day {uni['date']}, main venue, 9:30-16:00, "
        "converted to LOBSTER format by itch-book. Generated by "
        f"`scripts/robustness/` from the runs; nothing typed in by hand.",
        "",
        f"Setup (the headline): ${uni['quote_notional']:,.0f} quotes and a "
        f"${uni['inventory_cap_notional']:,.0f} cap at the opening mid; in-sample calibration "
        "(quotes = mid ± the median touch half-spread, linear inventory skew); tau = the queue "
        "run's holding time; queue fills on order ids; the defaults: best case for the maker on "
        "latency and post-only (zero latency, instant requotes, crossing adds post-only), hidden "
        "fills off (conservative), no fees, no quotes in the first "
        f"{float(cfg['sim'].get('open_hold') or 0):g} s after the open; unless a row says "
        f"otherwise. Intervals: {100 * rb['ci_level']:g}% percentile block bootstrap, "
        f"{rb['block_seconds']:g} s clock blocks (or the markout horizon if longer), "
        f"{rb['bootstrap_reps']} replicates, seed {rb['bootstrap_seed']}. Markout "
        f"{cfg['eval']['markout_horizon']:g} s unless a row says otherwise. 'fills' counts every "
        "fill; the adverse-selection split uses the fills with a full markout before the close "
        "(the universe summary's fill count is that smaller number).",
        "",
        "**Key conclusion tested:** with true queue position, our realized half-spread is "
        "≤ 0 and our adverse selection is significantly > 0 (the lower end of its interval is "
        "above 0). " + what,
        "",
    ]
    if excluded:
        lines += ["Excluded stocks: " + "; ".join(f"**{s}** ({r})" for s, r in excluded) + ".", ""]
    return lines


# --- the driver ------------------------------------------------------------------

def universe_record(cfg: dict, symbol: str) -> dict:
    path = REPO_ROOT / cfg["universe"]["out_dir"] / f"{symbol}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def stock_label(st: Stock) -> dict:
    rec = universe_record_cache.get(st.symbol, {})
    return {"symbol": st.symbol, "stress": st.stress, "date": st.date,
            "tick_type": rec.get("tick_type"), "quote_size": st.sizing["quote_size"],
            "max_inventory": st.sizing["max_inventory"], "tau": st.tau,
            "open_mid": st.sizing["open_mid"]}


universe_record_cache: dict = {}


def merged_rows(cfg: dict, saved: list[dict], new: list[dict]) -> tuple[list[dict], list[tuple[str, str]]]:
    """``new`` rows replace the saved rows of the same stocks; saved rows of
    stocks the universe no longer passes are dropped. Rows in basket order,
    and the excluded list of the WHOLE basket."""
    basket = universe_symbols(cfg)
    order = [s for s, _, _ in basket]
    passing = {s for s, _, reason in basket if not reason}
    ran = {r["symbol"] for r in new}
    rows = [r for r in saved if r["symbol"] in passing and r["symbol"] not in ran] + jsonable(new)
    rows.sort(key=lambda r: order.index(r["symbol"]))
    return rows, [(s, reason) for s, _, reason in basket if reason]


def run_tests(modules, cfg: dict, symbols_arg: str | None = None, merge: bool = False) -> dict:
    """Run each test module's ``per_stock`` on every selected stock, loading
    each stock once, then write each module's results.json and summary.md.
    ``merge``: fold the new stocks into the saved results.json instead of
    replacing it (for adding stocks without re-running the others)."""
    import gc
    import time as _time

    stocks, excluded = selected(cfg, symbols_arg)
    rows = {m.NAME: [] for m in modules}
    for symbol, stress in stocks:
        universe_record_cache[symbol] = universe_record(cfg, symbol)
        clock = _time.perf_counter()
        st = prepare(cfg, symbol, stress)
        for m in modules:
            t0 = _time.perf_counter()
            rows[m.NAME].append({**stock_label(st), **m.per_stock(st, cfg)})
            print(f"{symbol:<6} {m.NAME:<14} {_time.perf_counter() - t0:7.1f} s", flush=True)
        del st
        gc.collect()
        print(f"{symbol:<6} done in {_time.perf_counter() - clock:.1f} s", flush=True)
    for m in modules:
        path = out_dir(cfg, m.NAME) / "results.json"
        out, excl = rows[m.NAME], excluded
        if merge and path.is_file():
            saved = json.loads(path.read_text(encoding="utf-8"))["stocks"]
            out, excl = merged_rows(cfg, saved, rows[m.NAME])
        write_json(path, {"excluded": excl, "stocks": out})
        write_summary(m, cfg)
    return rows


def write_summary(module, cfg: dict) -> Path:
    """summary.md from the saved results.json. A fresh run and a later rebuild
    go through the same JSON, so they write the same file."""
    d = out_dir(cfg, module.NAME)
    saved = json.loads((d / "results.json").read_text(encoding="utf-8"))
    excluded = [tuple(x) for x in saved["excluded"]]
    lines = header_lines(module.TITLE, cfg, excluded, module.WHAT) + module.report(saved["stocks"], cfg)
    path = d / "summary.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {path}")
    return path


def main_for(module, argv=None) -> int:
    args = parse_args(module.TITLE, argv)
    cfg = load_config(args.config)
    if args.summaries_only:
        write_summary(module, cfg)
    else:
        run_tests([module], cfg, args.symbols, merge=args.merge)
    return 0


def split_groups(rows: list[dict]) -> list[tuple[str, list[dict]]]:
    """Rows grouped as the universe summary does: large-tick, small-tick, stress."""
    groups = [("Large-tick: median spread of one tick", [r for r in rows if not r["stress"] and r["tick_type"] == "large-tick"]),
              ("Small-tick: median spread of two ticks or more", [r for r in rows if not r["stress"] and r["tick_type"] != "large-tick"]),
              ("Stress case, reported separately", [r for r in rows if r["stress"]])]
    return [(g, rs) for g, rs in groups if rs]


def miss_reason(e: dict) -> str:
    """Which half of the conclusion rule a run fails (realized <= 0 AND the
    adverse-selection interval above 0)."""
    why = []
    if e["realized"] is not None and e["realized"] > 0:
        lo = (e.get("realized_ci") or [None])[0]
        why.append("realized > 0" + (" (significant)" if lo is not None and lo > 0
                                     else " (its interval includes 0)"))
    ci = e.get("adverse_ci") or [None]
    if ci[0] is None or not ci[0] > 0:
        why.append("adverse-selection interval reaches 0")
    return "; ".join(why) or "n/a"


def pnl_cell(e: dict) -> str:
    ci = e.get("pnl_ci") or [None, None]
    return (f"{num(e['pnl_net'], ',.0f')} [{num(ci[0], ',.0f')}, {num(ci[1], ',.0f')}] "
            f"({num(e.get('pnl_bps_of_notional'), '+.2f')} bps)")


def tally(evals: list[dict]) -> str:
    """'holds in a of b runs' over evaluation dicts (no-fill runs not counted)."""
    v = [e["conclusion_holds"] for e in evals if e.get("conclusion_holds") is not None]
    return f"holds in {sum(v)} of {len(v)} runs" + ("" if all(v) else f" ({len(v) - sum(v)} fail)")
