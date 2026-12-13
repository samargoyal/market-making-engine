"""Stage 5: the microprice fair-value signal (docs/02, "Stage 5 PRIMARY SPEC").

The microprice weights each side of the touch by the OTHER side's size:
``m = (best_bid*ask_sz + best_ask*bid_sz) / (bid_sz + ask_sz)``. Its gap to
the mid is the signal, in price units:

    s = m - mid = half_spread * I,   I = (bid_sz - ask_sz) / (bid_sz + ask_sz)

so a heavy bid (I > 0) puts the fair value above the mid. ``s`` is strictly
inside ``(-half_spread, +half_spread)``. It is 0 when the book is one-sided (a
touch size of 0), locked or crossed, or not finite.

Causality: the signal of step ``t`` reads row ``t``'s book only, which is the
state BEFORE step ``t`` (``schema``): the book the quoter sees when it posts.
``signal_series`` is that, row by row; ``lagged_signal`` (the placebo) reads
an EARLIER row only.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from mm_engine.schema import mid_asof


def _valid(best_bid, best_ask, bid_sz, ask_sz):
    with np.errstate(invalid="ignore"):
        return (np.isfinite(best_bid) & np.isfinite(best_ask) & np.isfinite(bid_sz)
                & np.isfinite(ask_sz) & (bid_sz > 0) & (ask_sz > 0) & (best_ask > best_bid))


def microprice(best_bid: float, best_ask: float, bid_sz: float, ask_sz: float) -> float:
    """Size-weighted touch price; the mid when the book is one-sided, locked
    or crossed (no information), NaN if the prices are not finite."""
    if not (math.isfinite(best_bid) and math.isfinite(best_ask)):
        return math.nan
    if not _valid(best_bid, best_ask, bid_sz, ask_sz):
        return 0.5 * (best_bid + best_ask)
    return (best_bid * ask_sz + best_ask * bid_sz) / (bid_sz + ask_sz)


def imbalance(bid_sz: float, ask_sz: float) -> float:
    """Touch imbalance ``(bid_sz - ask_sz) / (bid_sz + ask_sz)`` in [-1, 1];
    0 when both sizes are 0."""
    total = bid_sz + ask_sz
    return (bid_sz - ask_sz) / total if total > 0 else 0.0


def microprice_signal(state: dict, threshold: float = 0.0) -> float:
    """The signal of one book state: microprice minus mid (price units), 0 for
    a one-sided, locked or crossed book, and 0 while ``|I| < threshold`` (the
    thresholded variant; 0 = no threshold)."""
    _check_threshold(threshold)
    b, a, bs, as_ = state["best_bid"], state["best_ask"], state["bid_sz"], state["ask_sz"]
    if not _valid(b, a, bs, as_):
        return 0.0
    if abs(imbalance(bs, as_)) < threshold:
        return 0.0
    return microprice(b, a, bs, as_) - state["mid"]


def signal_series(df: pd.DataFrame, threshold: float = 0.0) -> np.ndarray:
    """``microprice_signal`` of every row: entry ``t`` reads row ``t`` only."""
    _check_threshold(threshold)
    b, a = df["best_bid"].to_numpy(dtype=float), df["best_ask"].to_numpy(dtype=float)
    bs, as_ = df["bid_sz"].to_numpy(dtype=float), df["ask_sz"].to_numpy(dtype=float)
    mid = df["mid"].to_numpy(dtype=float)
    ok = _valid(b, a, bs, as_)
    total = np.where(ok, bs + as_, 1.0)
    with np.errstate(invalid="ignore"):
        s = np.where(ok, (b * as_ + a * bs) / total - mid, 0.0)
        if threshold > 0:
            s = np.where(np.abs((bs - as_) / total) >= threshold, s, 0.0)
    return s


def lagged_signal(time: np.ndarray, signal: np.ndarray, lag: float) -> np.ndarray:
    """The placebo: at step ``t``, the signal of the book in effect ``lag``
    time units before the last event already seen (``time[t-1] - lag``), by
    ``schema.mid_asof``'s convention. 0 where that is before the first event
    (no lagged book) and at step 0. With ``lag > 0`` the row read is always
    before ``t - 1``: causal."""
    if not lag > 0:
        raise ValueError("lag must be > 0")
    time = np.asarray(time, dtype=float)
    signal = np.asarray(signal, dtype=float)
    out = np.zeros(len(time))
    if len(time) < 2:
        return out
    at = time[:-1] - lag  # step t = 1..n-1 sees time[t-1]
    have = at >= time[0]
    idx = np.searchsorted(time, at, side="right")
    vals = np.zeros(len(at))
    vals[have] = signal[idx[have]]
    out[1:] = vals
    return out


def signal_asof(time: np.ndarray, signal: np.ndarray, at: np.ndarray) -> np.ndarray:
    """The signal of the book in effect at clock times ``at`` (NaN from the
    last step's time on), by ``schema.mid_asof``'s convention."""
    return mid_asof(time, signal, at)


def _check_threshold(threshold: float) -> None:
    if not 0.0 <= threshold < 1.0:
        raise ValueError("threshold must be in [0, 1)")
