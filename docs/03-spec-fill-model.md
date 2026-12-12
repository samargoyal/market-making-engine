# 03 — Spec: multi-step queue-carry fill model

**Why:** a fill model that lets you trade at mid for free makes every downstream
number meaningless. Real fills happen because the size queued *ahead of you*
drains — from executions AND from cancellations — and you're next. Modelling that
is what makes "queue-reactive" a real claim (Huang–Rosenbaum–Saliba; Bouchaud on
LOB dynamics). It also makes adverse selection honest: you fill exactly when flow
is heavy (toxic).

Two fill models coexist behind the same interface
`fills(state, bid_px, ask_px, quote_size, frozen=False) -> (fill_buy, fill_sell)`:
- `IntensityFill` — AS-style `lambda(d)=A*exp(-kappa*d)`; fast baseline, flow-blind.
- `QueueCarryFill` — this spec. Stateful across calls, deterministic.

`QueueCarryFill` has two modes (built in Stage 3):
- **Order mode** (`QueueCarryFill(order_flow=lob.OrderFlow)`): TRUE queue
  position from order ids, the high-fidelity hook of docs/05. Used whenever the
  data has order ids (LOBSTER / ITCH; `fill.queue_mode: auto`).
- **Proportional mode** (no order ids): the algorithm below on the canonical
  frame, with the uniform-cancellation approximation. The fallback.

## State (persisted per side: `bid`, `ask`; `fill_model.QueueSide`)
- `price` — level we rest at (`None` if not resting)
- `ahead` — resting volume with time priority over us
- `behind` — resting volume behind us (proportional mode: apportions cancels)
- `remaining` — our unfilled size at this level
- `placed_seq` — order mode: the message our order arrived just before

## Order mode: true queue position

Each step's visible-book events come from `lob.OrderFlow` in message order.
Each event carries the order's displayed `price` (from its add), the message's
`print_price`, and its `birth` (add index, or `PRE_FILE`).

**1. Placement.** At a new price, or after a full fill: `ahead` = the size
displayed at our price in the step's pre-state, at ANY visible level (0 if we
improve on the best). `placed_seq` = the step's first message. A quote is not
placed when:
- it would cross the other side's best (a post-only order is rejected);
- it is beyond the last level of a full view (size unknown).

A resting order at an unchanged price keeps its time priority.

**2. Events.**
- **Cancel or execution of an order AHEAD of us** (at our price, born before
  `placed_seq`): `ahead` shrinks by exactly its size. Partial cancels,
  deletes, both halves of a replace, and pre-file orders are all exact.
- **Execution PRINTING at our price or at one the aggressor reaches only after
  ours** (any other visible execution): the aggressor would have reached us
  first. Once `ahead` is 0 it fills us, up to `remaining`, and walks through
  levels. With `ahead > 0` it would break time priority: it does not fill us
  and is counted in `priority_anomalies`.
- **Execution printing at a better price than ours:** it had priority and never
  fills us. This includes Nasdaq's price-to-comply orders, which display at `p`
  but rank (non-displayed) and print a tick better:
  - born before us, they count in `ahead`, and their execution shrinks it;
  - born after us, they still trade first.
  So "did the aggressor reach us" is decided on the PRINT price, and the
  ahead bookkeeping on the displayed price.
- **Never fill us** (by default; see the realism options below):
  - adds, which join behind anyone at their price;
  - hidden executions, which drain no displayed queue (decision: they never
    fill our displayed order);
  - an add that would have crossed our quote (its sender may be post-only).

**3. Halts.** On the first step after a stretch outside continuous trading
(`OrderFlow.segment_start`), both resting orders are dropped and re-placed
from scratch: the reopening cross reshuffles the book.

**4. Orders released at the open: we do not quote through them.** Priority
here is position in the file. In the first seconds after the open that is not
time priority:
- Adds arrive with order numbers older than adds already seen, and trade with
  that older priority (docs/05). On 2019-07-30 and 2019-08-30 such adds run
  for about 37 s on AAPL, MSFT and TSLA, and 1–4 s on PFE and SPY.
- The model could therefore rank such an order behind us when it was ahead
  (`priority_anomalies`: 9 on AAPL 2019-08-30, all in one sweep at 9:30:07,
  0 on every other stock-day checked).

So no quote rests in the first 40 s after the open (`sim.open_hold: 40`, in
the frame's time unit, counted from its first row; 0 on synthetic data). The
first 40 s held 2.5–3.4% of our fills on the stocks with the longest release
before this rule.

### The defaults, and the realism options

Three defaults are choices the data cannot settle. The defaults are the best
case for the maker on latency and post-only, and conservative on hidden fills:
1. **Zero latency and instant requotes** (`sim.latency: 0`,
   `sim.requote_interval: 0`): a new quote rests the moment the previous
   event is seen. Best case for the maker.
2. **Every crossing add is post-only** (`fill.post_only_share: 1.0`): an
   incoming limit order priced at or through our resting quote never trades
   with us. Best case for the maker on net PnL.
3. **No hidden fills** (`fill.hidden_fills: false`): a hidden execution never
   fills our displayed order. Conservative: turning it on helps the maker.
   The robustness tables show the hidden-fills-ON result next to the default.

The expectation was tested, not assumed (`scripts/robustness/realism.py`; on
the 2019-07-30 basket, 13 stocks, `outputs/robustness/realism/summary.md`):
- **Latency and requotes:** 1 ms, 10 ms, 100 ms and 1 s each lower our
  realized half-spread on 10 to 12 of the 13 stocks. Zero latency and instant
  requotes are the maker's best case on most stocks, not on every one.
- **Post-only share:** at 0.5 and at 0, the realized half-spread moves by less
  than 0.2¢ on 11 of 13 stocks, in either direction. Net PnL is lower on 12 of 13
  at share 0.
- **Hidden fills:** turning them on RAISES our realized half-spread on 11 of 13
  stocks and our net PnL on 9. The hidden-print fills carry less adverse
  selection than our other fills. So "no hidden fills" is NOT the maker's best
  case: it is the conservative choice for this one.

The key conclusion (realized half-spread ≤ 0, adverse selection significantly
> 0) holds in all 117 of those runs, whichever way each option moves it.

Each option below switches one default. All are OFF by default.
- `sim.latency` (seconds): a decision made on the state seen at `time[t-1]`
  rests only from the first step with `time > seen + latency`. Until then the
  old quotes stay (frozen).
- `sim.requote_interval` (seconds): at most one quote decision per interval.
- `fill.post_only_share` in `[0, 1]`: the share of incoming limit orders at
  or through our price that are post-only. The rest trade with us when we are
  first in line (`ahead == 0`): `(1 − share) × min(size, remaining)` fills
  us. Where `ahead > 0` the event is counted (`crossing_add_conflicts`) but
  never fills us. A crossing add does not change `ahead`.
- `fill.hidden_fills`: a hidden execution whose print reaches our displayed
  price (at or below our bid, at or above our ask) fills us first when we are
  first in line. Displayed orders have priority over hidden ones at the same
  price, so the aggressor would have taken ours.
- `fees.maker_rebate_per_share`, `fees.taker_fee_per_share`: ASSUMED fees,
  outside the reconciliation identity (`attribution.attribute`).
These options need order mode and raise in proportional mode. A latency or
requote interval needs `sim.freeze_within_timestamp`.

**Exactness.** On random days from a FIFO reference exchange
(`tests/order_book_fixture.py`), the model reproduces fills and the queue ahead
EXACTLY, with 0 anomalies. The exchange has:
- price, then displayed-before-non-displayed, then time priority;
- pre-file orders, replaces, partial cancels, sweeps, hidden executions and
  price-to-comply orders.

It replays each day with our order really resting in the book.

## Proportional mode (no order ids)

Per side and step (ASK side shown; buy MOs fill us; BID mirrors with sell MOs):

**1. Placement / reprice.** If the quoter's ask ≠ `price` (or we weren't
resting), re-place:
- `remaining = quote_size`, `behind = 0`
- **improve** (`ask_px < best_ask`): `ahead = 0`
- **join** (`ask_px == best_ask`): `ahead = ask_sz`
- `ask_px > best_ask`, or crossing the bid (post-only): not resting, no fills
  this step.

At an unchanged price the order keeps its queue, except when the touch has
moved since (the **level reset**, clarified):
- the touch moved to a better price than ours: we are off the touch, so we
  stop resting (re-place next step);
- the touch moved to a worse price: our level cleared, so we are alone at the
  front (`ahead = behind = 0`);
- the other side's touch now locks or crosses our price: we stop resting,
  with no fill. The frame only shows the touch, so a fill there would be
  invented.
With `frozen=True` (the simulator made no decision this step), a resting
order keeps its place but nothing new is placed.

**2. Executions drain the front.**
```
c = min(mo_buy_vol, ahead); ahead -= c; v = mo_buy_vol - c
fa = min(v, remaining); remaining -= fa; v -= fa
behind = max(behind - v, 0)          # leftover consumes the queue behind us
```

**3. Cancellations drain proportionally (uniform-over-queue assumption).**
```
others = ahead + behind               # NOT + remaining: we never cancel
ahead  -= ask_cancel_vol * ahead  / others
behind -= ask_cancel_vol * behind / others     (both floored at 0)
```
This runs every step, even when `mo_buy_vol == 0`. It is the mechanism that
advances you toward the front on quiet but cancelling levels.

Correction to the original spec: it divided by `ahead + behind +
our_remaining`. Every cancel is someone else's, so including our size
understated the advance (300 cancelled from 300 ahead and 300 behind, with
100 ours, would advance us 128.6 instead of 150).

**4. New adds go behind you.** `behind += ask_add_vol`.

Steps 3–4 apply only while we rest at the touch, since the frame's add/cancel
volumes are the touch's.

Return `(fill_buy, fill_sell)` accumulated this step.

### Fallback when add/cancel columns are absent (all zero)
With `flows_observed=False` (e.g. the synthetic generator), a step's adds and
cancels at an unchanged touch are inferred ONE STEP LATE from the net-size
identity:
`adds = max(new_size − prev_size + executed, 0)`,
`cancels = max(prev_size + adds − executed − new_size, 0)`.
`mo_*_vol` includes quote-rule-signed hidden executions, which drain no
displayed queue, so this mode over-advances the queue where hidden volume is
large. Prefer order mode on real data.

## Inside one matching event (`sim.freeze_within_timestamp`)
Events sharing a timestamp are one matching event (e.g. a market order
sweeping several resting orders, about 40% of main-venue visible executions).
A maker cannot act inside it. This is a simulator rule, so it applies to both
fill models:
- the quotes from the last step are kept, and the quoter is not called;
- a side whose order filled in full during the event stays down until the
  clock advances. Otherwise a fresh order would appear mid-sweep and be
  filled again by the same aggressor;
- the inventory cap still pulls a side, which is then not re-posted.
The simulator tells the fill model `frozen=True` on such a step. A latency or
requote interval (above) extends the same rule past one timestamp.

## Acceptance tests (`tests/test_fill_queue.py`)
Tests 1–5 run in both modes, with hand-computed queues:
1. **Deep queue, no trades** → zero fills.
2. **Improve (alone at new best)** → the first market order fills us
   immediately.
3. **Cancel-driven advance** → with `mo_buy_vol == 0`, cancels ahead shrink
   `ahead`; a later step's MO then fills us. (Proves step 3 works.)
4. **Conservation** → `remaining` is never negative, and per-placement fills
   are ≤ `quote_size` (property tests on random flow and random days).
5. **Reprice reset** → changing the quoted price resets `ahead` per the rule.
6. **Regression vs `IntensityFill`** (the naive baseline; the engine has no
   other fill model). On the same data and quoter, `QueueCarryFill` yields a
   LOWER fill rate and HIGHER measured adverse selection.
   - Unit test: synthetic informed flow (3 seeds × 20k steps, 5-step
     markout). The queue fill rate is below half of intensity's, and the
     adverse-selection gap is z > 2.
   - Control: with uninformed flow the gap vanishes (|z| < 2), so it comes from
     the flow's information, not from queue mechanics.
   - On real data: the Stage 3 acceptance gate (below). It is the headline
     comparison in the writeup.
7. **Our effective > realized** (moved here from Stage 2): **reported, not
   gated** (decision). `run_backtest.py` prints our adverse selection and its
   z against its own s.e., at `eval.markout_horizon`.
   - Stage 2's "our realized > 0" sanity gate is removed. Queue fills are
     adversely selected for real, so our realized half-spread is expected to
     go negative. It is reported, with the markout curve.
   - `IntensityFill` cannot show a gap: its fills ignore the order flow, so its
     gap is zero by construction (`tests/test_adverse_selection.py`).

**The Stage 3 gate on real data** (`validation.stage3_acceptance`, printed by
`run_backtest.py`):
- the queue run's fill rate is below IntensityFill's on the same data and
  quoter;
- its adverse selection exceeds IntensityFill's by more than
  `eval.acceptance.stage3_min_z` (2.0) combined standard errors. docs/03 asked
  only for the direction; the margin keeps noise from passing.

There is no profitability gate.

## Interface notes
- `queue_fraction` from the old naive model is retired — `ahead` replaces it.
- The object is stateful; the simulator holds one instance for the whole run.
  Order mode checks each step's `time` against its `OrderFlow` and raises on a
  frame it was not built for.
- Keep bid/ask state separate; a reprice on one side doesn't reset the other.
