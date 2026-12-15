"""The cross-entropy policy-search maker (docs/02, "Cross-entropy policy-search
maker"): a six-parameter linear quoting policy and the cross-entropy method
(CEM) that searches it. No neural network, no value function: not deep RL.

State at a decision (the pre-state of row ``t``, seen at ``time[t-1]``):
``x = q / cap`` and ``I = (qb - qa) / (qb + qa)`` of row ``t``'s book (0 for
an invalid book). Policy, in units of ``h`` (the calibrated half-spread):

* centre ``c = h * (theta0 + theta1 * x + theta2 * I)``;
* half-width ``w = h * max(0, 1 + theta3 + theta4 * |x| + theta5 * |I|)``;
* ``bid = mid + c - w``, ``ask = mid + c + w``; the engine rounds, keeps
  them post-only, and applies the opening hold and the cap.

Plain A-S under calibration is ``theta_as(S) = (0, -4 S, 0, 0, 0, 0)``.
The placebo reads ``I`` of the book in effect 600 s before ``time[t-1]``
(0 before the first event, ``signals.lagged_signal``'s convention).
"""
from __future__ import annotations

import math
from typing import Callable

import numpy as np

N_PARAMS = 6
POPULATION = 16
ELITE = 4
ITERATIONS = 10
SD0 = 0.5
SD_FLOOR = 0.05
SEED = 0
PLACEBO_LAG = 600.0


def theta_as(skew_spreads_at_half_cap: float) -> np.ndarray:
    """Plain A-S under calibration: centre ``-k q`` with ``k = 4 S h / cap``,
    half-width ``h``."""
    return np.array([0.0, -4.0 * float(skew_spreads_at_half_cap), 0.0, 0.0, 0.0, 0.0])


def touch_imbalance(best_bid: float, best_ask: float, bid_sz: float, ask_sz: float) -> float:
    """``(qb - qa) / (qb + qa)``; 0 for an invalid book (a side missing or
    not positive, or bid >= ask)."""
    vals = (best_bid, best_ask, bid_sz, ask_sz)
    if not all(math.isfinite(v) for v in vals) or bid_sz <= 0 or ask_sz <= 0 or best_bid >= best_ask:
        return 0.0
    return (bid_sz - ask_sz) / (bid_sz + ask_sz)


def policy_quotes(theta, mid: float, h: float, x: float, imb: float) -> tuple[float, float]:
    """The policy's continuous ``(bid, ask)``."""
    t = theta
    c = h * (t[0] + t[1] * x + t[2] * imb)
    w = h * max(0.0, 1.0 + t[3] + t[4] * abs(x) + t[5] * abs(imb))
    return mid + c - w, mid + c + w


def imbalance_series(df) -> np.ndarray:
    """``I`` of every row's book (0 where invalid)."""
    bb, ba = df["best_bid"].to_numpy(dtype=float), df["best_ask"].to_numpy(dtype=float)
    qb, qa = df["bid_sz"].to_numpy(dtype=float), df["ask_sz"].to_numpy(dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        valid = np.isfinite(bb) & np.isfinite(ba) & np.isfinite(qb) & np.isfinite(qa) \
            & (qb > 0) & (qa > 0) & (bb < ba)
        out = (qb - qa) / (qb + qa)
    return np.where(valid, out, 0.0)


class LaggedImbalance:
    """``I`` of the book in effect at ``seen - lag`` (``schema.mid_asof``'s
    row); 0 where that is before the first event."""

    def __init__(self, df, lag: float = PLACEBO_LAG):
        if not lag > 0:
            raise ValueError("lag must be > 0")
        self.time = df["time"].to_numpy(dtype=float)
        self.imb = imbalance_series(df)
        self.lag = float(lag)

    def __call__(self, seen: float) -> float:
        at = seen - self.lag
        if not len(self.time) or not at >= self.time[0]:
            return 0.0
        r = int(np.searchsorted(self.time, at, side="right"))
        return float(self.imb[min(r, len(self.imb) - 1)])


class LinearPolicy:
    """The policy as a ``quotes_for_book`` quoter (``simulator._decide``)."""

    def __init__(self, theta, h: float, cap: float, lagged: LaggedImbalance | None = None):
        theta = np.asarray(theta, dtype=float)
        if theta.shape != (N_PARAMS,) or not np.isfinite(theta).all():
            raise ValueError(f"theta must be {N_PARAMS} finite numbers")
        if not (h > 0 and cap > 0):
            raise ValueError("h and cap must be > 0")
        self.theta = theta
        self.h, self.cap = float(h), float(cap)
        self.lagged = lagged

    def quotes_for_book(self, book: dict, q: float, seen: float) -> tuple[float, float]:
        if self.lagged is None:
            imb = touch_imbalance(book["best_bid"], book["best_ask"], book["bid_sz"], book["ask_sz"])
        else:
            imb = self.lagged(seen)
        return policy_quotes(self.theta, book["mid"], self.h, q / self.cap, imb)


# --- the cross-entropy method -------------------------------------------------------

def sample(rng: np.random.Generator, mean, sd, n: int) -> np.ndarray:
    """``n`` candidates from ``N(mean, diag(sd^2))``."""
    mean, sd = np.asarray(mean, dtype=float), np.asarray(sd, dtype=float)
    return mean + sd * rng.standard_normal((n, len(mean)))


def update(candidates, rewards, elite: int = ELITE, floor: float = SD_FLOOR) -> tuple[np.ndarray, np.ndarray]:
    """The elite's mean and sd (ddof 0, floored). The elite is the ``elite``
    best rewards, ties by draw order; a NaN reward ranks last."""
    c = np.asarray(candidates, dtype=float)
    r = np.asarray(rewards, dtype=float)
    if not 1 <= elite <= len(c):
        raise ValueError("elite must be between 1 and the population")
    key = np.where(np.isfinite(r), -r, np.inf)
    best = np.argsort(key, kind="stable")[:elite]
    e = c[best]
    return e.mean(axis=0), np.maximum(e.std(axis=0), floor)


def search(evaluate: Callable[[np.ndarray], np.ndarray], mean0, sd0=SD0, iterations: int = ITERATIONS,
           population: int = POPULATION, elite: int = ELITE, floor: float = SD_FLOOR, seed: int = SEED,
           log: Callable[[dict], None] | None = None) -> dict:
    """The CEM loop. ``evaluate(candidates)`` returns the training reward of
    each row of a ``(population, N_PARAMS)`` array. The result is the mean
    after the last iteration (the learned policy), its sd, and per iteration
    the candidates, rewards, elite and the updated mean and sd."""
    rng = np.random.default_rng(seed)
    mean = np.asarray(mean0, dtype=float).copy()
    sd = np.broadcast_to(np.asarray(sd0, dtype=float), mean.shape).astype(float)
    history = []
    for it in range(iterations):
        cands = sample(rng, mean, sd, population)
        rewards = np.asarray(evaluate(cands), dtype=float)
        if rewards.shape != (population,):
            raise ValueError("evaluate must return one reward per candidate")
        new_mean, new_sd = update(cands, rewards, elite, floor)
        key = np.where(np.isfinite(rewards), -rewards, np.inf)
        best = np.argsort(key, kind="stable")[:elite]
        rec = {"iteration": it + 1, "candidates": cands.tolist(), "rewards": rewards.tolist(),
               "elite": best.tolist(), "mean_reward": float(np.nanmean(rewards)),
               "elite_reward": float(np.mean(rewards[best])), "mean": new_mean.tolist(), "sd": new_sd.tolist()}
        history.append(rec)
        if log is not None:
            log(rec)
        mean, sd = new_mean, new_sd
    return {"mean": mean, "sd": sd, "history": history}
