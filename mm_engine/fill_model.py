"""Fill models behind one interface (docs/02, docs/03).

``fills(state, bid_px, ask_px, quote_size, frozen=False) -> (fill_buy_qty, fill_sell_qty)``

* ``state`` is the current market-state row as a dict (canonical columns).
* A side whose price is ``None`` or NaN is not quoted and never fills.
* Fills execute at our own quoted price; per-side fill <= ``quote_size``.
* ``frozen``: no new decision of ours takes effect at this step (inside one
  matching event, or while a requote interval or order latency holds our
  last quotes). Resting orders keep resting and can fill; no NEW order may
  appear. The simulator sets it.

Models: ``IntensityFill`` (the flow-blind baseline) and ``QueueCarryFill``
(Stage 3, docs/03-spec-fill-model.md: queue position from order ids, or the
proportional approximation without them).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from mm_engine.lob import EVENT_ADD, EVENT_EXEC, EVENT_HIDDEN

# exp() argument cap: beyond this the fill probability is 1.0 to machine
# precision anyway, and math.exp would overflow.
_MAX_EXPONENT = 700.0


def is_quoted(px: float | None) -> bool:
    """True if ``px`` is a live quote price (not None, not NaN)."""
    return px is not None and not math.isnan(px)


INTENSITY_PROBABILITIES = ("poisson", "linear")


class IntensityFill:
    """Avellaneda–Stoikov Poisson-intensity fills: ``lambda(d) = A*exp(-kappa*d)``.

    ``d`` is the quote's distance from mid (``mid - bid`` or ``ask - mid``).
    Each side fills its full ``quote_size`` this step with probability
    ``1 - exp(-lambda(d) * dt)`` (``probability="poisson"``, the default), or
    ``min(1, lambda(d) * dt)`` (``"linear"``: the Avellaneda–Stoikov paper's
    own simulation, AS-1 in docs/02), independently of the other side.

    Deliberately **flow-blind**: fills ignore market-order volume and direction,
    so this model cannot see adverse selection. It is the naive baseline that
    ``QueueCarryFill`` is regressed against in Stage 3.

    A quote through the mid (``d < 0``) fills with probability near 1, at our
    own (worse-than-touch) price: conservative, never flattering.

    Two uniforms are drawn on every call, even for pulled sides, so runs that
    differ only in quoting share one random stream (common random numbers).
    """

    def __init__(
        self,
        A: float,
        kappa: float,
        dt: float = 1.0,
        rng: np.random.Generator | int | None = None,
        probability: str = "poisson",
    ) -> None:
        """``rng``: a seeded numpy Generator, or an int seed; None means seed 0."""
        if probability not in INTENSITY_PROBABILITIES:
            raise ValueError(f"probability must be one of {INTENSITY_PROBABILITIES}, got {probability!r}")
        if A <= 0:
            raise ValueError("A must be > 0")
        if kappa <= 0:
            raise ValueError("kappa must be > 0")
        if dt <= 0:
            raise ValueError("dt must be > 0")
        self.A = float(A)
        self.kappa = float(kappa)
        self.dt = float(dt)
        self.rng = np.random.default_rng(0 if rng is None else rng)
        self.probability = probability

    def fill_probability(self, distance: float) -> float:
        """P(fill this step) for a quote ``distance`` price units from mid."""
        intensity = self.A * math.exp(min(-self.kappa * distance, _MAX_EXPONENT))
        if self.probability == "linear":
            return min(1.0, intensity * self.dt)
        return -math.expm1(-intensity * self.dt)

    def fills(
        self,
        state: dict,
        bid_px: float | None,
        ask_px: float | None,
        quote_size: float,
        frozen: bool = False,
    ) -> tuple[float, float]:
        """``frozen`` changes nothing here: this model keeps no orders."""
        if quote_size <= 0:
            raise ValueError("quote_size must be > 0")
        mid = state["mid"]
        u_bid, u_ask = self.rng.random(2)
        fill_buy = 0.0
        fill_sell = 0.0
        if is_quoted(bid_px) and u_bid < self.fill_probability(mid - bid_px):
            fill_buy = float(quote_size)
        if is_quoted(ask_px) and u_ask < self.fill_probability(ask_px - mid):
            fill_sell = float(quote_size)
        return fill_buy, fill_sell


# --- QueueCarryFill (Stage 3, docs/03) --------------------------------------------

BID, ASK = 1, -1
_PRICE_EPS = 1e-9  # price-equality tolerance for float quotes (proportional mode)


@dataclass
class QueueSide:
    """Our hypothetical order on one side.

    ``price`` is None when we are not resting. ``ahead``: volume with priority
    over us at our price. ``behind``: volume queued after us (proportional
    mode only; it apportions cancels). ``remaining``: our unfilled size.
    ``placed_seq``: order mode, the message index our order arrived just
    before.
    """

    price: float | int | None = None
    ahead: float = 0.0
    behind: float = 0.0
    remaining: float = 0.0
    placed_seq: int = -1

    @property
    def resting(self) -> bool:
        return self.price is not None and self.remaining > 0


class QueueCarryFill:
    """Queue-position fills (docs/03): we fill only when the queue ahead drains.

    Two modes behind the one ``fills`` interface. Both are stateful, so use
    one instance per run, called once per step in order.

    **Order mode** (``order_flow`` given; ``lob.OrderFlow``): true queue
    position from order ids. We keep our real time priority at any visible
    level until we move the quote:

    * placing at price ``p`` at step ``t`` (a new price, or after a full
      fill): ``ahead`` = the size resting at ``p`` in the pre-state (0 if
      ``p`` improves on the best). A quote beyond the visible book, or
      crossing the other side (a post-only order would be rejected), does
      not rest;
    * a cancel or visible execution of an order AHEAD of us (at ``p``, born
      before our placement) shrinks ``ahead`` by exactly its size;
    * any other visible execution PRINTING at ``p`` or at a price the
      aggressor reaches only after ``p`` means the aggressor would have
      reached us first: it fills us, up to our remaining size, once
      ``ahead`` is 0. With volume still ahead it would break time priority:
      it is counted in ``priority_anomalies`` and does not fill us;
    * an execution printing at a better price than ours had priority and
      never fills us. That includes Nasdaq's price-to-comply orders, which
      display at ``p`` (so they count in ``ahead`` when born before us) but
      rank and print a tick better (so when born after us they still trade
      first).

    Three choices the data cannot settle, each with an option that switches
    it (off by default; docs/03 reports the measured direction of each).
    Latency and post-only are set to the maker's best case; hidden fills are
    off, the conservative side (turning them on HELPS the maker on most
    stocks):

    * an incoming limit order at or through our resting price never trades
      with us: its sender is taken to be post-only. ``post_only_share`` < 1
      lets ``1 - post_only_share`` of each such add's volume trade with our
      order (``(1 - share) * min(size, remaining)``, needing ``ahead`` 0; an
      add that crosses us with volume still ahead of us is counted in
      ``crossing_add_conflicts`` and does not fill us);
    * hidden executions never fill us. ``hidden_fills`` lets a hidden
      execution fill us when its aggressor would have reached our displayed
      price first: it printed at or through our price on the side we rest
      on, with nothing displayed ahead of us;
    * zero latency and instant requotes (the simulator's ``sim.latency`` and
      ``sim.requote_interval``).

    At a step that starts a new continuous segment (``OrderFlow.segment_start``:
    after a halt) any resting order is gone: we do not rest through a halt.

    **Proportional mode** (no order ids): docs/03's algorithm on the
    canonical frame, resting only at the touch or better. Per side and step:
    (1) place or re-place, (2) the touch's market-order volume drains
    ``ahead`` then fills us, (3) cancels come off the others pro rata,
    ``ahead`` vs ``behind``, (4) adds join ``behind``. At the next step a
    resting order whose touch has moved:

    * to a better price than ours is off the touch, so it stops resting;
    * to a worse price means our level cleared, so we are alone at the front
      (``ahead`` = ``behind`` = 0);
    * to where the OTHER side's touch locks or crosses our price, the real
      book contradicts our order, so it stops resting, with no fill (as in
      order mode's default post-only assumption).

    The two options above act on order-level events, so they need order
    mode. Proportional mode already drains the queue with quote-rule-signed
    hidden volume (see below).

    With ``flows_observed=False`` (all add/cancel columns zero, e.g. the
    synthetic generator), a step's adds and cancels at an unchanged touch are
    inferred one step late from the net size change,
    ``adds = max(sz' - sz + executed, 0)`` and
    ``cancels = max(sz + adds - executed - sz', 0)``. ``mo_*_vol`` includes
    quote-rule-signed hidden executions, which drain no displayed queue, so
    this mode over-advances the queue where hidden volume is large: prefer
    order mode on real data.
    """

    def __init__(
        self,
        order_flow=None,
        flows_observed: bool = True,
        post_only_share: float = 1.0,
        hidden_fills: bool = False,
    ) -> None:
        if not 0.0 <= post_only_share <= 1.0:
            raise ValueError("post_only_share must be in [0, 1]")
        self.flow = order_flow
        self.flows_observed = bool(flows_observed)
        self.mode = "orders" if order_flow is not None else "proportional"
        if self.mode == "proportional" and (post_only_share < 1.0 or hidden_fills):
            raise ValueError("post_only_share and hidden_fills need order mode (an order_flow)")
        self.post_only_share = float(post_only_share)
        self.hidden_fills = bool(hidden_fills)
        self.bid = QueueSide()
        self.ask = QueueSide()
        self.priority_anomalies = 0
        self.crossing_add_conflicts = 0
        self.fills_from_crossing_adds = 0.0
        self.fills_from_hidden = 0.0
        self._step = 0
        self._prev: dict | None = None

    def fills(
        self,
        state: dict,
        bid_px: float | None,
        ask_px: float | None,
        quote_size: float,
        frozen: bool = False,
    ) -> tuple[float, float]:
        if quote_size <= 0:
            raise ValueError("quote_size must be > 0")
        if self.mode == "orders":
            out = self._fills_orders(state, bid_px, ask_px, float(quote_size), bool(frozen))
        else:
            out = self._fills_proportional(state, bid_px, ask_px, float(quote_size), bool(frozen))
        self._step += 1
        return out

    def requeue(self, state: dict, side: str) -> None:
        """Send our resting order on ``side`` ("bid"/"ask") to the back of its
        level, keeping its price and unfilled size: the queue-priority
        placebo (docs/02). Call it at the step it applies to, before
        ``fills``. ``ahead`` becomes the displayed size at our price in the
        step's pre-state (0 if our price improves on the touch); in order mode
        the order counts as placed just before the step's first message. A
        side not resting is left alone (``fills`` places it fresh anyway).
        """
        if side not in ("bid", "ask"):
            raise ValueError("side must be 'bid' or 'ask'")
        s = self.bid if side == "bid" else self.ask
        if not s.resting:
            return
        sign = BID if side == "bid" else ASK
        if self.mode == "orders":
            t = self._step
            if t >= self.flow.n_steps:
                raise IndexError(f"step {t} is past the order flow's {self.flow.n_steps} steps")
            ahead = self.flow.size_at(t, sign, s.price)
            if ahead is None:  # beyond the visible book: the size there is unknown
                s.price = None
                return
            s.ahead, s.behind, s.placed_seq = ahead, 0.0, int(self.flow.first_message[t])
            return
        touch = state["best_bid"] if sign == BID else state["best_ask"]
        better = (s.price - touch) if sign == BID else (touch - s.price)
        if better > _PRICE_EPS:
            s.ahead = 0.0
        elif better >= -_PRICE_EPS:
            s.ahead = float(state["bid_sz" if sign == BID else "ask_sz"])
        s.behind = 0.0

    # --- order mode ---------------------------------------------------------------

    def _fills_orders(self, state, bid_px, ask_px, quote_size, frozen=False):
        f, t = self.flow, self._step
        if t >= f.n_steps:
            raise IndexError(f"step {t} is past the order flow's {f.n_steps} steps")
        if state["time"] != f.time[t]:
            raise ValueError(
                f"step {t}: frame time {state['time']} != order-flow time {f.time[t]}; "
                "the order flow was built for different data or binning"
            )
        if f.segment_start is not None and f.segment_start[t] and t > 0:
            self.bid.price = self.ask.price = None  # nothing rests through a halt
        best_bid, best_ask = int(f.bid_px[t, 0]), int(f.ask_px[t, 0])
        self._place_order(self.bid, bid_px, BID, quote_size, t, best_ask, frozen)
        self._place_order(self.ask, ask_px, ASK, quote_size, t, best_bid, frozen)
        filled = {BID: 0.0, ASK: 0.0}
        for e in range(f.event_start[t], f.event_start[t + 1]):
            kind = f.kind[e]
            sign = int(f.side[e])
            if kind == EVENT_ADD:  # joins behind anyone resting at its price
                if self.post_only_share < 1.0:
                    filled[-sign] += self._crossing_add(e, sign)
                continue
            s = self.bid if sign == BID else self.ask
            if not s.resting:
                continue
            if kind == EVENT_HIDDEN:  # drains no displayed queue
                if self.hidden_fills:
                    filled[sign] += self._hidden_fill(e, s, sign)
                continue
            price, size = int(f.price[e]), float(f.size[e])
            if price == s.price and f.birth[e] < s.placed_seq:
                s.ahead = max(s.ahead - size, 0.0)  # an order ahead of us leaves
                continue
            if kind != EVENT_EXEC:  # a cancel of an order behind us
                continue
            printed = int(f.print_price[e])
            reaches_us = printed == s.price or (printed < s.price if sign == BID else printed > s.price)
            if not reaches_us:
                continue  # printed at a better price than ours: it had priority
            if s.ahead > 0:
                self.priority_anomalies += 1
                continue
            fill = min(size, s.remaining)
            s.remaining -= fill
            filled[sign] += fill
        return filled[BID], filled[ASK]

    def _crossing_add(self, e: int, sign: int) -> float:
        """Fill from an incoming add on side ``sign`` at or through our order on
        the other side, for the share of adds that are not post-only."""
        s = self.ask if sign == BID else self.bid
        if not s.resting:
            return 0.0
        price = int(self.flow.price[e])
        if not (price >= s.price if sign == BID else price <= s.price):
            return 0.0
        if s.ahead > 0:
            self.crossing_add_conflicts += 1
            return 0.0
        fill = (1.0 - self.post_only_share) * min(float(self.flow.size[e]), s.remaining)
        s.remaining -= fill
        self.fills_from_crossing_adds += fill
        return fill

    def _hidden_fill(self, e: int, s: QueueSide, sign: int) -> float:
        """Fill from a hidden execution against side ``sign``, which would have
        reached our displayed order first."""
        printed = int(self.flow.print_price[e])
        reaches_us = printed <= s.price if sign == BID else printed >= s.price
        if not reaches_us or s.ahead > 0:
            return 0.0
        fill = min(float(self.flow.size[e]), s.remaining)
        s.remaining -= fill
        self.fills_from_hidden += fill
        return fill

    def _place_order(self, s: QueueSide, px, sign: int, quote_size: float, t: int,
                     other_best: int, frozen: bool = False) -> None:
        if not is_quoted(px):
            s.price = None
            return
        p = int(round(px * self.flow.price_scale))
        if s.resting and p == s.price:
            return  # keep the resting order and its time priority
        if frozen:
            s.price = None  # no new order can arrive while we cannot act
            return
        crosses = p >= other_best if sign == BID else p <= other_best
        ahead = None if crosses else self.flow.size_at(t, sign, p)
        if ahead is None:
            s.price = None
            return
        s.price, s.ahead, s.behind = p, ahead, 0.0
        s.remaining, s.placed_seq = quote_size, int(self.flow.first_message[t])

    # --- proportional mode --------------------------------------------------------

    def _fills_proportional(self, state, bid_px, ask_px, quote_size, frozen=False):
        if not self.flows_observed and self._prev is not None:
            self._apply_inferred_flows(state)
        self._place_touch(self.bid, bid_px, BID, quote_size, state, frozen)
        self._place_touch(self.ask, ask_px, ASK, quote_size, state, frozen)
        fill_buy = self._drain(self.bid, state["mo_sell_vol"])
        fill_sell = self._drain(self.ask, state["mo_buy_vol"])
        if self.flows_observed:
            for s, touch, add, cancel in (
                (self.bid, state["best_bid"], state["bid_add_vol"], state["bid_cancel_vol"]),
                (self.ask, state["best_ask"], state["ask_add_vol"], state["ask_cancel_vol"]),
            ):
                if s.resting and abs(s.price - touch) <= _PRICE_EPS:
                    self._cancel(s, cancel)
                    s.behind += add
        self._prev = {
            **state,
            "bid_at_touch": self.bid.resting and abs(self.bid.price - state["best_bid"]) <= _PRICE_EPS,
            "ask_at_touch": self.ask.resting and abs(self.ask.price - state["best_ask"]) <= _PRICE_EPS,
        }
        return fill_buy, fill_sell

    def _place_touch(self, s: QueueSide, px, sign: int, quote_size: float, state: dict,
                     frozen: bool = False) -> None:
        if not is_quoted(px):
            s.price = None
            return
        touch = state["best_bid"] if sign == BID else state["best_ask"]
        other = state["best_ask"] if sign == BID else state["best_bid"]
        # how far px is better than the touch, in price units (+ = improves)
        better = (px - touch) if sign == BID else (touch - px)
        crosses = (px >= other - _PRICE_EPS) if sign == BID else (px <= other + _PRICE_EPS)
        if s.resting and abs(px - s.price) <= _PRICE_EPS:
            if crosses:
                s.price = None  # the other touch locks or crosses us: stop, no fill
            elif better < -_PRICE_EPS:
                s.price = None  # the touch moved past us: off the touch
            elif better > _PRICE_EPS:
                s.ahead = s.behind = 0.0  # our level cleared: alone at the front
            return
        if frozen:
            s.price = None  # no new order can arrive while we cannot act
            return
        if crosses or better < -_PRICE_EPS:
            s.price = None  # post-only reject, or behind the touch: not resting
            return
        s.price, s.remaining, s.behind = float(px), quote_size, 0.0
        s.ahead = 0.0 if better > _PRICE_EPS else float(state["bid_sz" if sign == BID else "ask_sz"])

    @staticmethod
    def _drain(s: QueueSide, volume: float) -> float:
        if not s.resting or volume <= 0:
            return 0.0
        taken = min(volume, s.ahead)
        s.ahead -= taken
        volume -= taken
        fill = min(volume, s.remaining)
        s.remaining -= fill
        s.behind = max(s.behind - (volume - fill), 0.0)
        return fill

    @staticmethod
    def _cancel(s: QueueSide, volume: float) -> None:
        others = s.ahead + s.behind  # we never cancel, so the cancels are theirs
        if volume <= 0 or others <= 0:
            return
        s.ahead = max(s.ahead - volume * s.ahead / others, 0.0)
        s.behind = max(s.behind - volume * s.behind / others, 0.0)

    def _apply_inferred_flows(self, state: dict) -> None:
        """Net-size fallback: the previous step's adds and cancels at its touch."""
        prev = self._prev
        for s, at_touch, px, sz, executed in (
            (self.bid, prev["bid_at_touch"], "best_bid", "bid_sz", prev["mo_sell_vol"]),
            (self.ask, prev["ask_at_touch"], "best_ask", "ask_sz", prev["mo_buy_vol"]),
        ):
            if not (at_touch and s.resting and abs(state[px] - prev[px]) <= _PRICE_EPS):
                continue
            adds = max(state[sz] - prev[sz] + executed, 0.0)
            self._cancel(s, max(prev[sz] + adds - executed - state[sz], 0.0))
            s.behind += adds
