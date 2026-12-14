"""Synthetic informed-flow limit-order book (Stage 0).

Lets the whole pipeline run with no downloaded data. It is NOT market data and
must always be labelled as synthetic wherever results from it are reported.

Model (one row per step ``t``, timing per ``schema.py``):

* A latent efficient price ``v`` follows a Gaussian random walk with per-step
  standard deviation ``sigma``: ``v[t+1] = v[t] + sigma * z[t]``.
* The touch is ``v`` rounded onto the tick grid with a constant one-tick
  spread: ``best_bid = tick * floor(v / tick)``, ``best_ask = best_bid + tick``.
  (A large-tick stock regime, e.g. AAPL/MSFT, where the spread is almost always
  one tick.)
* Market orders arrive as two independent Poisson streams with total rate
  ``mo_rate`` per step. Flow is **informed**: during step ``t`` a market order
  is a buy with probability ``0.5 * (1 + info_strength * sign(z[t]))``, i.e. it
  leans toward the latent move that the mid reveals at ``t+1``. With
  ``info_strength = 0`` flow carries no information (no adverse selection);
  with ``info_strength = 1`` every market order trades in the direction of the
  next move.
* Market-order sizes are geometric on {1, 2, ...} with mean ``mo_size_mean``.
* Touch sizes are drawn i.i.d. per step as ``1 + Poisson(depth_mean - 1)``.

Placeholder until Stage 3: touch sizes have no queue dynamics, and the four
add/cancel columns are emitted as 0.0 (allowed by the schema). Stage 3 replaces
this with internally consistent add/cancel/execute queue flows.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from mm_engine.schema import MARKET_STATE_COLUMNS, validate_market_state


def _market_order_volume(
    rng: np.random.Generator, counts: np.ndarray, mo_size_mean: float
) -> np.ndarray:
    """Total volume of ``counts[t]`` geometric(mean ``mo_size_mean``) orders per step.

    A sum of N geometric variables on {1, 2, ...} with success probability p is
    ``N + NegativeBinomial(N, p)``; ``mo_size_mean == 1`` means unit orders.
    """
    volume = counts.astype(float)
    if mo_size_mean > 1.0:
        has_orders = counts > 0
        volume[has_orders] += rng.negative_binomial(
            counts[has_orders], 1.0 / mo_size_mean
        )
    return volume


def generate(
    n: int,
    seed: int,
    sigma: float,
    info_strength: float,
    mo_rate: float,
    s0: float = 100.0,
    tick_size: float = 0.01,
    depth_mean: float = 10.0,
    mo_size_mean: float = 1.0,
) -> pd.DataFrame:
    """Generate ``n`` steps of synthetic market state in the canonical schema.

    Args:
        n: number of steps (rows).
        seed: seed for the numpy ``Generator``; same seed -> identical frame.
        sigma: per-step standard deviation of the latent efficient price, in
            price units. The realised per-step mid volatility is slightly
            higher because of tick rounding.
        info_strength: in [0, 1]; how strongly market-order direction predicts
            the next latent move. 0 = uninformed flow.
        mo_rate: expected market orders per step (both sides together).
        s0: initial latent price.
        tick_size: price grid; the spread is always exactly one tick.
        depth_mean: mean resting size at each side of the touch (>= 1).
        mo_size_mean: mean market-order size (>= 1).

    Returns:
        DataFrame with exactly ``schema.MARKET_STATE_COLUMNS``.
    """
    if n < 1:
        raise ValueError("n must be >= 1")
    if sigma < 0:
        raise ValueError("sigma must be >= 0")
    if not 0.0 <= info_strength <= 1.0:
        raise ValueError("info_strength must be in [0, 1]")
    if mo_rate < 0:
        raise ValueError("mo_rate must be >= 0")
    if s0 <= 0 or tick_size <= 0:
        raise ValueError("s0 and tick_size must be > 0")
    if depth_mean < 1 or mo_size_mean < 1:
        raise ValueError("depth_mean and mo_size_mean must be >= 1")

    rng = np.random.default_rng(seed)

    # z[t] moves the latent price from v[t] to v[t+1]; z[n-1] is the move
    # after the last row, which only the last row's flow "knows" about.
    z = rng.standard_normal(n)
    v = s0 + sigma * np.concatenate(([0.0], np.cumsum(z)))[:n]

    bid_ticks = np.floor(v / tick_size)
    best_bid = bid_ticks * tick_size
    best_ask = (bid_ticks + 1.0) * tick_size
    mid = 0.5 * (best_bid + best_ask)

    p_buy = 0.5 * (1.0 + info_strength * np.sign(z))
    n_buy = rng.poisson(mo_rate * p_buy)
    n_sell = rng.poisson(mo_rate * (1.0 - p_buy))
    mo_buy_vol = _market_order_volume(rng, n_buy, mo_size_mean)
    mo_sell_vol = _market_order_volume(rng, n_sell, mo_size_mean)

    bid_sz = 1.0 + rng.poisson(depth_mean - 1.0, n)
    ask_sz = 1.0 + rng.poisson(depth_mean - 1.0, n)

    zeros = np.zeros(n)
    df = pd.DataFrame(
        {
            "time": np.arange(n),
            "mid": mid,
            "best_bid": best_bid,
            "best_ask": best_ask,
            "bid_sz": bid_sz,
            "ask_sz": ask_sz,
            "mo_buy_vol": mo_buy_vol,
            "mo_sell_vol": mo_sell_vol,
            "bid_add_vol": zeros,
            "bid_cancel_vol": zeros,
            "ask_add_vol": zeros,
            "ask_cancel_vol": zeros,
        },
        columns=list(MARKET_STATE_COLUMNS),
    )
    validate_market_state(df)
    return df


def as_paper_paths(sigma: float = 2.0, s0: float = 100.0, T: float = 1.0, dt: float = 0.005,
                   seed: int = 0, half_width: float = 1e-6) -> tuple[pd.DataFrame, float]:
    """One price path of the Avellaneda–Stoikov (2008) simulation (AS-1 in docs/02).

    The mid takes ``n = round(T / dt)`` binomial steps of ``±sigma*sqrt(dt)``
    with probability 1/2 each, from ``s0``. Returns the canonical frame of the
    ``n`` trading steps (row ``k``: time ``k*dt``, mid ``S_k``) and the terminal
    price ``S_n``, at which the paper marks the final inventory.

    There is no order book: ``best_bid``/``best_ask`` sit ``half_width`` around
    the mid only to satisfy the schema, sizes are 1 and every flow column is 0.
    The paper's fills (``IntensityFill``) depend only on the quote's distance
    from the mid. SYNTHETIC, not market data.
    """
    n = int(round(T / dt))
    if n < 1 or sigma < 0 or half_width <= 0:
        raise ValueError("need T/dt >= 1, sigma >= 0, half_width > 0")
    rng = np.random.default_rng(seed)
    steps = np.where(rng.random(n) < 0.5, 1.0, -1.0) * sigma * np.sqrt(dt)
    path = s0 + np.concatenate(([0.0], np.cumsum(steps)))
    mid = path[:-1]
    zeros = np.zeros(n)
    df = pd.DataFrame({"time": dt * np.arange(n), "mid": mid, "best_bid": mid - half_width,
                       "best_ask": mid + half_width, "bid_sz": np.ones(n), "ask_sz": np.ones(n),
                       "mo_buy_vol": zeros, "mo_sell_vol": zeros, "bid_add_vol": zeros,
                       "bid_cancel_vol": zeros, "ask_add_vol": zeros, "ask_cancel_vol": zeros},
                      columns=list(MARKET_STATE_COLUMNS))
    validate_market_state(df)
    return df, float(path[-1])
