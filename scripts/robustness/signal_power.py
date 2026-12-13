"""Stage 5, step 1: the microprice signal's predictive power for the mid
(outputs/<robustness>/signal_power/). No trading.

Pre-registered in docs/02 ("Stage 5 PRIMARY SPEC", step 1) and reported
before any trading run:
- on a clock grid (``robustness.signal.grid_seconds``, 1 s), the signal of the
  book in effect at grid time ``T`` against the mid change
  ``mid(T + H) - mid(T)`` for each horizon ``H`` (1, 5, 10, 30, 60 s): the OLS
  slope (1 = the microprice is an unbiased forecast of the mid at ``H``), the
  correlation, and the sign hit rate on grid points where both are non-zero;
- event time: from each step with a non-zero signal, the share of next mid
  changes in the signal's direction;
- the placebo: the same for the signal lagged by ``placebo_lag`` (600 s, the
  book in effect at ``T - 600``), and the signal's autocorrelation at that lag.
Intervals: block bootstrap on the fixed clock grid of ``block_seconds``
blocks (300 s), 2000 replicates, seed 0. Measured, not gated.

    .venv/Scripts/python scripts/robustness/signal_power.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
from mm_engine.schema import mid_asof  # noqa: E402
from mm_engine.signals import lagged_signal, signal_asof, signal_series  # noqa: E402

NAME = "signal_power"
TITLE = "Stage 5 step 1: the microprice signal's predictive power"
WHAT = ("Here: does the microprice signal (microprice − mid, from the book in effect) predict the "
        "next mid moves on our data? Per stock-day, on a 1 s clock grid: the OLS slope of the mid "
        "change over H on the signal (1 = an unbiased forecast), the correlation and the sign hit "
        "rate; in event time, the share of next mid changes in the signal's direction. The placebo "
        "is the same signal lagged by 10 min. Pre-registered in docs/02; reported before any "
        "trading run. Block-bootstrap 95% intervals (300 s blocks).")
STATS = ("n", "sx", "sy", "sxx", "sxy", "syy", "hit", "eligible")


def settings(cfg: dict) -> dict:
    s = cfg["robustness"]["signal"]
    return {"horizons": [float(h) for h in s["horizons"]], "grid": float(s["grid_seconds"]),
            "lag": float(s["placebo_lag"])}


def _sums(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Per-point contributions to ``STATS``."""
    both = (x != 0) & (y != 0)
    return np.column_stack((np.ones_like(x), x, y, x * x, x * y, y * y,
                            (both & (np.sign(x) == np.sign(y))).astype(float), both.astype(float)))


def _from_sums(S: np.ndarray) -> dict[str, np.ndarray]:
    """slope, correlation and hit rate from summed ``STATS`` (last axis)."""
    n, sx, sy, sxx, sxy, syy, hit, el = (S[..., i] for i in range(len(STATS)))
    with np.errstate(invalid="ignore", divide="ignore"):
        cov = sxy - sx * sy / n
        vx, vy = sxx - sx * sx / n, syy - sy * sy / n
        return {"slope": np.where(vx > 0, cov / vx, np.nan),
                "corr": np.where((vx > 0) & (vy > 0), cov / np.sqrt(vx * vy), np.nan),
                "hit": np.where(el > 0, hit / el, np.nan)}


def regression_stats(T: np.ndarray, x: np.ndarray, y: np.ndarray, t0: float, t_end: float,
                     block: float, reps: int, seed: int, level: float) -> dict:
    """OLS slope of ``y`` on ``x`` (with an intercept), their correlation and
    the sign hit rate, with block-bootstrap intervals: whole clock blocks of
    the fixed grid from ``t0`` resampled with replacement (seeded)."""
    keep = np.isfinite(x) & np.isfinite(y)
    T, x, y = T[keep], x[keep], y[keep]
    out = {"n": int(len(x)), "n_hit": 0}
    if len(x) < 3:
        return {**out, **{k: math.nan for k in ("slope", "corr", "hit")},
                **{f"{k}_ci": [math.nan, math.nan] for k in ("slope", "corr", "hit")}}
    contrib = _sums(x, y)
    point = _from_sums(contrib.sum(axis=0))
    out["n_hit"] = int(contrib[:, 7].sum())
    nb = int(math.floor((t_end - t0) / block)) + 1
    ids = np.floor((T - t0) / block).astype(np.int64)
    S = np.column_stack([np.bincount(ids, weights=contrib[:, i], minlength=nb) for i in range(len(STATS))])
    draws = np.random.default_rng(seed).integers(0, nb, size=(reps, nb))
    reps_stats = _from_sums(S[draws].sum(axis=1))
    for k in ("slope", "corr", "hit"):
        out[k] = float(point[k])
        out[f"{k}_ci"] = C.ci_of(reps_stats[k], level) if nb >= 2 else [math.nan, math.nan]
    return out


def next_move_hits(time: np.ndarray, mid: np.ndarray, s_step: np.ndarray) -> tuple[np.ndarray, ...]:
    """Event time: for each step ``t`` with ``s_step[t] != 0`` and a later mid
    change, whether the next change (the first row after ``t`` whose mid
    differs from row ``t``'s) goes the signal's way. Returns (times, hit,
    eligible) per step."""
    mid = np.asarray(mid, dtype=float)
    n = len(mid)
    chg = np.flatnonzero(mid[1:] != mid[:-1]) + 1
    pos = np.searchsorted(chg, np.arange(n), side="right")
    has = pos < len(chg)
    nxt = np.where(has, chg[np.minimum(pos, max(len(chg) - 1, 0))] if len(chg) else 0, 0)
    direction = np.where(has, np.sign(mid[nxt] - mid), 0.0)
    eligible = has & (s_step != 0)
    hit = eligible & (np.sign(s_step) == direction)
    return np.asarray(time, dtype=float), hit.astype(float), eligible.astype(float)


def event_stats(time, mid, s_step, block, reps, seed, level) -> dict:
    times, hit, el = next_move_hits(time, mid, s_step)
    n = float(el.sum())
    reps_ = C.block_bootstrap(times, hit, el, block, reps, seed, float(times[0]))
    return {"n": int(n), "hit": float(hit.sum() / n) if n else math.nan,
            "hit_ci": C.ci_of(reps_, level) if n else [math.nan, math.nan]}


def power(df, cfg: dict) -> dict:
    """The whole step-1 record of one stock-day."""
    p = settings(cfg)
    rb = cfg["robustness"]
    block = float(rb["block_seconds"])
    reps, seed, level = int(rb["bootstrap_reps"]), int(rb["bootstrap_seed"]), float(rb["ci_level"])
    time = df["time"].to_numpy(dtype=float)
    mid = df["mid"].to_numpy(dtype=float)
    s = signal_series(df)
    t0, t_end = float(time[0]), float(time[-1])
    T = np.arange(t0, t_end, p["grid"])
    x = signal_asof(time, s, T)
    lagged_at = T - p["lag"]
    xp = np.where(lagged_at >= t0, signal_asof(time, s, lagged_at), np.nan)
    m0 = mid_asof(time, mid, T)
    rows = []
    for h in p["horizons"]:
        y = mid_asof(time, mid, T + h) - m0
        rows.append({"horizon": h,
                     "signal": regression_stats(T, x, y, t0, t_end, block, reps, seed, level),
                     "placebo": regression_stats(T, xp, y, t0, t_end, block, reps, seed, level)})
    both = np.isfinite(x) & np.isfinite(xp)
    ac = float(np.corrcoef(x[both], xp[both])[0, 1]) if both.sum() > 2 and x[both].std() > 0 \
        and xp[both].std() > 0 else math.nan
    return {
        "placebo_lag": p["lag"], "grid_seconds": p["grid"], "n_grid": int(np.isfinite(x).sum()),
        "share_nonzero": float(np.mean(x[np.isfinite(x)] != 0)) if np.isfinite(x).any() else math.nan,
        "autocorr_at_lag": ac,
        "horizons": rows,
        "event": {"signal": event_stats(time, mid, s, block, reps, seed, level),
                  "placebo": event_stats(time, mid, lagged_signal(time, s, p["lag"]), block, reps,
                                         seed, level)},
    }


def per_stock(st: C.Stock, cfg: dict) -> dict:
    return power(st.df, cfg)


# --- the report --------------------------------------------------------------------

def _sig(v, ci) -> str:
    if v is None or ci is None or not all(c is not None and math.isfinite(c) for c in ci):
        return "n/a"
    return "> 0" if ci[0] > 0 else "< 0" if ci[1] < 0 else "n.s."


def _med(vals) -> float:
    vals = [v for v in vals if v is not None and math.isfinite(v)]
    return float(np.median(vals)) if vals else math.nan


def _ci_cell(v, ci, spec) -> str:
    if v is None or not math.isfinite(v):
        return "n/a"
    lo, hi = ci if ci else (math.nan, math.nan)
    inner = f" [{lo:{spec}}, {hi:{spec}}]" if lo is not None and math.isfinite(lo) else ""
    return f"{v:{spec}}{inner}"


def report(rows: list[dict], cfg: dict) -> list[str]:
    p = settings(cfg)
    base = [r for r in rows if not r["stress"]]
    n = len(base)
    lines = [
        f"**Pre-registered in docs/02 (Stage 5, step 1), reported before any trading run.** Signal: "
        f"microprice − mid of the book in effect at T; grid {p['grid']:g} s; placebo: the same signal "
        f"lagged by {p['lag']:g} s. Slope 1 = the microprice is an unbiased forecast of the mid at H.",
        "",
        f"**Summary ({n} stocks, stress case apart):** medians over stocks; 'slope > 0' counts stocks "
        "whose block-bootstrap interval for the slope is above 0.",
        "",
        "| horizon | signal slope (median) | slope > 0 / < 0 | correlation (median) | hit rate (median) "
        "| placebo slope (median) | placebo slope > 0 / < 0 | placebo correlation (median) "
        "| placebo hit rate (median) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for i, h in enumerate(p["horizons"]):
        sig = [r["horizons"][i]["signal"] for r in base]
        pla = [r["horizons"][i]["placebo"] for r in base]

        def count(xs):
            c = [_sig(x["slope"], x["slope_ci"]) for x in xs]
            return f"{c.count('> 0')} / {c.count('< 0')}"
        lines.append(
            f"| {h:g} s | {_med(x['slope'] for x in sig):.3f} | {count(sig)} "
            f"| {_med(x['corr'] for x in sig):.3f} | {_med(x['hit'] for x in sig):.1%} "
            f"| {_med(x['slope'] for x in pla):.3f} | {count(pla)} "
            f"| {_med(x['corr'] for x in pla):.3f} | {_med(x['hit'] for x in pla):.1%} |")
    ev, evp = [r["event"]["signal"] for r in base], [r["event"]["placebo"] for r in base]

    def above(xs):
        return sum(1 for x in xs if x["hit_ci"][0] is not None and math.isfinite(x["hit_ci"][0])
                   and x["hit_ci"][0] > 0.5)
    lines += [
        "",
        f"**Event time:** the next mid change goes the signal's way on a median "
        f"{_med(x['hit'] for x in ev):.1%} of steps (above 50% significantly on {above(ev)} of {n} "
        f"stocks); the placebo's median is {_med(x['hit'] for x in evp):.1%} ({above(evp)} of {n}). "
        f"The signal's autocorrelation at the placebo lag: median {_med(r['autocorr_at_lag'] for r in base):.3f}. "
        f"Share of grid points with a non-zero signal: median {_med(r['share_nonzero'] for r in base):.1%}.",
        "",
    ]
    for group, rs in C.split_groups(rows):
        lines += [f"## {group}", "",
                  "| stock | horizon | slope [95% CI] | correlation [95% CI] | hit rate [95% CI] "
                  "| placebo slope [95% CI] | placebo correlation | placebo hit rate |",
                  "|---|---|---|---|---|---|---|---|"]
        for r in rs:
            for x in r["horizons"]:
                s, q = x["signal"], x["placebo"]
                lines.append(
                    f"| {r['symbol']} | {x['horizon']:g} s | {_ci_cell(s['slope'], s['slope_ci'], '.3f')} "
                    f"| {_ci_cell(s['corr'], s['corr_ci'], '.3f')} | {_ci_cell(s['hit'], s['hit_ci'], '.3f')} "
                    f"| {_ci_cell(q['slope'], q['slope_ci'], '.3f')} | {C.num(q['corr'], '.3f')} "
                    f"| {C.num(q['hit'], '.3f')} |")
        lines += ["", "| stock | event-time hit rate [95% CI] (steps) | placebo [95% CI] (steps) "
                  "| autocorrelation at the lag | non-zero share |", "|---|---|---|---|---|"]
        for r in rs:
            e, ep = r["event"]["signal"], r["event"]["placebo"]
            lines.append(f"| {r['symbol']} | {_ci_cell(e['hit'], e['hit_ci'], '.3f')} ({e['n']:,}) "
                         f"| {_ci_cell(ep['hit'], ep['hit_ci'], '.3f')} ({ep['n']:,}) "
                         f"| {C.num(r['autocorr_at_lag'], '.3f')} | {C.num(r['share_nonzero'], '.1%')} |")
        lines.append("")
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
