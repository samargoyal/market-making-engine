"""Canonical data contracts (docs/02-architecture.md).

Two frames cross module boundaries:

* the **market-state frame** every loader emits (one row per step), and
* the **results frame** ``simulator.run`` emits.

Timing convention for a market-state row ``t`` (it is what makes "no
look-ahead" checkable):

* book fields (``mid, best_bid, best_ask, bid_sz, ask_sz``) describe the touch
  at the START of step ``t`` — what the quoter sees when it posts quotes;
* flow fields (``mo_*_vol``, ``*_add_vol``, ``*_cancel_vol``) describe what
  happens DURING step ``t`` — what the posted quotes then face.

So a quote at ``t`` may use book fields at ``t`` and flow fields at ``< t``
only; fills at ``t`` are driven by flow at ``t``.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MARKET_STATE_COLUMNS: tuple[str, ...] = (
    "time",
    "mid",
    "best_bid",
    "best_ask",
    "bid_sz",
    "ask_sz",
    "mo_buy_vol",
    "mo_sell_vol",
    "bid_add_vol",
    "bid_cancel_vol",
    "ask_add_vol",
    "ask_cancel_vol",
)

FLOW_COLUMNS: tuple[str, ...] = (
    "mo_buy_vol",
    "mo_sell_vol",
    "bid_add_vol",
    "bid_cancel_vol",
    "ask_add_vol",
    "ask_cancel_vol",
)

RESULT_COLUMNS: tuple[str, ...] = (
    "time",
    "mid",
    "q",
    "cash",
    "bid",
    "ask",
    "fill_buy",
    "fill_sell",
    "signal",
    "toxicity",
    "equity",
)


def mid_asof(time: np.ndarray, mid: np.ndarray, at: np.ndarray) -> np.ndarray:
    """Mid price in effect at clock times ``at``, under the timing convention.

    Row ``t``'s book is the state BEFORE step ``t``, and ``time[t]`` is when
    step ``t``'s last event happened. So the state at clock time ``T`` is the
    book of the first row whose step happens after ``T``. Before the first
    step that is ``mid[0]``. From the last step's time on it is unknown (the
    frame never holds the state after the last step): NaN.
    """
    time = np.asarray(time, dtype=float)
    mid = np.asarray(mid, dtype=float)
    idx = np.searchsorted(time, np.asarray(at, dtype=float), side="right")
    out = np.full(idx.shape, np.nan)
    known = idx < len(mid)
    out[known] = mid[idx[known]]
    return out


def validate_market_state(df: pd.DataFrame) -> None:
    """Raise ``ValueError`` if ``df`` violates the canonical market-state schema.

    Checks: exact column set and order, non-empty, no NaNs, monotone time,
    a non-crossed touch, ``mid`` equal to the bid/ask average, and
    non-negative sizes and flow volumes.
    """
    if tuple(df.columns) != MARKET_STATE_COLUMNS:
        raise ValueError(
            f"market-state columns must be exactly {list(MARKET_STATE_COLUMNS)}, "
            f"got {list(df.columns)}"
        )
    if len(df) == 0:
        raise ValueError("market-state frame is empty")
    if df.isna().to_numpy().any():
        bad = [c for c in df.columns if df[c].isna().any()]
        raise ValueError(f"market-state frame has NaNs in {bad}")
    if not df["time"].is_monotonic_increasing:
        raise ValueError("time must be monotone increasing")
    if (df["best_ask"] <= df["best_bid"]).any():
        raise ValueError("best_ask must be strictly above best_bid on every row")
    implied_mid = 0.5 * (df["best_bid"] + df["best_ask"])
    if not np.allclose(df["mid"], implied_mid, rtol=0.0, atol=1e-9):
        raise ValueError("mid must equal 0.5*(best_bid+best_ask)")
    for col in ("bid_sz", "ask_sz", *FLOW_COLUMNS):
        if (df[col] < 0).any():
            raise ValueError(f"{col} must be non-negative")
