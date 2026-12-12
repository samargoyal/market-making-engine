import math

import numpy as np
import pandas as pd
import pytest

from mm_engine import synth
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.calibration import (
    apply_calibration,
    calibrate,
    calibrate_gamma,
    calibrate_intensity_A,
    calibrate_kappa,
    sample_mid,
    sigma_at_horizon,
    touch_half_spread,
    touch_hit_probability,
    volatility_signature,
)
from mm_engine.fill_model import IntensityFill
from mm_engine.schema import mid_asof
from mm_engine.validation import calibrate_sigma


# --- the timing convention on a clock -----------------------------------------

def test_mid_asof_is_the_book_before_the_next_step():
    time = np.array([1.0, 2.0, 3.0])
    mid = np.array([10.0, 11.0, 12.0])  # row t: the book BEFORE step t's event
    at = np.array([0.5, 1.0, 1.5, 2.99, 3.0, 9.0])
    # before step 0 -> mid[0]; once step 0 (t=1) happened -> the book before
    # step 1 = mid[1]; after the last step the state is unknown.
    expected = np.array([10.0, 11.0, 11.0, 12.0, np.nan, np.nan])
    np.testing.assert_array_equal(mid_asof(time, mid, at), expected)


def test_sample_mid_stays_strictly_inside_the_data():
    df = pd.DataFrame({"time": [0.0, 1.0, 2.0, 3.0, 4.0], "mid": [1.0, 2.0, 3.0, 4.0, 5.0]})
    np.testing.assert_array_equal(sample_mid(df, 2.0), [2.0, 4.0])  # grid 0, 2 (< 4)


# --- sigma at the holding horizon ---------------------------------------------

def clock_random_walk(sigma, seconds=23_400.0, mean_gap=0.2, seed=0, flicker=0.0):
    """Mid sampled at Poisson event times from a Brownian motion in clock time.

    ``flicker``: each event, with probability 0.3, the mid is displaced by
    +-flicker for that one event only: the reverting noise of a thin touch.
    """
    rng = np.random.default_rng(seed)
    gaps = rng.exponential(mean_gap, int(1.3 * seconds / mean_gap))
    time = np.cumsum(gaps)
    time = time[time < seconds]
    steps = sigma * np.sqrt(np.diff(time, prepend=0.0)) * rng.standard_normal(len(time))
    mid = 100.0 + np.cumsum(steps)
    if flicker:
        mid = mid + flicker * rng.choice([-1.0, 1.0], len(time)) * (rng.random(len(time)) < 0.3)
    return pd.DataFrame({"time": time, "mid": mid})


@pytest.mark.parametrize("sigma", [0.01, 0.03])
def test_sigma_at_horizon_recovers_clock_volatility(sigma):
    df = clock_random_walk(sigma)
    assert sigma_at_horizon(df, 60.0) == pytest.approx(sigma, rel=0.10)


def test_horizon_sigma_ignores_flicker_that_inflates_the_per_step_estimate():
    true_sigma = 0.02
    df = clock_random_walk(true_sigma, flicker=0.05)
    per_step_as_clock = calibrate_sigma(df) / math.sqrt(0.2)  # per event -> per sqrt(s)
    assert per_step_as_clock > 3 * true_sigma               # the BX trap
    assert sigma_at_horizon(df, 60.0) == pytest.approx(true_sigma, rel=0.15)


def test_volatility_signature_is_flat_for_a_diffusion_and_falls_with_flicker():
    def ratio(df):
        sig = {row["interval"]: row["sigma"] for row in volatility_signature(df, [1, 300])}
        return sig[1.0] / sig[300.0]

    assert ratio(clock_random_walk(0.02)) == pytest.approx(1.0, abs=0.15)
    assert ratio(clock_random_walk(0.02, flicker=0.05)) > 2.0


def test_signature_flags_horizons_with_too_few_intervals():
    df = clock_random_walk(0.02, seconds=600.0)
    rows = volatility_signature(df, [1, 300])
    assert rows[0]["n_intervals"] >= 10 and np.isfinite(rows[0]["sigma"])
    assert rows[1]["n_intervals"] < 10 and math.isnan(rows[1]["sigma"])
    with pytest.raises(ValueError):
        sigma_at_horizon(df, 300.0)


# --- gamma, kappa, A: each round-trips through the object it parameterises ----

@pytest.mark.parametrize("sigma, tau", [(0.02, 60.0), (0.066, 60.0), (0.01, 300.0)])
def test_gamma_puts_the_target_skew_at_the_chosen_inventory(sigma, tau):
    gamma = calibrate_gamma(target_skew=0.01, inventory=500.0, sigma=sigma, tau=tau)
    quoter = ASQuoter(gamma=gamma, kappa=200.0, sigma=sigma, horizon=tau)
    assert 100.0 - quoter.reservation_price(100.0, q=500.0, t_frac=0.0) == pytest.approx(0.01)


@pytest.mark.parametrize("target, gamma, sigma, tau", [
    (0.005, 1e-3, 0.02, 60.0),
    (0.005, 0.0563, 0.0109, 60.0),
    (0.035, 5e-4, 0.066, 60.0),
])
def test_kappa_makes_the_as_half_spread_equal_the_market_half_spread(target, gamma, sigma, tau):
    kappa = calibrate_kappa(target, gamma, sigma, tau)
    quoter = ASQuoter(gamma=gamma, kappa=kappa, sigma=sigma, horizon=tau)
    assert quoter.optimal_half_spread(t_frac=0.0) == pytest.approx(target, rel=1e-12)


def test_kappa_refuses_a_target_below_the_inventory_risk_term():
    # 0.5 * gamma * sigma^2 * tau = 0.5 * 10 * 1e-4 * 60 = 0.03 > 0.005
    with pytest.raises(ValueError, match="inventory-risk"):
        calibrate_kappa(0.005, gamma=10.0, sigma=0.01, tau=60.0)


@pytest.mark.parametrize("p, dt", [(0.007, 1.0), (0.3, 1.0), (0.3, 0.5)])
def test_A_makes_a_touch_quote_fill_at_the_empirical_hit_rate(p, dt):
    kappa, touch = 200.0, 0.005
    A = calibrate_intensity_A(p, kappa, touch, dt)
    assert IntensityFill(A, kappa, dt=dt).fill_probability(touch) == pytest.approx(p)


def test_touch_statistics_on_a_hand_frame():
    df = pd.DataFrame({
        "best_bid": [99.99, 99.99, 99.98, 99.99],
        "best_ask": [100.00, 100.01, 100.01, 100.00],
        "mo_buy_vol": [0.0, 5.0, 0.0, 1.0],    # ask hit on 2 of 4 steps
        "mo_sell_vol": [3.0, 0.0, 0.0, 0.0],   # bid hit on 1 of 4
    })
    assert touch_half_spread(df) == pytest.approx(0.0075)  # median of .005 .01 .015 .005
    assert touch_hit_probability(df) == pytest.approx(0.5 * (0.5 + 0.25))


# --- end to end ---------------------------------------------------------------

def test_calibrate_on_synthetic_data_is_self_consistent():
    df = synth.generate(n=20_000, seed=0, sigma=0.01, info_strength=0.3, mo_rate=2.0)
    p = calibrate(df, tau=60.0, max_inventory=50, skew_spreads_at_half_cap=1.0)
    assert p["sigma"] == pytest.approx(0.01, rel=0.15)  # latent 0.01 plus tick rounding
    assert p["target_half_spread"] == pytest.approx(0.005)
    quoter = ASQuoter(gamma=p["gamma"], kappa=p["kappa"], sigma=p["sigma"], horizon=60.0)
    assert quoter.optimal_half_spread(0.0) == pytest.approx(0.005)
    assert 100.0 - quoter.reservation_price(100.0, q=25.0, t_frac=0.0) == pytest.approx(0.01)
    fills = IntensityFill(p["intensity_A"], p["kappa"])
    assert fills.fill_probability(0.005) == pytest.approx(p["touch_hit_probability"])


def test_calibration_needs_a_cap_and_does_not_mutate_the_config():
    df = synth.generate(n=2_000, seed=0, sigma=0.01, info_strength=0.0, mo_rate=2.0)
    with pytest.raises(ValueError, match="max_inventory"):
        calibrate(df, tau=60.0, max_inventory=None, skew_spreads_at_half_cap=1.0)
    cfg = {"quoter": {"sigma": 1.0, "gamma": 1.0, "kappa": 1.0, "horizon": 60.0},
           "fill": {"intensity_A": 1.0, "intensity_kappa": 1.0}}
    params = {"sigma": 0.02, "gamma": 0.1, "kappa": 150.0, "intensity_A": 2.0}
    out = apply_calibration(cfg, params)
    assert out["quoter"] == {"sigma": 0.02, "gamma": 0.1, "kappa": 150.0, "horizon": 60.0}
    assert out["fill"] == {"intensity_A": 2.0, "intensity_kappa": 150.0}
    assert cfg["quoter"]["sigma"] == 1.0 and cfg["fill"]["intensity_A"] == 1.0


def test_calibrate_uses_the_horizon_sigma_not_the_per_event_flicker():
    raw = clock_random_walk(0.02, flicker=0.05)
    mid = np.round(raw["mid"].to_numpy() / 0.005) * 0.005  # mids on the half-tick grid
    rng = np.random.default_rng(5)
    df = pd.DataFrame({
        "time": raw["time"], "mid": mid, "best_bid": mid - 0.005, "best_ask": mid + 0.005,
        "mo_buy_vol": (rng.random(len(mid)) < 0.02) * 100.0,
        "mo_sell_vol": (rng.random(len(mid)) < 0.02) * 100.0,
    })
    p = calibrate(df, tau=60.0, max_inventory=1000, skew_spreads_at_half_cap=1.0)
    assert p["sigma"] == pytest.approx(0.02, rel=0.15)
    assert p["touch_hit_probability"] == pytest.approx(0.02, abs=0.003)


@pytest.mark.parametrize("tau", [3.0, 9.0, 60.0])
def test_calibrated_quotes_are_mid_plus_minus_the_median_half_spread_with_a_linear_skew(tau):
    # The plain statement in CLAUDE.md / docs/02: under calibration,
    # bid, ask = mid - k*q -/+ h with h the median touch half-spread and
    # k = 4*S*h/cap; sigma and tau cancel out of the posted quotes.
    df = synth.generate(n=20_000, seed=0, sigma=0.001, info_strength=0.3, mo_rate=2.0)
    cap, S = 50.0, 1.0
    p = calibrate(df, tau=tau, max_inventory=cap, skew_spreads_at_half_cap=S)
    quoter = ASQuoter(gamma=p["gamma"], kappa=p["kappa"], sigma=p["sigma"], horizon=tau)
    h = touch_half_spread(df)
    k = 4.0 * S * h / cap
    for q in (-50.0, -25.0, -3.0, 0.0, 7.0, 25.0, 50.0):
        bid, ask = quoter.quotes(100.0, q, 0.0)
        assert bid == pytest.approx(100.0 - k * q - h, abs=1e-12)
        assert ask == pytest.approx(100.0 - k * q + h, abs=1e-12)
