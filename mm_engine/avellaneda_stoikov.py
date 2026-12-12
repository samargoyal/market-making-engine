"""Avellaneda–Stoikov quoting policy (Cartea–Jaimungal–Penalva, ch. 10).

Pure functions of (mid, inventory, time, signal, toxicity) -> quotes. Units:
prices in price units; ``sigma`` per sqrt(time unit) and ``horizon`` in time
units (the frame's ``time`` column: seconds for LOBSTER), so ``sigma**2 * tau``
is the mid's variance over the holding horizon; ``kappa`` = fill-intensity
decay per price unit. ``calibration.py`` fits them to data. Mind the
cheatsheet in CLAUDE.md: half-spread ~ 1/kappa, inventory skew
~ q * gamma * sigma^2 * tau.
"""
from __future__ import annotations

import math

MODES = ("infinite", "finite")


class ASQuoter:
    """Reservation price + optimal spread quoter.

    * reservation price ``r = mid - q*gamma*sigma^2*tau + signal_coef*signal``
    * half-spread ``0.5*(gamma*sigma^2*tau + (2/gamma)*ln(1 + gamma/kappa))``,
      floored at ``min_half_spread``, then scaled by ``(1 + toxicity)``
    * ``mode="infinite"`` holds ``tau = horizon``;
      ``mode="finite"`` uses ``tau = horizon * (1 - t_frac)``
    """

    def __init__(
        self,
        gamma: float,
        kappa: float,
        sigma: float,
        horizon: float = 1.0,
        mode: str = "infinite",
        signal_coef: float = 0.0,
        min_half_spread: float = 0.0,
    ) -> None:
        if gamma <= 0:
            raise ValueError("gamma must be > 0")
        if kappa <= 0:
            raise ValueError("kappa must be > 0")
        if sigma < 0:
            raise ValueError("sigma must be >= 0")
        if horizon <= 0:
            raise ValueError("horizon must be > 0")
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
        if min_half_spread < 0:
            raise ValueError("min_half_spread must be >= 0")
        self.gamma = float(gamma)
        self.kappa = float(kappa)
        self.sigma = float(sigma)
        self.horizon = float(horizon)
        self.mode = mode
        self.signal_coef = float(signal_coef)
        self.min_half_spread = float(min_half_spread)

    def tau(self, t_frac: float) -> float:
        """Remaining horizon used by the formulas; ``t_frac`` in [0, 1]."""
        if not 0.0 <= t_frac <= 1.0:
            raise ValueError(f"t_frac must be in [0, 1], got {t_frac}")
        if self.mode == "infinite":
            return self.horizon
        return self.horizon * (1.0 - t_frac)

    def reservation_price(
        self, mid: float, q: float, t_frac: float, signal: float = 0.0
    ) -> float:
        """Inventory- and signal-adjusted fair value.

        Long inventory (q > 0) lowers it so we quote lower and shed; short
        raises it. ``signal`` is in price units (fair value minus mid).
        """
        skew = q * self.gamma * self.sigma**2 * self.tau(t_frac)
        return mid - skew + self.signal_coef * signal

    def optimal_half_spread(self, t_frac: float, toxicity: float = 0.0) -> float:
        """Half of the AS optimal spread, floored, then widened by toxicity >= 0."""
        if toxicity < 0:
            raise ValueError("toxicity must be >= 0")
        g = self.gamma
        half = 0.5 * (
            g * self.sigma**2 * self.tau(t_frac)
            + (2.0 / g) * math.log1p(g / self.kappa)
        )
        return max(half, self.min_half_spread) * (1.0 + toxicity)

    def quotes(
        self,
        mid: float,
        q: float,
        t_frac: float,
        signal: float = 0.0,
        toxicity: float = 0.0,
    ) -> tuple[float, float]:
        """Return ``(bid_px, ask_px)`` symmetric around the reservation price.

        Prices are continuous here and may cross the touch at extreme
        inventory. With a tick size, the simulator rounds them passively onto
        the grid and keeps them post-only (``simulator.quote_on_grid``).
        """
        r = self.reservation_price(mid, q, t_frac, signal)
        h = self.optimal_half_spread(t_frac, toxicity)
        return r - h, r + h
