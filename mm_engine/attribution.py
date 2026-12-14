"""PnL attribution and risk metrics for a ``simulator.run`` results frame.

The identity (CLAUDE.md golden rule 5)::

    total_pnl_gross == spread_capture + inventory_holding_pnl      (residual ~ 0)

* ``total_pnl_gross``: final ``cash + q * mid`` from the simulator's own
  bookkeeping (marked to mid, no exit cost).
* ``spread_capture``: sum over fills of the edge versus mid at fill time,
  ``fill_buy*(mid - bid) + fill_sell*(ask - mid)``.
* ``inventory_holding_pnl``: sum of ``q[t-1] * (mid[t] - mid[t-1])``.

This holds exactly in algebra because
``d(cash + q*mid)[t] = spread_capture[t] + q[t-1]*dmid[t]``. The two sides are
computed from different columns, so a nonzero residual means the simulator's
cash/inventory accounting is wrong. Fix the accounting, not the market.

Adverse selection is NOT a third additive term: it sits inside
``inventory_holding_pnl`` (the mid moves against inventory just acquired) and
is measured separately by Harris's effective/realized spread split
(``adverse_selection.spread_decomposition``).

Results frames must start from a flat book (q = 0, cash = 0 before row 0), as
``simulator.run`` does; a frame that does not will show up as a nonzero residual.
"""
from __future__ import annotations

import math
from collections import deque

import numpy as np
import pandas as pd

BPS = 1e-4
# Reconciliation tolerance in currency units (1e-6 = a ten-thousandth of a
# cent): far above float accumulation error, far below any real PnL leak.
RECONCILIATION_ATOL = 1e-6


def spread_capture_per_step(results: pd.DataFrame) -> np.ndarray:
    """Edge versus mid earned by each step's fills (pulled sides contribute 0)."""
    mid = results["mid"].to_numpy(dtype=float)
    fb = results["fill_buy"].to_numpy(dtype=float)
    fs = results["fill_sell"].to_numpy(dtype=float)
    bid = results["bid"].to_numpy(dtype=float)
    ask = results["ask"].to_numpy(dtype=float)
    buy_edge = np.where(fb > 0.0, fb * (mid - bid), 0.0)
    sell_edge = np.where(fs > 0.0, fs * (ask - mid), 0.0)
    return buy_edge + sell_edge


def inventory_pnl_per_step(results: pd.DataFrame) -> np.ndarray:
    """Mark-to-mid PnL of the inventory carried into each step: ``q[t-1]*dmid[t]``."""
    q = results["q"].to_numpy(dtype=float)
    mid = results["mid"].to_numpy(dtype=float)
    q_prev = np.concatenate(([0.0], q[:-1]))
    dmid = np.concatenate(([0.0], np.diff(mid)))
    return q_prev * dmid


def attribute(
    results: pd.DataFrame,
    terminal_impact_bps: float = 0.0,
    maker_rebate_per_share: float = 0.0,
    taker_fee_per_share: float = 0.0,
    terminal_liq_cost: float | None = None,
) -> dict:
    """Decompose total PnL; see the module docstring for the identity.

    ``terminal_liq_cost`` charges a flat ``terminal_impact_bps`` of notional to
    unwind the final inventory: ``|q_T| * mid_T * bps * 1e-4`` (linear in
    ``|q_T|``). Passing ``terminal_liq_cost`` (Stage 7, ``mm_engine.impact``)
    replaces that linear charge with the given cost.

    ``fees`` (ASSUMED exchange fees; 0 by default, so off): every share we
    fill earns ``maker_rebate_per_share`` (all our fills add liquidity), and
    the terminal unwind takes liquidity, paying ``taker_fee_per_share`` on
    ``|q_T|``. ``total_pnl_net = total_pnl_gross - terminal_liq_cost + fees``.
    The reconciliation identity is on the gross, before fees.
    """
    if len(results) == 0:
        raise ValueError("results frame is empty")
    if terminal_impact_bps < 0:
        raise ValueError("terminal_impact_bps must be >= 0")
    if taker_fee_per_share < 0:
        raise ValueError("taker_fee_per_share must be >= 0")
    q_end = float(results["q"].iloc[-1])
    mid_end = float(results["mid"].iloc[-1])
    total_gross = float(results["cash"].iloc[-1]) + q_end * mid_end
    spread_capture = float(spread_capture_per_step(results).sum())
    inventory_holding = float(inventory_pnl_per_step(results).sum())
    if terminal_liq_cost is None:
        terminal_liq_cost = abs(q_end) * mid_end * terminal_impact_bps * BPS
    elif not (math.isfinite(terminal_liq_cost) and terminal_liq_cost >= 0):
        raise ValueError("terminal_liq_cost must be finite and >= 0")
    filled =float(results["fill_buy"].sum() + results["fill_sell"].sum())
    fees = maker_rebate_per_share * filled - taker_fee_per_share * abs(q_end)
    return {
        "total_pnl_gross": total_gross,
        "total_pnl_net": total_gross - terminal_liq_cost + fees,
        "terminal_liq_cost": terminal_liq_cost,
        "fees": fees,
        "spread_capture": spread_capture,
        "inventory_holding_pnl": inventory_holding,
        "residual": total_gross - (spread_capture + inventory_holding),
    }


def reconciles(attr: dict, atol: float = RECONCILIATION_ATOL) -> bool:
    """True if the attribution residual is within ``atol`` currency units of 0."""
    return abs(attr["residual"]) <= atol


def metrics(results: pd.DataFrame) -> dict:
    """Risk and activity metrics.

    No Sharpe ratio: a Sharpe built from one day's event steps depends on how
    the PnL is bucketed and means nothing annualised. A daily Sharpe needs
    many days.

    * ``max_drawdown`` is the largest peak-to-trough fall in equity, as a
      positive currency amount (the peak includes the flat start at 0).
    * ``fill_rate`` = filled sides / quoted sides: the chance that a live quote
      on one side fills within one step. Pulled sides are not counted.
      Partial fills count as fills, so also see ``filled_volume``.
    * ``filled_volume`` (shares) and ``traded_notional`` (sum of shares x our
      price), the base for PnL in basis points of what we traded.
    """
    if len(results) == 0:
        raise ValueError("results frame is empty")
    equity = np.concatenate(([0.0], results["equity"].to_numpy(dtype=float)))
    max_drawdown = float(np.max(np.maximum.accumulate(equity) - equity))

    q = results["q"].to_numpy(dtype=float)
    fb = results["fill_buy"].to_numpy(dtype=float)
    fs = results["fill_sell"].to_numpy(dtype=float)
    n_buy = int((fb > 0).sum())
    n_sell = int((fs > 0).sum())
    quoted_sides = int(results["bid"].notna().sum() + results["ask"].notna().sum())
    fill_rate = (n_buy + n_sell) / quoted_sides if quoted_sides else math.nan
    notional = float(np.where(fb > 0, fb * results["bid"].to_numpy(dtype=float), 0.0).sum()
                     + np.where(fs > 0, fs * results["ask"].to_numpy(dtype=float), 0.0).sum())

    return {
        "max_drawdown": max_drawdown,
        "filled_volume": float(fb.sum() + fs.sum()),
        "traded_notional": notional,
        "inventory_mean": float(q.mean()),
        "inventory_std": float(q.std()),
        "inventory_min": float(q.min()),
        "inventory_max": float(q.max()),
        "n_buy_fills": n_buy,
        "n_sell_fills": n_sell,
        "fill_rate": float(fill_rate),
    }


def inventory_on_clock(results: pd.DataFrame, interval: float) -> np.ndarray:
    """Inventory held at ``time[0], time[0] + interval, ...`` up to the last step.

    Rows hold END-of-step inventory, so the position at clock time ``T`` is
    that of the last step done by ``T`` (0, the flat start, before any).
    """
    if interval <= 0:
        raise ValueError("interval must be > 0")
    time = results["time"].to_numpy(dtype=float)
    q = results["q"].to_numpy(dtype=float)
    grid = np.arange(time[0], time[-1] + interval / 2, interval)
    idx = np.searchsorted(time, grid, side="right") - 1
    return np.where(idx >= 0, q[np.maximum(idx, 0)], 0.0)


def inventory_dynamics(
    results: pd.DataFrame, interval: float, max_inventory: float | None, quote_size: float
) -> dict:
    """Does inventory mean-revert around zero without pinning the cap?

    On a clock grid of ``interval`` (time-weighted, unlike the per-step
    ``metrics``): the mean position, the AR(1) coefficient ``phi`` of
    ``q[k+1]`` on ``q[k]`` fitted through zero (reversion TOWARD ZERO), the
    half-life ``interval * ln2 / -ln(phi)`` (0 if ``phi <= 0``: it reverts
    within one interval; inf if ``phi >= 1``: no reversion), and
    ``share_steps_at_cap``: the share of steps on which the cap BINDS, i.e.
    pulls a side because a full fill of ``quote_size`` from the position
    held entering the step would breach it (``simulator.apply_inventory_cap``).
    That can happen with ``|q|`` below the cap.
    """
    q = inventory_on_clock(results, interval)
    lagged, nxt = q[:-1], q[1:]
    denom = float(lagged @ lagged)
    phi = float(lagged @ nxt) / denom if denom > 0 else math.nan
    if math.isnan(phi):
        half_life = math.nan
    elif phi <= 0:
        half_life = 0.0
    elif phi >= 1:
        half_life = math.inf
    else:
        half_life = interval * math.log(2.0) / -math.log(phi)
    q_steps = results["q"].to_numpy(dtype=float)
    if max_inventory is None:
        at_cap = math.nan
    else:
        if quote_size <= 0:
            raise ValueError("quote_size must be > 0")
        q_in = np.concatenate(([0.0], q_steps[:-1]))  # position entering each step
        binds = (q_in + quote_size > max_inventory) | (q_in - quote_size < -max_inventory)
        at_cap = float(np.mean(binds))
    return {
        "interval": float(interval),
        "clock_mean": float(q.mean()),
        "clock_std": float(q.std()),
        "ar1_phi": phi,
        "half_life": half_life,
        "share_steps_at_cap": at_cap,
    }


def holding_times(results: pd.DataFrame) -> dict:
    """How long inventory is actually held: FIFO lot matching of our fills.

    Each fill that adds to the position opens a lot at its step's time; each
    fill that reduces it closes the oldest open lots first. A lot's holding
    time is close time minus open time. Within one step the buy is booked
    before the sell, so a same-step round trip holds for 0. Returns the
    quantity-weighted mean and the median (per unit) holding time, the
    quantity round-tripped, and what is still open at the end (not counted).
    """
    time = results["time"].to_numpy(dtype=float)
    buys = results["fill_buy"].to_numpy(dtype=float)
    sells = results["fill_sell"].to_numpy(dtype=float)
    lots: deque[list] = deque()  # [sign, qty, open_time], oldest first
    durations, quantities = [], []
    for t in np.flatnonzero((buys > 0) | (sells > 0)):
        for sign, qty in ((1.0, buys[t]), (-1.0, sells[t])):
            while qty > 0 and lots and lots[0][0] == -sign:
                matched = min(qty, lots[0][1])
                durations.append(time[t] - lots[0][2])
                quantities.append(matched)
                lots[0][1] -= matched
                qty -= matched
                if lots[0][1] <= 0:
                    lots.popleft()
            if qty > 0:
                lots.append([sign, qty, time[t]])
    d, w = np.array(durations), np.array(quantities)
    if len(d) == 0:
        mean = median = math.nan
    else:
        mean = float(w @ d / w.sum())
        order = np.argsort(d)
        cum = np.cumsum(w[order])
        median = float(d[order][np.searchsorted(cum, 0.5 * cum[-1])])
    return {
        "mean_holding_time": mean,
        "median_holding_time": median,
        "round_trip_quantity": float(w.sum()) if len(w) else 0.0,
        "open_quantity_at_end": float(sum(lot[1] for lot in lots)),
    }
