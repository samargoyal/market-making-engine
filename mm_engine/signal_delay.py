"""Stage 5 signal delay (docs/02, pre-registered 2026-12-15; descriptive, report
only): the microprice signal's predictive power when it is acted on ``d``
after the book changes.

Timing (``schema``): row ``t``'s book is the state BEFORE step ``t``, so the
book in effect at clock time ``T`` is row ``searchsorted(time, T, "right")``.

- A **decision point** is a distinct timestamp ``u`` at which the signal
  changes: the book after every event at ``u`` (the row in effect at ``u``)
  has a different signal from the book before ``u`` (the first row at ``u``).
  The signal used is ``x(u)``, that of the row in effect at ``u``.
- The action is at ``a = u + d``. ``m_a`` is the mid in effect at ``a``.
  Targets use only events strictly after ``a``: the next mid change
  (``m_next - m_a``) and ``mid(a + H) - m_a``.
- The placebo reads the book in effect at ``u - lag`` (step 1's 10 min).
"""
from __future__ import annotations

import math

import numpy as np

from mm_engine.schema import mid_asof
from mm_engine.signals import signal_asof

NEXT = "next mid change"


def decision_points(time: np.ndarray, signal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``(u, row)``: each distinct timestamp ``u`` at which the signal changes,
    and the row in effect at ``u`` (the book after every event at ``u``).
    A timestamp with no row after it is not a decision point."""
    time = np.asarray(time, dtype=float)
    s = np.asarray(signal, dtype=float)
    if len(time) == 0:
        return np.empty(0), np.empty(0, dtype=np.int64)
    if np.any(np.diff(time) < 0):
        raise ValueError("time must be non-decreasing")
    u, first = np.unique(time, return_index=True)
    after = np.append(first[1:], len(time))  # the first row whose step is after u
    keep = after < len(time)
    u, first, after = u[keep], first[keep], after[keep]
    changed = s[after] != s[first]
    return u[changed], after[changed].astype(np.int64)


def next_change_rows(mid: np.ndarray, rows: np.ndarray) -> np.ndarray:
    """For each row ``r``: the first row ``k > r`` whose mid differs from
    ``mid[r]``, or -1 if the mid never changes again."""
    mid = np.asarray(mid, dtype=float)
    rows = np.asarray(rows, dtype=np.int64)
    chg = np.flatnonzero(mid[1:] != mid[:-1]) + 1
    pos = np.searchsorted(chg, rows, side="right")
    has = pos < len(chg)
    out = np.full(len(rows), -1, dtype=np.int64)
    out[has] = chg[pos[has]]
    return out


def targets(time: np.ndarray, mid: np.ndarray, u: np.ndarray, delay: float,
            horizons) -> dict[str, np.ndarray]:
    """The targets of acting at ``a = u + delay``: ``{NEXT: y, "<H> s": y, ...}``,
    each measured from the mid in effect at ``a`` (NaN where dropped), plus
    ``"m_a"``. Only events strictly after ``a`` enter a target."""
    time = np.asarray(time, dtype=float)
    mid = np.asarray(mid, dtype=float)
    a = np.asarray(u, dtype=float) + float(delay)
    n = len(time)
    ja = np.searchsorted(time, a, side="right")
    known = ja < n
    m_a = np.full(len(a), np.nan)
    m_a[known] = mid[ja[known]]
    k = next_change_rows(mid, np.where(known, ja, 0))
    k[~known] = -1
    y_next = np.full(len(a), np.nan)
    y_next[k >= 0] = mid[k[k >= 0]] - m_a[k >= 0]
    out = {"m_a": m_a, NEXT: y_next}
    for h in horizons:
        out[f"{float(h):g} s"] = mid_asof(time, mid, a + float(h)) - m_a
    return out


def stats(x: np.ndarray, y: np.ndarray) -> dict:
    """Step 1's statistics on the points where both are finite: the OLS slope
    of ``y`` on ``x`` with an intercept, the correlation, and the sign hit
    rate on points where both are non-zero (``signal_power``)."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    keep = np.isfinite(x) & np.isfinite(y)
    x, y = x[keep], y[keep]
    both = (x != 0) & (y != 0)
    n_hit = int(both.sum())
    out = {"n": int(len(x)), "n_hit": n_hit,
           "hit": float(np.mean(np.sign(x[both]) == np.sign(y[both]))) if n_hit else math.nan,
           "slope": math.nan, "corr": math.nan}
    if len(x) < 3:
        return out
    dx, dy = x - x.mean(), y - y.mean()
    vx, vy, cov = float(dx @ dx), float(dy @ dy), float(dx @ dy)
    if vx > 0:
        out["slope"] = cov / vx
        if vy > 0:
            out["corr"] = cov / math.sqrt(vx * vy)
    return out


def stock_day(time: np.ndarray, mid: np.ndarray, signal: np.ndarray, delays, horizons,
              lag: float) -> dict:
    """The whole record of one stock-day: per delay and target, the signal's
    statistics on every decision point, and the signal's and the placebo's on
    the points that have a placebo (``u - lag`` at or after the first event)."""
    if not lag > 0:
        raise ValueError("lag must be > 0")
    time = np.asarray(time, dtype=float)
    mid = np.asarray(mid, dtype=float)
    signal = np.asarray(signal, dtype=float)
    u, rows = decision_points(time, signal)
    x = signal[rows]
    at = u - float(lag)
    has_p = at >= time[0] if len(time) else np.zeros(0, dtype=bool)
    xp = np.full(len(u), np.nan)
    xp[has_p] = signal_asof(time, signal, at[has_p])
    k0 = next_change_rows(mid, rows)
    wait = np.full(len(u), np.nan)
    wait[k0 >= 0] = time[k0[k0 >= 0] - 1] - u[k0 >= 0]  # step k-1 moved the mid
    finite = np.isfinite(wait)
    rec = {"n_points": int(len(u)), "n_placebo_points": int(has_p.sum()),
           "median_wait": float(np.median(wait[finite])) if finite.any() else math.nan,
           "delays": []}
    for d in delays:
        ys = targets(time, mid, u, float(d), horizons)
        row = {"delay": float(d),
               "moved_before_action": float(np.mean(wait[finite] <= float(d))) if finite.any() else math.nan,
               "targets": {}}
        for name, y in ys.items():
            if name == "m_a":
                continue
            row["targets"][name] = {"signal": stats(x, y),
                                    "signal_common": stats(x[has_p], y[has_p]),
                                    "placebo": stats(xp[has_p], y[has_p])}
        rec["delays"].append(row)
    return rec
