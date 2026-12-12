"""Adverse selection: Harris's effective / realized spread split (docs/02).

For a liquidity provider who buys at ``p`` when the mid is ``m``, and sees
the mid at ``m_h`` one markout horizon ``h`` later:

* effective half-spread ``e = m - p``: earned against the mid at the fill;
* realized half-spread ``r = m_h - p``: what is left after the mid moves;
* adverse selection ``e - r = m - m_h``: the move against the provider.

Sells mirror this. Averages are volume-weighted. ``h`` is in the frame's time
unit (seconds for LOBSTER), and the mid at ``t + h`` follows the timing
convention (``schema.mid_asof``). Fills whose markout falls past the end of
the data are left out.

``adverse_selection_se`` is a block-bootstrap standard error of that
volume-weighted mean (``block_bootstrap_se``): fills are grouped into clock
blocks of ``max(SE_BLOCK, h)`` and whole blocks are resampled, so serial
correlation inside a block (one sweep's many partial fills, a trend) is kept.
The plain iid formula understated it, by 4-6x for the market's trades.

Stage 2 pulls ``spread_decomposition``, ``market_spread_decomposition`` and
the markout curve forward; ``ToxicityEstimator`` and the toxicity ablation are
Stage 4.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from mm_engine.schema import mid_asof

SE_BLOCK = 300.0  # clock block for the bootstrap, in time units (5 min on LOBSTER)
SE_REPS = 2000  # bootstrap replicates
SE_SEED = 0


def block_bootstrap_se(
    times: np.ndarray,
    values: np.ndarray,
    weights: np.ndarray,
    block: float,
    reps: int = SE_REPS,
    seed: int = SE_SEED,
) -> float:
    """Standard error of ``sum(w * x) / sum(w)`` by a block bootstrap.

    Observations are grouped into clock blocks ``floor((time - time_0) / block)``;
    each replicate draws as many blocks as there are (non-empty ones), with
    replacement, and recomputes the weighted mean. Seeded, so deterministic.
    NaN with fewer than two blocks.
    """
    if block <= 0:
        raise ValueError("block must be > 0")
    times = np.asarray(times, dtype=float)
    if len(times) == 0:
        return float("nan")
    ids = np.floor((times - times.min()) / block).astype(np.int64)
    _, inverse = np.unique(ids, return_inverse=True)
    n_blocks = int(inverse.max()) + 1
    if n_blocks < 2:
        return float("nan")
    weights = np.asarray(weights, dtype=float)
    num = np.bincount(inverse, weights=weights * np.asarray(values, dtype=float), minlength=n_blocks)
    den = np.bincount(inverse, weights=weights, minlength=n_blocks)
    draws = np.random.default_rng(seed).integers(0, n_blocks, size=(reps, n_blocks))
    est = num[draws].sum(axis=1) / den[draws].sum(axis=1)
    return float(np.std(est, ddof=1))


def _split(effective: np.ndarray, realized: np.ndarray, volume: np.ndarray, horizon: float,
           times: np.ndarray, se_block: float = SE_BLOCK) -> dict:
    adverse = effective - realized
    n = len(volume)
    if n == 0:
        nan = float("nan")
        return {
            "effective_half_spread": nan,
            "realized_half_spread": nan,
            "adverse_selection": nan,
            "adverse_selection_se": nan,
            "n_fills": 0,
            "volume": 0.0,
            "horizon": float(horizon),
        }
    w = volume / volume.sum()
    se = block_bootstrap_se(times, adverse, volume, max(float(se_block), float(horizon)))
    return {
        "effective_half_spread": float(w @ effective),
        "realized_half_spread": float(w @ realized),
        "adverse_selection": float(w @ adverse),
        "adverse_selection_se": se,
        "n_fills": int(n),
        "volume": float(volume.sum()),
        "horizon": float(horizon),
    }


def _decompose(time, mid, buy_px, buy_vol, sell_px, sell_vol, horizon: float) -> dict:
    """Provider-side split for buys at ``buy_px`` and sells at ``sell_px`` (per row)."""
    if horizon <= 0:
        raise ValueError("horizon must be > 0")
    later = mid_asof(time, mid, np.asarray(time, dtype=float) + horizon)
    known = np.isfinite(later)
    buy = (buy_vol > 0) & known
    sell = (sell_vol > 0) & known
    effective = np.concatenate((mid[buy] - buy_px[buy], sell_px[sell] - mid[sell]))
    realized = np.concatenate((later[buy] - buy_px[buy], sell_px[sell] - later[sell]))
    volume = np.concatenate((buy_vol[buy], sell_vol[sell]))
    times = np.concatenate((np.asarray(time, dtype=float)[buy], np.asarray(time, dtype=float)[sell]))
    return _split(effective, realized, volume, horizon, times)


def spread_decomposition(results: pd.DataFrame, horizon: float) -> dict:
    """Harris split of OUR fills in a ``simulator.run`` results frame.

    Returns effective_half_spread, realized_half_spread, adverse_selection
    (all volume-weighted, price units), adverse_selection_se (block-bootstrap
    standard error of that weighted mean; module docstring), n_fills, volume
    and horizon.
    """
    time = results["time"].to_numpy(dtype=float)
    mid = results["mid"].to_numpy(dtype=float)
    return _decompose(
        time,
        mid,
        results["bid"].to_numpy(dtype=float),
        results["fill_buy"].to_numpy(dtype=float),
        results["ask"].to_numpy(dtype=float),
        results["fill_sell"].to_numpy(dtype=float),
        horizon,
    )


def market_spread_decomposition(df: pd.DataFrame, horizon: float) -> dict:
    """Harris split of the MARKET's trades, from the resting side's point of view.

    A buy market order at step ``t`` is booked as a provider sale at the
    step's best ask, a sell market order as a provider purchase at the best
    bid. Hidden executions inside the spread are booked at the touch too,
    which overstates their effective (and realized) half-spread; the
    canonical frame does not carry their prices. So are Nasdaq's
    price-to-comply executions, which print one tick through the displayed
    touch they drain (2019-07-30 main venue: 1.6% of AAPL's and 3.4% of
    MSFT's visible volume, +$0.0002 / +$0.0003 on the effective half-spread).
    """
    time = df["time"].to_numpy(dtype=float)
    mid = df["mid"].to_numpy(dtype=float)
    return _decompose(
        time,
        mid,
        df["best_bid"].to_numpy(dtype=float),
        df["mo_sell_vol"].to_numpy(dtype=float),
        df["best_ask"].to_numpy(dtype=float),
        df["mo_buy_vol"].to_numpy(dtype=float),
        horizon,
    )


def markout_curve(df: pd.DataFrame, results: pd.DataFrame | None, horizons) -> list[dict]:
    """The split at each horizon: the market's, and ours if ``results`` is given."""
    rows = []
    for h in horizons:
        row = {"horizon": float(h), "market": market_spread_decomposition(df, h)}
        if results is not None:
            row["ours"] = spread_decomposition(results, h)
        rows.append(row)
    return rows


def realized_zero_crossing(horizons, realized) -> float | None:
    """First horizon at which the realized half-spread reaches zero, or None.

    Linear interpolation between the last positive point and the first
    non-positive one. A curve that starts at or below zero crosses at its
    first horizon. Horizons with no estimate (NaN: no fills) are skipped.
    """
    h = np.asarray(horizons, dtype=float)
    r = np.asarray(realized, dtype=float)
    known = np.isfinite(r)
    h, r = h[known], r[known]
    below = np.flatnonzero(r <= 0)
    if len(below) == 0:
        return None
    k = int(below[0])
    if k == 0:
        return float(h[0])
    return float(h[k - 1] + (h[k] - h[k - 1]) * r[k - 1] / (r[k - 1] - r[k]))


def describe_realized_curve(horizons, realized, unit: str = "") -> str:
    """Where a markout curve's realized half-spread reaches zero, in words.

    Says whether the curve is already non-positive at its first horizon (so
    there is no crossing to interpolate), and whether it is positive again at
    its last one (impact that reverts). NaN points are skipped.
    """
    h = np.asarray(horizons, dtype=float)
    r = np.asarray(realized, dtype=float)
    known = np.isfinite(r)
    if not known.any():
        return "no estimate at any markout"
    h, r = h[known], r[known]
    crossing = realized_zero_crossing(h, r)
    if crossing is None:
        return f"stays positive out to {h[-1]:g}{unit}"
    if r[0] <= 0:
        text = f"already <= 0 at the first markout ({h[0]:g}{unit})"
    else:
        text = f"reaches zero at ~{crossing:.3g}{unit}"
    if r[-1] > 0:
        text += f"; positive again by {h[-1]:g}{unit}"
    return text
