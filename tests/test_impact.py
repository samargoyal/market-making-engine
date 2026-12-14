"""Stage 7: square-root-law and propagator unwind costs (docs/02)."""
import math

import numpy as np
import pandas as pd
import pytest

from mm_engine import impact
from mm_engine.attribution import attribute


def test_sqrt_cost_on_hand_values():
    # |Q| = 400, mid 100, h 0.005, sigma 0.01 $/sqrt(s), V = 1e6, Y = 1, session 23400 s:
    # sigma_D = 0.01 * sqrt(23400) / 100; impact = 2/3 * sigma_D * sqrt(4e-4) * 100
    sigma_d = 0.01 * math.sqrt(23400) / 100
    want = 400 * (0.005 + (2 / 3) * sigma_d * 0.02 * 100)
    assert impact.sqrt_unwind_cost(-400, 100.0, 0.005, 0.01, 1e6) == pytest.approx(want, rel=1e-12)
    assert impact.sqrt_unwind_cost(400, 100.0, 0.005, 0.01, 1e6, Y=2.0) == pytest.approx(
        400 * (0.005 + 2 * (2 / 3) * sigma_d * 0.02 * 100), rel=1e-12)


def test_zero_inventory_costs_nothing():
    assert impact.sqrt_unwind_cost(0, 100.0, 0.005, 0.01, 1e6) == 0.0
    assert impact.propagator_unwind_cost(0, np.ones(5), 0.005, 100) == 0.0


def test_sqrt_cost_rejects_bad_inputs():
    with pytest.raises(ValueError):
        impact.sqrt_unwind_cost(100, 100.0, 0.005, 0.01, 0.0)


def test_constant_propagator_is_permanent_impact_closed_form():
    # constant G = g: child i pays h + i*g; N children of size v: v*(N*h + g*N(N-1)/2)
    g, h, v = 0.002, 0.005, 100.0
    cost = impact.propagator_unwind_cost(1000, np.full(50, g), h, v, participation=0.1)
    n = 10
    assert cost == pytest.approx(v * (n * h + g * n * (n - 1) / 2), rel=1e-12)


def test_propagator_uses_the_lag_in_market_trades_and_the_remainder():
    # G(k) = k for k = 1..30; spacing 10: child 1 sees G(10) = 10, child 2 sees G(20) + G(10) = 30
    G = np.arange(1.0, 31.0)
    cost = impact.propagator_unwind_cost(250, G, 0.0, 100, participation=0.1)
    assert cost == pytest.approx(100 * 0 + 100 * 10 + 50 * 30)
    # beyond the last lag the kernel stays at its last value
    cost = impact.propagator_unwind_cost(300, np.arange(1.0, 16.0), 0.0, 100, participation=0.1)
    assert cost == pytest.approx(100 * 10 + 100 * (15 + 10))


def test_trades_merge_a_same_timestamp_sweep():
    t = np.array([1.0, 1.0, 1.0, 2.0, 2.0, 3.0])
    mid = np.array([10.0, 10.0, 10.01, 10.02, 10.02, 10.0])
    buy = np.array([100, 50, 0, 0, 0, 30], dtype=float)
    sell = np.array([0, 0, 0, 20, 20, 0], dtype=float)
    eps, m, size = impact.trades_from_frame(t, mid, buy, sell)
    assert eps.tolist() == [1.0, -1.0, 1.0]
    assert m.tolist() == [10.0, 10.02, 10.0]  # the mid at the start of each trade's first row
    assert size.tolist() == [150.0, 40.0, 30.0]


def _long_memory_signs(n, rng):
    # a sum of AR(1) sign processes with slow decay: positive, slowly decaying correlation
    x = np.zeros(n)
    for rho, w in ((0.5, 1.0), (0.95, 0.7), (0.995, 0.5)):
        e = rng.standard_normal(n)
        y = np.empty(n)
        y[0] = e[0]
        for i in range(1, n):
            y[i] = rho * y[i - 1] + math.sqrt(1 - rho * rho) * e[i]
        x += w * y
    return np.where(x >= 0, 1.0, -1.0)


def test_fit_recovers_a_known_propagator():
    rng = np.random.default_rng(0)
    n, L = 200_000, 40
    eps = _long_memory_signs(n, rng)
    lags = np.arange(1, L + 1)
    G_true = 0.01 / (1 + lags) ** 0.5
    # m_n = sum_{k<n} G(n-k) eps_k, with G constant beyond L, plus noise
    kernel = np.concatenate(([0.0], G_true))
    m = np.convolve(eps, kernel)[:n]
    tail = G_true[-1] * (np.cumsum(eps) - np.convolve(eps, np.ones(L + 1))[:n])
    tail = np.concatenate(([0.0], tail[:-1]))  # trades more than L back, each at G(L)
    m = m + tail + rng.normal(0, 0.002, n)
    C = impact.sign_autocorrelation(eps, L)
    R = impact.response_function(eps, m, L)
    G = impact.fit_propagator(R, C)
    assert np.allclose(G[:20], G_true[:20], atol=0.15 * G_true[0])


def test_attribution_override_replaces_only_the_terminal_charge():
    res = pd.DataFrame({"time": [0.0, 1.0, 2.0], "mid": [100.0, 100.5, 101.0], "q": [0.0, 10.0, 10.0],
                        "cash": [0.0, -999.0, -999.0], "bid": [99.9, 99.9, 99.9], "ask": [100.1, 100.6, 101.1],
                        "fill_buy": [0.0, 10.0, 0.0], "fill_sell": [0.0, 0.0, 0.0]})
    base = attribute(res, terminal_impact_bps=1.0)
    alt = attribute(res, terminal_impact_bps=1.0, terminal_liq_cost=3.5)
    assert alt["terminal_liq_cost"] == 3.5
    assert alt["total_pnl_gross"] == base["total_pnl_gross"]
    assert alt["total_pnl_net"] == pytest.approx(base["total_pnl_gross"] - 3.5)
    assert alt["residual"] == base["residual"]
    with pytest.raises(ValueError):
        attribute(res, terminal_liq_cost=-1.0)
