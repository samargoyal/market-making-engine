"""Backtest event loop: market state -> quotes -> fills -> inventory and cash.

Per step ``t`` (timing convention in ``schema.py``):

1. the quoter sees only the book at ``t`` (plus, with ``use_toxicity``, a
   toxicity built from the market orders of steps ``< t``; with
   ``use_signal``, the microprice signal of the book at ``t``, or of an
   earlier book for the placebo) and posts ``(bid, ask)``;
   with ``cfg["tick_size"]`` set, quotes are rounded passively onto the tick
   grid and never cross the touch (``quote_on_grid``);
2. sides that would breach ``max_inventory`` if filled are pulled (NaN);
3. the fill model applies the flow during ``t`` to those quotes;
4. inventory ``q`` and ``cash`` update at our quoted prices; ``equity`` is
   marked to ``mid[t]``.

Results rows hold end-of-step ``q``/``cash``. The loop only ever hands row
``t`` to the quoter and fill model, so nothing from ``t+1...`` can leak into
step ``t``; ``tests/test_simulator.py`` checks this by corrupting the future.
"""
from __future__ import annotations

import math
from collections import deque

import numpy as np
import pandas as pd

from mm_engine.adverse_selection import ToxicityEstimator, side_widenings, toxicity_widening
from mm_engine.signals import lagged_signal, signal_series
from mm_engine.fill_model import is_quoted
from mm_engine.schema import MARKET_STATE_COLUMNS, RESULT_COLUMNS, validate_market_state

REQUIRED_CFG_KEYS = ("quote_size", "max_inventory", "use_signal", "use_toxicity")

# Tolerance, in ticks, for prices that sit on the grid up to float error.
_GRID_EPS = 1e-9

# The pre-state fields a ``quotes_for_book`` quoter sees: the book only. The
# step's flow columns and its ``time`` (when its last message arrives) are
# the future at decision time, so they are never handed to a quoter.
QUOTER_BOOK_FIELDS = ("mid", "best_bid", "best_ask", "bid_sz", "ask_sz")


def quote_on_grid(
    bid_px: float, ask_px: float, best_bid: float, best_ask: float, tick: float
) -> tuple[float, float]:
    """Round quotes passively onto the tick grid and keep them post-only.

    The bid rounds down and the ask rounds up, so rounding never makes a quote
    more aggressive. Post-only: the bid stays at least a tick below the best
    ask and the ask a tick above the best bid, so we never take liquidity.
    Pulled (NaN) sides stay pulled.
    """
    if tick <= 0:
        raise ValueError("tick must be > 0")
    if is_quoted(bid_px):
        ticks = math.floor(bid_px / tick + _GRID_EPS)
        bid_px = min(ticks, round(best_ask / tick) - 1) * tick
    if is_quoted(ask_px):
        ticks = math.ceil(ask_px / tick - _GRID_EPS)
        ask_px = max(ticks, round(best_bid / tick) + 1) * tick
    return bid_px, ask_px


def quote_clock_fraction(time: np.ndarray) -> np.ndarray:
    """Session fraction elapsed when each step's quotes are posted, in [0, 1].

    Quotes for step ``t`` go up before its events, so the clock reads the
    time of the last event already seen, ``time[t-1]`` (``time[0]`` for the
    first step). The session is taken to run from ``time[0]`` to
    ``time[-1]``: its close is known in advance. On clock time this keeps the
    finite-horizon ``tau = horizon * (1 - t_frac)`` in the same unit as sigma.
    """
    time = np.asarray(time, dtype=float)
    span = time[-1] - time[0]
    if span <= 0:
        return np.zeros(len(time))
    seen = np.concatenate((time[:1], time[:-1]))
    return np.clip((seen - time[0]) / span, 0.0, 1.0)


def apply_inventory_cap(
    bid_px: float,
    ask_px: float,
    q: float,
    quote_size: float,
    max_inventory: float | None,
) -> tuple[float, float]:
    """Pull (set NaN) any side whose full fill would push ``|q|`` past the cap."""
    if max_inventory is None:
        return bid_px, ask_px
    if q + quote_size > max_inventory:
        bid_px = math.nan
    if q - quote_size < -max_inventory:
        ask_px = math.nan
    return bid_px, ask_px


def track_open_orders(
    open_qty: tuple[float, float],
    previous: tuple[float, float],
    posted: tuple[float, float],
    quote_size: float,
) -> tuple[float, float]:
    """Unfilled size of our order per side once this step's quotes are posted.

    A side gets a new order of ``quote_size`` when its price changes (a
    pulled side, NaN, counts as no order) or when its last order filled in
    full; an unchanged price keeps the resting order's unfilled size. The
    queue model makes the same distinction, keeping its time priority only
    for a resting order at an unchanged price.
    """
    out = []
    for left, before, now in zip(open_qty, previous, posted):
        if not is_quoted(now):
            out.append(0.0)
        elif left <= 0.0 or not is_quoted(before) or now != before:
            out.append(float(quote_size))
        else:
            out.append(left)
    return out[0], out[1]


def frozen_quotes(
    bid_px: float, ask_px: float, open_qty: tuple[float, float]
) -> tuple[float, float]:
    """The quotes inside one matching event: the last posted ones, minus any
    side whose order filled in full during the event (a new one cannot
    arrive before the event ends)."""
    if open_qty[0] <= 0.0:
        bid_px = math.nan
    if open_qty[1] <= 0.0:
        ask_px = math.nan
    return bid_px, ask_px


def keep_resting(side: str, p_old: float, p_new: float, best_bid: float, best_ask: float,
                 tick: float) -> bool:
    """Queue-priority rule (docs/02): keep a resting order at ``p_old`` in
    place of OFF's ``p_new``?

    True when all three hold: ``p_new`` is quoted; ``p_old`` is at most one
    tick LESS aggressive than ``p_new`` and never more aggressive (bid:
    ``p_new - tick <= p_old <= p_new``; ask: ``p_new <= p_old <= p_new +
    tick``); ``p_old`` is still passive (bid < best ask, ask > best bid).
    Prices are on the tick grid; comparisons allow float error.
    """
    if side not in ("bid", "ask"):
        raise ValueError("side must be 'bid' or 'ask'")
    if tick <= 0:
        raise ValueError("tick must be > 0")
    if not (is_quoted(p_old) and is_quoted(p_new)):
        return False
    eps = _GRID_EPS * tick
    gap = (p_new - p_old) if side == "bid" else (p_old - p_new)  # ticks less aggressive, in price
    if gap < -eps or gap > tick + eps:
        return False
    return p_old < best_ask - eps if side == "bid" else p_old > best_bid + eps


def join_price(side: str, p_off: float, best_bid: float, best_ask: float,
               tick: float) -> float | None:
    """Join rule (item 4b, docs/02): the touch price to post in place of OFF's
    ``p_off``, or None to keep OFF's quote.

    The touch is the decision's pre-state best price on ``side``, put on the
    tick grid. It is joined when ``p_off`` is quoted and at most one tick LESS
    aggressive than it, never more aggressive (bid: ``touch - tick <= p_off
    <= touch``; ask: ``touch <= p_off <= touch + tick``), and the touch is
    still passive (bid < best ask, ask > best bid). So a join is never more
    than one tick more aggressive than OFF's quote, and never fills a pulled
    side.
    """
    if side not in ("bid", "ask"):
        raise ValueError("side must be 'bid' or 'ask'")
    if tick <= 0:
        raise ValueError("tick must be > 0")
    touch = best_bid if side == "bid" else best_ask
    if not (is_quoted(p_off) and math.isfinite(touch) and touch > 0):
        return None
    eps = _GRID_EPS * tick
    px = round(touch / tick) * tick
    gap = (px - p_off) if side == "bid" else (p_off - px)  # how much less aggressive OFF is
    if gap < -eps or gap > tick + eps:
        return None
    passive = px < best_ask - eps if side == "bid" else px > best_bid + eps
    return px if passive else None


def apply_active(bid_px: float, ask_px: float, mask) -> tuple[float, float]:
    """The quoting mask at one step: a scalar False pulls both sides; a
    ``(bid, ask)`` pair pulls each side whose entry is False."""
    if np.ndim(mask) == 0:
        return (bid_px, ask_px) if mask else (math.nan, math.nan)
    return (bid_px if mask[0] else math.nan), (ask_px if mask[1] else math.nan)


def _decide(quoter, state: dict, q: float, t_frac: float, signal: float,
            toxicity: tuple[float, float], tick: float | None, seen: float,
            shift: float = 0.0) -> tuple[float, float]:
    """The maker's quotes for a pre-state: the quoter's, on the grid when ``tick`` is set.

    ``toxicity`` is the ``(bid, ask)`` widening; when they differ (the
    one-sided variant) each side comes from the quoter at its own widening
    (the reservation price does not depend on it).

    A quoter with ``quotes_for_book(book, q, seen)`` (the robustness baselines)
    gets the pre-state book (``QUOTER_BOOK_FIELDS``) and ``seen``, the time of
    the last event already seen (``time[t-1]``; -inf at the first step),
    instead of ``quotes(mid, q, t_frac, signal, toxicity)``.

    ``shift`` (Stage 8's cross-asset fair value) moves both quotes, i.e. the
    reservation price, before tick rounding.
    """
    hook = getattr(quoter, "quotes_for_book", None)
    if hook is not None:
        bid, ask = hook({k: state[k] for k in QUOTER_BOOK_FIELDS}, q, seen)
    else:
        bid_w, ask_w = toxicity
        bid, ask = quoter.quotes(state["mid"], q, t_frac, signal, bid_w)
        if ask_w != bid_w:
            ask = quoter.quotes(state["mid"], q, t_frac, signal, ask_w)[1]
    if shift:
        bid, ask = bid + shift, ask + shift
    if tick is not None:
        bid, ask = quote_on_grid(bid, ask, state["best_bid"], state["best_ask"], tick)
    return bid, ask


def _check_fill(qty: float, px: float, quote_size: float, side: str) -> None:
    """Enforce the fill-model contract; the inventory cap relies on it."""
    if not 0.0 <= qty <= quote_size:
        raise RuntimeError(f"fill model returned {side} fill {qty} outside [0, {quote_size}]")
    if qty > 0.0 and not is_quoted(px):
        raise RuntimeError(f"fill model filled the pulled {side} side")


def run(df: pd.DataFrame, quoter, fill_model, cfg: dict, widening=None, shift=None,
        active=None, join=None) -> pd.DataFrame:
    """Run one backtest over the market-state frame ``df``.

    Args:
        df: canonical market-state frame (validated).
        quoter: object with ``quotes(mid, q, t_frac, signal, toxicity)``, or
            with ``quotes_for_book(book, q, seen)`` (``_decide``).
        fill_model: object with ``fills(state, bid_px, ask_px, quote_size)``.
        cfg: the ``sim`` config section. Required keys: ``quote_size``,
            ``max_inventory`` (None disables the cap), ``use_signal``,
            ``use_toxicity``. Optional ``tick_size`` (None: continuous
            quotes) turns on ``quote_on_grid``. Optional
            ``freeze_within_timestamp`` (default False): while the clock
            does not advance (``time[t] == time[t-1]``), step ``t`` keeps
            step ``t-1``'s posted quotes. Events sharing a timestamp are one
            matching event, e.g. a market order sweeping several resting
            orders, and a maker cannot act inside it: no re-quote, and no
            new order on a side whose order filled in full during the event
            (``frozen_quotes``). The inventory cap still applies, so a side
            can be pulled but never re-posted.
            Optional ``latency`` and ``requote_interval`` (seconds, in the
            frame's time unit; default 0; need the freeze). The maker decides
            new quotes when it sees a new pre-state, at most once per
            ``requote_interval``; a decision made on the state seen at
            ``time[t-1]`` takes effect only for messages after
            ``time[t-1] + latency``. Until then the last effective quotes
            stand, exactly as inside a matching event (``frozen_quotes``), and
            cancels are late too. At 0 and 0 this is the freeze rule above:
            zero latency and instant requotes (the maker's best case on latency,
            measured on most stocks, docs/03).
            The fill model is told (``frozen=True``) on every step where no
            new decision takes effect, so no new order appears there.
            ``use_toxicity`` (Stage 4; default off; the primary spec in
            docs/02): a ``ToxicityEstimator`` of ``toxicity_window`` trades
            (default 50) with a warm-up of ``toxicity_min_values`` values
            (default 1000) is fed each step's market orders after the step.
            While the toxicity's running percentile is >=
            ``toxicity_trigger`` (default 0.9), the half-spread is scaled by
            ``1 + toxicity_scale * toxicity`` (default scale 1) on both sides,
            or with ``toxicity_side: hit`` only on the side the flow hits
            (``side_widenings``). The ``toxicity`` result column holds the
            widening: + on both sides or the ask only, - on the bid only.
            Needs an A-S quoter (``quotes``), not a book hook.
            ``use_signal`` (Stage 5; default off; the primary spec in
            docs/02): step ``t`` hands the quoter the microprice signal of
            row ``t``'s book (``signals.signal_series``), which the A-S
            quoter adds to its reservation price times its ``signal_coef``.
            Optional ``signal_threshold`` (default 0: none) zeroes it while
            the touch imbalance is below it in size (the thresholded
            variant); optional ``signal_lag`` (default 0: none) replaces it by
            the signal of the book in effect ``signal_lag`` time units before
            the last event seen (the placebo, ``signals.lagged_signal``). The
            ``signal`` result column holds what the quoter got. Needs an A-S
            quoter (``quotes``), not a book hook.
            Optional ``open_hold`` (default 0, in the frame's time unit): no
            quotes rest on any step before ``time[0] + open_hold``. On a
            LOBSTER day that starts at the open, 40 s skips the opening
            release, when orders entered before the open trade with priority
            from their old order numbers, not their file position (docs/03).
            Optional ``queue_priority`` (default False; the spec in docs/02):
            on a decision step, a side whose unfilled order rests at
            ``p_old`` keeps it (posts ``p_old`` again, so the queue model
            keeps its time priority) when ``keep_resting`` holds against the
            quote OFF would post there (after tick rounding and post-only,
            before the inventory cap, which applies afterwards). Needs
            ``tick_size``, the freeze and ``latency`` 0. Optional
            ``queue_priority_placebo`` (default False; needs
            ``queue_priority``): the same prices, but every order the rule
            keeps where OFF would have moved it re-enters at the back of its
            level (the fill model's ``requeue``). With the rule on, the
            result's ``attrs["queue_priority"]`` counts decision sides,
            those with an unfilled resting order, and those kept where OFF
            moved.

        widening: optional per-step ``(bid, ask)`` widening schedule, an
            array of shape ``(len(df), 2)``, applied at step ``t`` exactly as
            the toxicity rule's widening would be. For controls only (the
            Stage 4 random-timing control, docs/02); it needs
            ``use_toxicity`` off and an A-S quoter. The caller answers for
            what the schedule was built from.
        shift: optional per-step fair-value shift (price units, shape
            ``(len(df),)``, finite), added to both quotes of the decision
            made at step ``t`` before tick rounding (Stage 8's cross-asset
            fair value, ``mm_engine.cross_asset``). The caller builds it from
            information up to ``time[t-1]`` only.
        active: optional per-step bool mask (Stage 8's selective quoting): a
            decision made at a step where it is False pulls both sides (the
            maker stays out; inventory is carried). Same timing rule. A
            ``(len(df), 2)`` mask (item 4a's imbalance-timed cancels) pulls
            each side whose ``(bid, ask)`` entry is False, that side only.
        join: optional per-step ``(len(df), 2)`` bool array (item 4b, docs/02):
            at a decision where a side's entry is True, that side posts the
            touch price of the decision's pre-state in place of OFF's quote
            when ``join_price`` allows it (OFF's quote quoted, at most one tick
            less aggressive than the touch). Applied after ``active`` and
            before the opening hold and the inventory cap. Needs
            ``tick_size``, the freeze and ``latency`` 0; refused with
            ``queue_priority``. The result's ``attrs["join"]`` counts the
            decision sides flagged, those joined (``made``) and those whose
            price moved from OFF's (``moved``).

    Returns:
        DataFrame with ``schema.RESULT_COLUMNS``; ``bid``/``ask`` are NaN on
        steps where that side was pulled.
    """
    validate_market_state(df)
    missing = [k for k in REQUIRED_CFG_KEYS if k not in cfg]
    if missing:
        raise KeyError(f"sim cfg missing keys: {missing}")
    signals = None
    if cfg["use_signal"]:
        if getattr(quoter, "quotes_for_book", None) is not None:
            raise ValueError("use_signal needs a quoter with quotes(...), not a book hook")
        signals = signal_series(df, float(cfg.get("signal_threshold") or 0.0))
        lag = float(cfg.get("signal_lag") or 0.0)
        if lag < 0:
            raise ValueError("signal_lag must be >= 0")
        if lag > 0:
            signals = lagged_signal(df["time"].to_numpy(dtype=float), signals, lag)
    use_toxicity = bool(cfg["use_toxicity"])
    toxicity_est = None
    if use_toxicity:
        if getattr(quoter, "quotes_for_book", None) is not None:
            raise ValueError("use_toxicity needs a quoter with quotes(...), not a book hook")
        warmup = cfg.get("toxicity_min_values")
        toxicity_est = ToxicityEstimator(window=int(cfg.get("toxicity_window") or 50),
                                         min_values=1000 if warmup is None else int(warmup))
        trigger = float(cfg.get("toxicity_trigger") or 0.9)
        scale = float(cfg.get("toxicity_scale") or 1.0)
        side = cfg.get("toxicity_side") or "both"
        side_widenings(toxicity_widening(0.0, 0.0, trigger, scale), 0.0, side)  # validates
    if widening is not None:
        if use_toxicity:
            raise ValueError("a widening schedule replaces the toxicity rule: use_toxicity must be off")
        if getattr(quoter, "quotes_for_book", None) is not None:
            raise ValueError("a widening schedule needs a quoter with quotes(...), not a book hook")
        widening = np.asarray(widening, dtype=float)
        if widening.shape != (len(df), 2) or not np.isfinite(widening).all() or (widening < 0).any():
            raise ValueError("widening must be a finite, non-negative (len(df), 2) array")
    if shift is not None:
        shift = np.asarray(shift, dtype=float)
        if shift.shape != (len(df),) or not np.isfinite(shift).all():
            raise ValueError("shift must be a finite (len(df),) array")
    if active is not None:
        active = np.asarray(active)
        if active.shape not in ((len(df),), (len(df), 2)) or active.dtype != bool:
            raise ValueError("active must be a (len(df),) or (len(df), 2) bool array")
    if join is not None:
        join = np.asarray(join)
        if join.shape != (len(df), 2) or join.dtype != bool:
            raise ValueError("join must be a (len(df), 2) bool array")
    quote_size = float(cfg["quote_size"])
    max_inventory = cfg["max_inventory"]
    if quote_size <= 0:
        raise ValueError("quote_size must be > 0")
    if max_inventory is not None and quote_size > max_inventory:
        raise ValueError("quote_size > max_inventory: no quote could ever be posted")
    tick = cfg.get("tick_size")
    freeze = bool(cfg.get("freeze_within_timestamp", False))
    latency = float(cfg.get("latency") or 0.0)
    requote = float(cfg.get("requote_interval") or 0.0)
    if latency < 0 or requote < 0:
        raise ValueError("latency and requote_interval must be >= 0")
    if (latency > 0 or requote > 0) and not freeze:
        raise ValueError("latency and requote_interval need freeze_within_timestamp")
    time = df["time"].to_numpy()
    open_hold = float(cfg.get("open_hold") or 0.0)
    if open_hold < 0:
        raise ValueError("open_hold must be >= 0")
    hold_until = time[0] + open_hold if len(time) and open_hold > 0 else -math.inf
    sticky = bool(cfg.get("queue_priority", False))
    placebo = bool(cfg.get("queue_priority_placebo", False))
    if placebo and not sticky:
        raise ValueError("queue_priority_placebo needs queue_priority")
    if sticky and (tick is None or not freeze or latency > 0):
        raise ValueError("queue_priority needs tick_size, freeze_within_timestamp and latency 0")
    if placebo and getattr(fill_model, "requeue", None) is None:
        raise ValueError("queue_priority_placebo needs a fill model with requeue (QueueCarryFill)")
    qp = {"decision_sides": 0, "resting_sides": 0, "kept_sides": 0}
    if join is not None:
        if tick is None or not freeze or latency > 0:
            raise ValueError("join needs tick_size, freeze_within_timestamp and latency 0")
        if sticky:
            raise ValueError("join is refused together with queue_priority")
    joins = {"flagged_sides": 0, "made": 0, "moved": 0}

    cols = list(MARKET_STATE_COLUMNS)
    rows = df[cols].to_numpy(dtype=float).tolist()
    n = len(rows)
    q_out, cash_out = np.empty(n), np.empty(n)
    bid_out, ask_out = np.empty(n), np.empty(n)
    fb_out, fs_out = np.empty(n), np.empty(n)
    signal_out, tox_out = np.zeros(n), np.zeros(n)

    t_frac = quote_clock_fraction(df["time"].to_numpy())

    q = 0.0
    cash = 0.0
    posted = (math.nan, math.nan)  # last posted quotes (freeze bookkeeping)
    open_qty = (0.0, 0.0)  # unfilled size of our order on each side (freeze bookkeeping)
    in_flight: deque = deque()  # (takes effect after this time, quotes) decisions
    last_decision = -math.inf
    for t, row in enumerate(rows):
        state = dict(zip(cols, row))
        signal = float(signals[t]) if signals is not None else 0.0  # row t's book (or earlier)
        toxicity = (0.0, 0.0)  # (bid, ask) widening
        if use_toxicity:  # the estimator holds steps < t only
            w = toxicity_widening(toxicity_est.value, toxicity_est.percentile, trigger, scale)
            toxicity = side_widenings(w, toxicity_est.imbalance, side)
        elif widening is not None:
            toxicity = (float(widening[t, 0]), float(widening[t, 1]))
        seen = time[t - 1] if t > 0 else -math.inf  # when this pre-state appeared
        move = float(shift[t]) if shift is not None else 0.0
        if not freeze:
            decided = True
            bid, ask = _decide(quoter, state, q, float(t_frac[t]), signal, toxicity, tick, seen, move)
            if active is not None:
                bid, ask = apply_active(bid, ask, active[t])
        else:
            if (t == 0 or time[t] != time[t - 1]) and seen >= last_decision + requote:
                quotes = _decide(quoter, state, q, float(t_frac[t]), signal, toxicity, tick, seen, move)
                if active is not None:
                    quotes = apply_active(*quotes, active[t])
                if join is not None and join[t].any():
                    quotes = list(quotes)
                    for i, side in enumerate(("bid", "ask")):
                        if not join[t, i]:
                            continue
                        joins["flagged_sides"] += 1
                        px = join_price(side, quotes[i], state["best_bid"], state["best_ask"], tick)
                        if px is not None:
                            joins["made"] += 1
                            joins["moved"] += px != quotes[i]
                            quotes[i] = px
                    quotes = tuple(quotes)
                in_flight.append((seen + latency, quotes))
                last_decision = seen
            decided = False
            while in_flight and in_flight[0][0] < time[t]:
                bid, ask = in_flight.popleft()[1]
                decided = True
            if not decided:  # inside one matching event, or a decision still in flight
                bid, ask = frozen_quotes(bid_out[t - 1], ask_out[t - 1], open_qty)
        moved = (False, False)  # kept where OFF would have moved (placebo: re-enter at the back)
        if sticky and decided:
            new = [bid, ask]
            moved = [False, False]
            for i, side in enumerate(("bid", "ask")):
                qp["decision_sides"] += 1
                if open_qty[i] <= 0.0 or not is_quoted(posted[i]):
                    continue
                qp["resting_sides"] += 1
                if keep_resting(side, posted[i], new[i], state["best_bid"], state["best_ask"], tick):
                    if posted[i] != new[i]:
                        moved[i] = True
                        qp["kept_sides"] += 1
                    new[i] = posted[i]
            bid, ask = new
        if time[t] < hold_until:  # the opening release: nothing rests yet
            bid, ask = math.nan, math.nan
        bid, ask = apply_inventory_cap(bid, ask, q, quote_size, max_inventory)
        if placebo:
            for i, (side, px) in enumerate((("bid", bid), ("ask", ask))):
                if moved[i] and is_quoted(px):
                    fill_model.requeue(state, side)
        if freeze:
            open_qty = track_open_orders(open_qty, posted, (bid, ask), quote_size)
            posted = (bid, ask)

        fill_buy, fill_sell = fill_model.fills(state, bid, ask, quote_size, frozen=not decided)
        _check_fill(fill_buy, bid, quote_size, "bid")
        _check_fill(fill_sell, ask, quote_size, "ask")
        if freeze:
            open_qty = (open_qty[0] - fill_buy, open_qty[1] - fill_sell)
        if fill_buy > 0.0:
            cash -= fill_buy * bid
            q += fill_buy
        if fill_sell > 0.0:
            cash += fill_sell * ask
            q -= fill_sell
        if use_toxicity:  # step t's trades: seen from step t + 1 on
            toxicity_est.update(state["mo_buy_vol"], state["mo_sell_vol"])

        q_out[t], cash_out[t] = q, cash
        bid_out[t], ask_out[t] = bid, ask
        fb_out[t], fs_out[t] = fill_buy, fill_sell
        signal_out[t] = signal
        tox_out[t] = toxicity[1] if toxicity[1] > 0 else -toxicity[0]

    mid = df["mid"].to_numpy(dtype=float)
    results = pd.DataFrame(
        {
            "time": df["time"].to_numpy(),
            "mid": mid,
            "q": q_out,
            "cash": cash_out,
            "bid": bid_out,
            "ask": ask_out,
            "fill_buy": fb_out,
            "fill_sell": fs_out,
            "signal": signal_out,
            "toxicity": tox_out,
            "equity": cash_out + q_out * mid,
        },
        columns=list(RESULT_COLUMNS),
    )
    if sticky:
        results.attrs["queue_priority"] = dict(qp)
    if join is not None:
        results.attrs["join"] = {k: int(v) for k, v in joins.items()}
    return results
