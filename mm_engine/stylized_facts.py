"""Stylized facts of a canonical market-state frame (Bouchaud–Bonart–Donier).

Checks that a frame behaves like a real limit-order book before trading on it:

* **spread** in ticks: a large-tick stock sits at one tick most of the time;
* **touch depth**: broad and right-skewed;
* **order-sign memory**: the autocorrelation of market-order signs decays
  as a power law ``C(l) ~ l^-gamma`` with ``0 < gamma < 1``. That is long
  memory (Lillo–Farmer), a sum over lags that diverges, not an exponential
  decay. Real order flow shows it; the Stage 0 synthetic generator does not.
* **touch flow**: cancellations at the touch outnumber executions there.

Works on any loader's output. For order signs, event-time frames
(LOBSTER ``bin_events = 1``) are the faithful input.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from mm_engine.validation import calibrate_sigma

# Long-memory verdict: the power-law fit must be good (log-log R^2 >= MIN_FIT_R2)
# with an exponent in (0, 1), AND the sign ACF at MEMORY_PROBE_LAG must still
# be above the 2/sqrt(N) noise band. Without the R^2 guard, noise around zero
# (i.i.d. or short-memory signs) can fit a spurious gamma in (0, 1).
MEMORY_PROBE_LAG = 100
MIN_FIT_R2 = 0.8


def spread_in_ticks(df: pd.DataFrame, tick_size: float) -> np.ndarray:
    """Quoted spread of every row, in whole ticks."""
    return np.rint((df["best_ask"] - df["best_bid"]).to_numpy() / tick_size)


def spread_summary(df: pd.DataFrame, tick_size: float) -> dict:
    s = spread_in_ticks(df, tick_size)
    return {
        "mean_ticks": float(s.mean()),
        "median_ticks": float(np.median(s)),
        "p95_ticks": float(np.percentile(s, 95)),
        "share_1_tick": float(np.mean(s == 1)),
        "share_2_ticks": float(np.mean(s == 2)),
        "share_3plus_ticks": float(np.mean(s >= 3)),
    }


def depth_summary(df: pd.DataFrame) -> dict:
    """Distribution of resting size at the touch, per side."""
    out = {}
    for side, col in (("bid", "bid_sz"), ("ask", "ask_sz")):
        sz = df[col].to_numpy(dtype=float)
        out[f"{side}_mean"] = float(sz.mean())
        out[f"{side}_median"] = float(np.median(sz))
        out[f"{side}_p90"] = float(np.percentile(sz, 90))
        out[f"{side}_p99"] = float(np.percentile(sz, 99))
    return out


def market_order_signs(df: pd.DataFrame) -> np.ndarray:
    """+1/-1 sign of each market order, in time order.

    One row's sign is the sign of its net market-order volume (rows whose
    buys and sells cancel are dropped). A market order that walks the book
    prints one execution per resting order hit, all with the same timestamp,
    so consecutive executions with identical ``time`` and sign merge into one
    order (the standard same-timestamp heuristic).
    """
    net = (df["mo_buy_vol"] - df["mo_sell_vol"]).to_numpy(dtype=float)
    traded = net != 0
    signs = np.sign(net[traded])
    times = df["time"].to_numpy()[traded]
    keep = np.ones(len(signs), dtype=bool)
    keep[1:] = ~((times[1:] == times[:-1]) & (signs[1:] == signs[:-1]))
    return signs[keep]


def autocorrelation(x: np.ndarray, max_lag: int) -> np.ndarray:
    """Sample autocorrelation at lags 1..max_lag (biased estimator, divide by n)."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    if max_lag < 1 or max_lag >= n:
        raise ValueError(f"max_lag must be in [1, {n - 1}], got {max_lag}")
    xc = x - x.mean()
    c0 = xc @ xc / n
    if c0 == 0:
        raise ValueError("autocorrelation of a constant series is undefined")
    return np.array([xc[:-k] @ xc[k:] / n / c0 for k in range(1, max_lag + 1)])


def fit_power_law(acf: np.ndarray, lag_min: int, lag_max: int, n_bins: int = 20) -> dict:
    """Fit ``acf[l] ~ A * l^-gamma`` over lags [lag_min, lag_max].

    Lags are grouped into log-spaced bins and the ACF averaged per bin
    before an OLS fit in log-log space. Averaging tames the noise at long
    lags; bins with a non-positive mean are skipped. Returns gamma, the
    log-log R^2, the amplitude A and the number of bins used (gamma, r2 and
    A are NaN if fewer than 3 bins are usable).
    """
    if not 1 <= lag_min < lag_max <= len(acf):
        raise ValueError(f"need 1 <= lag_min < lag_max <= {len(acf)}")
    edges = np.unique(np.round(np.geomspace(lag_min, lag_max + 1, n_bins + 1)).astype(int))
    centers, means = [], []
    for lo, hi in zip(edges[:-1], edges[1:]):
        lags = np.arange(lo, hi)
        m = acf[lags - 1].mean()
        if m > 0:
            centers.append(math.exp(np.log(lags).mean()))
            means.append(m)
    if len(means) < 3:
        return {"gamma": math.nan, "r2": math.nan, "amplitude": math.nan, "n_bins": len(means)}
    x, y = np.log(centers), np.log(means)
    slope, intercept = np.polyfit(x, y, 1)
    resid = y - (slope * x + intercept)
    r2 = 1.0 - resid @ resid / ((y - y.mean()) @ (y - y.mean()))
    return {
        "gamma": float(-slope),
        "r2": float(r2),
        "amplitude": float(math.exp(intercept)),
        "n_bins": len(means),
    }


def sign_memory(df: pd.DataFrame, max_lag: int, fit_lag_min: int, fit_lag_max: int) -> dict:
    """Order-sign autocorrelation, its power-law fit and a long-memory verdict.

    The verdict is conservative. In finite samples the demeaned ACF of a
    long-memory series is biased down at long lags, so the fitted gamma is
    biased UP (e.g. ~0.6 for a true 0.5 at 40k orders). It can therefore miss
    real long memory but does not invent it; ``tests/test_stylized_facts.py``
    checks both directions on processes whose memory is known.
    """
    signs = market_order_signs(df)
    n = len(signs)
    max_lag = min(max_lag, n - 1)
    acf = autocorrelation(signs, max_lag)
    fit = fit_power_law(acf, fit_lag_min, min(fit_lag_max, max_lag))
    noise_band = 2.0 / math.sqrt(n)
    probe = min(MEMORY_PROBE_LAG, max_lag)
    out = {
        "n_market_orders": n,
        "buy_share": float(np.mean(signs > 0)),
        "noise_band": noise_band,
        "gamma": fit["gamma"],
        "fit_r2": fit["r2"],
        "fit_amplitude": fit["amplitude"],
        "fit_lags": (fit_lag_min, min(fit_lag_max, max_lag)),
    }
    for lag in (1, 10, 100, 1000):
        if lag <= max_lag:
            out[f"acf_lag_{lag}"] = float(acf[lag - 1])
    out["long_memory"] = bool(
        0 < fit["gamma"] < 1 and fit["r2"] >= MIN_FIT_R2 and acf[probe - 1] > noise_band
    )
    out["acf"] = acf
    return out


def touch_flow_summary(df: pd.DataFrame) -> dict:
    """Total add / cancel / executed volume at the touch, per side."""
    out = {}
    for side, add, cancel, executed in (
        ("bid", "bid_add_vol", "bid_cancel_vol", "mo_sell_vol"),
        ("ask", "ask_add_vol", "ask_cancel_vol", "mo_buy_vol"),
    ):
        a, c, e = (float(df[col].sum()) for col in (add, cancel, executed))
        out[f"{side}_add_vol"] = a
        out[f"{side}_cancel_vol"] = c
        out[f"{side}_executed_vol"] = e
        out[f"{side}_cancel_to_exec"] = c / e if e > 0 else math.nan
    return out


def volatility_summary(df: pd.DataFrame) -> dict:
    mid = df["mid"].to_numpy(dtype=float)
    return {
        "sigma_per_step": calibrate_sigma(df),
        "share_steps_mid_moves": float(np.mean(np.diff(mid) != 0)),
        "mid_first": float(mid[0]),
        "mid_last": float(mid[-1]),
        "mid_min": float(mid.min()),
        "mid_max": float(mid.max()),
    }


def stylized_facts(
    df: pd.DataFrame,
    tick_size: float,
    max_lag: int = 1000,
    fit_lag_min: int = 5,
    fit_lag_max: int = 200,
) -> dict:
    """All stylized-fact summaries for one frame, grouped by section."""
    return {
        "n_steps": len(df),
        "spread": spread_summary(df, tick_size),
        "depth": depth_summary(df),
        "sign_memory": sign_memory(df, max_lag, fit_lag_min, fit_lag_max),
        "touch_flow": touch_flow_summary(df),
        "volatility": volatility_summary(df),
    }
