"""A univariate Hawkes process with an exponential kernel (docs/02, "Stage 8b"):
``lambda(t) = mu + sum_{t_i < t} alpha * beta * exp(-beta (t - t_i))``.
``alpha`` is the branching ratio: the expected number of events each event
triggers.

* ``excitation``: ``R_i = sum_{j < i} exp(-beta (t_i - t_j))`` for every event,
  vectorized in segments short enough that ``exp(beta * dt)`` cannot overflow.
* ``loglik``: the exact log-likelihood on a window ``(T0, T1]``; events before
  ``T0`` are ignored.
* ``fit``: maximum likelihood (L-BFGS-B, bounds mu > 0, 0 <= alpha <= 0.999,
  0.01 <= beta <= 1000 per second) from a fixed grid of three starting points;
  NaN with fewer than ``MIN_EVENTS`` events or if no start converges.
* ``simulate``: Ogata thinning, seeded (for the tests).
"""
from __future__ import annotations

import math

import numpy as np
from scipy.optimize import minimize

MIN_EVENTS = 50
ALPHA_MAX = 0.999
BETA_BOUNDS = (0.01, 1000.0)
STARTS = ((0.2, 1.0), (0.5, 10.0), (0.8, 100.0))  # (alpha, beta); mu from the event rate
_SEGMENT = 500.0  # max beta * dt inside one vectorized segment (exp(500) ~ 1e217)


def excitation(t: np.ndarray, beta: float) -> np.ndarray:
    """``R_i = sum_{j < i} exp(-beta (t_i - t_j))`` for sorted event times ``t``."""
    t = np.asarray(t, dtype=float)
    n = t.size
    R = np.zeros(n)
    if n < 2:
        return R
    start, ref, carry = 1, t[0], 1.0  # carry = 1 + R at the reference event: its weight at time ref
    while start < n:
        end = int(np.searchsorted(t, ref + _SEGMENT / beta, side="left"))
        end = min(max(end, start + 1), n)
        tt = t[start:end] - ref
        if end == start + 1:
            R[start] = math.exp(-beta * tt[0]) * carry
        else:
            grow = np.exp(beta * tt)
            before = np.concatenate(([0.0], np.cumsum(grow)[:-1]))  # events start..i-1 (all after ref)
            R[start:end] = np.exp(-beta * tt) * (carry + before)
        ref, carry, start = t[end - 1], 1.0 + R[end - 1], end
    return R


def loglik(mu: float, alpha: float, beta: float, t: np.ndarray, T0: float, T1: float) -> float:
    """Exact log-likelihood of events ``t`` (sorted, in ``(T0, T1]``)."""
    t = np.asarray(t, dtype=float)
    lam = mu + alpha * beta * excitation(t, beta)
    if np.any(lam <= 0):
        return -math.inf
    return float(np.sum(np.log(lam)) - mu * (T1 - T0) - alpha * np.sum(1.0 - np.exp(-beta * (T1 - t))))


def fit(t: np.ndarray, T0: float, T1: float) -> dict:
    """Maximum-likelihood ``(mu, alpha, beta)`` on the events in ``(T0, T1]``."""
    t = np.asarray(t, dtype=float)
    t = t[(t > T0) & (t <= T1)]
    nan = {"mu": math.nan, "alpha": math.nan, "beta": math.nan, "n": int(t.size), "converged": False}
    if t.size < MIN_EVENTS or T1 <= T0:
        return nan
    rate = t.size / (T1 - T0)

    def neg(p):
        v = loglik(p[0], p[1], p[2], t, T0, T1)
        return -v if math.isfinite(v) else 1e300

    best = None
    bounds = [(1e-9, None), (0.0, ALPHA_MAX), BETA_BOUNDS]
    for a0, b0 in STARTS:
        r = minimize(neg, x0=np.array([max(rate * (1 - a0), 1e-6), a0, b0]), method="L-BFGS-B", bounds=bounds)
        if r.success and np.all(np.isfinite(r.x)) and (best is None or r.fun < best.fun):
            best = r
    if best is None:
        return nan
    mu, alpha, beta = (float(v) for v in best.x)
    return {"mu": mu, "alpha": alpha, "beta": beta, "n": int(t.size), "converged": True}


def simulate(mu: float, alpha: float, beta: float, T: float, rng: np.random.Generator) -> np.ndarray:
    """Event times on ``(0, T]`` by Ogata thinning."""
    out, t, S = [], 0.0, 0.0  # S = sum over past events of exp(-beta (t - t_i))
    while True:
        bound = mu + alpha * beta * S  # the intensity only decays until the next event
        w = rng.exponential(1.0 / bound)
        t += w
        if t > T:
            return np.asarray(out)
        S *= math.exp(-beta * w)
        if rng.uniform() * bound <= mu + alpha * beta * S:
            out.append(t)
            S += 1.0
