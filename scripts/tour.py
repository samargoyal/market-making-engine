"""A tour of the engine on real order-level data: six figures and one fill, end to end.

    python scripts/tour.py [--config PATH] [--out-dir DIR] [--window SECONDS]
                           [--walk-horizons 1,5,60] [--fill-step STEP]

Runs the configured quoter, calibrated exactly as run_backtest.py does, with
the queue-position fill model on TRUE queue position (order ids), and the
IntensityFill baseline on the same data and quoter. Writes to outputs/tour/
(git-ignored):

  1_book.png                a window of the book: touch, mid, our quotes and fills
  2_queue_life.png          one order's life in the queue, event by event
  3_inventory.png           inventory over the day, with the cap
  4_pnl.png                 cumulative PnL: spread capture, inventory holding, total
  5_markout.png             realized half-spread vs markout horizon, ours and the market's
  6_queue_vs_intensity.png  the two fill models side by side
  walkthrough.txt           one fill end to end, in plain English (also printed)

Real data only: it refuses the synthetic generator. Read-only: it calls the
engine's public functions and wraps the fill model to record its queue state.
Every number it re-derives (the posted quote, the replayed queue, the PnL
paths, the markout means) is checked against the engine's own, and the tour
stops if one disagrees.
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from mm_engine import simulator  # noqa: E402
from mm_engine.adverse_selection import markout_curve  # noqa: E402
from mm_engine.attribution import (  # noqa: E402
    RECONCILIATION_ATOL,
    attribute,
    inventory_pnl_per_step,
    metrics,
    spread_capture_per_step,
)
from mm_engine.calibration import apply_calibration, calibrate  # noqa: E402
from mm_engine.config import (  # noqa: E402
    describe_data,
    flows_observed,
    load_config,
    load_market_data,
    load_order_flow,
    make_fill_model,
    make_quoter,
    resolve_config_path,
    sim_config,
    time_unit,
)
from mm_engine.lob import ASK_SIDE, BID_SIDE, EVENT_CANCEL, EVENT_EXEC  # noqa: E402
from mm_engine.schema import mid_asof  # noqa: E402

# Reference palette (dataviz skill, light mode): categorical slots 1-3 in their
# fixed order, plus the neutral inks. Slots 2-3 sit under 3:1 contrast on white,
# so every series they draw is also named in a legend or a direct label.
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
INK, INK_2, GRID, BASELINE = "#191919", "#666666", "#e7e7e7", "#c2c2c2"

CANCEL_AHEAD, EXEC_AHEAD, FILL, ANOMALY = "cancel ahead", "execution ahead", "fill", "anomaly"
LIFE_COLUMNS = ("step", "what", "size", "ours", "ahead", "advance", "shown", "printed", "birth")
MIN_LIFE_MOVES, MAX_LIFE_MOVES = 10, 40  # the walkthrough order's queue moves: enough to see, few enough to read
PNL_POINTS = 20_000  # clock samples of the day's PnL paths
CENTS = 100.0
SIDE_NAME = {BID_SIDE: "bid", ASK_SIDE: "ask"}


# --- recording the engine (no engine changes) ------------------------------------


class RecordingFill:
    """Pass-through fill model that records QueueCarryFill's state after each step.

    Per step and side (column 0 bid, 1 ask): the price our order rests at
    (LOBSTER integer; NaN when not resting), the shares ahead, our unfilled
    size, and the message our order arrived just before (-1 when none).
    """

    def __init__(self, model, n_steps: int) -> None:
        self.model = model
        self.price = np.full((n_steps, 2), np.nan)
        self.ahead = np.full((n_steps, 2), np.nan)
        self.remaining = np.zeros((n_steps, 2))
        self.placed_seq = np.full((n_steps, 2), -1, dtype=np.int64)
        self._t = 0

    def fills(self, state, bid_px, ask_px, quote_size, frozen=False):
        out = self.model.fills(state, bid_px, ask_px, quote_size, frozen=frozen)
        t = self._t
        for j, s in enumerate((self.model.bid, self.model.ask)):
            if s.price is not None:
                self.price[t, j] = s.price
                self.ahead[t, j] = s.ahead
                self.remaining[t, j] = s.remaining
                self.placed_seq[t, j] = s.placed_seq
        self._t += 1
        return out

    def __getattr__(self, name):
        if name == "model":
            raise AttributeError(name)
        return getattr(self.model, name)


# --- pure helpers ----------------------------------------------------------------


def clock(seconds: float, decimals: int = 0) -> str:
    """Seconds after midnight as HH:MM:SS[.fff]."""
    scale = 10**decimals
    units = int(round(float(seconds) * scale))
    whole, frac = divmod(units, scale)
    h, rem = divmod(whole, 3600)
    m, s = divmod(rem, 60)
    text = f"{h:02d}:{m:02d}:{s:02d}"
    return f"{text}.{frac:0{decimals}d}" if decimals else text


def pnl_paths(results: pd.DataFrame) -> dict:
    """Cumulative spread capture, inventory-holding PnL and total (mark-to-mid
    equity) at every step, from attribution's own per-step terms. Raises if
    the identity fails at ANY step, not just the last."""
    spread = np.cumsum(spread_capture_per_step(results))
    holding = np.cumsum(inventory_pnl_per_step(results))
    total = results["equity"].to_numpy(dtype=float)
    gap = float(np.max(np.abs(total - (spread + holding)))) if len(total) else 0.0
    if gap > RECONCILIATION_ATOL:
        raise RuntimeError(f"PnL paths do not reconcile: max step residual {gap:.3e}")
    return {"spread_capture": spread, "inventory_holding": holding, "total": total, "max_residual": gap}


def on_clock(time: np.ndarray, values: np.ndarray, n_points: int = PNL_POINTS):
    """End-of-step ``values`` sampled on an even clock grid, last step included."""
    grid = np.linspace(time[0], time[-1], max(int(n_points), 2))
    idx = np.searchsorted(time, grid, side="right") - 1
    return grid, values[np.maximum(idx, 0)]


def realized_curve(time, mid, buy_px, buy_vol, sell_px, sell_vol, horizons) -> list[dict]:
    """Volume-weighted effective and realized half-spread at each horizon, with
    the standard error of the realized mean (per-fill std / sqrt(n), as the
    engine's adverse-selection s.e.). Same markout convention as the engine
    (``schema.mid_asof``); fills whose markout falls past the data are left out."""
    time = np.asarray(time, dtype=float)
    out = []
    for h in horizons:
        later = mid_asof(time, mid, time + float(h))
        known = np.isfinite(later)
        buy, sell = (buy_vol > 0) & known, (sell_vol > 0) & known
        realized = np.concatenate((later[buy] - buy_px[buy], sell_px[sell] - later[sell]))
        effective = np.concatenate((mid[buy] - buy_px[buy], sell_px[sell] - mid[sell]))
        volume = np.concatenate((buy_vol[buy], sell_vol[sell]))
        n = len(volume)
        if n < 2:
            out.append({"horizon": float(h), "effective": math.nan, "realized": math.nan,
                        "realized_se": math.nan, "n": n})
            continue
        w = volume / volume.sum()
        out.append({
            "horizon": float(h),
            "effective": float(w @ effective),
            "realized": float(w @ realized),
            "realized_se": float(np.std(realized, ddof=1) / math.sqrt(n)),
            "n": n,
        })
    return out


def ours_columns(results: pd.DataFrame):
    return (results["time"].to_numpy(dtype=float), results["mid"].to_numpy(dtype=float),
            results["bid"].to_numpy(dtype=float), results["fill_buy"].to_numpy(dtype=float),
            results["ask"].to_numpy(dtype=float), results["fill_sell"].to_numpy(dtype=float))


def market_columns(df: pd.DataFrame):
    """The market's trades from the resting side, as the engine books them."""
    return (df["time"].to_numpy(dtype=float), df["mid"].to_numpy(dtype=float),
            df["best_bid"].to_numpy(dtype=float), df["mo_sell_vol"].to_numpy(dtype=float),
            df["best_ask"].to_numpy(dtype=float), df["mo_buy_vol"].to_numpy(dtype=float))


def check_curve(mine: list[dict], engine: list[dict], who: str) -> None:
    """Our re-derived markout means must equal the engine's (to float noise)."""
    for row, split in zip(mine, engine):
        for key, eng in (("effective", "effective_half_spread"), ("realized", "realized_half_spread")):
            a, b = row[key], split[eng]
            if not (math.isnan(a) and math.isnan(b)) and not math.isclose(a, b, rel_tol=0, abs_tol=1e-12):
                raise RuntimeError(f"{who} {key} at {row['horizon']:g}: tour {a!r} != engine {b!r}")


def explain_quote(quoter, df: pd.DataFrame, results: pd.DataFrame, sim_cfg: dict, t: int) -> dict:
    """Recompute the quote in effect at step ``t`` term by term and check it
    against what the engine posted.

    Inside one matching event the simulator keeps the last posted quotes, so
    the quote is computed at ``tq``, the last step at or before ``t`` where
    the clock advanced.
    """
    time = df["time"].to_numpy(dtype=float)
    tq = t
    if sim_cfg.get("freeze_within_timestamp", False):
        while tq > 0 and time[tq] == time[tq - 1]:
            tq -= 1
    t_frac = float(simulator.quote_clock_fraction(time)[tq])
    q = float(results["q"].iloc[tq - 1]) if tq > 0 else 0.0
    row = df.iloc[tq]
    mid, best_bid, best_ask = float(row["mid"]), float(row["best_bid"]), float(row["best_ask"])
    tau = quoter.tau(t_frac)
    g, sigma, kappa = quoter.gamma, quoter.sigma, quoter.kappa
    skew = q * g * sigma**2 * tau
    reservation = quoter.reservation_price(mid, q, t_frac)
    risk_term = 0.5 * g * sigma**2 * tau
    liquidity_term = math.log1p(g / kappa) / g
    half = quoter.optimal_half_spread(t_frac)
    raw_bid, raw_ask = quoter.quotes(mid, q, t_frac)
    tick = sim_cfg.get("tick_size")
    if tick:
        grid_bid, grid_ask = simulator.quote_on_grid(raw_bid, raw_ask, best_bid, best_ask, tick)
        floor_bid = math.floor(raw_bid / tick + 1e-9) * tick
        ceil_ask = math.ceil(raw_ask / tick - 1e-9) * tick
    else:
        grid_bid, grid_ask, floor_bid, ceil_ask = raw_bid, raw_ask, raw_bid, raw_ask
    posted = simulator.apply_inventory_cap(grid_bid, grid_ask, q, sim_cfg["quote_size"],
                                           sim_cfg["max_inventory"])
    engine = (float(results["bid"].iloc[tq]), float(results["ask"].iloc[tq]))
    for mine, theirs in zip(posted, engine):
        if not ((math.isnan(mine) and math.isnan(theirs)) or mine == theirs):
            raise RuntimeError(f"step {tq}: recomputed quote {posted} != engine's {engine}")
    return {
        "step": tq, "carried": tq != t, "t_frac": t_frac, "q": q, "mid": mid,
        "best_bid": best_bid, "best_ask": best_ask, "tau": tau, "gamma": g, "sigma": sigma,
        "kappa": kappa, "skew": skew, "reservation": reservation, "risk_term": risk_term,
        "liquidity_term": liquidity_term, "half_spread": half,
        "floored": half > risk_term + liquidity_term + 1e-15,
        "raw_bid": raw_bid, "raw_ask": raw_ask, "grid_bid": grid_bid, "grid_ask": grid_ask,
        "clamped_bid": tick is not None and grid_bid != floor_bid,
        "clamped_ask": tick is not None and grid_ask != ceil_ask,
        "posted_bid": posted[0], "posted_ask": posted[1], "tick": tick,
    }


def queue_life(flow, side: int, price: int, t0: int, quote_size: float, last_step: int):
    """Replay one order's life from the order flow alone.

    The order goes in at step ``t0`` (just before its first message) at the
    integer ``price`` on ``side``, and the replay runs to the end of
    ``last_step`` or until the order is filled in full. Same rules as
    ``QueueCarryFill``'s order mode (docs/03): an event at our price from an
    order born before us moves us forward by its size; a visible execution
    that reaches our price with nothing ahead fills us. Returns the shares
    ahead at placement and one row per event that touched our order.
    """
    seq = int(flow.first_message[t0])
    ahead0 = flow.size_at(t0, side, price)
    if ahead0 is None:
        raise ValueError(f"step {t0}: price {price} is beyond the visible book")
    e0, e1 = int(flow.event_start[t0]), int(flow.event_start[last_step + 1])
    idx = np.arange(e0, e1)
    # Cancels and visible executions move a displayed queue; adds join behind
    # us and hidden executions drain nothing displayed.
    keep = (flow.side[e0:e1] == side) & np.isin(flow.kind[e0:e1], (EVENT_CANCEL, EVENT_EXEC))
    idx = idx[keep]
    steps = (np.searchsorted(flow.event_start, idx, side="right") - 1).tolist()
    kinds, sizes = flow.kind[idx].tolist(), flow.size[idx].tolist()
    shown, printed = flow.price[idx].tolist(), flow.print_price[idx].tolist()
    births = flow.birth[idx].tolist()
    ahead, remaining, rows = float(ahead0), float(quote_size), []
    for t, kind, size, disp, prt, birth in zip(steps, kinds, sizes, shown, printed, births):
        if disp == price and birth < seq:  # an order ahead of us leaves
            after = max(ahead - size, 0.0)
            what = EXEC_AHEAD if kind == EVENT_EXEC else CANCEL_AHEAD
            rows.append((t, what, size, 0.0, after, ahead - after, disp, prt, birth))
            ahead = after
            continue
        if kind != EVENT_EXEC:
            continue  # a cancel behind us
        reaches = prt == price or (prt < price if side == BID_SIDE else prt > price)
        if not reaches:
            continue  # printed at a better price: it had priority over us
        if ahead > 0:
            rows.append((t, ANOMALY, size, 0.0, ahead, 0.0, disp, prt, birth))
            continue
        ours = min(size, remaining)
        remaining -= ours
        rows.append((t, FILL, size, ours, ahead, 0.0, disp, prt, birth))
        if remaining <= 0:
            break
    return float(ahead0), pd.DataFrame(rows, columns=list(LIFE_COLUMNS))


def check_life(order: dict, ahead0: float, life: pd.DataFrame, rec: RecordingFill,
               fills: np.ndarray) -> None:
    """The replay must equal the engine's recorded queue state at every step of
    the order's life: same price, same order, same shares ahead, same fills."""
    j, t0, t_end = order["j"], order["t0"], int(order["fill_steps"][-1])
    span = np.arange(t0, t_end + 1)
    steps = life["step"].to_numpy(dtype=np.int64)
    if len(steps):
        k = np.searchsorted(steps, span, side="right") - 1
        want_ahead = np.where(k >= 0, life["ahead"].to_numpy()[np.maximum(k, 0)], ahead0)
    else:
        want_ahead = np.full(len(span), ahead0)
    want_fill = np.zeros(len(span))
    np.add.at(want_fill, steps - t0, life["ours"].to_numpy())
    checks = {
        "price": np.all(rec.price[span, j] == order["price"]),
        "order": np.all(rec.placed_seq[span, j] == order["seq"]),
        "shares ahead": np.array_equal(rec.ahead[span, j], want_ahead),
        "fills": np.array_equal(fills[span], want_fill),
    }
    bad = [name for name, ok in checks.items() if not ok]
    if bad:
        raise RuntimeError(f"{SIDE_NAME[order['side']]} order placed at step {t0}: the replayed "
                           f"queue disagrees with the engine on {', '.join(bad)}")


def filled_orders(rec: RecordingFill, results: pd.DataFrame, flow) -> list[dict]:
    """Every order of ours that filled at least once, from the recorded state."""
    orders = []
    for j, (column, side) in enumerate((("fill_buy", BID_SIDE), ("fill_sell", ASK_SIDE))):
        fills = results[column].to_numpy(dtype=float)
        steps = np.flatnonzero(fills > 0)
        if not len(steps):
            continue
        seqs = rec.placed_seq[steps, j]
        starts = np.flatnonzero(np.r_[True, seqs[1:] != seqs[:-1]])
        for a, b in zip(starts, np.r_[starts[1:], len(steps)]):
            seq = int(seqs[a])
            t0 = int(np.searchsorted(flow.first_message, seq))
            if t0 >= flow.n_steps or int(flow.first_message[t0]) != seq:
                raise RuntimeError(f"no step starts at message {seq}")
            orders.append({"side": side, "j": j, "seq": seq, "t0": t0,
                           "price": int(rec.price[steps[a], j]), "fill_steps": steps[a:b],
                           "filled": float(fills[steps[a:b]].sum())})
    return orders


def replay_orders(orders: list[dict], flow, rec: RecordingFill, results: pd.DataFrame,
                  quote_size: float) -> None:
    """Replay and check every filled order; attach its life and summary."""
    fills = {0: results["fill_buy"].to_numpy(dtype=float), 1: results["fill_sell"].to_numpy(dtype=float)}
    for o in orders:
        ahead0, life = queue_life(flow, o["side"], o["price"], o["t0"], quote_size,
                                  int(o["fill_steps"][-1]))
        check_life(o, ahead0, life, rec, fills[o["j"]])
        o["ahead0"], o["life"] = ahead0, life
        o["full"] = o["filled"] >= quote_size
        o["n_cancel"] = int((life["what"] == CANCEL_AHEAD).sum())
        o["n_exec"] = int((life["what"] == EXEC_AHEAD).sum())
        o["cancelled_ahead"] = float(life.loc[life["what"] == CANCEL_AHEAD, "advance"].sum())
        o["executed_ahead"] = float(life.loc[life["what"] == EXEC_AHEAD, "advance"].sum())


def pick_order(orders: list[dict], fill_step: int | None = None) -> tuple[dict, str]:
    """The order the walkthrough follows, and the rule that picked it.

    By default: filled in full after queueing, moved forward by both cancels
    and executions in enough moves to see and few enough to read; of those,
    the one whose queue at placement is closest to their median. It is picked
    to show the mechanism, so it waits longer than a typical order (the
    walkthrough's context line gives the typical one). Each condition is
    relaxed in turn if nothing qualifies.
    """
    if fill_step is not None:
        for o in orders:
            if fill_step in o["fill_steps"]:
                return o, f"the order that filled at step {fill_step} (--fill-step)"
        raise ValueError(f"no fill of ours at step {fill_step}")
    queued = [o for o in orders if o["full"] and o["ahead0"] > 0 and o["t0"] > 0]
    rules = (
        ("filled in full after queueing, moved forward by both cancels and executions in "
         f"{MIN_LIFE_MOVES}-{MAX_LIFE_MOVES} moves (enough to see, few enough to read)",
         lambda o: o["n_cancel"] and o["n_exec"]
         and MIN_LIFE_MOVES <= o["n_cancel"] + o["n_exec"] <= MAX_LIFE_MOVES),
        ("filled in full after queueing, moved forward by both cancels and executions",
         lambda o: o["n_cancel"] and o["n_exec"]),
        ("filled in full after queueing", lambda o: True),
    )
    for text, rule in rules:
        pool = [o for o in queued if rule(o)]
        if pool:
            median = float(np.median([o["ahead0"] for o in pool]))
            best = min(pool, key=lambda o: (abs(o["ahead0"] - median), o["t0"]))
            return best, (f"{text}; of those {len(pool):,} orders, the one whose queue at placement "
                          f"is closest to the median ({median:,.0f} shares). Picked to show the "
                          "mechanism, not as a typical order")
    pool = [o for o in orders if o["t0"] > 0]
    if not pool:
        raise ValueError("no fills to follow")
    return pool[0], "the first order that filled (no order filled in full after queueing)"


def symbol_day(data_cfg: dict) -> str:
    """``AAPL 2019-07-30`` from a LOBSTER file name, else the file stem."""
    name = Path(data_cfg["lobster"]["message_path"]).name
    match = re.match(r"([A-Z.]+)_(\d{4}-\d{2}-\d{2})_", name)
    return f"{match.group(1)} {match.group(2)}" if match else Path(name).stem


# --- the walkthrough -----------------------------------------------------------------


def _money(x: float, decimals: int = 2) -> str:
    return f"-${-x:,.{decimals}f}" if x < 0 else f"${x:,.{decimals}f}"


def _n(count: float, word: str) -> str:
    """``1 share``, ``2 shares``."""
    return f"{count:,.0f} {word}{'' if count == 1 else 's'}"


def _ladder(flow, t: int, side: int, levels: int = 3) -> str:
    px = flow.bid_px[t] if side == BID_SIDE else flow.ask_px[t]
    sz = flow.bid_sz[t] if side == BID_SIDE else flow.ask_sz[t]
    cells = [f"{_money(p / flow.price_scale)} x {s:,.0f}" for p, s in zip(px[:levels], sz[:levels])
             if abs(int(p)) < 9_000_000_000]
    return "   ".join(cells)


def _where(price: int, best: int, side: int, tick_int: int) -> str:
    name = SIDE_NAME[side]
    ticks = abs(price - best) // tick_int
    plural = "s" if ticks != 1 else ""
    if price == best:
        return f"at the best {name}: we join the back of its queue"
    if (price - best) * side > 0:
        return f"{ticks} tick{plural} better than the best {name}: a new level, alone at its front"
    return f"{ticks} tick{plural} behind the best {name}"


def walkthrough(order, rule, quote, df, flow, orders, horizons, sim_cfg, labels) -> str:
    """One order, from the quote to the markout, in plain English."""
    tick, quote_size, cap = sim_cfg.get("tick_size"), float(sim_cfg["quote_size"]), sim_cfg["max_inventory"]
    side, price_int, t0 = order["side"], order["price"], order["t0"]
    scale = flow.price_scale
    price = price_int / scale
    tick_int = int(round(tick * scale)) if tick else 1
    time = df["time"].to_numpy(dtype=float)
    mid = df["mid"].to_numpy(dtype=float)
    life = order["life"]
    placed_at = time[t0 - 1]
    buy = side == BID_SIDE
    we, aggressor = ("buy", "sell") if buy else ("sell", "buy")
    full = [o for o in orders if o["full"] and o["ahead0"] > 0]
    lines = [f"One fill, end to end: {labels['title']} (real data)", f"  {labels['data']}", ""]
    lines.append(f"Picked: our {SIDE_NAME[side]} order placed at {clock(placed_at, 3)} (step {t0:,}).")
    lines.append(f"  Rule: {rule}. Override with --fill-step.")
    if full:
        cancelled = sum(o["cancelled_ahead"] for o in full)
        executed = sum(o["executed_ahead"] for o in full)
        waits = [time[int(o["fill_steps"][-1])] - time[o["t0"] - 1] for o in full if o["t0"] > 0]
        lines.append(f"  Typical order, all {len(full):,} orders filled in full after queueing: median "
                     f"queue at placement {np.median([o['ahead0'] for o in full]):,.0f} shares, median "
                     f"wait to the full fill {np.median(waits):.2f} s; of the shares ahead of them, "
                     f"{cancelled / (cancelled + executed):.0%} left by cancellation and "
                     f"{executed / (cancelled + executed):.0%} by execution.")

    q = quote
    lines += ["", f"1. The book when we quoted (just after {clock(time[max(q['step'] - 1, 0)], 6)}, "
                  f"step {q['step']:,}; best three levels a side)",
              f"   asks  {_ladder(flow, q['step'], ASK_SIDE)}",
              f"   bids  {_ladder(flow, q['step'], BID_SIDE)}"]
    spread_ticks = round((q["best_ask"] - q["best_bid"]) / tick) if tick else float("nan")
    lines.append(f"   mid {_money(q['mid'], 3)}, spread {_n(spread_ticks, 'tick')}. "
                 f"Our inventory going in: {q['q']:+,.0f} shares.")

    lines += ["", "2. Our quote and why (Avellaneda-Stoikov; calibrated in-sample)",
              f"   sigma {q['sigma']:.4g} $/sqrt(s), gamma {q['gamma']:.4g}, kappa {q['kappa']:.4g} "
              f"per $, tau {q['tau']:.4g} s"]
    if q["q"] > 0:
        why = "long, so the reservation price sits below the mid: we lean toward selling"
    elif q["q"] < 0:
        why = "short, so the reservation price sits above the mid: we lean toward buying"
    else:
        why = "flat, so the reservation price is the mid"
    lines.append(f"   reservation price r = mid - q*gamma*sigma^2*tau = {q['mid']:.4f} - "
                 f"({q['q']:+,.0f})({q['gamma']:.4g})({q['sigma']:.4g})^2({q['tau']:.4g}) = "
                 f"{q['mid']:.4f} {'-' if q['skew'] >= 0 else '+'} {abs(q['skew']):.4f} = {q['reservation']:.4f}")
    lines.append(f"     ({why}; the skew is {abs(q['skew']) / tick:.2f} ticks)" if tick else f"     ({why})")
    lines.append(f"   half-spread h = gamma*sigma^2*tau/2 + ln(1 + gamma/kappa)/gamma = "
                 f"{q['risk_term']:.5f} (inventory risk) + {q['liquidity_term']:.5f} (fill odds) = "
                 f"{q['half_spread']:.5f}" + (" (floored at min_half_spread)" if q["floored"] else ""))
    lines.append(f"   raw quotes r -/+ h: bid {q['raw_bid']:.4f}, ask {q['raw_ask']:.4f}")
    if tick:
        notes = []
        if q["clamped_bid"]:
            notes.append("the bid was pulled back to stay post-only")
        if q["clamped_ask"]:
            notes.append("the ask was pulled back to stay post-only")
        lines.append(f"   on the {_money(tick)} grid, rounded passively (bid down, ask up): "
                     f"bid {_money(q['grid_bid'])}, ask {_money(q['grid_ask'])}"
                     + (f"; {'; '.join(notes)}" if notes else ""))
    posted = q["posted_bid"] if buy else q["posted_ask"]
    if cap is not None:
        after = q["q"] + (quote_size if buy else -quote_size)
        lines.append(f"   inventory cap +/-{cap:,}: a full {we} would leave q at {after:+,.0f}, inside "
                     "the cap, so the side stays up")
    lines.append(f"   => posted bid {_money(q['posted_bid'])}, ask {_money(q['posted_ask'])}; "
                 f"we follow the {SIDE_NAME[side]} at {_money(posted)}")
    if q["carried"]:
        lines.append(f"   (the clock did not advance between steps {q['step']:,} and {t0:,}: the quote was "
                     "carried through one matching event, as the simulator's freeze rule says)")
    lines.append("   [check] the engine posted exactly these prices at this step.")

    best = int(flow.bid_px[t0, 0] if buy else flow.ask_px[t0, 0])
    lines += ["", "3. Queue position",
              f"   our {we} order for {quote_size:,.0f} shares rests at {_money(price)}, "
              f"{_where(price_int, best, side, tick_int)}.",
              f"   Shares displayed there before us, all ahead of us: {order['ahead0']:,.0f}."]

    moves = life[life["what"].isin([CANCEL_AHEAD, EXEC_AHEAD])]
    end = int(order["fill_steps"][-1])
    lines += ["", f"4. Life in the queue ({time[end] - placed_at:.3f} s; {_n(len(moves), 'event')} moved us forward)",
              f"   cancels of orders ahead: {_n(order['n_cancel'], 'event')}, {_n(order['cancelled_ahead'], 'share')};"
              f" executions of orders ahead: {_n(order['n_exec'], 'event')}, {_n(order['executed_ahead'], 'share')}"]
    for row in life.itertuples(index=False):
        if row.what == FILL:
            continue
        verb = "cancelled" if row.what == CANCEL_AHEAD else ("executed" if row.what == EXEC_AHEAD else "ANOMALY")
        lines.append(f"     +{time[row.step] - placed_at:8.3f} s  {verb:<9} {row.size:>7,.0f} sh ahead "
                     f"-> {row.ahead:>7,.0f} ahead")

    lines += ["", "5. How it filled"]
    previous = None
    for row in life[life["what"] == FILL].itertuples(index=False):
        if row.shown == price_int and row.birth >= order["seq"]:
            whom = "an order that joined our price after us"
        elif row.shown != price_int and row.printed == price_int:
            whom = (f"a price-to-comply order displayed at {_money(row.shown / scale)} and ranked at "
                    "our price after us")
        else:
            whom = f"an order resting at {_money(row.shown / scale)}, past our price: it swept through us"
        if time[row.step] == previous:
            lines.append(f"   In the same instant it executed {_n(row.size, 'more share')} at "
                         f"{_money(row.printed / scale)} against {whom}: we {we} {row.ours:,.0f} more.")
        else:
            lines.append(f"   {clock(time[row.step], 6)} (+{time[row.step] - placed_at:.3f} s): an incoming "
                         f"{aggressor} order executed {_n(row.size, 'share')} printing at "
                         f"{_money(row.printed / scale)} against {whom}.")
            lines.append(f"   Nothing was left ahead of us, so it would have reached us first: we {we} "
                         f"{row.ours:,.0f} at {_money(price)}.")
        previous = time[row.step]
    lines.append(f"   [check] the replayed queue equals the engine's state at all {end - t0 + 1:,} steps "
                 f"of this order's life, and for every one of our {len(orders):,} filled orders.")

    first = int(order["fill_steps"][0])
    m0 = mid[first]
    qty = float(order["filled"])
    sign = 1.0 if buy else -1.0
    effective = sign * (m0 - price)
    lines += ["", "6. What the mid did next (markout; mid at fill + h, the engine's convention)",
              f"   mid at the fill {_money(m0, 3)}: effective half-spread {effective * CENTS:+.2f} cents/share "
              f"({_money(effective * qty)} on {qty:,.0f} shares)"]
    for h in horizons:
        later = float(mid_asof(time, mid, np.array([time[first] + h]))[0])
        if math.isnan(later):
            lines.append(f"   +{h:g} s: past the end of the data")
            continue
        realized = sign * (later - price)
        lines.append(f"   +{h:g} s: mid {_money(later, 3)}, realized half-spread {realized * CENTS:+.2f} "
                     f"cents/share ({_money(realized * qty)}); the mid moved "
                     f"{(later - m0) * CENTS:+.2f} cents")
    return "\n".join(lines) + "\n"


# --- figures -------------------------------------------------------------------------


def _style(ax, title: str | None = None) -> None:
    if title:
        ax.set_title(title, loc="left", fontsize=10, color=INK)
    ax.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(BASELINE)
    ax.tick_params(colors=INK_2, labelsize=8)
    ax.xaxis.label.set_color(INK_2)
    ax.yaxis.label.set_color(INK_2)


def _titles(fig, title: str, subtitle: str, legend_rows: int = 0) -> float:
    """Title and wrapped subtitle at the top; returns the axes' top (figure
    fraction) leaving room for them and ``legend_rows`` of legend above the axes."""
    import textwrap

    width, height = fig.get_size_inches()
    lines = textwrap.wrap(subtitle, width=int(width * 15) - 4)
    fig.text(0.01, 1 - 0.12 / height, title, ha="left", va="top", fontsize=12, color=INK)
    fig.text(0.01, 1 - 0.42 / height, "\n".join(lines), ha="left", va="top", fontsize=8,
             color=INK_2, linespacing=1.4)
    top = 1 - (0.42 + 0.16 * len(lines) + 0.3 + 0.2 * legend_rows) / height
    fig.subplots_adjust(top=top)
    return top


def _clock_axis(ax, span: float) -> None:
    """Clock-time ticks on round steps: about 4-8 of them across ``span`` seconds."""
    from matplotlib.ticker import FuncFormatter, MultipleLocator

    steps = (0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)
    step = next((s for s in steps if span / s <= 8), 3600)
    ax.xaxis.set_major_locator(MultipleLocator(step))
    if step >= 60:
        label = lambda v: clock(v)[:5]  # noqa: E731
    else:
        label = lambda v: clock(v, 1 if step < 1 else 0)  # noqa: E731
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: label(v)))


def _save(fig, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150, facecolor="white")


def plot_book(path, df, results, order, window, labels, plt) -> None:
    time = df["time"].to_numpy(dtype=float)
    centre = time[int(order["fill_steps"][0])]
    w0 = max(time[0], centre - window / 2)
    w1 = min(time[-1], w0 + window)
    w0 = max(time[0], w1 - window)
    m = (time >= w0) & (time <= w1)
    x = time[m]
    fb, fs = results["fill_buy"].to_numpy(), results["fill_sell"].to_numpy()
    bid, ask = results["bid"].to_numpy(), results["ask"].to_numpy()
    q = results["q"].to_numpy()

    fig, (ax, axq) = plt.subplots(2, 1, figsize=(13, 7.6), sharex=True,
                                  gridspec_kw={"height_ratios": [3.2, 1]})
    fig.subplots_adjust(left=0.07, right=0.98, top=0.80, bottom=0.08, hspace=0.08)
    ax.plot(x, df["best_bid"].to_numpy()[m], drawstyle="steps-pre", color=BLUE, lw=6, alpha=0.22,
            solid_capstyle="butt", label="best bid (market)")
    ax.plot(x, df["best_ask"].to_numpy()[m], drawstyle="steps-pre", color=ORANGE, lw=6, alpha=0.22,
            solid_capstyle="butt", label="best ask (market)")
    ax.plot(x, df["mid"].to_numpy()[m], drawstyle="steps-pre", color=INK_2, lw=0.6, ls=(0, (1, 1.5)),
            label="mid")
    ax.plot(x, bid[m], drawstyle="steps-pre", color=BLUE, lw=1.1, label="our bid")
    ax.plot(x, ask[m], drawstyle="steps-pre", color=ORANGE, lw=1.1, label="our ask")
    buys, sells = m & (fb > 0), m & (fs > 0)
    ax.plot(time[buys], bid[buys], ls="none", marker="^", ms=7, color=BLUE, mec="white", mew=0.7,
            label=f"our buy fill ({buys.sum()})")
    ax.plot(time[sells], ask[sells], ls="none", marker="v", ms=7, color=ORANGE, mec="white", mew=0.7,
            label=f"our sell fill ({sells.sum()})")
    t0, steps = order["t0"], order["fill_steps"]
    own = bid if order["side"] == BID_SIDE else ask
    ax.axvspan(time[t0 - 1], time[int(steps[-1])], color=AQUA, alpha=0.15, lw=0,
               label="walkthrough order: placed to filled")
    ax.plot(time[steps], own[steps], ls="none", marker="o", ms=14, mfc="none", mec=INK, mew=1.2,
            label="walkthrough fill")
    ax.set_ylabel("price ($)")
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.01), ncol=5, fontsize=8, frameon=False,
              labelcolor=INK)
    _style(ax)

    before = np.flatnonzero(time < w0)
    q_start = q[before[-1]] if len(before) else 0.0
    axq.step(np.r_[w0, x], np.r_[q_start, q[m]], where="post", color=INK, lw=1.0)
    axq.axhline(0, color=BASELINE, lw=0.8)
    axq.set_ylabel("our inventory\n(shares)")
    axq.set_xlabel("time (ET)")
    _clock_axis(axq, w1 - w0)
    _style(axq)
    _titles(fig, f"{window / 60:g} minutes of the book with our quotes: {labels['title']}",
            f"Steps show the book in effect between events; our quote is posted before each event. "
            f"Fills mark the time and our price. Centred on the walkthrough fill. {labels['run']}",
            legend_rows=2)
    _save(fig, path)
    plt.close(fig)


def plot_queue_life(path, flow, df, order, labels, plt) -> None:
    time = df["time"].to_numpy(dtype=float)
    life, t0 = order["life"], order["t0"]
    side, price = order["side"], order["price"]
    end = int(order["fill_steps"][-1])
    placed_at = time[t0 - 1]
    x_end = time[end] - placed_at

    fig, ax = plt.subplots(figsize=(12, 6))
    fig.subplots_adjust(left=0.08, right=0.97, top=0.80, bottom=0.10)
    span = np.arange(t0, end + 1)
    level = np.array([flow.size_at(int(t), side, price) or 0.0 for t in span])
    ax.step(np.r_[time[span - 1] - placed_at, x_end], np.r_[level, level[-1]], where="post",
            color=BASELINE, lw=1.4, label="all shares displayed at our price (ahead of us + behind us)")
    moves = life[life["what"].isin([CANCEL_AHEAD, EXEC_AHEAD])]
    xs = np.r_[0.0, time[moves["step"].to_numpy()] - placed_at, x_end]
    ys = np.r_[order["ahead0"], moves["ahead"].to_numpy(), 0.0 if len(moves) else order["ahead0"]]
    ax.step(xs, ys, where="post", color=INK, lw=1.8, label="shares ahead of us")
    for what, marker, colour, text, total in (
        (CANCEL_AHEAD, "o", BLUE, "cancel of an order ahead", order["cancelled_ahead"]),
        (EXEC_AHEAD, "D", ORANGE, "execution of an order ahead", order["executed_ahead"]),
    ):
        rows = life[life["what"] == what]
        ax.plot(time[rows["step"].to_numpy()] - placed_at, rows["ahead"], ls="none", marker=marker,
                ms=7, color=colour, mec="white", mew=0.8,
                label=f"{text}: {_n(len(rows), 'event')}, {_n(total, 'share')}")
    fills = life[life["what"] == FILL]
    fx = time[fills["step"].to_numpy()] - placed_at
    ax.plot(fx, np.zeros(len(fx)), ls="none", marker="*", ms=16, color=AQUA, mec=INK, mew=0.6,
            label="our fill")
    for xf in np.unique(fx):  # one label per instant: a sweep can fill us in pieces
        at = fills[fx == xf]
        sizes = " + ".join(f"{v:,.0f}" for v in at["size"])
        what = f"executions of {sizes} shares" if len(at) > 1 else f"an execution of {sizes} shares"
        ax.annotate(f"filled {at['ours'].sum():,.0f} @ ${price / flow.price_scale:,.2f}\n({what} reached us)",
                    (xf, 0), xytext=(-10, 28), textcoords="offset points", ha="right", fontsize=8,
                    color=INK, arrowprops={"arrowstyle": "-", "color": INK_2, "lw": 0.6})
    ax.set_xlabel("seconds since our order was placed")
    ax.set_ylabel("shares")
    ax.set_ylim(bottom=-0.06 * max(level.max(initial=0), order["ahead0"], 1))
    ax.legend(loc="upper right", fontsize=8, frameon=False, labelcolor=INK)
    _style(ax)
    name = SIDE_NAME[side]
    _titles(fig, f"One order's life in the queue: our {name} at ${price / flow.price_scale:,.2f}, "
                 f"placed {clock(placed_at, 3)} behind {order['ahead0']:,.0f} shares",
            f"Only cancels and executions of orders that were there before us move us forward; "
            f"orders that join later queue behind us. Filled after {x_end:.3f} s. "
            f"{labels['title']} · {labels['run']}")
    _save(fig, path)
    plt.close(fig)


def plot_inventory(path, results, max_inventory, labels, plt) -> None:
    time = results["time"].to_numpy(dtype=float)
    q = results["q"].to_numpy(dtype=float)
    change = np.flatnonzero(np.diff(np.r_[0.0, q]) != 0)
    xs, ys = np.r_[time[0], time[change], time[-1]], np.r_[0.0, q[change], q[-1]]
    held = np.diff(np.r_[time, time[-1]])
    tw_mean = float(q @ held / held.sum()) if held.sum() > 0 else 0.0

    fig, ax = plt.subplots(figsize=(13, 5))
    fig.subplots_adjust(left=0.07, right=0.97, top=0.80, bottom=0.12)
    ax.step(xs, ys, where="post", color=INK, lw=0.7, label="our inventory")
    ax.axhline(0, color=BASELINE, lw=0.8)
    if max_inventory is not None:
        for level in (max_inventory, -max_inventory):
            ax.axhline(level, color=INK_2, lw=1.0, ls="--")
            ax.text(time[0], level, f" cap {level:+,.0f}", va="bottom" if level > 0 else "top",
                    ha="left", fontsize=8, color=INK_2)
        ax.set_ylim(-1.12 * max_inventory, 1.12 * max_inventory)
    ax.set_ylabel("inventory (shares)")
    ax.set_xlabel("time (ET)")
    _clock_axis(ax, time[-1] - time[0])
    _style(ax)
    _titles(fig, f"Inventory over the day: {labels['title']}",
            f"Range {q.min():+,.0f} to {q.max():+,.0f} shares; time-weighted mean {tw_mean:+,.1f}. "
            f"A side is pulled when one more fill would take |q| past the cap. {labels['run']}")
    _save(fig, path)
    plt.close(fig)


def plot_pnl(path, results, paths, attr, labels, plt) -> None:
    time = results["time"].to_numpy(dtype=float)
    fig, ax = plt.subplots(figsize=(13, 5.5))
    fig.subplots_adjust(left=0.08, right=0.86, top=0.80, bottom=0.12)
    grid = None
    for key, colour, name, lw in (
        ("spread_capture", BLUE, "spread capture", 1.4),
        ("inventory_holding", ORANGE, "inventory holding", 1.4),
        ("total", INK, "total (mark-to-mid)", 1.8),
    ):
        grid, y = on_clock(time, paths[key])
        ax.plot(grid, y, color=colour, lw=lw, label=name)
        ax.annotate(f"{name}\n{_money(paths[key][-1], 0)}", (grid[-1], y[-1]), xytext=(6, 0),
                    textcoords="offset points", va="center", fontsize=8, color=INK)
    ax.axhline(0, color=BASELINE, lw=0.8)
    ax.set_ylabel("cumulative PnL ($)")
    ax.set_xlabel("time (ET)")
    ax.legend(loc="upper left", fontsize=8, frameon=False, labelcolor=INK)
    _clock_axis(ax, time[-1] - time[0])
    _style(ax)
    step = (time[-1] - time[0]) / (PNL_POINTS - 1)
    _titles(fig, f"Where the PnL came from: {labels['title']}",
            f"total = spread capture (edge vs mid at each fill) + inventory holding (q x mid moves); "
            f"reconciles at every step (max residual {paths['max_residual']:.1e}). Net after the "
            f"{_money(attr['terminal_liq_cost'])} exit cost: {_money(attr['total_pnl_net'])}. "
            f"Sampled every {step:.2g} s. {labels['run']}")
    _save(fig, path)
    plt.close(fig)


def _markout_axis(ax, horizons) -> None:
    from matplotlib.ticker import FixedLocator, NullLocator

    ax.set_xscale("log")
    ax.xaxis.set_major_locator(FixedLocator(horizons))
    ax.xaxis.set_minor_locator(NullLocator())
    ax.set_xticklabels([f"{h:g} s" for h in horizons])
    ax.axhline(0, color=BASELINE, lw=0.9)
    ax.set_xlabel("markout horizon (log scale)")
    ax.set_ylabel("half-spread (cents per share)")


def _curve(ax, rows, colour, name, marker="o", ls="-") -> None:
    h = np.array([r["horizon"] for r in rows])
    y = np.array([r["realized"] for r in rows]) * CENTS
    se = np.array([r["realized_se"] for r in rows]) * CENTS
    ax.errorbar(h, y, yerr=se, color=colour, lw=1.6, ls=ls, marker=marker, ms=6, capsize=3,
                label=f"{name}: realized (+/- 1 s.e.)")


def plot_markout(path, ours, market, labels, plt) -> None:
    horizons = [r["horizon"] for r in ours]
    fig, ax = plt.subplots(figsize=(10, 6))
    fig.subplots_adjust(left=0.10, right=0.97, top=0.80, bottom=0.12)
    _curve(ax, ours, BLUE, "our fills (queue model)")
    _curve(ax, market, INK_2, "market trades", marker="s")
    for rows, colour, name in ((ours, BLUE, "our fills"), (market, INK_2, "market trades")):
        eff = np.nanmean([r["effective"] for r in rows]) * CENTS
        ax.axhline(eff, color=colour, lw=0.9, ls="--", label=f"{name}: effective, at the fill ({eff:.2f})")
    _markout_axis(ax, horizons)
    ax.legend(loc="lower left", fontsize=8, frameon=False, labelcolor=INK)
    _style(ax)
    _titles(fig, f"Markout: how much of the spread survives the next move: {labels['title']}",
            "realized = mid h later minus our buy price (or sell price minus it); effective - realized "
            f"= adverse selection. Below zero, the mid moved against the fill by more than the edge. "
            f"{labels['run']}")
    _save(fig, path)
    plt.close(fig)


def plot_comparison(path, df, runs, curves, market_rows, labels, plt) -> None:
    time = df["time"].to_numpy(dtype=float)
    span = time[-1] - time[0]
    fig, (ax_rate, ax_pnl, ax_mark) = plt.subplots(1, 3, figsize=(16, 5.6),
                                                   gridspec_kw={"width_ratios": [0.7, 1.3, 1]})
    fig.subplots_adjust(left=0.05, right=0.98, top=0.78, bottom=0.13, wspace=0.28)
    colours = {"queue": BLUE, "intensity": ORANGE}
    names = {"queue": "QueueCarryFill (order ids)", "intensity": "IntensityFill"}
    touch_hits = float((df["mo_buy_vol"] > 0).sum() + (df["mo_sell_vol"] > 0).sum())
    for k, key in enumerate(("queue", "intensity")):
        risk = runs[key]["risk"]
        n = risk["n_buy_fills"] + risk["n_sell_fills"]
        ax_rate.bar(k, risk["fill_rate"] * 100, width=0.6, color=colours[key])
        ax_rate.text(k, risk["fill_rate"] * 100, f"{risk['fill_rate']:.3%}\n{n / span:.2f} fills/s\n"
                     f"{n / touch_hits:.0%} of touch hits", ha="center", va="bottom", fontsize=8, color=INK)
    ax_rate.set_xticks([0, 1], ["QueueCarry\n(order ids)", "Intensity"])
    ax_rate.set_ylabel("fill rate (% of quoted side-steps)")
    ax_rate.margins(y=0.35)
    _style(ax_rate, "Fill rate")

    for key in ("queue", "intensity"):
        grid, y = on_clock(time, runs[key]["paths"]["total"])
        ax_pnl.plot(grid, y, color=colours[key], lw=1.5,
                    label=f"{names[key]}: net {_money(runs[key]['attr']['total_pnl_net'], 0)}")
    ax_pnl.axhline(0, color=BASELINE, lw=0.8)
    ax_pnl.set_ylabel("cumulative PnL, mark-to-mid ($)")
    ax_pnl.set_xlabel("time (ET)")
    ax_pnl.legend(loc="upper left", fontsize=8, frameon=False, labelcolor=INK)
    _clock_axis(ax_pnl, span)
    _style(ax_pnl, "PnL over the day")

    for key in ("queue", "intensity"):
        _curve(ax_mark, curves[key], colours[key], names[key])
    _curve(ax_mark, market_rows, INK_2, "market trades", marker="s", ls="--")
    _markout_axis(ax_mark, [r["horizon"] for r in market_rows])
    ax_mark.legend(loc="lower left", fontsize=7.5, frameon=False, labelcolor=INK)
    _style(ax_mark, "Realized half-spread")
    _titles(fig, f"IntensityFill vs QueueCarryFill on the same data and quoter: {labels['title']}",
            "IntensityFill fills on distance from mid alone, blind to the order flow; the queue model "
            f"fills only when the shares ahead of us are gone. {labels['run']}")
    _save(fig, path)
    plt.close(fig)


# --- main -------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", help="config YAML (default: config.yaml)")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "outputs" / "tour"),
                        help="where the figures and walkthrough go (default: outputs/tour)")
    parser.add_argument("--window", type=float, default=300.0,
                        help="length of the book window in seconds (default: 300, five minutes)")
    parser.add_argument("--walk-horizons", default="1,5,60",
                        help="markout horizons for the walkthrough fill, in seconds (default: 1,5,60)")
    parser.add_argument("--fill-step", type=int, help="follow the order that filled at this step")
    args = parser.parse_args(argv)
    walk_horizons = [float(h) for h in args.walk_horizons.split(",")]
    out_dir = Path(args.out_dir)

    config_path = resolve_config_path(args.config, REPO_ROOT)
    cfg = load_config(config_path)
    if cfg["data"]["source"] != "lobster":
        print(f"tour: needs real order-level data (data.source: lobster); {config_path} has "
              f"source {cfg['data']['source']!r}. The tour does not run on synthetic data.")
        return 2
    df = load_market_data(cfg["data"], base_dir=REPO_ROOT)
    unit = time_unit(cfg["data"])
    print(f"config : {config_path}")
    print(f"data   : {describe_data(cfg['data'], len(df))}")
    if cfg["calibration"]["enabled"]:
        params = calibrate(df, tau=cfg["quoter"]["horizon"], max_inventory=cfg["sim"]["max_inventory"],
                           skew_spreads_at_half_cap=cfg["calibration"]["skew_spreads_at_half_cap"],
                           dt=cfg["fill"]["dt"])
        cfg = apply_calibration(cfg, params)
    flow = load_order_flow(cfg["data"], REPO_ROOT)
    sim_cfg = sim_config(cfg)
    quote_size = float(sim_cfg["quote_size"])

    print("run    : QueueCarryFill on order ids (true queue position), recording its queue state ...")
    rec = RecordingFill(make_fill_model({**cfg["fill"], "fill_model": "queue"}, flow, flows_observed(df)),
                        len(df))
    quoter = make_quoter(cfg["quoter"])
    results = simulator.run(df, quoter, rec, sim_cfg)
    print("run    : IntensityFill baseline on the same data and quoter ...")
    base = simulator.run(df, make_quoter(cfg["quoter"]),
                         make_fill_model({**cfg["fill"], "fill_model": "intensity"}), sim_cfg)

    bps = cfg["sim"]["terminal_impact_bps"]
    runs = {}
    for key, res in (("queue", results), ("intensity", base)):
        runs[key] = {"attr": attribute(res, terminal_impact_bps=bps), "risk": metrics(res),
                     "paths": pnl_paths(res)}
    for key, run in runs.items():
        risk, attr = run["risk"], run["attr"]
        print(f"         {key:<9} fills {risk['n_buy_fills']:,} buy + {risk['n_sell_fills']:,} sell, "
              f"fill rate {risk['fill_rate']:.4%}, net PnL {_money(attr['total_pnl_net'])}")
    print(f"         priority anomalies {rec.priority_anomalies}")

    horizons = cfg["eval"]["markout_curve"]
    engine_curve = markout_curve(df, results, horizons)
    engine_base = markout_curve(df, base, horizons)
    curves = {"queue": realized_curve(*ours_columns(results), horizons),
              "intensity": realized_curve(*ours_columns(base), horizons)}
    market_rows = realized_curve(*market_columns(df), horizons)
    check_curve(curves["queue"], [r["ours"] for r in engine_curve], "our")
    check_curve(curves["intensity"], [r["ours"] for r in engine_base], "intensity")
    check_curve(market_rows, [r["market"] for r in engine_curve], "market")

    orders = filled_orders(rec, results, flow)
    replay_orders(orders, flow, rec, results, quote_size)
    order, rule = pick_order(orders, args.fill_step)
    quote = explain_quote(quoter, df, results, sim_cfg, order["t0"])

    q = cfg["quoter"]
    labels = {
        "title": symbol_day(cfg["data"]),
        "data": describe_data(cfg["data"], len(df)),
        "run": (f"Calibrated in-sample: sigma {q['sigma']:.3g} $/sqrt({unit}), gamma {q['gamma']:.3g}, "
                f"kappa {q['kappa']:.4g}/$, tau {q['horizon']:g} {unit}; {quote_size:g}-share quotes, "
                f"cap {cfg['sim']['max_inventory']}."),
    }
    text = walkthrough(order, rule, quote, df, flow, orders, walk_horizons, sim_cfg, labels)

    import matplotlib

    matplotlib.use("Agg")
    matplotlib.rcParams["text.parse_math"] = False  # "$" in labels is money, not math
    import matplotlib.pyplot as plt

    plot_book(out_dir / "1_book.png", df, results, order, args.window, labels, plt)
    plot_queue_life(out_dir / "2_queue_life.png", flow, df, order, labels, plt)
    plot_inventory(out_dir / "3_inventory.png", results, cfg["sim"]["max_inventory"], labels, plt)
    plot_pnl(out_dir / "4_pnl.png", results, runs["queue"]["paths"], runs["queue"]["attr"], labels, plt)
    plot_markout(out_dir / "5_markout.png", curves["queue"], market_rows, labels, plt)
    plot_comparison(out_dir / "6_queue_vs_intensity.png", df, runs, curves, market_rows, labels, plt)
    (out_dir / "walkthrough.txt").write_text(text, encoding="utf-8")

    print("\nchecks : the recomputed quote, the replayed queue of every filled order, the PnL paths "
          "(every step) and the markout means all equal the engine's")
    print(f"wrote  : {out_dir} (6 figures + walkthrough.txt)\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
