"""Stage 8b's stay-out conditions (docs/02, "Stage 8b"), built only from data
at or before each decision.

* Condition 1, self-exciting order flow: a Hawkes branching ratio fitted to
  market-order arrivals (the distinct timestamps of steps with market-order
  volume) on the last 300 s, at every whole minute from 9:35
  (``rolling_fits``). Stay out while the latest fit at a whole minute <= T
  is at or above the 90th percentile of the day's fits so far, itself
  included, with at least 30 earlier finite fits (``hawkes_trigger``,
  ``latest``). A NaN fit never triggers and never enters the percentile.
* Condition 2, a book shock: at whole second k the touch spread is at least
  2 x its median over seconds k-300..k-1, or the touch depth (qb + qa) / 2
  at most 0.5 x its median over the same seconds, or a side is empty
  (``shock_seconds``). Stay out if a shock held at any whole second in
  [T - 30 s, T] (``shock_out``).

Times are seconds after midnight.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from mm_engine import cross_asset as X
from mm_engine import hawkes as H
from mm_engine.ofi import valid_book

FIT_WINDOW = 300.0  # s: the Hawkes fit's window
FIT_EVERY = 60.0  # s: a fit at every whole minute ...
FIT_START = 9 * 3600.0 + 35 * 60.0  # ... from 9:35
TOP = 0.90  # stay out at or above the day's 90th percentile so far
MIN_FITS = 30  # earlier finite fits needed before the trigger can fire
SHOCK_SPREAD = 2.0  # spread >= 2 x its trailing median
SHOCK_DEPTH = 0.5  # depth <= 0.5 x its trailing median
SHOCK_WINDOW = 300  # s: the trailing median, excluding the current second
SHOCK_WAIT = 30.0  # s: out until 30 s after the last shocked second
MODES = ("none", "hawkes", "shock", "both")


def event_times(time, mo_buy_vol, mo_sell_vol) -> np.ndarray:
    """The distinct timestamps of steps with market-order volume (both sides)."""
    time = np.asarray(time, dtype=float)
    vol = np.asarray(mo_buy_vol, dtype=float) + np.asarray(mo_sell_vol, dtype=float)
    return np.unique(time[vol > 0])


def fit_times(start: float, end: float) -> np.ndarray:
    """Every whole minute from ``max(start, 9:35)`` rounded up, to ``end``."""
    first = max(FIT_START, math.ceil(start / FIT_EVERY) * FIT_EVERY)
    return np.arange(first, end + 1e-9, FIT_EVERY)


def rolling_fits(events: np.ndarray, times: np.ndarray) -> np.ndarray:
    """The branching ratio fitted on ``(T - 300, T]`` at each fit time ``T`` (NaN if not fitted)."""
    events = np.asarray(events, dtype=float)
    out = np.full(len(times), np.nan)
    for i, T in enumerate(times):
        lo, hi = np.searchsorted(events, [T - FIT_WINDOW, T], side="right")
        f = H.fit(events[lo:hi], T - FIT_WINDOW, T)
        out[i] = f["alpha"] if f["converged"] else np.nan
    return out


def hawkes_trigger(alpha: np.ndarray, top: float = TOP, min_fits: int = MIN_FITS) -> np.ndarray:
    """Per fit: at or above the ``top`` percentile of the day's finite fits up to
    and including it, with at least ``min_fits`` earlier finite fits."""
    alpha = np.asarray(alpha, dtype=float)
    out = np.zeros(len(alpha), dtype=bool)
    seen: list[float] = []
    for i, a in enumerate(alpha):
        if not math.isfinite(a):
            continue
        earlier = len(seen)
        seen.append(a)
        if earlier >= min_fits:
            out[i] = a >= np.percentile(seen, 100 * top)
    return out


def latest(at: np.ndarray, times: np.ndarray, flags: np.ndarray) -> np.ndarray:
    """``flags`` of the latest fit time <= each ``at`` (False before the first)."""
    at = np.asarray(at, dtype=float)
    k = np.searchsorted(times, np.where(np.isfinite(at), at, -np.inf), side="right") - 1
    return np.where(k >= 0, np.asarray(flags, dtype=bool)[np.maximum(k, 0)], False)


def shock_seconds(clock: np.ndarray, spread: np.ndarray, depth: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """Per whole second of ``clock``: a shock (spread >= 2 x, or depth <= 0.5 x,
    the median over the previous 300 s, the current second excluded; or an
    invalid book). Too little history: only an invalid book is a shock."""
    s = pd.Series(np.where(valid, spread, np.nan))
    d = pd.Series(np.where(valid, depth, np.nan))
    s_med = s.rolling(SHOCK_WINDOW, min_periods=SHOCK_WINDOW).median().shift(1).to_numpy()
    d_med = d.rolling(SHOCK_WINDOW, min_periods=SHOCK_WINDOW).median().shift(1).to_numpy()
    with np.errstate(invalid="ignore"):
        wide = np.isfinite(s_med) & (np.asarray(spread, dtype=float) >= SHOCK_SPREAD * s_med)
        thin = np.isfinite(d_med) & (np.asarray(depth, dtype=float) <= SHOCK_DEPTH * d_med)
    return (wide | thin | ~np.asarray(valid, dtype=bool)) & np.isfinite(np.asarray(clock, dtype=float))


def shock_clock(time, best_bid, best_ask, bid_sz, ask_sz, start: float, end: float) -> dict[str, np.ndarray]:
    """The 1-s clock as of each whole second, its shocked seconds and the last
    shocked second at or before each."""
    time = np.asarray(time, dtype=float)
    ok = valid_book(best_bid, best_ask, bid_sz, ask_sz).astype(float)
    spread = np.asarray(best_ask, dtype=float) - np.asarray(best_bid, dtype=float)
    depth = 0.5 * (np.asarray(bid_sz, dtype=float) + np.asarray(ask_sz, dtype=float))
    clock, sg = X.one_second_grid(time, spread, start, end)
    _, dg = X.one_second_grid(time, depth, start, end)
    _, vg = X.one_second_grid(time, ok, start, end)
    valid = np.nan_to_num(vg, nan=0.0) > 0.5
    shocked = shock_seconds(clock, sg, dg, valid)
    last = pd.Series(np.where(shocked, clock, np.nan)).ffill().to_numpy()
    return {"clock": clock, "shocked": shocked, "last_shock": last}


def shock_out(at: np.ndarray, sc: dict[str, np.ndarray], wait: float = SHOCK_WAIT) -> np.ndarray:
    """Out if a shock held at a whole second in ``[at - wait, at]``."""
    at = np.asarray(at, dtype=float)
    k = np.searchsorted(sc["clock"], np.where(np.isfinite(at), at, -np.inf), side="right") - 1
    last = np.where(k >= 0, sc["last_shock"][np.maximum(k, 0)], np.nan)
    with np.errstate(invalid="ignore"):
        return np.isfinite(last) & (last >= at - wait)


class StayOut:
    """One stock-day's two conditions: build once from the frame, then read
    either at any decision times (the placebo reads them 600 s earlier)."""

    def __init__(self, df: pd.DataFrame):
        time = df["time"].to_numpy(dtype=float)
        self.events = event_times(time, df["mo_buy_vol"], df["mo_sell_vol"])
        self.fit_times = fit_times(time[0], time[-1])
        self.alpha = rolling_fits(self.events, self.fit_times)
        self.trigger = hawkes_trigger(self.alpha)
        self.shock = shock_clock(time, df["best_bid"], df["best_ask"], df["bid_sz"], df["ask_sz"], time[0], time[-1])

    def out(self, at: np.ndarray, mode: str) -> np.ndarray:
        """True where the condition(s) of ``mode`` keep the maker out at ``at``."""
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}, not {mode!r}")
        at = np.asarray(at, dtype=float)
        h = latest(at, self.fit_times, self.trigger) if mode in ("hawkes", "both") else np.zeros(len(at), bool)
        s = shock_out(at, self.shock) if mode in ("shock", "both") else np.zeros(len(at), bool)
        return h | s

    def summary(self) -> dict:
        a = self.alpha[np.isfinite(self.alpha)]
        q = np.percentile(a, [10, 50, 90]) if a.size else [math.nan] * 3
        return {"fits": int(len(self.alpha)), "nan_share": float(np.mean(~np.isfinite(self.alpha)))
                if len(self.alpha) else math.nan, "alpha_p10": float(q[0]), "alpha_median": float(q[1]),
                "alpha_p90": float(q[2]), "events": int(self.events.size),
                "shocked_share": float(np.mean(self.shock["shocked"])) if len(self.shock["shocked"]) else math.nan}
