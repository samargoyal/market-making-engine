"""Stage 2: calibrate the AS quoter and the intensity fill model to a data file.

Units (the point of this module). Time is the frame's ``time`` column: seconds
for LOBSTER, the step index for the synthetic generator.

* ``sigma`` is in price / sqrt(time unit), estimated from mid changes over
  exactly the quoter's holding horizon ``tau``. So ``sigma**2 * tau`` is the
  variance of the mid over the holding horizon, and the inventory term
  ``q * gamma * sigma**2 * tau`` is a price shift of the right size. The
  per-event change of a thin book's mid is mostly flicker that reverts
  within seconds (docs/07), so estimating at ``tau`` also skips that noise.
* ``gamma`` is per (price unit * inventory unit): set so the reservation
  price moves by a chosen number of spreads at half the inventory cap.
* ``kappa`` (per price unit) is backed out of the AS half-spread formula so
  the optimal half-spread equals the market's median touch half-spread.
  Under AS, ``kappa`` is the market's fill-intensity decay, so the same value
  goes into ``IntensityFill``.
* ``A`` (per step): a quote at the median touch distance fills with the
  empirical per-step probability that a market order hits that side.

Calibrating on the day being traded is in-sample; Stage 6 fits on train days.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from mm_engine.schema import mid_asof

# Fewer horizon-long intervals than this and the sigma estimate is too noisy.
MIN_INTERVALS = 10


def sample_mid(df: pd.DataFrame, interval: float) -> np.ndarray:
    """Mid at ``time[0], time[0] + interval, ...``, strictly before the last step."""
    if interval <= 0:
        raise ValueError("interval must be > 0")
    time = df["time"].to_numpy(dtype=float)
    grid = np.arange(time[0], time[-1], interval)
    return mid_asof(time, df["mid"].to_numpy(dtype=float), grid)


def sigma_at_horizon(df: pd.DataFrame, horizon: float) -> float:
    """Mid volatility per sqrt(time unit), from non-overlapping changes over ``horizon``.

    ``sqrt(mean(dmid**2) / horizon)``: not demeaned, like ``calibrate_sigma``.
    """
    changes = np.diff(sample_mid(df, horizon))
    if len(changes) < MIN_INTERVALS:
        raise ValueError(
            f"only {len(changes)} intervals of {horizon:g} in the data; need {MIN_INTERVALS}"
        )
    return float(np.sqrt(np.mean(changes**2) / horizon))


def volatility_signature(df: pd.DataFrame, intervals) -> list[dict]:
    """``sigma_at_horizon`` across sampling intervals.

    For a diffusion this is flat. Microstructure noise (flicker, bid-ask
    bounce) inflates the short intervals, so a falling signature says the
    short-interval estimate is noise.
    """
    span = float(df["time"].iloc[-1] - df["time"].iloc[0])
    out = []
    for interval in intervals:
        n_changes = len(sample_mid(df, interval)) - 1
        sigma = sigma_at_horizon(df, interval) if n_changes >= MIN_INTERVALS else math.nan
        out.append(
            {
                "interval": float(interval),
                "n_intervals": int(n_changes),
                "sigma": sigma,
                "implied_span_vol": sigma * math.sqrt(span),
            }
        )
    return out


def touch_half_spread(df: pd.DataFrame) -> float:
    """Median half-spread of the touch over steps: the market's typical quote distance."""
    return float(np.median(0.5 * (df["best_ask"] - df["best_bid"])))


def touch_hit_probability(df: pd.DataFrame) -> float:
    """Per-step probability that market orders hit a side, averaged over both sides."""
    p_ask_hit = float(np.mean(df["mo_buy_vol"].to_numpy() > 0))
    p_bid_hit = float(np.mean(df["mo_sell_vol"].to_numpy() > 0))
    return 0.5 * (p_ask_hit + p_bid_hit)


def calibrate_gamma(target_skew: float, inventory: float, sigma: float, tau: float) -> float:
    """Gamma such that ``inventory * gamma * sigma**2 * tau == target_skew``."""
    if min(target_skew, inventory, sigma, tau) <= 0:
        raise ValueError("target_skew, inventory, sigma and tau must be > 0")
    return target_skew / (inventory * sigma**2 * tau)


def calibrate_kappa(target_half_spread: float, gamma: float, sigma: float, tau: float) -> float:
    """Kappa such that the AS optimal half-spread equals ``target_half_spread``.

    Solves ``target = 0.5*gamma*sigma**2*tau + (1/gamma)*ln(1 + gamma/kappa)``.
    """
    if gamma <= 0:
        raise ValueError("gamma must be > 0")
    spread_term = target_half_spread - 0.5 * gamma * sigma**2 * tau
    if spread_term <= 0:
        raise ValueError(
            f"target half-spread {target_half_spread:g} is not above the inventory-risk "
            f"term {0.5 * gamma * sigma**2 * tau:g}: no kappa can produce it; lower gamma"
        )
    return gamma / math.expm1(gamma * spread_term)


def calibrate_intensity_A(
    hit_probability: float, kappa: float, touch_distance: float, dt: float = 1.0
) -> float:
    """``A`` such that ``IntensityFill(A, kappa, dt)`` fills a quote at
    ``touch_distance`` from mid with probability ``hit_probability`` per step."""
    if not 0.0 < hit_probability < 1.0:
        raise ValueError(f"hit probability must be in (0, 1), got {hit_probability}")
    intensity = -math.log1p(-hit_probability) / dt
    return intensity * math.exp(kappa * touch_distance)


def calibrate(
    df: pd.DataFrame,
    tau: float,
    max_inventory: float | None,
    skew_spreads_at_half_cap: float,
    dt: float = 1.0,
) -> dict:
    """All Stage 2 parameters for ``df``, with the inputs that produced them.

    ``skew_spreads_at_half_cap``: at ``|q| = max_inventory / 2`` the reservation
    price moves by this many target spreads (2 x the target half-spread).
    """
    if max_inventory is None:
        raise ValueError("calibration needs sim.max_inventory to scale gamma")
    sigma = sigma_at_horizon(df, tau)
    half_spread = touch_half_spread(df)
    gamma = calibrate_gamma(
        target_skew=skew_spreads_at_half_cap * 2.0 * half_spread,
        inventory=0.5 * max_inventory,
        sigma=sigma,
        tau=tau,
    )
    kappa = calibrate_kappa(half_spread, gamma, sigma, tau)
    hit_probability = touch_hit_probability(df)
    return {
        "tau": float(tau),
        "sigma": sigma,
        "target_half_spread": half_spread,
        "gamma": gamma,
        "kappa": kappa,
        "touch_hit_probability": hit_probability,
        "intensity_A": calibrate_intensity_A(hit_probability, kappa, half_spread, dt),
    }


def apply_calibration(cfg: dict, params: dict) -> dict:
    """A copy of ``cfg`` whose quoter and intensity-fill parameters are ``params``."""
    out = {**cfg, "quoter": dict(cfg["quoter"]), "fill": dict(cfg["fill"])}
    for key in ("sigma", "gamma", "kappa"):
        out["quoter"][key] = params[key]
    out["fill"]["intensity_A"] = params["intensity_A"]
    out["fill"]["intensity_kappa"] = params["kappa"]
    return out


FINITE_REFERENCES = ("none", "half_session")


def finite_reference_params(params: dict, session: float) -> dict:
    """AS-3 (docs/02): the finite-horizon quoter that equals the headline at mid-session.

    With ``tau = session * (1 - t_frac)``, ``gamma_f = gamma * tau / (session/2)``
    gives the headline's skew at ``t_frac = 1/2``, and ``kappa_f`` is backed out
    so the half-spread there is the headline's target half-spread. Earlier the
    skew is up to twice as strong; toward the close it fades to 0.
    """
    if session <= 0:
        raise ValueError("session must be > 0")
    half = 0.5 * float(session)
    gamma_f = params["gamma"] * params["tau"] / half
    kappa_f = calibrate_kappa(params["target_half_spread"], gamma_f, params["sigma"], half)
    return {"gamma": gamma_f, "kappa": kappa_f, "horizon": float(session), "mode": "finite"}


def apply_finite_reference(cfg: dict, params: dict, session: float) -> dict:
    """``cfg`` with the AS-3 finite quoter when ``calibration.finite_reference``
    is ``half_session``; unchanged when ``none`` (the default). Only the quoter
    changes: the intensity fill keeps the headline's calibration."""
    ref = cfg["calibration"].get("finite_reference", "none")
    if ref not in FINITE_REFERENCES:
        raise ValueError(f"unknown calibration.finite_reference {ref!r}; expected one of {FINITE_REFERENCES}")
    if ref == "none":
        return cfg
    return {**cfg, "quoter": {**cfg["quoter"], **finite_reference_params(params, session)}}
