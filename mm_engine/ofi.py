"""Stage 8a input (docs/02, "Stage 8a"): the order-flow imbalance at the touch
as a fair-value input, built only from data before each decision.

* ``e_n`` (Cont, Kukanov and Stoikov 2014, level 1): for consecutive book
  states n - 1 -> n (consecutive rows of the frame; row t is the book before
  step t), with best bid b, best ask a and touch sizes qb, qa:
  ``1{b_n >= b_{n-1}} qb_n - 1{b_n <= b_{n-1}} qb_{n-1}
  - 1{a_n <= a_{n-1}} qa_n + 1{a_n >= a_{n-1}} qa_{n-1}``;
  0 if either state has an empty side or a crossed or locked touch.
* ``C(T)``: the cumulative OFI of the book state in effect at clock T, the
  row ``schema.mid_asof`` reads (the first row whose step happens after T).
* ``x(T) = (C(T) - C(T - 5 s)) / D(T)``, with ``D(T)`` the median touch depth
  ``(qb + qa) / 2`` over the previous 300 s on the 1-s clock (as of each whole
  second; read at the last whole second <= T). NaN or 0 depth: NaN ``x``.

The shift ``beta * x * mid``, beta, selective quoting and the placebo are
Stage 8's (``mm_engine.cross_asset``). Times are seconds after midnight.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from mm_engine import cross_asset as X

W_SECONDS = X.W_SECONDS  # the OFI window: Stage 8's w
DEPTH_WINDOW = 300  # s: the depth median over the previous 5 minutes (Stage 8's spread window)


def valid_book(best_bid, best_ask, bid_sz, ask_sz) -> np.ndarray:
    """Both sides present (finite price, positive size) and bid < ask."""
    b, a = np.asarray(best_bid, dtype=float), np.asarray(best_ask, dtype=float)
    qb, qa = np.asarray(bid_sz, dtype=float), np.asarray(ask_sz, dtype=float)
    with np.errstate(invalid="ignore"):
        return np.isfinite(b) & np.isfinite(a) & np.isfinite(qb) & np.isfinite(qa) & (qb > 0) & (qa > 0) & (b < a)


def increments(best_bid, best_ask, bid_sz, ask_sz) -> np.ndarray:
    """``e_n`` for every row (``e_0 = 0``): the change from row n - 1's book to row n's."""
    b, a = np.asarray(best_bid, dtype=float), np.asarray(best_ask, dtype=float)
    qb, qa = np.asarray(bid_sz, dtype=float), np.asarray(ask_sz, dtype=float)
    ok = valid_book(b, a, qb, qa)
    out = np.zeros(len(b))
    if len(b) < 2:
        return out
    both = ok[1:] & ok[:-1]
    with np.errstate(invalid="ignore"):
        e = (np.where(b[1:] >= b[:-1], qb[1:], 0.0) - np.where(b[1:] <= b[:-1], qb[:-1], 0.0)
             - np.where(a[1:] <= a[:-1], qa[1:], 0.0) + np.where(a[1:] >= a[:-1], qa[:-1], 0.0))
    out[1:] = np.where(both, e, 0.0)
    return out


def cumulative(best_bid, best_ask, bid_sz, ask_sz) -> np.ndarray:
    """``C`` per row: the OFI of every book change up to that row's state."""
    return np.cumsum(increments(best_bid, best_ask, bid_sz, ask_sz))


def depth_conditions(time, bid_sz, ask_sz, valid, start: float, end: float) -> dict[str, np.ndarray]:
    """The 1-s clock from ``start`` to ``end`` and, at each second k, the median
    touch depth over seconds k-299..k (NaN until the window is full, and while
    it holds a second with an empty side, as Stage 8's spread median)."""
    depth = np.where(np.asarray(valid, dtype=bool),
                     0.5 * (np.asarray(bid_sz, dtype=float) + np.asarray(ask_sz, dtype=float)), np.nan)
    clock, d = X.one_second_grid(np.asarray(time, dtype=float), depth, start, end)
    med = pd.Series(d).rolling(DEPTH_WINDOW, min_periods=DEPTH_WINDOW).median().to_numpy()
    return {"clock": clock, "depth_median": med}


def depth_at(at, cond: dict[str, np.ndarray]) -> np.ndarray:
    """``D`` at clock times ``at``: the median read at the last whole second <= at."""
    at = np.asarray(at, dtype=float)
    k = np.searchsorted(cond["clock"], np.where(np.isfinite(at), at, -np.inf), side="right") - 1
    return np.where(k >= 0, cond["depth_median"][np.maximum(k, 0)], np.nan)


class Flow:
    """One stock-day's OFI input: build once from the frame's touch columns,
    then read ``x`` at any clock times."""

    def __init__(self, time, best_bid, best_ask, bid_sz, ask_sz, start: float | None = None,
                 end: float | None = None):
        self.time = np.asarray(time, dtype=float)
        valid = valid_book(best_bid, best_ask, bid_sz, ask_sz)
        self.cum = cumulative(best_bid, best_ask, bid_sz, ask_sz)
        lo = self.time[0] if start is None else start
        hi = self.time[-1] if end is None else end
        self.cond = depth_conditions(self.time, bid_sz, ask_sz, valid, lo, hi)

    @classmethod
    def from_frame(cls, df: pd.DataFrame, **kw) -> "Flow":
        return cls(df["time"], df["best_bid"], df["best_ask"], df["bid_sz"], df["ask_sz"], **kw)

    def ofi(self, at, w: float = W_SECONDS) -> np.ndarray:
        """``C(at) - C(at - w)``, both as of their clock times (NaN past the frame's last step)."""
        at = np.asarray(at, dtype=float)
        return X.asof(self.time, self.cum, at) - X.asof(self.time, self.cum, at - w)

    def x(self, at, w: float = W_SECONDS) -> np.ndarray:
        """The input ``x(at) = OFI(at - w, at] / D(at)``; NaN where ``D`` is NaN or 0."""
        d = depth_at(at, self.cond)
        with np.errstate(invalid="ignore", divide="ignore"):
            out = self.ofi(at, w) / d
        out[~(np.isfinite(d) & (d > 0))] = np.nan
        return out


def beta_two(x: np.ndarray, z: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """The two-regressor OLS through 0 of ``y`` on ``x`` and ``z`` (the
    ``etf+ofi`` variant) over the finite triples; NaNs if singular."""
    x, z, y = (np.asarray(v, dtype=float) for v in (x, z, y))
    ok = np.isfinite(x) & np.isfinite(z) & np.isfinite(y)
    m = np.array([[x[ok] @ x[ok], x[ok] @ z[ok]], [x[ok] @ z[ok], z[ok] @ z[ok]]])
    if not np.all(np.isfinite(m)) or abs(np.linalg.det(m)) <= 1e-12 * max(1.0, float(np.abs(m).max()) ** 2):
        return math.nan, math.nan
    b = np.linalg.solve(m, np.array([x[ok] @ y[ok], z[ok] @ y[ok]]))
    return float(b[0]), float(b[1])


def fit_beta(flow: Flow, stock: tuple[np.ndarray, np.ndarray], x_etf: np.ndarray | None = None) -> dict:
    """On the TRAINING day: beta of the stock's log change over the next H s on
    the OFI input (through 0, Stage 8's 1-s clock 10:00-15:50); with
    ``x_etf`` (the ETF input on that clock) also the joint betas of the
    ``etf+ofi`` variant."""
    clock = X.beta_clock()
    x = flow.x(clock)
    t, m = stock
    y = np.log(X.asof(t, m, clock + X.H_SECONDS)) - np.log(X.asof(t, m, clock))
    out = {"beta": X.beta_through_zero(x, y), "n": int(np.sum(np.isfinite(x) & np.isfinite(y)))}
    if x_etf is not None:
        b_etf, b_ofi = beta_two(np.asarray(x_etf, dtype=float), x, y)
        out.update({"joint_beta_etf": b_etf, "joint_beta_ofi": b_ofi})
    return out
