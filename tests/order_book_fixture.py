"""LOBSTER-format days with real order ids, from a FIFO reference exchange.

Independent of ``mm_engine``. ``FifoExchange`` ranks orders by price, then
displayed before non-displayed at a price, then time. ``DayBuilder``
scripts a day action by action and writes it in the itch-book export's
conventions:

* a market order walks the book in priority order and prints one visible
  execution per resting order it hits, all with one timestamp;
* a replace is a delete plus an add with a new id, both rows carrying the
  post-replace book;
* hidden executions have direction +1 and change no book;
* a price-to-comply order (Nasdaq) is DISPLAYED at ``p`` (its add message and
  the book rows show ``p``) but RANKED one tick better, non-displayed, so it
  trades before ``p``'s displayed queue and its executions print at the
  ranked price, a tick through the displayed one.

``random_order_day`` drives a builder at random. ``counterfactual`` replays a
day with one hypothetical displayed order inserted: the truth a
queue-position fill model must reproduce from the real stream alone.

Prices are LOBSTER integers (USD * 10_000); one tick = $0.01 = 100.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np

TICK = 100
BID, ASK = 1, -1
DUMMY_ASK = 9_999_999_999
DUMMY_BID = -9_999_999_999
OURS = -1  # the hypothetical order's id in the counterfactual
BEST_BID, BEST_ASK = 1_000_000, 1_000_100  # $100.00 / $100.01


def _better(side: int, a: int, b: int) -> bool:
    """True if price ``a`` has price priority over ``b`` on ``side``."""
    return a > b if side == BID else a < b


class FifoExchange:
    def __init__(self) -> None:
        self.levels: dict[int, dict[int, deque]] = {BID: {}, ASK: {}}  # ranked price -> queue
        self.where: dict[int, tuple[int, int]] = {}  # oid -> (side, ranked price)
        self.shown: dict[int, int] = {}  # oid -> displayed price
        self.arrival: dict[int, int] = {}  # oid -> arrival order

    def best(self, side: int) -> int:
        """The best RANKED price (displayed or not)."""
        return max(self.levels[side]) if side == BID else min(self.levels[side])

    def best_shown(self, side: int) -> int:
        prices = [self.shown[o] for o, (s, _) in self.where.items() if s == side]
        return max(prices) if side == BID else min(prices)

    def volume(self, side: int) -> int:
        return sum(entry[1] for queue in self.levels[side].values() for entry in queue)

    def size_of(self, oid: int) -> int:
        side, ranked = self.where[oid]
        return next(e[1] for e in self.levels[side][ranked] if e[0] == oid)

    def add(self, oid: int, side: int, price: int, size: int, ranked: int | None = None) -> None:
        """Rest ``size`` displayed at ``price``, ranked at ``ranked`` (default: ``price``)."""
        ranked = price if ranked is None else ranked
        queue = self.levels[side].setdefault(ranked, deque())
        entry = [oid, size]
        if ranked == price:  # displayed: ahead of the non-displayed orders at its price
            pos = next((i for i, (o, _) in enumerate(queue) if self.shown[o] != ranked), len(queue))
            queue.insert(pos, entry)
        else:
            queue.append(entry)
        self.where[oid] = (side, ranked)
        self.shown[oid] = price
        self.arrival[oid] = len(self.arrival)

    def reduce(self, oid: int, size: int | None = None) -> None:
        """Take ``size`` off order ``oid``; all of it when None (a delete)."""
        side, ranked = self.where[oid]
        queue = self.levels[side][ranked]
        entry = next(e for e in queue if e[0] == oid)
        take = entry[1] if size is None else size
        assert 0 < take <= entry[1], "fixture bug: removing more than the order holds"
        entry[1] -= take
        if entry[1] == 0:
            queue.remove(entry)
            del self.where[oid], self.shown[oid]
            if not queue:
                del self.levels[side][ranked]

    def hit_front(self, side: int, size: int) -> tuple[int, int, int]:
        """Execute up to ``size`` against the first order in priority on ``side``;
        returns (oid, size taken, price printed = its ranked price)."""
        ranked = self.best(side)
        oid, available = self.levels[side][ranked][0]
        take = min(size, available)
        self.reduce(oid, take)
        return oid, take, ranked

    def ahead_of(self, oid: int) -> int:
        """The queue ahead of ``oid``: volume displayed at its displayed price,
        already resting when it arrived, that trades before it.

        A price-to-comply order arriving later at the same displayed price
        also trades first (it is ranked a tick better), but it was not in
        the queue we joined: a fill model sees it only when it executes.
        """
        side, ranked = self.where[oid]
        shown, arrived = self.shown[oid], self.arrival[oid]
        total = 0
        for level, queue in self.levels[side].items():
            if level != ranked and not _better(side, level, ranked):
                continue
            for other, size in queue:
                if other == oid:
                    break
                if self.shown[other] == shown and self.arrival[other] < arrived:
                    total += size
        return total

    def snapshot(self, levels: int) -> list[int]:
        shown = {BID: {}, ASK: {}}
        for side in (BID, ASK):
            for queue in self.levels[side].values():
                for oid, size in queue:
                    shown[side][self.shown[oid]] = shown[side].get(self.shown[oid], 0) + size
        asks = sorted(shown[ASK].items())[:levels]
        bids = sorted(shown[BID].items(), reverse=True)[:levels]
        row: list[int] = []
        for i in range(levels):
            row += list(asks[i]) if i < len(asks) else [DUMMY_ASK, 0]
            row += list(bids[i]) if i < len(bids) else [DUMMY_BID, 0]
        return row


@dataclass
class Day:
    messages: list = field(default_factory=list)  # (time, type, oid, size, price, direction)
    rows: list = field(default_factory=list)  # orderbook row k = the book after message k
    actions: list = field(default_factory=list)  # (kind, first message, n messages, payload)
    initial: list = field(default_factory=list)  # pre-file orders (oid, side, price, size)


class DayBuilder:
    """Script a day. Each method is one action and returns what it created.

    ``initial`` orders rest before the file (no add messages), all displayed.
    Message 0 is a seed add, because a LOBSTER loader uses message 0 only to
    initialise the book. ``dt`` advances the clock before every action, so
    that scripted actions never share a timestamp (a delete then an add with
    one timestamp and side reads as a replace).
    """

    def __init__(self, initial, levels: int = 5, t0: float = 34200.0, dt: float = 0.0):
        self.ex = FifoExchange()
        self.day = Day(initial=[tuple(o) for o in initial])
        for order in self.day.initial:
            self.ex.add(*order)
        self.levels = levels
        self.t = t0
        self.next_oid = max((o[0] for o in self.day.initial), default=0) + 1
        self.dt = 0.0
        self.seed = self.add(BID, self.ex.best_shown(BID), 100)
        self.dt = dt

    def wait(self, dt: float) -> None:
        self.t += dt

    def _emit(self, message, row=None) -> None:
        self.day.messages.append(message)
        self.day.rows.append(row if row is not None else self.ex.snapshot(self.levels))

    def _start(self) -> int:
        self.t += self.dt
        return len(self.day.messages)

    def _action(self, kind: str, first: int, payload) -> None:
        self.day.actions.append((kind, first, len(self.day.messages) - first, payload))

    def add(self, side: int, price: int, size: int, comply: bool = False) -> int:
        """A displayed add at ``price``; ``comply``: a price-to-comply order
        displayed at ``price`` and ranked one tick better."""
        oid = self.next_oid
        self.next_oid += 1
        ranked = price + side * TICK if comply else price
        assert _better(-side, self.ex.best(-side), ranked) is False and ranked != self.ex.best(-side), \
            "fixture bug: the ranked price would lock or cross the other side"
        self.ex.add(oid, side, price, size, ranked)
        first = self._start()
        self._emit((self.t, 1, oid, size, price, side))
        self._action("add", first, (oid, side, price, size, ranked))
        return oid

    def cancel(self, oid: int, size: int | None = None) -> None:
        """A partial cancel of ``size``, or a delete when None."""
        side, price = self.ex.where[oid][0], self.ex.shown[oid]
        full = self.ex.size_of(oid)
        typ = 3 if size is None or size == full else 2
        size = full if size is None else size
        self.ex.reduce(oid, size)
        first = self._start()
        self._emit((self.t, typ, oid, size, price, side))
        self._action("cancel", first, (oid, size, typ))

    def replace(self, oid: int, size: int) -> int:
        """Delete ``oid`` and re-add ``size`` displayed at its displayed price, new id."""
        side, price = self.ex.where[oid][0], self.ex.shown[oid]
        old = self.ex.size_of(oid)
        new = self.next_oid
        self.next_oid += 1
        self.ex.reduce(oid)
        self.ex.add(new, side, price, size)
        row = self.ex.snapshot(self.levels)
        first = self._start()
        self._emit((self.t, 3, oid, old, price, side), row)
        self._emit((self.t, 1, new, size, price, side), row)
        self._action("replace", first, (oid, new, side, price, size))
        return new

    def market(self, side: int, size: int) -> list[int]:
        """A market order of ``size`` against the RESTING ``side``; returns the ids hit."""
        first = self._start()
        hit_ids, left = [], size
        while left > 0:
            oid, take, printed = self.ex.hit_front(side, left)
            self._emit((self.t, 4, oid, take, printed, side))
            hit_ids.append(oid)
            left -= take
        self._action("market", first, (side, size))
        return hit_ids

    def hidden(self, price: int, size: int = 100) -> None:
        first = self._start()
        self._emit((self.t, 5, 0, size, price, BID))
        self._action("hidden", first, None)


def standard_book(rng: np.random.Generator | None = None, depth: int = 4) -> list:
    """Pre-file orders: ``depth`` levels a side from $100.00 / $100.01, 1–3 orders each."""
    orders, oid = [], 0
    for side, best in ((BID, BEST_BID), (ASK, BEST_ASK)):
        for level in range(depth):
            n = 1 if rng is None else int(rng.integers(1, 4))
            for _ in range(n):
                oid += 1
                size = 300 if rng is None else int(rng.integers(1, 4)) * 100
                orders.append((oid, side, best - side * level * TICK, size))
    return orders


def random_order_day(seed: int, n_messages: int = 800, levels: int = 5,
                     price_to_comply: float = 0.3) -> Day:
    """A valid random day with consistent order ids.

    Adds (improving, joining or deeper), partial cancels and deletes of
    random live orders, replaces, market orders walking the book in
    priority, hidden executions and orders resting before the file. A share
    ``price_to_comply`` of joining adds, when the spread leaves room, are
    price-to-comply orders. Never empties a side and never crosses.
    """
    rng = np.random.default_rng(seed)
    b = DayBuilder(standard_book(rng), levels=levels)
    ex = b.ex
    while len(b.day.messages) < n_messages:
        b.wait(float(rng.choice([0.0, 0.001, 0.01])))
        side = BID if rng.random() < 0.5 else ASK
        best_bid, best_ask = ex.best(BID), ex.best(ASK)  # ranked: what an add must not cross
        best = best_bid if side == BID else best_ask
        live = [o for o, (s, _) in ex.where.items() if s == side]
        u = rng.random()
        if u < 0.38:
            depth = int(rng.integers(-1, 3))
            price = best - side * depth * TICK
            if depth < 0 and not best_bid < price < best_ask:
                price = best
            shown = ex.best_shown(side)
            ranked = shown + side * TICK
            if depth == 0 and best_bid < ranked < best_ask and rng.random() < price_to_comply:
                b.add(side, shown, int(rng.integers(1, 5)) * 100, comply=True)
            else:
                b.add(side, price, int(rng.integers(1, 5)) * 100)
        elif u < 0.45:
            b.replace(int(rng.choice(live)), int(rng.integers(1, 5)) * 100)
        elif u < 0.68:
            victim = int(rng.choice(live))
            available = ex.size_of(victim)
            if available == ex.volume(side):
                continue  # keep the side non-empty
            partial = available > 1 and rng.random() < 0.4
            b.cancel(victim, int(rng.integers(1, available)) if partial else None)
        elif u < 0.92:
            size = min(int(rng.integers(1, 9)) * 100, ex.volume(side) - 1)
            if size >= 1:
                b.market(side, size)
        else:
            b.hidden(int(rng.choice([best_bid, (best_bid + best_ask) // 2, best_ask])))
    return b.day


def counterfactual(day: Day, side: int, price: int, place_before: int, size: int):
    """Replay ``day`` with our displayed order (``size`` at ``price`` on
    ``side``) joining the back of its price's displayed queue just before
    message ``place_before``, which must start an action.

    Market orders replay by size and walk the queues in priority, ours
    included; cancels, deletes and replaces replay by id; adds rest without
    matching (the fill model's post-only assumption). Returns, per message,
    our cumulative fill and the volume displayed at our price that trades
    before us (``FifoExchange.ahead_of``), both NaN except at the last message
    of each action (where the replay's state is defined); ``ahead`` is NaN
    once we are fully filled.
    """
    ex = FifoExchange()
    for order in day.initial:
        ex.add(*order)
    n = len(day.messages)
    filled_at, ahead_at = np.full(n, np.nan), np.full(n, np.nan)
    filled, placed = 0, False
    for kind, first, count, payload in day.actions:
        if not placed and first >= place_before:
            assert first == place_before, "place only at the start of an action"
            ex.add(OURS, side, price, size)
            placed = True
        if kind == "add":
            ex.add(*payload)
        elif kind == "replace":
            victim, new, s, p, new_size = payload
            ex.reduce(victim)
            ex.add(new, s, p, new_size)
        elif kind == "cancel":
            victim, cancel_size, typ = payload
            ex.reduce(victim, None if typ == 3 else cancel_size)
        elif kind == "market":
            resting, left = payload
            while left > 0:
                hit, take, _ = ex.hit_front(resting, left)
                if hit == OURS:
                    filled += take
                left -= take
        if placed:
            last = first + count - 1
            filled_at[last] = filled
            ahead_at[last] = ex.ahead_of(OURS) if OURS in ex.where else np.nan
    return filled_at, ahead_at
