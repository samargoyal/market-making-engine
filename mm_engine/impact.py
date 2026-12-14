"""Stage 7: square-root-law and propagator costs of unwinding the final
inventory (docs/02, "Stage 7 PRIMARY SPEC").

Accounting only: these replace the flat ``terminal_impact_bps`` charge on
``|q_T|`` in ``attribution.attribute``; no quote or fill changes. Both models
charge the half-spread ``h`` for crossing, since the unwind takes liquidity.

* ``sqrt``: ``cost = |Q| * (h + (2/3) * Y * sigma_D * sqrt(|Q| / V_D) * mid_T)``
  with ``sigma_D = sigma * sqrt(session) / mid_T`` the day's return
  volatility (``sigma`` in price per sqrt(second) at the holding horizon) and
  ``V_D`` the day's executed volume. 2/3 is the mean cost of a metaorder
  relative to its peak square-root impact (Bouchaud-Bonart-Donier, ch. 12).
* ``propagator``: the transient-impact model in trade time,
  ``m_n = m_0 + sum_{k<n} G(n-k) eps_k + noise`` (ch. 13). With
  ``C(l) = E[eps_n eps_{n+l}]`` and ``R(l) = E[eps_n (m_{n+l} - m_n)]``,
  ``R(l) = sum_{j>=1} G(j) [C(|j-l|) - C(j)]``. ``G`` is solved for lags
  ``1..L`` by least squares, with ``G(j) = G(L)`` for ``j > L`` (the tail
  then telescopes to ``G(L) * sum_{i=L-l+1}^{L} C(i)``). The unwind sends
  ``|Q|`` in child market orders at a participation rate; child ``i`` pays
  ``v_i * (h + sum_{j<i} G(spacing * (i - j)))``: only our own earlier
  children move the price.
"""
from __future__ import annotations

import math

import numpy as np

SESSION_SECONDS = 23_400.0  # 09:30-16:00


def sqrt_unwind_cost(q: float, mid: float, half_spread: float, sigma: float, volume: float,
                     Y: float = 1.0, session_seconds: float = SESSION_SECONDS) -> float:
    """Square-root-law cost (currency) of unwinding ``q`` shares at ``mid``."""
    Q = abs(float(q))
    if Q == 0.0:
        return 0.0
    if not (volume > 0 and mid > 0 and sigma >= 0 and half_spread >= 0 and Y >= 0):
        raise ValueError("need volume > 0, mid > 0, sigma >= 0, half_spread >= 0, Y >= 0")
    sigma_day = sigma * math.sqrt(session_seconds) / mid
    return Q * (half_spread + (2.0 / 3.0) * Y * sigma_day * math.sqrt(Q / volume) * mid)


def trades_from_frame(time: np.ndarray, mid: np.ndarray, buy_vol: np.ndarray,
                      sell_vol: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(signs, mid before each trade, trade sizes) from a one-message-per-row frame.

    A row with market-order volume is one execution; consecutive executions
    with the same timestamp and sign are one aggressor's trade (a sweep), so
    they merge. Book fields describe the START of a row (schema timing), so a
    trade's mid-before is the mid of its first row.
    """
    buy = np.asarray(buy_vol, dtype=float)
    sell = np.asarray(sell_vol, dtype=float)
    rows = np.flatnonzero((buy > 0) | (sell > 0))
    if rows.size == 0:
        return np.empty(0), np.empty(0), np.empty(0)
    if np.any((buy[rows] > 0) & (sell[rows] > 0)):
        raise ValueError("a row with both buy and sell volume: the frame must be one message per row")
    sign = np.where(buy[rows] > 0, 1.0, -1.0)
    size = buy[rows] + sell[rows]
    t = np.asarray(time)[rows]
    new = np.ones(rows.size, dtype=bool)
    new[1:] = (t[1:] != t[:-1]) | (sign[1:] != sign[:-1]) | (rows[1:] != rows[:-1] + 1)
    start = np.flatnonzero(new)
    sizes = np.add.reduceat(size, start)
    return sign[start], np.asarray(mid, dtype=float)[rows[start]], sizes


def sign_autocorrelation(eps: np.ndarray, L: int) -> np.ndarray:
    """``C(l) = mean(eps_n * eps_{n+l})`` for ``l = 0..L`` (raw, not demeaned:
    the propagator identity uses the raw product)."""
    eps = np.asarray(eps, dtype=float)
    if L < 0 or eps.size <= L:
        raise ValueError("need more trades than lags")
    return np.array([float(np.mean(eps[:eps.size - l] * eps[l:])) for l in range(L + 1)])


def response_function(eps: np.ndarray, mid_before: np.ndarray, L: int) -> np.ndarray:
    """``R(l) = mean(eps_n * (m_{n+l} - m_n))`` for ``l = 1..L`` (index 0 is lag 1)."""
    eps = np.asarray(eps, dtype=float)
    m = np.asarray(mid_before, dtype=float)
    if eps.size != m.size or eps.size <= L or L < 1:
        raise ValueError("eps and mid_before must match and exceed L")
    return np.array([float(np.mean(eps[:eps.size - l] * (m[l:] - m[:m.size - l]))) for l in range(1, L + 1)])


def propagator_matrix(C: np.ndarray) -> np.ndarray:
    """``A`` with ``R = A @ G`` for lags 1..L, from ``C(0..L)``."""
    C = np.asarray(C, dtype=float)
    L = C.size - 1
    lags = np.arange(1, L + 1)
    A = C[np.abs(lags[None, :] - lags[:, None])] - C[lags][None, :]
    tail = np.array([C[L - l + 1:L + 1].sum() for l in lags])  # sum_{i=L-l+1}^{L} C(i)
    A[:, -1] += tail
    return A


def fit_propagator(R: np.ndarray, C: np.ndarray) -> np.ndarray:
    """Least-squares ``G(1..L)`` from ``R(1..L)`` and ``C(0..L)``."""
    R = np.asarray(R, dtype=float)
    if np.asarray(C).size != R.size + 1:
        raise ValueError("C must cover lags 0..L for R at lags 1..L")
    G, *_ = np.linalg.lstsq(propagator_matrix(C), R, rcond=None)
    return G


def propagator_unwind_cost(q: float, G: np.ndarray, half_spread: float, child_size: float,
                           participation: float = 0.1) -> float:
    """Cost (currency) of unwinding ``q`` shares in child market orders of
    ``child_size`` (the last one the remainder), one every ``1/participation``
    market trades. ``G[k-1]`` is the propagator at lag ``k`` trades; beyond its
    last lag it stays at the last value."""
    Q = abs(float(q))
    if Q == 0.0:
        return 0.0
    if not (child_size > 0 and 0 < participation <= 1 and half_spread >= 0):
        raise ValueError("need child_size > 0, 0 < participation <= 1, half_spread >= 0")
    G = np.asarray(G, dtype=float)
    spacing = int(round(1.0 / participation))
    n = int(math.ceil(Q / child_size - 1e-12))
    sizes = np.full(n, float(child_size))
    sizes[-1] = Q - child_size * (n - 1)
    lag_idx = np.minimum(spacing * np.arange(1, n) - 1, G.size - 1)  # lags spacing, 2*spacing, ...
    kernel = G[lag_idx] if n > 1 else np.empty(0)
    impact = np.array([kernel[:i].sum() for i in range(n)])  # child i: earlier children at lags spacing*(i-j)
    return float(np.sum(sizes * (half_spread + impact)))


UNWIND_KINDS = ("linear", "sqrt", "propagator")


def day_volume(df) -> float:
    """The day's executed volume in the frame: visible executions plus the
    hidden prints the loader signs by the quote rule (an unsigned hidden print
    at the mid is not in ``mo_*_vol``)."""
    return float(df["mo_buy_vol"].sum() + df["mo_sell_vol"].sum())


def unwind_cost(kind: str, q: float, df, half_spread: float, sigma: float, settings: dict,
                Y: float | None = None, propagator: dict | None = None) -> float | None:
    """The Stage 7 terminal cost of ``q`` from the day's frame ``df``; None for
    ``linear`` (the flat ``terminal_impact_bps`` charge in ``attribute``) and
    for a propagator that could not be fitted (too few trades).

    ``settings``: ``Y`` (list; the primary is 1.0 unless ``Y`` is given),
    ``participation``, ``max_lag``, ``trades_per_lag``, ``min_lag``.
    ``propagator``: a ``fit_day_propagator`` result to reuse.
    """
    if kind not in UNWIND_KINDS:
        raise ValueError(f"unwind_cost must be one of {UNWIND_KINDS}, not {kind!r}")
    if kind == "linear":
        return None
    mid_T = float(df["mid"].iloc[-1])
    if kind == "sqrt":
        return sqrt_unwind_cost(q, mid_T, half_spread, sigma, day_volume(df),
                                Y=1.0 if Y is None else Y)
    fit = propagator or fit_day_propagator(df["time"].to_numpy(), df["mid"].to_numpy(),
                                           df["mo_buy_vol"].to_numpy(), df["mo_sell_vol"].to_numpy(),
                                           int(settings["max_lag"]), int(settings["trades_per_lag"]),
                                           int(settings["min_lag"]))
    if fit["G"] is None:
        return None
    return propagator_unwind_cost(q, fit["G"], half_spread, fit["median_trade_size"],
                                  float(settings["participation"]))


def fit_day_propagator(time, mid, buy_vol, sell_vol, max_lag: int = 1000,
                       trades_per_lag: int = 20, min_lag: int = 10) -> dict:
    """The day's propagator: trades, ``L = min(max_lag, trades // trades_per_lag)``,
    ``C``, ``R`` and ``G``. ``G`` is None when ``L < min_lag`` (too few trades)."""
    eps, m, sizes = trades_from_frame(time, mid, buy_vol, sell_vol)
    L = int(min(max_lag, eps.size // trades_per_lag))
    out = {"n_trades": int(eps.size), "L": L,
           "median_trade_size": float(np.median(sizes)) if sizes.size else math.nan}
    if L < min_lag:
        return {**out, "C": None, "R": None, "G": None}
    C = sign_autocorrelation(eps, L)
    R = response_function(eps, m, L)
    return {**out, "C": C, "R": R, "G": fit_propagator(R, C)}
