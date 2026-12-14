"""AS-2 (docs/02): the exact Avellaneda–Stoikov quotes with an inventory limit.

Guéant, Lehalle & Fernandez-Tapia (2013), "Dealing with the inventory risk",
for fills of ``lot`` shares: CARA utility ``gamma``, mid ``dS = sigma dW``,
fills of one lot at rate ``A exp(-kappa delta)``, inventory ``q = n * lot``
with ``|n| <= max_lots``. With ``theta(t, q) = (lot / kappa) ln v_n(t)`` the
HJB becomes linear:

    dv_n/dt = alpha n^2 v_n - eta (v_{n-1} + v_{n+1}),  v_n(T) = 1,
    alpha = (kappa / 2) gamma sigma^2 lot,
    eta = A (1 + gamma lot / kappa)^-(1 + kappa / (gamma lot)),

so ``v(t) = exp(-M (T - t)) 1`` with ``M`` tridiagonal (``alpha n^2`` on the
diagonal, ``-eta`` beside it; no ``v_{N+1}``: no bid at the limit). The
optimal distances from the mid are

    delta_b(n) = (1/kappa) ln(v_n / v_{n+1}) + (1/(gamma lot)) ln(1 + gamma lot / kappa),
    delta_a(n) = (1/kappa) ln(v_n / v_{n-1}) + the same constant.

As ``T - t -> inf`` the ratios converge to those of ``M``'s ground state
(``ergodic``). Units: ``sigma`` per sqrt(time unit) and ``A`` per time unit,
the same unit as ``T - t``.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.linalg import eigh, expm

MODES = ("infinite", "finite")


def coefficients(gamma: float, kappa: float, sigma: float, A: float, lot: float) -> tuple[float, float]:
    """``(alpha, eta)`` of the linear system, per lot."""
    if min(gamma, kappa, A, lot) <= 0 or sigma < 0:
        raise ValueError("gamma, kappa, A and lot must be > 0 and sigma >= 0")
    x = gamma * lot / kappa
    return 0.5 * kappa * gamma * sigma**2 * lot, A * (1.0 + x) ** -(1.0 + 1.0 / x)


def matrix(alpha: float, eta: float, max_lots: int) -> np.ndarray:
    """``M`` on ``n = -max_lots .. max_lots`` (row ``i`` is ``n = i - max_lots``)."""
    if max_lots < 1 or int(max_lots) != max_lots:
        raise ValueError("max_lots must be a whole number >= 1")
    n = np.arange(-max_lots, max_lots + 1, dtype=float)
    return np.diag(alpha * n**2) - eta * (np.eye(len(n), k=1) + np.eye(len(n), k=-1))


def distances(v: np.ndarray, gamma: float, kappa: float, lot: float) -> tuple[np.ndarray, np.ndarray]:
    """``(delta_b, delta_a)`` per ``n`` from a positive ``v``; NaN where the
    side is closed (no bid at ``n = N``, no ask at ``n = -N``)."""
    v = np.asarray(v, dtype=float)
    if (v <= 0).any() or not np.isfinite(v).all():
        raise ValueError("v must be finite and > 0")
    const = math.log1p(gamma * lot / kappa) / (gamma * lot)
    lv = np.log(v)
    bid = np.full(len(v), math.nan)
    ask = np.full(len(v), math.nan)
    bid[:-1] = (lv[:-1] - lv[1:]) / kappa + const
    ask[1:] = (lv[1:] - lv[:-1]) / kappa + const
    return bid, ask


class GLFTSolution:
    """The exact value ``v`` at any remaining horizon, and its quotes."""

    def __init__(self, gamma: float, kappa: float, sigma: float, A: float, lot: float, max_lots: int):
        self.gamma, self.kappa, self.sigma, self.A = float(gamma), float(kappa), float(sigma), float(A)
        self.lot, self.max_lots = float(lot), int(max_lots)
        self.alpha, self.eta = coefficients(gamma, kappa, sigma, A, lot)
        self.M = matrix(self.alpha, self.eta, self.max_lots)
        w, U = eigh(self.M)
        ground = U[:, 0] * np.sign(U[:, 0].sum())
        if (ground <= 0).any():  # Perron-Frobenius: -M is irreducible with M's off-diagonals <= 0
            raise ArithmeticError("ground state is not positive")
        self.w0, self.ground = float(w[0]), ground
        self.n = np.arange(-self.max_lots, self.max_lots + 1)

    def v(self, tau: float) -> np.ndarray:
        """``exp(-M tau) 1``, scaled by ``exp(w0 tau)`` (ratios unchanged)."""
        if tau < 0:
            raise ValueError("tau must be >= 0")
        shifted = self.M - self.w0 * np.eye(len(self.n))
        return expm(-shifted * tau) @ np.ones(len(self.n))

    def quotes_table(self, tau: float | None) -> tuple[np.ndarray, np.ndarray]:
        """``(delta_b, delta_a)`` per ``n`` at remaining horizon ``tau``; None: ergodic."""
        v = self.ground if tau is None else self.v(tau)
        return distances(v, self.gamma, self.kappa, self.lot)


def _interp(x: float, grid: np.ndarray, y: np.ndarray) -> float:
    """Linear in ``x`` between the lots where ``y`` is defined; NaN outside them."""
    ok = np.isfinite(y)
    lo, hi = grid[ok][0], grid[ok][-1]
    if x < lo - 1e-9 or x > hi + 1e-9:
        return math.nan
    return float(np.interp(x, grid[ok], y[ok]))


class GLFTQuoter:
    """``quotes(mid, q, t_frac, signal, toxicity)`` from the exact solution.

    ``mode="infinite"``: the ergodic quotes (``T - t -> inf``); ``"finite"``:
    remaining horizon ``horizon * (1 - t_frac)``, as ``ASQuoter``. ``q`` is in
    shares; between whole lots (partial fills) each side's distance is
    interpolated linearly in ``q``, and a side is pulled (NaN) beyond its last
    defined lot (the simulator's cap pulls it too). Toxicity widening is not
    supported. ``signal_coef * signal`` shifts both quotes, as in ``ASQuoter``.
    """

    def __init__(self, gamma: float, kappa: float, sigma: float, A: float, lot: float, max_lots: int,
                 horizon: float = 1.0, mode: str = "infinite", signal_coef: float = 0.0):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
        if horizon <= 0:
            raise ValueError("horizon must be > 0")
        self.solution = GLFTSolution(gamma, kappa, sigma, A, lot, max_lots)
        self.horizon, self.mode, self.signal_coef = float(horizon), mode, float(signal_coef)
        self._tables: dict = {}

    def table(self, t_frac: float) -> tuple[np.ndarray, np.ndarray]:
        if not 0.0 <= t_frac <= 1.0:
            raise ValueError(f"t_frac must be in [0, 1], got {t_frac}")
        tau = None if self.mode == "infinite" else self.horizon * (1.0 - t_frac)
        if tau not in self._tables:
            self._tables[tau] = self.solution.quotes_table(tau)
        return self._tables[tau]

    def quotes(self, mid: float, q: float, t_frac: float, signal: float = 0.0,
               toxicity: float = 0.0) -> tuple[float, float]:
        if toxicity != 0:
            raise ValueError("the exact (GLFT) quoter takes no toxicity widening")
        bid_d, ask_d = self.table(t_frac)
        x = q / self.solution.lot
        centre = mid + self.signal_coef * signal
        return centre - _interp(x, self.solution.n, bid_d), centre + _interp(x, self.solution.n, ask_d)


def intensity_per_time_unit(A_per_step: float, fill_dt: float, time: np.ndarray) -> float:
    """The calibrated ``A`` per time unit (docs/02, AS-2 clarification).

    ``IntensityFill`` fills with ``lambda * fill_dt`` per step, so ``A`` is per
    ``fill_dt`` unit. On clock-time frames (``fill_dt`` = the step length) that
    is already per time unit; on event-time frames (``fill_dt = 1``, one step)
    it is per event, and one time unit holds ``(len - 1) / span`` events.
    Returns ``A * fill_dt / mean step length``.
    """
    time = np.asarray(time, dtype=float)
    span = time[-1] - time[0]
    if span <= 0 or len(time) < 2:
        raise ValueError("need at least two steps over a positive span")
    return float(A_per_step) * float(fill_dt) * (len(time) - 1) / span
