"""Stage 8 inputs (docs/02, "Stage 8 PRIMARY SPEC"): cross-asset fair value and
selective quoting, built only from data before each decision.

* ``x``: at a decision, the log change of the ETF mid over the last
  ``w = 5`` s, as of the decision's information time (``schema.mid_asof``,
  never later). The ETF move is the mean of SPY's and QQQ's; SPY uses QQQ's,
  QQQ uses SPY's (``etf_x``).
* ``beta``: the OLS slope through 0 of the stock's log mid change over the
  next ``H = 5`` s on ``x``, on a 1-s clock from 10:00 to 15:50 of the
  TRAINING day (``fit_beta``).
* the selection mask: quote only while the touch spread is at or above its
  median over the previous 5 minutes (1-s clock) AND the realized
  volatility of the mid over the last 60 s (root mean square of its 1-s
  changes) is at or below its median over the previous 30 minutes; never
  before 10:10 (``selection_mask``).
* the placebo takes ``x`` and both conditions from 10 minutes earlier
  (``lag``); it also stays out before 10:10.

A decision at step ``t`` sees the state at ``time[t-1]``
(``decision_times``). Times are seconds after midnight.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from mm_engine.schema import mid_asof

W_SECONDS = 5.0  # the ETF move's window
H_SECONDS = 5.0  # beta's forward horizon
BETA_START = 10 * 3600.0  # beta's 1-s clock: 10:00 ...
BETA_END = 15 * 3600.0 + 50 * 60.0  # ... to 15:50
STAY_OUT_UNTIL = 10 * 3600.0 + 10 * 60.0  # 10:10: too little history before
SPREAD_WINDOW = 300  # s: the spread's median over the previous 5 minutes
RV_WINDOW = 60  # s: realized volatility over the last 60 s
RV_MEDIAN_WINDOW = 1800  # s: its median over the previous 30 minutes
PLACEBO_LAG = 600.0  # s: the time-shifted placebo
ETFS = ("SPY", "QQQ", "IWM")


def decision_times(time: np.ndarray) -> np.ndarray:
    """The information time of each step's decision: ``time[t-1]`` (-inf at t = 0)."""
    time = np.asarray(time, dtype=float)
    return np.concatenate(([-np.inf], time[:-1]))


def asof(time: np.ndarray, values: np.ndarray, at: np.ndarray) -> np.ndarray:
    """``values`` (a frame column) in effect at clock times ``at`` (``schema.mid_asof``);
    NaN for ``at`` = -inf or past the frame's last step."""
    at = np.asarray(at, dtype=float)
    out = mid_asof(time, values, np.where(np.isfinite(at), at, -np.inf))
    out[~np.isfinite(at)] = np.nan
    return out


def log_move(time: np.ndarray, mid: np.ndarray, at: np.ndarray, w: float = W_SECONDS) -> np.ndarray:
    """log mid(at) − log mid(at − w), both as of their clock times."""
    at = np.asarray(at, dtype=float)
    return np.log(asof(time, mid, at)) - np.log(asof(time, mid, at - w))


def etf_x(symbol: str, moves: dict[str, np.ndarray]) -> np.ndarray:
    """The ETF move for ``symbol`` from SPY's and QQQ's moves at the same times:
    SPY uses QQQ's, QQQ uses SPY's, every other instrument (IWM included) the
    mean of the two."""
    if symbol == "SPY":
        return np.asarray(moves["QQQ"], dtype=float)
    if symbol == "QQQ":
        return np.asarray(moves["SPY"], dtype=float)
    return 0.5 * (np.asarray(moves["SPY"], dtype=float) + np.asarray(moves["QQQ"], dtype=float))


def beta_through_zero(x: np.ndarray, y: np.ndarray) -> float:
    """OLS slope through 0 of ``y`` on ``x`` over the finite pairs; NaN without variation."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    sxx = float(x[ok] @ x[ok])
    return float(x[ok] @ y[ok]) / sxx if sxx > 0 else math.nan


def beta_clock(start: float = BETA_START, end: float = BETA_END) -> np.ndarray:
    """The 1-s clock beta is sampled on."""
    return np.arange(start, end + 0.5, 1.0)


def fit_beta(symbol: str, stock: tuple[np.ndarray, np.ndarray],
             etfs: dict[str, tuple[np.ndarray, np.ndarray]]) -> dict:
    """beta of one stock on the TRAINING day: the stock's log change over the
    next H s regressed (through 0) on x, on the 1-s clock 10:00-15:50.
    ``stock`` and each of ``etfs["SPY"]``, ``etfs["QQQ"]`` are (time, mid)."""
    clock = beta_clock()
    x = etf_x(symbol, {e: log_move(*etfs[e], clock) for e in ("SPY", "QQQ")})
    t, m = stock
    y = np.log(asof(t, m, clock + H_SECONDS)) - np.log(asof(t, m, clock))
    ok = np.isfinite(x) & np.isfinite(y)
    return {"beta": beta_through_zero(x, y), "n": int(ok.sum())}


def one_second_grid(time: np.ndarray, values: np.ndarray, start: float, end: float) -> tuple[np.ndarray, np.ndarray]:
    """(clock, values as of each whole second from ``start`` to ``end``)."""
    clock = np.arange(math.ceil(start), math.floor(end) + 0.5, 1.0)
    return clock, asof(time, values, clock)


def rolling_conditions(clock: np.ndarray, spread: np.ndarray, mid: np.ndarray) -> dict[str, np.ndarray]:
    """On the 1-s clock: the spread's median over the previous 5 minutes, the
    realized volatility over the last 60 s and that volatility's median over
    the previous 30 minutes. Each value at second k uses seconds <= k only;
    NaN until its window is full."""
    s = pd.Series(np.asarray(spread, dtype=float))
    d2 = pd.Series(np.diff(np.asarray(mid, dtype=float), prepend=np.nan) ** 2)
    rv = np.sqrt(d2.rolling(RV_WINDOW, min_periods=RV_WINDOW).mean())
    return {"clock": np.asarray(clock, dtype=float),
            "spread_median": s.rolling(SPREAD_WINDOW, min_periods=SPREAD_WINDOW).median().to_numpy(),
            "rv": rv.to_numpy(),
            "rv_median": rv.rolling(RV_MEDIAN_WINDOW, min_periods=RV_MEDIAN_WINDOW).median().to_numpy()}


def selection_mask(at: np.ndarray, spread_now: np.ndarray, cond: dict[str, np.ndarray],
                   stay_out_until: float = STAY_OUT_UNTIL, clock_at: np.ndarray | None = None) -> np.ndarray:
    """Quote (True) at information times ``at`` only if both conditions hold
    there: ``spread_now`` (the touch spread in effect at ``at``) >= the 5-min
    median, and the 60-s volatility <= its 30-min median, each read at the
    last whole second <= ``clock_at`` (default ``at``). Never before
    ``stay_out_until``; a NaN condition (too little history) stays out."""
    at = np.asarray(at, dtype=float)
    when = at if clock_at is None else np.asarray(clock_at, dtype=float)
    clock = cond["clock"]
    k = np.searchsorted(clock, np.where(np.isfinite(when), when, -np.inf), side="right") - 1
    known = k >= 0
    kk = np.where(known, k, 0)
    med, rv, rv_med = (np.where(known, cond[c][kk], np.nan) for c in ("spread_median", "rv", "rv_median"))
    with np.errstate(invalid="ignore"):
        ok = (np.asarray(spread_now, dtype=float) >= med) & (rv <= rv_med)
    return ok & np.isfinite(med) & np.isfinite(rv_med) & (at >= stay_out_until)


def widen_factor(training_spread_ticks: float, symbol: str, factor: float = 2.0) -> float:
    """``factor`` for a stock whose median touch spread on the training day is
    at least 3 ticks; 1 for every other stock and for the ETFs."""
    if symbol in ETFS or not (math.isfinite(training_spread_ticks) and training_spread_ticks >= 3.0 - 1e-9):
        return 1.0
    return float(factor)
