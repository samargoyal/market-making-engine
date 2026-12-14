"""AS-2 / AS-3 (docs/02): the exact GLFT quotes and the finite-horizon calibration."""
import math

import numpy as np
import pytest
from scipy.optimize import minimize_scalar

from mm_engine import glft
from mm_engine.avellaneda_stoikov import ASQuoter
from mm_engine.calibration import apply_finite_reference, finite_reference_params
from mm_engine.config import make_quoter

P = {"gamma": 0.1, "kappa": 1.5, "sigma": 2.0, "A": 140.0}


def brute_force_hjb(gamma, kappa, sigma, A, lot, N, T, steps, grid):
    """theta(t, q) from the HJB in shares, before any change of variable:
    d theta/dt = (sigma^2/2) gamma q^2 - H_bid - H_ask, theta(T) = 0, each H the
    sup over delta of (A e^{-kappa delta}/gamma)(1 - e^{-gamma(lot delta + theta(q+-lot) - theta(q))}),
    taken numerically on ``grid``; explicit Euler backward. Returns theta(0)
    and the argmax distances at t = 0 (refined by a bounded scalar search)."""
    q = lot * np.arange(-N, N + 1)
    theta = np.zeros(len(q))
    h = T / steps
    gain = A * np.exp(-kappa * grid) / gamma

    def sup(d):  # d = theta(neighbour) - theta(q), per state
        return (gain[None, :] * -np.expm1(-gamma * (lot * grid[None, :] + d[:, None]))).max(axis=1)

    for _ in range(steps):
        hb = np.zeros(len(q))
        ha = np.zeros(len(q))
        hb[:-1] = sup(theta[1:] - theta[:-1])
        ha[1:] = sup(theta[:-1] - theta[1:])
        theta = theta + h * (hb + ha - 0.5 * sigma**2 * gamma * q**2)

    def argmax(d):
        f = lambda x: -(A * math.exp(-kappa * x) / gamma) * -math.expm1(-gamma * (lot * x + d))  # noqa: E731
        return minimize_scalar(f, bounds=(grid[0], grid[-1]), method="bounded",
                               options={"xatol": 1e-10}).x

    bid = [argmax(theta[i + 1] - theta[i]) for i in range(len(q) - 1)] + [math.nan]
    ask = [math.nan] + [argmax(theta[i - 1] - theta[i]) for i in range(1, len(q))]
    return theta, np.array(bid), np.array(ask)


def test_exact_quotes_match_a_brute_force_hjb_with_a_non_unit_lot():
    # lot = 2 checks the change of variable: alpha carries lot, not lot^2
    lot, N, T = 2.0, 3, 0.3
    sol = glft.GLFTSolution(**P, lot=lot, max_lots=N)
    theta, bid, ask = brute_force_hjb(**P, lot=lot, N=N, T=T, steps=3000, grid=np.linspace(-3, 8, 2201))
    db, da = sol.quotes_table(T)
    assert np.allclose(db[:-1], bid[:-1], atol=2e-3) and np.allclose(da[1:], ask[1:], atol=2e-3)
    # theta = (lot/kappa) ln v up to the scaling constant exp(w0 T)
    th = lot / P["kappa"] * (np.log(sol.v(T)) - sol.w0 * T)
    assert np.allclose(th, theta, atol=2e-3)


def test_quotes_are_symmetric_and_closed_at_the_limit():
    sol = glft.GLFTSolution(**P, lot=1.0, max_lots=5)
    for tau in (None, 0.0, 0.4, 1.0):
        db, da = sol.quotes_table(tau)
        assert math.isnan(db[-1]) and math.isnan(da[0])
        assert np.allclose(db[:-1], da[1:][::-1])  # delta_b(n) = delta_a(-n)
        if tau != 0.0:
            assert (np.diff(db[:-1]) > 0).all()  # longer -> bid further away
    db, _ = sol.quotes_table(0.0)  # at T the quotes are the constant: no inventory term
    assert np.allclose(db[:-1], math.log1p(P["gamma"] / P["kappa"]) / P["gamma"])


def test_ergodic_quotes_are_the_long_horizon_limit():
    sol = glft.GLFTSolution(**P, lot=1.0, max_lots=5)
    db_inf, da_inf = sol.quotes_table(None)
    db_long, da_long = sol.quotes_table(200.0)
    assert np.allclose(db_inf[:-1], db_long[:-1], atol=1e-9)
    assert np.allclose(da_inf[1:], da_long[1:], atol=1e-9)


def test_ergodic_skew_matches_gueants_asymptotic_formula():
    # delta_b(q) ~ const + ((2q + lot)/2) sqrt(gamma sigma^2 / (2 A lot kappa) (1 + gamma lot/kappa)^(1 + kappa/(gamma lot)))
    for lot in (1.0, 4.0):
        sol = glft.GLFTSolution(**P, lot=lot, max_lots=40)
        db, _ = sol.quotes_table(None)
        g, k, s, A = P["gamma"], P["kappa"], P["sigma"], P["A"]
        x = g * lot / k
        slope = math.sqrt(g * s**2 / (2 * A * lot * k) * (1 + x) ** (1 + 1 / x))
        exact = db[40] - math.log1p(x) / (g * lot)  # at q = 0
        assert exact == pytest.approx(lot / 2 * slope, rel=0.05)


def test_quoter_interpolates_between_lots_and_pulls_beyond_the_last():
    qt = glft.GLFTQuoter(**P, lot=10.0, max_lots=3, mode="infinite")
    db, da = qt.solution.quotes_table(None)
    bid, ask = qt.quotes(100.0, 5.0, 0.3)  # half way between n = 0 and n = 1
    assert bid == pytest.approx(100.0 - 0.5 * (db[3] + db[4]))
    assert ask == pytest.approx(100.0 + 0.5 * (da[3] + da[4]))
    bid, ask = qt.quotes(100.0, 25.0, 0.3)  # n = 2.5: past the last bid lot (n = 2)
    assert math.isnan(bid) and math.isfinite(ask)
    with pytest.raises(ValueError):
        qt.quotes(100.0, 0.0, 0.3, toxicity=0.5)


def test_finite_quoter_reads_the_remaining_horizon():
    qt = glft.GLFTQuoter(**P, lot=1.0, max_lots=5, horizon=1.0, mode="finite")
    db, da = qt.solution.quotes_table(0.25)
    bid, ask = qt.quotes(100.0, 2.0, 0.75)
    assert bid == pytest.approx(100.0 - db[7]) and ask == pytest.approx(100.0 + da[7])


def test_intensity_per_time_unit():
    t = np.linspace(0.0, 10.0, 101)  # 10 steps per time unit
    assert glft.intensity_per_time_unit(2.0, 1.0, t) == pytest.approx(20.0)  # per event -> per unit
    t = 0.005 * np.arange(200)  # clock-time steps of fill_dt: already per time unit
    assert glft.intensity_per_time_unit(140.0, 0.005, t) == pytest.approx(140.0)


def test_make_quoter_model_option():
    base = {"gamma": 0.1, "kappa": 1.5, "sigma": 2.0, "horizon": 1.0, "mode": "finite",
            "signal_coef": 0.0, "min_half_spread": 0.0}
    assert isinstance(make_quoter(base), ASQuoter)  # default: the closed form
    assert isinstance(make_quoter({**base, "model": "as_approx"}), ASQuoter)
    with pytest.raises(ValueError):
        make_quoter({**base, "model": "glft_exact"})  # needs quoter.glft
    with pytest.raises(ValueError):
        make_quoter({**base, "model": "exact"})
    q = make_quoter({**base, "model": "glft_exact", "glft": {"A": 140.0, "lot": 1.0, "max_lots": 5}})
    assert isinstance(q, glft.GLFTQuoter) and q.mode == "finite"


def test_finite_reference_equals_the_headline_at_mid_session():
    params = {"gamma": 0.02, "sigma": 0.012, "tau": 6.7, "target_half_spread": 0.005, "kappa": 0.0}
    from mm_engine.calibration import calibrate_kappa
    params["kappa"] = calibrate_kappa(0.005, 0.02, 0.012, 6.7)
    headline = ASQuoter(params["gamma"], params["kappa"], params["sigma"], horizon=6.7, mode="infinite")
    f = finite_reference_params(params, session=23_400.0)
    finite = ASQuoter(f["gamma"], f["kappa"], params["sigma"], horizon=f["horizon"], mode="finite")
    for q in (-300.0, 0.0, 120.0):
        assert finite.quotes(50.0, q, 0.5) == pytest.approx(headline.quotes(50.0, q, 0.3), abs=1e-12)
    # earlier: twice the skew at the open; at the close: no skew
    r0 = 50.0 - finite.reservation_price(50.0, 100.0, 0.0)
    rh = 50.0 - headline.reservation_price(50.0, 100.0, 0.0)
    assert r0 == pytest.approx(2 * rh) and finite.reservation_price(50.0, 100.0, 1.0) == 50.0
    cfg = {"calibration": {"finite_reference": "none"}, "quoter": {"mode": "infinite", "gamma": 1.0}}
    assert apply_finite_reference(cfg, params, 23_400.0) is cfg  # OFF by default: unchanged
    on = apply_finite_reference({**cfg, "calibration": {"finite_reference": "half_session"}}, params, 23_400.0)
    assert on["quoter"]["mode"] == "finite" and on["quoter"]["gamma"] == pytest.approx(f["gamma"])
    with pytest.raises(ValueError):
        apply_finite_reference({**cfg, "calibration": {"finite_reference": "close"}}, params, 1.0)
