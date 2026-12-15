"""The taker on extreme touch imbalance (docs/02, "Taker on extreme imbalance"):
a separate strategy, not market making. It crosses the spread only when the
touch imbalance is extreme, holds 5 s and crosses back, paying the full
spread both ways. No rebates, no fees.

* ``I = (qb - qa) / (qb + qa)`` of the book in effect at the decision time
  (``schema.mid_asof``'s row: the first row whose step happens after it);
  NaN for an empty side or a locked or crossed touch.
* Decisions: every distinct timestamp from 10:10 to 15:50. Flat and
  ``|I| >= 0.8``: buy at the ask (``I > 0``) or sell at the bid (``I < 0``)
  of the state in effect at ``u``; $20,000 at the mid, whole shares, capped
  at the displayed size taken. Exit at the touch in effect at ``u + 5 s``
  (the next valid book if that one has an empty side). One position at a
  time; the next entry at the first decision after the exit.
* The placebo takes the entry and its direction from ``I(u - 600 s)``.
* The variant exits at the first mid change after the entry, or at 5 s.

Times are seconds after midnight.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from mm_engine.ofi import valid_book

THRESHOLD = 0.8
NOTIONAL = 20_000.0
HOLD = 5.0
START = 10 * 3600.0 + 10 * 60.0  # 10:10
END = 15 * 3600.0 + 50 * 60.0  # 15:50
PLACEBO_LAG = 600.0
EXITS = ("hold", "first_change")


def imbalance(bid_sz, ask_sz, valid) -> np.ndarray:
    """``(qb - qa) / (qb + qa)``; NaN where the book is not valid."""
    qb, qa = np.asarray(bid_sz, dtype=float), np.asarray(ask_sz, dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = (qb - qa) / (qb + qa)
    return np.where(np.asarray(valid, dtype=bool), out, np.nan)


def rows_at(time: np.ndarray, at: np.ndarray) -> np.ndarray:
    """The row in effect at each clock time (``len(time)`` = past the last step)."""
    return np.searchsorted(np.asarray(time, dtype=float), np.asarray(at, dtype=float), side="right")


def round_trips(df: pd.DataFrame, lag: float = 0.0, exit_rule: str = "hold", threshold: float = THRESHOLD,
                notional: float = NOTIONAL, hold: float = HOLD, start: float = START, end: float = END) -> pd.DataFrame:
    """Every round trip of one stock-day, one row each: entry and exit times,
    side (+1 buy, -1 sell), shares, prices, PnL and its two parts."""
    if exit_rule not in EXITS:
        raise ValueError(f"exit_rule must be one of {EXITS}, not {exit_rule!r}")
    time = df["time"].to_numpy(dtype=float)
    bid, ask = df["best_bid"].to_numpy(dtype=float), df["best_ask"].to_numpy(dtype=float)
    qb, qa = df["bid_sz"].to_numpy(dtype=float), df["ask_sz"].to_numpy(dtype=float)
    mid = df["mid"].to_numpy(dtype=float)
    n = len(time)
    valid = valid_book(bid, ask, qb, qa)
    I = imbalance(qb, qa, valid)
    # the next valid row at or after each row (n if none)
    idx = np.where(valid, np.arange(n), n)
    next_valid = np.minimum.accumulate(idx[::-1])[::-1] if n else idx
    chg = np.flatnonzero(mid[1:] != mid[:-1]) + 1  # rows whose state differs from the previous row's mid

    U = np.unique(time)
    U = U[(U >= start) & (U <= end)]
    r_sig = rows_at(time, U - lag)
    sig = np.where(r_sig < n, I[np.minimum(r_sig, n - 1)], np.nan)
    r_now = rows_at(time, U)
    with np.errstate(invalid="ignore"):
        cand = np.flatnonzero((np.abs(sig) >= threshold) & (r_now < n))
    out, free_after = [], -math.inf
    for k in cand:
        u = U[k]
        if u <= free_after:
            continue
        r = r_now[k]
        if not valid[r]:
            continue
        side = 1 if sig[k] > 0 else -1
        t_exit = u + hold
        if exit_rule == "first_change":
            j = np.searchsorted(chg, r, side="right")  # the first state after r with a different mid
            if j < len(chg):
                t_exit = min(t_exit, time[chg[j] - 1])  # that state appears at its previous step's time
        rx = rows_at(time, np.array([t_exit]))[0]
        if rx >= n:
            continue
        rx = next_valid[rx]
        if rx >= n:
            continue
        shares = math.floor(notional / mid[r])
        shares = min(shares, int(qa[r] if side > 0 else qb[r]))
        if shares < 1:
            continue
        p_in = ask[r] if side > 0 else bid[r]
        p_out = bid[rx] if side > 0 else ask[rx]
        out.append({"t_entry": u, "t_exit": t_exit, "side": side, "shares": shares, "p_in": p_in, "p_out": p_out,
                    "mid_in": mid[r], "mid_out": mid[rx], "signal": float(sig[k])})
        free_after = t_exit
    trips = pd.DataFrame(out, columns=["t_entry", "t_exit", "side", "shares", "p_in", "p_out", "mid_in", "mid_out",
                                       "signal"])
    s, q = trips["side"].to_numpy(dtype=float), trips["shares"].to_numpy(dtype=float)
    trips["pnl"] = s * q * (trips["p_out"] - trips["p_in"])
    trips["move"] = s * q * (trips["mid_out"] - trips["mid_in"])
    trips["spread_paid"] = q * (s * (trips["p_in"] - trips["mid_in"]) + s * (trips["mid_out"] - trips["p_out"]))
    trips["notional"] = q * trips["p_in"]
    return trips


def summarize(trips: pd.DataFrame) -> dict:
    """One stock-day: round trips, net PnL per traded notional (bps of the entry
    notional, a ratio of sums), its parts, the hit rate and dollar PnL."""
    n = len(trips)
    notional = float(trips["notional"].sum()) if n else 0.0

    def bps(col: str) -> float | None:
        return 1e4 * float(trips[col].sum()) / notional if notional else None

    return {"n_trips": n, "pnl": float(trips["pnl"].sum()) if n else 0.0, "notional": notional,
            "pnl_bps": bps("pnl"), "move_bps": bps("move"), "spread_bps": bps("spread_paid"),
            "hit_rate": float(np.mean(trips["move"] > 0)) if n else None,
            "reconciles": bool(np.allclose(trips["pnl"], trips["move"] - trips["spread_paid"], atol=1e-6))
            if n else True}
