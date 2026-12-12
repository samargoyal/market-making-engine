import math

import pytest

from mm_engine.avellaneda_stoikov import ASQuoter

# Cheatsheet-scale parameters for a ~$100 stock with a ~$0.01 half-spread.
G, K, S = 5.0, 100.0, 0.01
MID = 100.0


def quoter(**kw):
    params = dict(gamma=G, kappa=K, sigma=S)
    params.update(kw)
    return ASQuoter(**params)


def closed_form_half(gamma, kappa, sigma, tau):
    return 0.5 * (gamma * sigma**2 * tau + (2.0 / gamma) * math.log(1.0 + gamma / kappa))


# --- reservation price -------------------------------------------------------

def test_reservation_price_moves_down_when_long_up_when_short():
    qt = quoter()
    assert qt.reservation_price(MID, 10, 0.0) < MID
    assert qt.reservation_price(MID, -10, 0.0) > MID
    assert qt.reservation_price(MID, 0, 0.0) == MID


def test_inventory_skew_magnitude_matches_formula():
    qt = quoter(horizon=2.0)
    q = 7.0
    expected_skew = q * G * S**2 * 2.0
    assert MID - qt.reservation_price(MID, q, 0.3) == pytest.approx(expected_skew)


def test_signal_shifts_reservation_price_by_signal_coef_times_signal():
    qt = quoter(signal_coef=0.5)
    assert qt.reservation_price(MID, 0, 0.0, signal=0.004) == pytest.approx(MID + 0.002)
    assert qt.reservation_price(MID, 0, 0.0, signal=-0.004) == pytest.approx(MID - 0.002)


def test_signal_ignored_when_signal_coef_is_zero():
    assert quoter().reservation_price(MID, 0, 0.0, signal=0.05) == MID


# --- half-spread -------------------------------------------------------------

def test_half_spread_matches_closed_form():
    qt = quoter()
    assert qt.optimal_half_spread(0.0) == pytest.approx(closed_form_half(G, K, S, 1.0))


def test_half_spread_is_about_one_over_kappa_at_cheatsheet_scale():
    half = quoter().optimal_half_spread(0.0)
    assert half == pytest.approx(1.0 / K, rel=0.05)


def test_small_kappa_gives_absurd_spread_cheatsheet_failure_mode():
    # kappa ~1.5 on a $100 stock puts quotes ~30 ticks away from the touch.
    assert quoter(kappa=1.5).optimal_half_spread(0.0) > 0.25


def test_min_half_spread_floors_the_closed_form():
    qt = quoter(min_half_spread=0.05)
    assert qt.optimal_half_spread(0.0) == pytest.approx(0.05)


def test_toxicity_widens_after_the_floor():
    qt = quoter(min_half_spread=0.05)
    assert qt.optimal_half_spread(0.0, toxicity=0.5) == pytest.approx(0.075)
    base = quoter().optimal_half_spread(0.0)
    assert quoter().optimal_half_spread(0.0, toxicity=1.0) == pytest.approx(2 * base)


# --- infinite vs finite tau --------------------------------------------------

def test_infinite_mode_holds_tau_constant():
    qt = quoter(mode="infinite", horizon=3.0)
    assert qt.tau(0.0) == qt.tau(0.5) == qt.tau(1.0) == 3.0
    assert qt.optimal_half_spread(0.0) == qt.optimal_half_spread(0.9)


def test_finite_mode_decays_tau_to_zero_at_the_horizon():
    qt = quoter(mode="finite", horizon=2.0)
    assert qt.tau(0.0) == 2.0
    assert qt.tau(0.25) == pytest.approx(1.5)
    assert qt.tau(1.0) == 0.0
    # At the horizon the inventory skew vanishes and only the kappa term remains.
    assert qt.reservation_price(MID, 10, 1.0) == MID
    assert qt.optimal_half_spread(1.0) == pytest.approx(closed_form_half(G, K, S, 0.0))
    assert qt.optimal_half_spread(0.0) > qt.optimal_half_spread(0.5) > qt.optimal_half_spread(1.0)


# --- quotes ------------------------------------------------------------------

def test_quotes_are_symmetric_around_reservation_price():
    qt = quoter(signal_coef=0.5)
    bid, ask = qt.quotes(MID, 4, 0.2, signal=0.003, toxicity=0.2)
    r = qt.reservation_price(MID, 4, 0.2, signal=0.003)
    h = qt.optimal_half_spread(0.2, toxicity=0.2)
    assert bid == pytest.approx(r - h)
    assert ask == pytest.approx(r + h)
    assert bid < ask


def test_long_inventory_lowers_both_quotes():
    qt = quoter()
    flat_bid, flat_ask = qt.quotes(MID, 0, 0.0)
    long_bid, long_ask = qt.quotes(MID, 20, 0.0)
    assert long_bid < flat_bid and long_ask < flat_ask


# --- validation --------------------------------------------------------------

@pytest.mark.parametrize(
    "kw",
    [
        {"gamma": 0.0},
        {"kappa": -1.0},
        {"sigma": -0.01},
        {"horizon": 0.0},
        {"mode": "weekly"},
        {"min_half_spread": -0.001},
    ],
)
def test_rejects_invalid_parameters(kw):
    with pytest.raises(ValueError):
        quoter(**kw)


def test_rejects_t_frac_outside_unit_interval_and_negative_toxicity():
    qt = quoter()
    with pytest.raises(ValueError):
        qt.quotes(MID, 0, 1.5)
    with pytest.raises(ValueError):
        qt.optimal_half_spread(0.0, toxicity=-0.1)
