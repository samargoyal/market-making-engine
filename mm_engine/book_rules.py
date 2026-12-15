"""Imbalance-timed cancels and joining newly formed levels (docs/02, item 4):
the per-step arrays ``simulator.run`` takes (``active`` and ``join``).

Timing: row ``t``'s book is the state before step ``t``, seen at
``time[t-1]``. The maker decides at the first step of each timestamp
(``decision_rows``; latency 0, no requote interval), so a rule read at
decision ``t`` uses row ``t``'s book or earlier rows only.

* (4a) cancels: at a decision, ``I = (qb - qa) / (qb + qa)`` of row ``t``'s
  book. ``I >= 0.8`` pulls the ask, ``I <= -0.8`` the bid; an invalid book
  pulls nothing. The placebo reads ``I`` of the state in effect 600 s before
  ``time[t-1]`` (nothing in the session's first 600 s).
* (4b) joins: a level is new on the bid at decision ``t`` when row ``t``'s
  best bid is above the previous decision's (on the ask, below), both books
  valid. The join flags are the new levels. The placebo puts the same number
  of flags per side on decisions drawn at random (seed 0) among those whose
  level on that side is not new (both books valid, not the first decision).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from mm_engine.ofi import valid_book
from mm_engine.taker import imbalance, rows_at

THRESHOLD = 0.8
PLACEBO_LAG = 600.0
SEED = 0


def decision_rows(time) -> np.ndarray:
    """True at the first step of each timestamp: where the maker decides
    (freeze on, latency 0, no requote interval)."""
    time = np.asarray(time, dtype=float)
    out = np.ones(len(time), dtype=bool)
    if len(time) > 1:
        out[1:] = time[1:] != time[:-1]
    return out


def _book(df: pd.DataFrame):
    bid, ask = df["best_bid"].to_numpy(dtype=float), df["best_ask"].to_numpy(dtype=float)
    qb, qa = df["bid_sz"].to_numpy(dtype=float), df["ask_sz"].to_numpy(dtype=float)
    return bid, ask, qb, qa, valid_book(bid, ask, qb, qa)


def cancel_mask(df: pd.DataFrame, lag: float = 0.0, threshold: float = THRESHOLD) -> np.ndarray:
    """The ``(len(df), 2)`` quoting mask of (4a): False on the side pulled.

    ``lag`` 0 reads row ``t``'s book at decision ``t``; the placebo
    (``lag`` = 600 s) reads the state in effect at ``time[t-1] - lag``, and
    nothing where that is before the first event (``signals.lagged_signal``'s
    convention; ``time[t-1] - lag`` is then always before ``t``). Rows
    that are not decisions stay True (the simulator reads the mask only at
    decisions).
    """
    if lag < 0:
        raise ValueError("lag must be >= 0")
    time = df["time"].to_numpy(dtype=float)
    _, _, qb, qa, valid = _book(df)
    I = imbalance(qb, qa, valid)
    n = len(time)
    dec = decision_rows(time)
    if lag > 0:  # Stage 5's lagged-signal convention: nothing before the first event
        at = np.concatenate(([-np.inf], time[:-1])) - lag if n else time
        r = np.minimum(rows_at(time, at), max(n - 1, 0))
        sig = np.where(at >= (time[0] if n else 0.0), I[r] if n else I, np.nan)
    else:
        sig = I
    mask = np.ones((n, 2), dtype=bool)
    with np.errstate(invalid="ignore"):
        mask[:, 0] = ~(dec & (sig <= -threshold))  # bid pulled: sellers heavy
        mask[:, 1] = ~(dec & (sig >= threshold))  # ask pulled: buyers heavy
    return mask


def new_levels(df: pd.DataFrame, tick: float) -> tuple[np.ndarray, np.ndarray]:
    """``(new, defined)``, both ``(len(df), 2)`` bool (bid, ask).

    ``defined``: a decision other than the first, with row ``t``'s book and
    the previous decision's both valid. ``new``: defined, and row ``t``'s
    best bid above the previous decision's (ask: below), compared in whole
    ticks.
    """
    if tick <= 0:
        raise ValueError("tick must be > 0")
    time = df["time"].to_numpy(dtype=float)
    bid, ask, _, _, valid = _book(df)
    n = len(time)
    new = np.zeros((n, 2), dtype=bool)
    defined = np.zeros((n, 2), dtype=bool)
    d = np.flatnonzero(decision_rows(time))
    if len(d) < 2:
        return new, defined
    cur, prev = d[1:], d[:-1]
    ok = valid[cur] & valid[prev]
    b = np.where(valid, np.rint(np.nan_to_num(bid) / tick), 0).astype(np.int64)  # whole ticks
    a = np.where(valid, np.rint(np.nan_to_num(ask) / tick), 0).astype(np.int64)
    defined[cur, 0] = defined[cur, 1] = ok
    new[cur, 0] = ok & (b[cur] > b[prev])
    new[cur, 1] = ok & (a[cur] < a[prev])
    return new, defined


def join_flags(df: pd.DataFrame, tick: float) -> np.ndarray:
    """The join flags of (4b): a new level on that side."""
    return new_levels(df, tick)[0]


def placebo_join_flags(df: pd.DataFrame, tick: float, seed: int = SEED) -> np.ndarray:
    """The random-timing placebo of (4b): per side (bid, then ask, one seeded
    generator), as many flags as there are new levels, placed on decisions
    drawn without replacement among those where the level is defined and
    not new (all of them if there are fewer)."""
    new, defined = new_levels(df, tick)
    rng = np.random.default_rng(seed)
    out = np.zeros_like(new)
    for i in range(2):
        pool = np.flatnonzero(defined[:, i] & ~new[:, i])
        k = min(int(new[:, i].sum()), len(pool))
        if k:
            out[rng.choice(pool, size=k, replace=False), i] = True
    return out


def pulled_share(mask: np.ndarray, time) -> dict:
    """Of the decisions: the share with a side pulled, and each side's share."""
    dec = decision_rows(time)
    n = int(dec.sum())
    m = np.asarray(mask, dtype=bool)[dec]
    if not n:
        return {"decisions": 0, "any": float("nan"), "bid": float("nan"), "ask": float("nan")}
    return {"decisions": n, "any": float((~m).any(axis=1).mean()),
            "bid": float((~m[:, 0]).mean()), "ask": float((~m[:, 1]).mean())}
