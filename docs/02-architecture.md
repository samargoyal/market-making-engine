# 02 — Architecture: modules, interfaces, data contract

These signatures are a **contract**. Implement to them; change them only by
updating this doc and every caller.

## Canonical market-state schema
Every data loader (synth, LOBSTER, Databento, crypto) returns a pandas DataFrame
with exactly these columns, one row per step (level-1 / touch):
```
time            int/float  monotone step or timestamp
mid             float      0.5*(best_bid+best_ask)
best_bid        float
best_ask        float
bid_sz          float      resting size at best bid
ask_sz          float      resting size at best ask
mo_buy_vol      float      buy market-order volume executed this step (lifts ask)
mo_sell_vol     float      sell market-order volume executed this step (hits bid)
bid_add_vol     float      limit-add volume at best bid this step   (queue model)
bid_cancel_vol  float      cancel volume at best bid this step       (queue model)
ask_add_vol     float      limit-add volume at best ask this step    (queue model)
ask_cancel_vol  float      cancel volume at best ask this step       (queue model)
```
A loader that cannot produce the four add/cancel columns sets them to 0.0; the
queue-carry model then falls back to the net-size cancellation estimate.
A visible execution that prints off the cent grid at $1 or more traded at a
non-display price (ITCH "C"; seen: the midpoint of a one-tick spread). Nobody
hit the touch, so the LOBSTER loader counts it as a cancel at its side's touch,
not as a market order (docs/05).
The column list and `validate_market_state(df)` live in `mm_engine/schema.py`.

**Timing convention (what makes "no look-ahead" checkable):** in row `t`, the
book fields (`mid, best_bid, best_ask, bid_sz, ask_sz`) are the touch at the
START of step `t`, when we quote; the flow fields (`mo_*`, `*_add_vol`,
`*_cancel_vol`) are what happens DURING step `t`, which our quotes then face.
A quote at `t` may use book fields at `t` and flow fields at `< t` only. Fills
at `t` are driven by flow at `t`. Every loader must align its rows this way.
For event-time loaders, `time` is the timestamp of the step's last message.
So the state in effect at clock time `T` is the book of the first row whose
`time > T` (`schema.mid_asof(time, mid, at)`; NaN from the last step's time on).
Sigma, markouts and the inventory clock all sample the frame this way.

**Time unit:** the `time` column's (seconds for LOBSTER, the step index for
`synth`). `quoter.sigma` is price per sqrt(time unit), and `quoter.horizon`
and `eval.markout_horizon` are in time units.

## Data flow
```
loader (synth|lob|databento|crypto)  ->  market-state DataFrame
                                            |
             +------------------------------+------------------------------+
             v                              v                              v
      signals.microprice_signal   adverse_selection.ToxicityEstimator   (per step)
             |                              |
             +---------------+--------------+
                             v
          avellaneda_stoikov.ASQuoter.quotes(...)  -> (bid_px, ask_px)
                             v
          fill_model.*.fills(state, bid_px, ask_px, qsize) -> (fill_buy, fill_sell)
                             v
          simulator.run(...) -> results DataFrame (per-step q, cash, fills, equity)
                             v
          attribution.attribute/metrics + adverse_selection.spread_decomposition
                             v
          validation.walk_forward(...) wraps all of the above across days
```

## Interfaces

### `synth` (Stage 0 data source)
```
generate(n, seed, sigma, info_strength, mo_rate, s0=100.0, tick_size=0.01,
         depth_mean=10.0, mo_size_mean=1.0) -> market-state DataFrame
```
- Latent efficient price: Gaussian RW, per-step sd `sigma`. Touch = that price
  floored onto the tick grid, constant one-tick spread.
- Informed flow: a market order in step `t` is a buy with probability
  `0.5*(1 + info_strength*sign(next latent move))`; total rate `mo_rate`.
- Touch sizes are i.i.d. and the add/cancel columns are 0.0, so the queue
  model runs in proportional mode with its net-size fallback. The generator
  has no persistent queue; at the example's `sigma = 0.001` the touch moves
  on about 8% of steps, so queues can drain.
- Synthetic output is always labelled as synthetic when reported.

### `lob` (Stage 1: LOBSTER)
```
load_lobster(message_path, orderbook_path, levels=5, bin_events=1, tick_size=0.01)
    -> market-state DataFrame
market_state_from_lobster(messages, book_l1, bin_events=1) -> DataFrame   # no I/O
step_boundaries(messages, book_l1, bin_events=1) -> (first_msg, last_msg)   # per step
replace_followers(messages, book_l1) / pre_state_index(messages, book_l1)
outside_continuous_trading(messages) -> bool array   # up to the opening cross; halts
message_summary(messages, book_l1) -> dict   # counts by type, replaces, hidden signing
touch_consistency(df) -> dict    # eligible_steps, violations, hidden_execution_steps,
                                 # share_consistent
```
- **Events.** An ITCH replace (U) arrives as a deletion plus a submission
  with the same timestamp and side. The itch-book export also gives both rows
  the post-replace book, so the pair (identical level-1 rows) is ONE event.
  A deletion and a submission that share an instant but not their book rows
  are two messages. Every other message is an event on its own.
- **Continuous trading only.** Steps up to and including the opening cross's
  instant are dropped (the first cross, when no execution comes earlier and
  it is not in a halt), and so are steps from a halt (type 7, price −1)
  through the resume's instant (price 1). Before the open the book is the
  pre-open book, and executions in a cross's instant are the auction's.
- **Alignment**, with `B = bin_events`. Message 0 seeds the book. Step `t`
  covers `B` events. Its book fields are the orderbook row before its first
  message (the pre-state). Each message is classified against its own
  pre-state; for a replace's submission, that is the state before the
  replace. The step's post-state is row `t+1`'s book and is never read for
  row `t`.
- **Touch flows:** types 1 / 2+3 at the pre-message best price on that side.
  A price-improving add is not an add at the touch. Types 6 and 7 carry no
  flow.
- **Executions:** visible executions (4) go to `mo_*` by resting side (an
  executed ask is a buy). Hidden executions (5) are signed by the quote rule
  against the pre-trade mid, because Nasdaq no longer sends their side (the
  direction field is always +1). Hidden executions exactly at the mid are
  unsigned and left out.
- `touch_consistency` is an exact audit, `Δsize = add − cancel − executed`
  wherever the touch price holds. The one exception is hidden executions,
  which consume no visible depth. In event time it must report 0 violations
  on real data, and `scripts/stylized_facts.py` fails if it does not.
- Steps with a one-sided or crossed pre-state touch are dropped with a warning.

**Order-level flow (Stage 3: true queue position).**
```
read_orderbook(path, levels) -> int64 array (rows, 4*levels)    # every level
order_flow_from_lobster(messages, book, bin_events=1) -> OrderFlow   # no I/O
load_lobster_order_flow(message_path, orderbook_path, levels=5, bin_events=1) -> OrderFlow
OrderFlow.size_at(t, side, price) -> float | None
EVENT_ADD, EVENT_CANCEL, EVENT_EXEC, EVENT_HIDDEN = 0, 1, 2, 3;  PRE_FILE = -1
```
- `OrderFlow` has the frame's steps exactly: same boundaries, same dropped
  rows, and `time[t]` equal to the frame's `time` (the fill model checks it).
- Per step: `first_message[t]` and the full pre-state book (`bid_px`,
  `bid_sz`, `ask_px`, `ask_sz`, every level).
- Per book event (types 1–4, plus hidden executions, in message order;
  `event_start[t]:event_start[t+1]` are step `t`'s): `side`, `kind`, `size`,
  `price`, `print_price` and `birth`.
  - `price` is the order's DISPLAYED price, from its add: its depth comes
    off that level. `print_price` is the message's own price, where an
    execution printed.
  - They differ for Nasdaq's price-to-comply orders, which display at `p`
    but rank (non-displayed) and print a tick better. 627 AAPL and 678 MSFT
    executions on 2019-07-30 (docs/05).
  - `birth` is the add's message index, or `PRE_FILE` for an order resting
    before the file. Orders are matched by id. A duplicated add id, or a
    message about an order added later, raises.
  - Events of a dropped step join the preceding kept step. Events outside
    continuous trading are left out.
  - Hidden executions (`EVENT_HIDDEN`) move no displayed queue. They are kept
    for the optional `hidden_fills` rule, signed by the quote rule (`side` is
    the side they would have hit; at the mid they are left out). Crosses and
    halts are left out.
- `segment_start[t]` is True on the first kept step after a stretch outside
  continuous trading (a halt): the fill model resets its resting orders
  there.
- `n_prefile_exec_off_book` counts executions of pre-file orders printing off
  every visible level of their side (no add to recover their resting price).
- `size_at`: 0 for a price better than the best or an empty price inside the
  view (or when the side has fewer levels than the view); None beyond the last
  level of a full view (unknown).

### `stylized_facts` (any loader's frame)
```
stylized_facts(df, tick_size, max_lag=1000, fit_lag_min=5, fit_lag_max=200) -> dict
  # sections: spread, depth, sign_memory, touch_flow, volatility
spread_summary / depth_summary / market_order_signs / autocorrelation /
fit_power_law / sign_memory / touch_flow_summary / volatility_summary
```
- Order signs: the sign of net MO volume per row, with consecutive executions
  that share a timestamp and sign merged into one order.
- Long-memory verdict: the log-binned power-law fit needs `0 < gamma < 1` and
  `R² >= 0.8`, and the ACF at lag 100 must be above `2/sqrt(N)`. The verdict
  is conservative: the finite-sample bias pushes gamma up, so it can miss
  real long memory but never invents it.

### `avellaneda_stoikov.ASQuoter`
```
ASQuoter(gamma, kappa, sigma, horizon=1.0, mode="infinite",
         signal_coef=0.0, min_half_spread=0.0)
  .reservation_price(mid, q, t_frac, signal=0.0) -> float
  .optimal_half_spread(t_frac, toxicity=0.0)     -> float
  .quotes(mid, q, t_frac, signal=0.0, toxicity=0.0) -> (bid_px, ask_px)
```
- reservation price: `mid - q*gamma*sigma^2*tau + signal_coef*signal`
- half-spread: `0.5*(gamma*sigma^2*tau + (2/gamma)*ln(1+gamma/kappa))`,
  floored at `min_half_spread`, scaled by `(1+toxicity)`
- `mode="infinite"` holds `tau=horizon`; `"finite"` uses `tau=horizon*(1-t_frac)`
  (then `horizon` = the session length, in time units)
- `sigma` is per sqrt(time unit) and `horizon` is in time units, so
  `sigma^2*tau` is the mid's variance over the holding horizon.

### `glft` (AS-2: the exact quotes with an inventory limit; OFF by default)
```
coefficients(gamma, kappa, sigma, A, lot) -> (alpha, eta)
matrix(alpha, eta, max_lots) -> M                    # n = -max_lots .. max_lots
distances(v, gamma, kappa, lot) -> (delta_b, delta_a)  # NaN where a side is closed
GLFTSolution(gamma, kappa, sigma, A, lot, max_lots)
  .v(tau) -> array; .quotes_table(tau | None) -> (delta_b, delta_a)   # None: ergodic
GLFTQuoter(gamma, kappa, sigma, A, lot, max_lots, horizon=1.0, mode="infinite", signal_coef=0.0)
  .quotes(mid, q, t_frac, signal=0.0, toxicity=0.0) -> (bid_px, ask_px)
intensity_per_time_unit(A_per_step, fill_dt, time) -> float
```
- `config.make_quoter` builds it when `quoter.model: glft_exact` (default
  `as_approx`, the closed form above). It needs `quoter.glft = {A, lot,
  max_lots}`, which no config sets by default. The equations and the
  clarifications are under "Avellaneda–Stoikov paper additions" below.

### `calibration` (Stage 2)
```
sample_mid(df, interval) -> array                  # mid on a clock grid
sigma_at_horizon(df, horizon) -> float             # per sqrt(time unit)
volatility_signature(df, intervals) -> list[dict]  # interval, n_intervals, sigma, implied_span_vol
touch_half_spread(df) -> float                     # median (ask-bid)/2
touch_hit_probability(df) -> float                 # per-step P(MO hits a side), both sides averaged
calibrate_gamma(target_skew, inventory, sigma, tau) -> float
calibrate_kappa(target_half_spread, gamma, sigma, tau) -> float
calibrate_intensity_A(hit_probability, kappa, touch_distance, dt=1.0) -> float
calibrate(df, tau, max_inventory, skew_spreads_at_half_cap, dt=1.0) -> dict
apply_calibration(cfg, params) -> cfg               # copy; quoter + intensity fill
finite_reference_params(params, session) -> dict    # AS-3: gamma_f, kappa_f, horizon, mode
apply_finite_reference(cfg, params, session) -> cfg # AS-3: unchanged unless calibration.finite_reference: half_session
```
- `sigma_at_horizon`: `sqrt(mean(dmid^2)/horizon)` over non-overlapping
  clock intervals of `horizon`. It needs at least 10 intervals.
- `gamma`: `|q| = max_inventory/2` moves the reservation price by
  `skew_spreads_at_half_cap` × 2 × the target half-spread.
- `kappa`: solves `target = 0.5*gamma*sigma^2*tau + ln(1+gamma/kappa)/gamma`.
  It refuses if the target is not above the inventory term.
- `A`: `IntensityFill(A, kappa).fill_probability(target) == touch_hit_probability`.
- All in-sample; Stage 6 fits on train days.
- **What calibration reduces the quotes to.** Under calibration, the quotes are the mid ± the day's median touch half-spread `h`, with a linear inventory skew: `bid, ask = mid - k*q ∓ h`, `k = 4*S*h / cap` (`S = skew_spreads_at_half_cap`), then rounded passively onto the tick grid, kept post-only and capped. kappa is backed out so the AS half-spread is exactly `h`, and gamma so that `q = cap/2` moves the reservation price `S` spreads, so sigma and tau cancel out of the posted quotes. The Avellaneda–Stoikov machinery only sets those two numbers. It adds no information about where to quote beyond the median spread and the cap.

### `fill_model` (stateful objects; same signature)
```
IntensityFill(A, kappa, dt=1.0, rng=None)   # naive baseline (rng None => seed 0)
QueueCarryFill(order_flow=None, flows_observed=True,
               post_only_share=1.0, hidden_fills=False)   # Stage 3; 03-spec-fill-model.md
  .fills(state: dict, bid_px, ask_px, quote_size, frozen=False)
      -> (fill_buy_qty, fill_sell_qty)
  .requeue(state: dict, side)   # "bid"/"ask": the resting order to the back of its
                                # level, same price and size (queue-priority placebo)
  .mode                 # "orders" (order_flow given) | "proportional"
  .bid, .ask            # QueueSide(price, ahead, behind, remaining, placed_seq)
  .priority_anomalies   # order mode: executions behind us while volume was ahead
```
These are the engine's only two fill models. `IntensityFill` is flow-blind:
`P(fill) = 1 - exp(-A*exp(-kappa*d)*dt)` with `d` the distance from mid, so it
cannot see adverse selection. That makes it the naive baseline for the Stage 3
regression.
`QueueCarryFill` is deterministic (no RNG) and stateful: one instance per
run, called once per step in order. Order mode needs `lob.OrderFlow` for the
same data and binning, and raises on a frame it was not built for.
`flows_observed=False` (all add/cancel columns zero) turns on proportional
mode's net-size fallback.
`state` carries the canonical columns for the current step (as a dict).
`frozen=True` says the simulator made no quote decision for this step: an
order resting at the same price keeps its place, but nothing new is placed.
`post_only_share` and `hidden_fills` are realism options for order mode
(docs/03), off by default. Which way each one moves the result is measured, not
assumed (docs/03, "The defaults, and the realism options").
A side priced `None`/NaN is pulled and must return 0. Fills execute at our own
quoted price, and each side's fill is in `[0, quote_size]` (the simulator
enforces this; the inventory cap depends on it).

### `signals`
```
microprice(best_bid, best_ask, bid_sz, ask_sz) -> float
imbalance(bid_sz, ask_sz) -> float            # in [-1,1]
microprice_signal(state: dict, threshold=0.0) -> float  # fair-value minus mid, price units
signal_series(df, threshold=0.0) -> array      # Stage 5; entry t reads row t only
lagged_signal(time, signal, lag) -> array      # Stage 5 placebo; the book at time[t-1] - lag
signal_asof(time, signal, at) -> array         # the signal in effect at clock times
```
- `microprice_signal` is 0 for a one-sided (a touch size of 0), locked,
  crossed or non-finite book, and while `|imbalance| < threshold`.
- `lagged_signal` needs `lag > 0`; it is 0 at step 0 and wherever
  `time[t-1] - lag` is before the first event (no lagged book), and otherwise
  reads a row before `t - 1`. `signal_asof` follows `schema.mid_asof`.
New signals follow the same `signal(state) -> float` contract.

#### Stage 5 PRIMARY SPEC (pre-registered 2026-12-13, committed before any result)

Written and committed before any Stage 5 code ran on any data. The primary
spec is never switched on the basis of results; everything else below is a
pre-declared variant, placebo or sensitivity, reported next to it.

- **Signal:** the microprice
  `m = (best_bid*ask_sz + best_ask*bid_sz) / (bid_sz + ask_sz)` minus the
  mid, in price units: `s = m - mid = half_spread * I` with the touch
  imbalance `I = (bid_sz - ask_sz) / (bid_sz + ask_sz)`. `s = 0` when both
  sizes are 0 or the book is one-sided, locked or crossed.
- **Causal:** the signal at step `t` uses only row `t`'s book, which is the
  state BEFORE step `t` (`schema`), the book the quoter sees when it posts.
  Nothing of step `t`'s flows or of any later row enters it. Tested: the
  quotes at `t` are unchanged when every row after `t`, and step `t`'s own
  flows, are replaced.
- **Quotes (primary):** the reservation price is centred on the microprice,
  `r = mid - k*q + c*s` with `c = signal_coef = 1` (at `q = 0`, `r = m`).
  Then the Stage 3 pipeline unchanged: `r ∓ h` (times the Stage 4 widening
  where toxicity is on), rounded passively onto the tick grid, post-only,
  inventory-capped. Config: `sim.use_signal` (default false) and
  `quoter.signal_coef` (1).
- **Discreteness, stated in advance:** `s` is strictly inside
  `(-half_spread, +half_spread)`. On a one-tick stock at `q = 0`, any
  `s > 0` moves the ask one tick back and keeps the bid at the touch (`s < 0`
  the reverse), whatever `c > 0` is. So `c` matters only on multi-tick
  spreads and through its sum with the inventory skew. The coefficient
  sensitivity is therefore expected to be flat on large-tick stocks; it is
  reported as found.

**Step 1, reported first: the signal's predictive power** (no trading; on
the 13-stock basket and every universe day, before any trading run):
- on a 1 s clock grid, the signal of the book in effect at grid time `T`
  against the mid change `mid(T + H) - mid(T)` for `H` = **1, 5, 10, 30,
  60 s**; per stock-day the OLS slope (1 = the microprice is an unbiased
  forecast of the mid at `H`), the correlation, and the sign hit rate (grid
  points where both are non-zero);
- event time: from each step with `s != 0`, the share of next mid changes in
  the signal's direction;
- intervals: block bootstrap, 300 s blocks, 2000 replicates, seed 0; across
  stock-days, cluster-bootstrap means over stocks, by tick group;
- **placebo:** the same statistics for the signal lagged by **10 min** (the
  book in effect at `T - 600 s`), expected ≈ 0. The signal's autocorrelation
  at that lag is reported with it.

**Step 2: the trading ablation**, each stock-day with the same calibration
and the same queue fills as the headline:
1. **OFF**: the headline (Stage 3).
2. **signal**: the primary spec.
3. **placebo**: the primary spec fed the signal lagged by 10 min clock time
   (the book in effect at `seen - 600 s`; causal). For the first 10 min
   after the first event it has no lagged book and quotes unskewed; stated
   in the report.
4. **toxicity**: the Stage 4 primary spec alone, re-run for pairing.
5. **signal + toxicity**: both primary specs together.

**Pre-declared variant (run everywhere the primary runs):** **thresholded**:
the same, but the signal is set to 0 unless `|I| >= 0.5`. Because `s` is
proportional to `I`, this is the one change that moves quotes on one-tick
stocks, where the coefficient cannot.

**Sensitivity (13-stock basket, 2019-07-30, signal alone), reported as a
table:** `c` = **0 / 0.5 / 1 / 1.5**. `c = 1` is the primary run; `c = 0`
must reproduce OFF exactly (checked and tested).

**Measured, not gated:** for each comparison, the change in adverse
selection, adverse selection / effective half-spread, realized half-spread,
net PnL ($ and bps of traded notional), the PnL split into spread capture
and inventory-holding PnL, max drawdown, fill count, mean |inventory| and
the key conclusion under each run. Per stock-day, paired block-bootstrap
intervals as in Stage 4; across stock-days, cluster-bootstrap means over
stocks. The comparisons, fixed in advance: signal − OFF, placebo − OFF,
**signal − placebo** (the key one: does the signal's information matter,
beyond skewing at all), signal + toxicity − toxicity, and signal + toxicity
− OFF.

**Also reported, not part of the reading below (added 2026-12-13 at spec
approval, before any result):**
- **Quoting presence:** for OFF, signal, placebo and the thresholded variant,
  the share of quoted-time steps on which each side (bid, ask) is (a) at the
  touch, (b) backed off behind it, (c) not quoted. This confirms that the
  placebo matches the signal's presence at the touch, so signal − placebo
  compares the information, not how often each side was at the touch.
- **Fill counts next to every adverse-selection number** (each run, and both
  runs of each difference), so that a lower adverse selection which comes
  only from trading less is visible.

**Reading, fixed before it ran:** the report says the microprice skew
improves the maker's fills only if signal − placebo is lower in adverse
selection / effective half-spread with a universe interval ("all but the
stress case") that excludes 0. Otherwise it says there is no evidence.
Every direction is reported either way.

#### Stage 5 diagnostic: the queue position of our fills (added 2026-12-14, AFTER the Stage 5 results; descriptive)

**Why.** The Stage 5 report offers an untested explanation for its result.
On a one-tick book the skew backs off the thin side and keeps the quote on
the thick side. A quote at the back of the thick queue fills mostly when the
level is eaten through, so the fills it keeps are the ones the next move
goes against. This analysis measures where in the queue our fills come
from. It is descriptive only: no new strategy and nothing tuned. The engine
is unchanged. A recording subclass of `QueueCarryFill` in
`scripts/robustness/queue_position.py` reads the queue state that order mode
already keeps, and its fills are tested identical to the engine's.

**Data.** The OFF (Stage 3) and signal (Stage 5 primary) runs on the 7
top-50 days of the Stage 5 results, 2019-01-30 to 2019-12-30: 333
stock-days, with BYND apart. It does not use 2020-01-30. That day was held
out for anything designed from this analysis (a Stage 5b). After the
results, Stage 5b was dropped (2026-12-14), and 2020-01-30 was released as
an ordinary day; this diagnostic stays on the 7 days declared here. Each run is
checked to reproduce the saved Stage 5 run of its stock-day: the same fill
count and net PnL.

**Per fill** (each step and side with a fill), two queue positions, each the
shares ahead of us as a fraction of the displayed size at our price:
- **at placement**, when our order joined its level. It joins at the back,
  so this is 1 (back) on an existing level and 0 (front) on an empty or new
  one. There is no middle.
- **at fill**, at the last step the maker could act before the fill: the
  start of the matching event that filled us (inside one timestamp the
  quotes are frozen). At the fill itself the shares ahead are 0 by FIFO, so
  this is the position the maker last saw. "Back" here means the matching
  event ate through most of the level ahead of us at once.
- Also recorded, reported only: the book's imbalance at that decision step,
  signed against our side.

**Buckets:** front < 1/3 ≤ middle < 2/3 ≤ back.

**Measured, per run, bucket and stock-day:**
- fill count and volume;
- volume-weighted effective half-spread, realized half-spread and adverse
  selection, in bps of the fill's mid, at the 60 s markout (fills with a
  full markout before the close), with block-bootstrap intervals as
  elsewhere (300 s blocks, 2000 replicates, seed 0);
- back − front, with a paired block bootstrap on the same clock blocks.

Across stock-days, by tick group, the measures are means over the
stock-days with fills in the bucket, with cluster-bootstrap intervals over
stocks. Fills are given as totals and the bucket shares as means.

**Also reported, not part of the reading:**
- adverse selection by bucket and by whether the imbalance was against us;
- "mix only": the OFF run's per-bucket adverse selection weighted by the
  signal run's bucket shares. It shows how much of signal − OFF comes from
  where the fills sit in the queue.

**Reading, fixed before it runs.** The explanation is stated for one-tick
books, so the reading uses the large-tick stocks. It moves from "hypothesis"
to "supported" only if both hold:
- (a) in the signal runs, back − front adverse selection (at fill) is above
  0, with an interval that excludes 0;
- (b) the signal runs have a higher share of back fills (at fill, by count)
  than the OFF runs, with an interval on signal − OFF that excludes 0.

If one holds it is "partly supported". If neither holds it is "not
supported". Small-tick and all-but-the-stress-case are reported beside it,
and every direction is reported either way.

#### Stage 5 signal delay: the signal acted on late (pre-registered 2026-12-15, before any run; descriptive, report only)

**Why.** Step 1 reads the signal from the book with no delay. A real
participant sees each change of the book some time after it happens. This
test measures how much of the signal's predictive power is left when it
is acted on 0, 1, 10 or 100 ms after the book changes.
- It was added at the user's request on 2026-12-15, after the Stage 5
  results had been seen, and is labelled that way.
- It is descriptive only. No quoting rule, parameter or strategy changes
  on its result. The engine's default of zero latency stays. It is not run
  on the December 2025 block.

**Data.**
- Every stock-day of the 8 2019–20 top-50 days whose universe record is
  `ok`. BYND is reported apart as the stress case.
- The frame from the converted files (`lob.load_lobster`,
  `bin_events = 1`), 9:30–16:00, with ITCH's nanosecond timestamps.
- It reads data only and runs no backtest.

**The signal** is step 1's: microprice − mid (`signals.signal_series`).

**Decision points.** Each distinct timestamp `u` at which the signal
changes:
- the book after every event at `u` (the row in effect at `u`, by
  `schema.mid_asof`'s convention) has a different signal from the book
  before `u`;
- the signal used is `x(u)`, the signal of the book after `u`. A
  participant with a delay acts on this view. Changes inside the delay
  are not seen.
- Timestamps with no row after them are not decision points.

**Delays and targets.** For each delay `d` in **0, 1, 10, 100 ms**, the
action is at `a = u + d`. Let `m_a` be the mid in effect at `a`. Every
target uses only events strictly after `a`:
1. **Next mid change:** `y = m_next − m_a`, where `m_next` is the first mid
   after `a` that differs from `m_a`. A point with no later change is
   dropped.
2. **H = 1 s and 5 s:** `y = mid(a + H) − m_a`, the mid in effect at
   `a + H`. A point whose `a + H` is at or after the last event is dropped.

**Statistics,** per stock-day, delay and target, defined as in step 1:
- the OLS slope of `y` on `x` with an intercept;
- the sign hit rate on points where `x` and `y` are both non-zero;
- the number of points used for each.

**Placebo.** The same statistics at the same decision points and action
times, with `x` replaced by step 1's 10-minute lag: the signal of the book
in effect at `u − 600 s`.
- Points with `u − 600 s` before the first event have no placebo.
- **Edge** = signal hit rate − placebo hit rate, both on the points that
  have a placebo. Slope edge is defined the same way.

**Context, reported but not read:**
- the number of decision points;
- the median time from `u` to the next mid change after `u`;
- for each delay, the share of decision points whose next mid change came
  at or before `u + d`. In those cases the move had already happened when
  the participant acts.

**Approved 2026-12-15 as committed (8ef631e), before any run.** At
approval the user asked for the share of decision points where the mid had
already changed during the delay window, for each delay and by tick group,
reported only and not part of any reading.
- It is the share in the last context bullet above: the first mid change
  after `u` came in `(u, u + d]`, so the move happened before the
  participant could act.
- It counts even if the mid has moved back by `u + d`. At 0 ms it is 0 by
  construction.
- The summary shows it as its own table: tick groups by delay, means over
  stock-days with cluster-bootstrap intervals over stocks.

**Aggregation:**
- Groups: large-tick, small-tick and all but the stress case; BYND apart.
- Means over stock-days, each counting equally, with 95% cluster-bootstrap
  intervals over stocks (2000 reps, seed 0; `informedness.cluster_bootstrap`).
- The change from 0 ms, `hit(d) − hit(0)` and `slope(d) − slope(0)`, is
  taken per stock-day and pooled the same way.
- Step 1's event-time hit rate counts every step with a non-zero signal.
  Here only the timestamps where the signal changes count, and each after
  its whole same-timestamp batch. So the 0 ms row is not expected to equal
  step 1's figure.

**Reading, fixed now (descriptive):** for each group, target and delay the
report gives the hit rate and slope, the placebo's, the edge, and the
change from 0 ms, each with its interval.
- At delay `d` the signal **still predicts** the target if the hit-rate
  edge's interval lies above 0.
- The delay **costs predictive power** if the interval of `hit(d) − hit(0)`
  lies below 0.
- The share of the 0 ms edge left, `mean edge(d) / mean edge(0)`, is given
  as a point value.
- That is many intervals at the 95% level, so a few may cross by chance.
  The report reads the pattern across delays, not single cells.
- No strategy, quoting rule or parameter is changed on this result.

**Command and outputs:**
- `scripts/signal_delay.py` writes `outputs/signal_delay/`: one file per day
  in `days/<date>.json`, then `results.json` and `summary.md`.
- The pure functions are in `mm_engine/signal_delay.py`.
- It runs one stock-day at a time under the lock, after the December
  processing.

**Tests:**
- Decision points are exactly the timestamps where the signal changes,
  taken after same-timestamp batches.
- The mid at the action time and every target on a hand-made frame at each
  delay, including a move inside the delay.
- No look-ahead: `x(u)` is unchanged when every row after `u` is replaced,
  and no target uses an event at or before `a`.
- The statistics equal step 1's (`signal_power`) on the same points.
- The placebo reads the book at `u − 600 s`, and a point before the first
  event + 600 s has none.

### `adverse_selection`
```
order_flow_imbalance(mo_buy, mo_sell) -> float                  # Stage 4; in [-1,1]
ToxicityEstimator(window=50, bins=1000, min_values=0)           # Stage 4
  .update(mo_buy, mo_sell) -> float     # toxicity after this step, in [0,1]
  .value, .imbalance, .percentile, .n_values
toxicity_widening(toxicity, percentile, trigger, scale=1.0) -> float  # Stage 4
side_widenings(widening, imbalance, side) -> (bid_w, ask_w)     # Stage 4; side both | hit
spread_decomposition(results_df, horizon) -> dict               # Stage 2: OUR fills
market_spread_decomposition(df, horizon) -> dict                # Stage 2: the MARKET's trades
  # effective_half_spread, realized_half_spread, adverse_selection,
  # adverse_selection_se, n_fills, volume, horizon
block_bootstrap_se(times, values, weights, block, reps=2000, seed=0) -> float
markout_curve(df, results_df | None, horizons) -> list[dict]     # Stage 2
  # one row per horizon: {horizon, market, ours (if results_df given)}
realized_zero_crossing(horizons, realized) -> float | None       # Stage 2
describe_realized_curve(horizons, realized, unit="") -> str      # Stage 2
```
- `realized_zero_crossing`: the first horizon where the realized half-spread
  reaches zero, interpolated linearly. It is the first horizon if the curve
  starts at or below zero, and None if it never gets there. NaN points are
  skipped.
- `describe_realized_curve` puts that in words for the reports. It says
  whether the curve is already ≤ 0 at its first horizon, and whether it is
  positive again at its last (impact that reverts).
- Provider's side: a buy at `p` has effective `mid - p` and realized
  `mid(t+horizon) - p`; sells mirror. Volume-weighted.
- `horizon` is in time units. Fills whose markout falls past the data are
  dropped.
- `adverse_selection_se` is a block-bootstrap standard error: clock blocks of
  `max(300, horizon)` time units (5 min on LOBSTER), whole blocks resampled,
  the volume-weighted mean recomputed; 2000 replicates, seed 0. Fills inside
  one block share markouts (one sweep fills several orders), so an i.i.d.
  standard error is too small.
- The market split books each market order at the step's touch. Hidden
  executions inside the spread are therefore overstated.
- `ToxicityEstimator` (Stage 4): VPIN-style, `|sum(buy) - sum(sell)| /
  sum(buy + sell)` over the last `window` TRADES (steps with market-order
  volume; other steps leave it unchanged, so on LOBSTER the window is not
  diluted by adds and cancels). 0 before the first trade. `percentile` is the
  share of the day's values so far (one per trade once the window is full)
  that are <= the current one: VPIN's CDF, causal, exact to one of `bins`
  bins (a Fenwick tree); 0 until `min_values` values exist (the warm-up).
  `imbalance` is the window's signed imbalance. `toxicity_widening` returns
  `scale * toxicity` when the percentile is >= `trigger`, else 0;
  `side_widenings` puts it on both sides, or (`hit`) on the ask when
  `imbalance > 0` and the bid when `< 0`.
- Why a trigger and not a plain `(1 + toxicity)`: calibrated quotes sit at
  the median half-spread, which on a one-tick stock is the touch, and the
  bid rounds passively down. Any widening > 0 then moves the quote a whole
  tick back, and an imbalance is almost never exactly 0, so the plain rule
  would quote one tick back nearly all day (the sensitivity test's kappa ×
  0.5), not respond to toxicity.

#### Stage 4 PRIMARY SPEC (pre-registered 2026-12-13, committed before any result)

Written and committed before the ablation had run on any real data. The
primary spec is never switched on the basis of results; every other setting
below is a pre-declared variant or sensitivity, reported next to it.

- **Toxicity:** VPIN-style `|sum(buy) - sum(sell)| / sum(buy + sell)` over the
  last **50 trades** (`toxicity_window: 50`), fed each step's market orders
  after the step (quotes at `t` see trades up to `t-1`).
- **Trigger:** widen while the current toxicity is in the **top 10%** of the
  day's values so far: running percentile >= **0.9** (`toxicity_trigger`).
- **Warm-up:** no trigger until **1,000** toxicity values exist that day
  (`toxicity_min_values: 1000`; one value per trade once the 50-trade window
  is full). Why 1,000: consecutive values share 49 of their 50 trades, so
  1,000 values hold about 20 non-overlapping windows, the fewest for which
  the strictest threshold tested (the top 5%) contains even one independent
  window. Ranking against the previous day instead was rejected: the sample
  days are about a month apart and the first day has none. The distribution
  keeps accumulating during the warm-up; only the trigger waits.
- **Widening:** while triggered, the half-spread on **both sides** is scaled by
  `1 + toxicity` (the current value; `toxicity_scale: 1.0`,
  `toxicity_side: both`). Untriggered: the Stage 3 quotes.
- **Measured, not gated:** OFF vs primary per stock-day; ON − OFF in adverse
  selection, realized half-spread, net PnL and max drawdown, with paired
  block-bootstrap intervals (300 s blocks, 2000 replicates, seed 0); across
  stock-days, cluster-bootstrap means over stocks. No intraday Sharpe.

**Pre-declared variant (run everywhere the primary runs, reported alongside):**
- **One-sided** (`toxicity_side: hit`): the same trigger and size, but only
  the side the toxic flow is hitting widens. The window's signed imbalance
  `(sum(buy) - sum(sell)) / sum(buy + sell)` > 0 means buyers are lifting
  asks, so only our ask widens; < 0 widens only our bid.

**Sensitivity (13-stock basket, 2019-07-30), reported as a table:**
- thresholds top **5% / 10% / 20%** (trigger 0.95 / 0.90 / 0.80) × widening
  size **× 0.5 / × 1 / × 2** (`toxicity_scale`; the half-spread scaled by
  `1 + scale * toxicity`), symmetric, the warm-up as above. The centre cell is
  the primary spec. On a one-tick stock every size moves a triggered quote
  one tick back unless `scale * toxicity` exceeds 1, so the sizes differ
  mainly on small-tick stocks; that is reported as found.

#### Stage 4 random-timing control (added 2026-12-13, AFTER the Stage 4 results)

Not part of the pre-registered spec: it was added at the user's request
after the primary results had been seen, and it is labelled that way
wherever it is reported. Its design and its reading below were committed
before it ran. It asks whether the detector's TIMING matters, or whether
any widening of the same amount would have done the same.

- **Schedule:** from the primary ON run of the same stock-day, take its
  per-step widening series (both sides). From the first step on which the
  trigger could fire (warm-up complete) to the day's last step, split it
  into widened episodes (maximal runs of widened steps, each keeping its own
  sequence of widening values) and the gaps between them (the leading and
  trailing gaps included, possibly empty). Shuffle the episodes and the gaps
  independently with a seeded RNG and lay them out again: gap, episode,
  gap, ..., gap. Steps before the warm-up stay unwidened, as in the primary.
- **What it keeps and what it breaks:** the same number of widened steps, the
  same episode lengths, the same widening sizes. Their placement no longer
  depends on the market at those moments. The day's totals it uses are not
  known to a real-time strategy; that is fine for a control, which is a
  counterfactual, not a strategy. Steps are events, so the share of clock
  time widened can differ from the primary's; both are reported.
- **Run:** the simulator applies the schedule as the step's widening exactly
  as it applies the primary's (`run(..., widening=schedule)`, the estimator
  off). One draw per stock-day, seed = `bootstrap_seed` + crc32 of
  `"SYMBOL DATE"`.
- **Compared:** random − OFF and timed (primary) − random, with the Stage 4
  paired block bootstrap; across stock-days, cluster-bootstrap means over
  stocks. Where Stage 4 runs: the 13-stock basket and every universe day.
- **Reading, fixed before it ran:** the detector adds something beyond
  widening as often only if timed − random is lower in adverse selection /
  effective half-spread (or higher in realized half-spread) with a universe
  interval ("all but the stress case") that excludes 0. Otherwise the report
  says there is no evidence that the timing matters. Every direction is
  reported either way.

### `simulator`
```
run(df, quoter, fill_model, cfg: dict, widening=None, shift=None, active=None,
    join=None) -> results_df                    # active (n,) or (n, 2); join (n, 2): item 4
  # results columns: time, mid, q, cash, bid, ask, fill_buy, fill_sell,
  #                  signal, toxicity, equity
  # cfg flags: quote_size, max_inventory, use_signal, use_toxicity,
  #            toxicity_window, toxicity_trigger, toxicity_min_values,
  #            toxicity_scale, toxicity_side, signal_threshold, signal_lag,
  #            terminal_impact_bps; optional tick_size,
  #            freeze_within_timestamp, latency, requote_interval,
  #            queue_priority, queue_priority_placebo
apply_inventory_cap(bid_px, ask_px, q, quote_size, max_inventory) -> (bid_px, ask_px)
quote_on_grid(bid_px, ask_px, best_bid, best_ask, tick) -> (bid_px, ask_px)   # Stage 2
quote_clock_fraction(time) -> array                                           # Stage 2
track_open_orders(open_qty, previous, posted, quote_size) -> open_qty         # Stage 3
frozen_quotes(bid_px, ask_px, open_qty) -> (bid_px, ask_px)                   # Stage 3
keep_resting(side, p_old, p_new, best_bid, best_ask, tick) -> bool           # queue priority
join_price(side, p_off, best_bid, best_ask, tick) -> price | None            # item 4b
apply_active(bid_px, ask_px, mask) -> (bid_px, ask_px)                        # Stage 8, item 4a
```
- `cfg` is the `sim` section; `quote_size`, `max_inventory` (null = no cap),
  `use_signal` and `use_toxicity` are required.
- `use_signal` (Stage 5, default false): step `t` hands the quoter the
  microprice signal of row `t`'s book (`signals.signal_series`), which the
  A-S quoter adds to its reservation price times `signal_coef`. Optional
  `signal_threshold` (default 0: none) zeroes it while `|imbalance|` is
  below it; optional `signal_lag` (default 0: none) replaces it by the
  signal of the book in effect `signal_lag` before the last event seen
  (`signals.lagged_signal`, the placebo). The `signal` result column holds
  what the quoter got. It needs an A-S quoter (`quotes`); a book-hook quoter
  raises.
- `use_toxicity` (Stage 4, default false): a `ToxicityEstimator` of
  `toxicity_window` trades (default 50, warm-up `toxicity_min_values`,
  default 1000) is fed each step's market orders AFTER the step's quotes and
  fills, so the quotes at `t` see trades up to `t-1` only. Each side's
  half-spread is scaled by `1 +` its widening from `side_widenings(
  toxicity_widening(value, percentile, toxicity_trigger, toxicity_scale),
  imbalance, toxicity_side)` (defaults 0.9, 1.0, both: the primary spec);
  with unequal widenings each side comes from the quoter at its own. The
  `toxicity` result column holds the widening, + for both sides or the ask
  only, - for the bid only. It needs an A-S quoter (`quotes`); a book-hook
  quoter raises.
- `widening` (controls only; default None): a `(len(df), 2)` array of
  per-step `(bid, ask)` widenings, applied exactly as the toxicity rule's
  would be. It needs `use_toxicity` off and an A-S quoter. The Stage 4
  random-timing control uses it; the caller answers for what the schedule
  was built from. A zero schedule is OFF, and the primary run's own
  `toxicity` column fed back reproduces the primary run exactly (tested).
- Optional `cfg["tick_size"]` (scripts set it from the data when
  `sim.round_to_tick`, via `config.sim_config`):
  - quotes round passively (bid down, ask up);
  - quotes stay post-only (bid ≤ best ask − tick, ask ≥ best bid + tick);
  - this runs before the inventory cap.
- `t_frac` for the quoter is the clock fraction at quote time. The clock reads
  the last event already seen, `time[t-1]`. The session runs from `time[0]`
  to `time[-1]`.
- Optional `cfg["freeze_within_timestamp"]` (Stage 3; default False). Events
  sharing a timestamp are one matching event, such as a market order sweeping
  several resting orders, and a maker cannot act inside it:
  - while `time[t] == time[t-1]`, step `t` keeps step `t-1`'s posted quotes;
    the quoter is not called;
  - a side whose order filled in full during the event stays down until the
    clock advances (a new order cannot arrive mid-event). `track_open_orders`
    follows the queue model's rule: an unchanged price keeps the resting
    order, a new price or a spent order is a new one;
  - the inventory cap still applies, so a side can be pulled but never
    re-posted.
- A quoter may define `quotes_for_book(book, q, seen)` instead of `quotes`
  (the robustness baselines: join-the-touch, the random-side placebo, a
  time-window wrapper). It gets the pre-state book only
  (`QUOTER_BOOK_FIELDS`: mid, best bid/ask and their sizes) and `seen`, the
  time of the last event already seen (`time[t-1]`, -inf at the first step).
  The step's flows and its own `time` are the future at decision time and
  are never handed to a quoter (tested).
- Optional `cfg["latency"]` and `cfg["requote_interval"]` (seconds; default
  0, instant; both need the freeze). A decision made on
  the state seen at `time[t-1]` takes effect on the first step with
  `time > seen + latency`, and at most one decision is made per
  `requote_interval`. Until a decision lands, the posted quotes stay as
  frozen quotes, and the fill model is told `frozen=True`.
- Inventory cap: a side is pulled (NaN) whenever its full fill would push `|q|`
  past `max_inventory`, so the cap holds by construction.
- Rows hold end-of-step `q`/`cash`; `equity = cash + q*mid`; `bid`/`ask` are
  NaN where that side was pulled.

### `attribution`
```
attribute(results_df, terminal_impact_bps=0.0, maker_rebate_per_share=0.0,
          taker_fee_per_share=0.0) -> dict
  # total_pnl_gross, total_pnl_net, terminal_liq_cost, fees,
  # spread_capture, inventory_holding_pnl, residual (~0)
reconciles(attr, atol=RECONCILIATION_ATOL) -> bool      # |residual| <= 1e-6
metrics(results_df) -> dict
  # max_drawdown, filled_volume, traded_notional, inventory_{mean,std,min,max},
  # n_buy_fills, n_sell_fills, fill_rate
inventory_on_clock(results_df, interval) -> array        # Stage 2; end-of-step q
inventory_dynamics(results_df, interval, max_inventory, quote_size) -> dict   # Stage 2
  # interval, clock_mean, clock_std, ar1_phi, half_life, share_steps_at_cap
holding_times(results_df) -> dict                                 # Stage 2
  # mean_holding_time, median_holding_time, round_trip_quantity,
  # open_quantity_at_end
```
- `holding_times` matches fills into FIFO lots.
  - A lot's holding time is its close time minus its open time.
  - Within a step the buy is booked before the sell, so a same-step round
    trip holds for 0.
  - The mean is quantity-weighted. On a path that ends flat it equals the
    time integral of `|q|` divided by the quantity round-tripped.
  - Lots still open at the end are reported, not timed.
- `inventory_dynamics`:
  - `ar1_phi` is fitted through zero, so it measures reversion toward FLAT.
    Inventory stuck at a level, however wiggly, gives `phi ≈ 1`.
  - `half_life = interval*ln2/-ln(phi)`. It is 0 if `phi ≤ 0` and inf if
    `phi ≥ 1`.
  - `share_steps_at_cap`: the share of steps on which the cap binds, i.e. a
    full fill on one side would breach it, so that side is pulled
    (`q + quote_size > cap` or `q - quote_size < -cap`, with `q` the
    inventory going into the step).
- The identity: `total_pnl_gross == spread_capture + inventory_holding_pnl`.
  - `spread_capture = Σ fill_buy*(mid-bid) + fill_sell*(ask-mid)`
  - `inventory_holding_pnl = Σ q[t-1]*(mid[t]-mid[t-1])`
  - `total_pnl_gross` = final `cash + q*mid`, from the simulator's own books.
  The two sides use different columns, so the residual tests the accounting.
- Adverse selection is not a separate additive term. It lives inside
  `inventory_holding_pnl` and is measured separately by Harris's
  effective/realized split (`spread_decomposition`, Stage 4).
- `terminal_liq_cost = |q_T| * mid_T * terminal_impact_bps * 1e-4`.
- `fees` are ASSUMED exchange fees, off (0) by default: the maker rebate on
  every share we fill, minus the taker fee on the terminal unwind of `|q_T|`.
  `total_pnl_net = total_pnl_gross - terminal_liq_cost + fees`. The identity
  is checked on the gross, before fees.
- `fill_rate` = filled sides / quoted sides. No Sharpe ratio is reported: one
  day of event steps cannot support one, and an annualized figure would
  mislead. A daily Sharpe needs many days.

### `validation`  (see 04-spec-walkforward.md)
```
calibrate_sigma(df) -> float           # built in Stage 1: per-step RMS
sigma_mismatch_warning(quoter_sigma, data_sigma, label="per-step mid vol") -> str | None
stage2_acceptance(attr, risk, inventory, holding, ours, market, market_curve, tau,
                  acceptance, max_inventory) -> list[dict]
stage3_acceptance(queue, baseline, queue_curve, acceptance) -> list[dict]
walk_forward_plan(dates, window="previous") -> list[dict]       # Stage 6: {test, train}, train < test
pool_params(params: list[dict], keys) -> dict                     # Stage 6: per-key median (expanding)
parameter_ratios(params_by_date: dict, keys) -> list[dict]        # Stage 6: consecutive-day ratios
```
- `calibrate_sigma` returns the RMS of one-step mid changes: per-step,
  so it depends on the loader's binning, and on a thin book it is mostly
  flicker. The quoter uses `calibration.sigma_at_horizon` instead.
- Both scripts warn when `quoter.sigma` is off the data's sigma at the
  quoter's horizon by more than 2×, unless calibration sets it. The warning
  names the value to use.
- `stage2_acceptance`: one `{check, status, detail}` per check, status
  PASS, FAIL or INFO (docs/07, Stage 2). INFO is reported, not gated.
  `holding` comes from `attribution.holding_times`, and `market_curve` from
  `adverse_selection.markout_curve`. Since Stage 3 it does not gate our
  realized half-spread.
- `stage3_acceptance`: the queue run against the IntensityFill run on the same
  data and quoter. Each is a dict with `fill_rate`, `ours` (Harris split at
  the markout horizon) and `holding`; the queue's may add
  `priority_anomalies`.
  - Gated: the queue's fill rate is lower, and its adverse selection beats the
    baseline's by more than `acceptance["stage3_min_z"]` combined standard
    errors.
  - INFO only: our adverse selection against its own s.e. (docs/03 item 7),
    effective vs realized, the realized curve, holding times and priority
    anomalies. No profitability gate.

#### Stage 6 PRIMARY SPEC: walk-forward (pre-registered 2026-12-14, committed before any Stage 6 run)

This supersedes docs/04's grid search, objective and "mean test-day PnL > 0"
acceptance (the user's 2026-12-13 rules: no profitability gates, no tuning).
Nothing is chosen by PnL. There is no grid and no objective. The "fit" is the
Stage 2 calibration rules applied to earlier days.

**The days are about a month apart.** Our sample days are not consecutive
trading days. They are 12 to 125 calendar days apart (median 49; 8 to 89
trading days), so "the next day" is the next sample day, usually one to two
months later. Stage 6 therefore tests whether parameters fitted in one
market (its volatility, price level and spread regime) carry over to a
different month's market. That is a harder test of stability than
day-to-day persistence, and it says nothing about recalibrating every day.

| test day | train day (primary) | gap |
|---|---|---|
| 2019-03-27 | 2019-01-30 | 56 days |
| 2019-07-30 | 2019-03-27 | 125 days |
| 2019-08-30 | 2019-07-30 | 31 days |
| 2019-10-18 | 2019-08-30 | 49 days |
| 2019-10-30 | 2019-10-18 | 12 days |
| 2019-12-30 | 2019-10-30 | 61 days |
| 2020-01-30 | 2019-12-30 | 31 days (released 2026-12-14, before any of its results: Stage 5b was dropped, so the day is no longer held out. A test day under the same rules as the others, once its universe run passes) |

2019-01-30 has no earlier day, so it is never a test day.

**Fitted on past days vs measured on the test day:**

| quantity | source |
|---|---|
| target half-spread `h` (the median touch half-spread) → `kappa` | train day |
| `sigma` at the holding horizon | train day |
| `tau` (the queue model's mean holding time; the quoter's horizon) | train day |
| `gamma` (skew-target rule, from the train day's `h`, `sigma`, `tau` and cap) | train day |
| `A` (IntensityFill only; unused by queue fills) | train day |
| quote size and inventory cap, in shares | test day's opening mid: $20,000 and $200,000, as in the headline. This uses only the first mid of the day, known at the open, so the risk budget is set in dollars each morning. Its skew per share is the train day's. |
| tick size | test day (an exchange rule, known in advance) |
| fills, adverse selection, realized half-spread, PnL, holding time, the key conclusion | measured on the test day |
| tick group (large / small) | the test day's median spread, for grouping the report only, as in every other table |

The train day's parameters are read from its universe record
(`outputs/top50/<train>/<SYMBOL>.json`, `backtest.calibration` and
`backtest.tau`), written when that day ran. Nothing of the test day enters
them. Stocks are matched across days by their fixed-list name (renames
mapped as in the universe report).

**A stock with no saved calibration on the previous sample day** (excluded,
or failed a check that day). This rule was added 2026-12-14 at spec
approval, before any Stage 6 run:
- if it has ok results on earlier sample days, its out-of-sample parameters
  are the median of each parameter over those days. That stock-day is
  flagged "fallback: median of earlier days" and listed;
- if it has none, the stock-day is excluded from the out-of-sample
  comparison and listed with the reason. Its in-sample run is unaffected.

**Runs, per test stock-day** (headline settings: queue fills on order ids,
no signal, no toxicity):
1. **in-sample**: the headline, calibrated on the test day itself (Stage 3).
2. **out-of-sample (primary)**: the parameters of the previous sample day
   (the train day in the table), unchanged; or the fallback above.
3. **out-of-sample, expanding (pre-declared sensitivity)**: each parameter
   is the median over all earlier sample days with an ok result for the
   stock. On 2019-03-27 this equals run 2.

**Measured and reported, not gated:**
- **Per-day table:** test day, train day, gap, stock-days; the key
  conclusion's count out-of-sample against in-sample; mean realized
  half-spread (bps of price), adverse selection / effective half-spread and
  net PnL (bps of traded notional), each out-of-sample and in-sample; fills.
- **Staleness (the primary comparison): out-of-sample − in-sample on the
  same test day.** Per stock-day, paired block-bootstrap intervals (300 s
  blocks, 2000 replicates, seed 0). Across stock-days, cluster-bootstrap
  means over stocks, by tick group.
- **Train − test gap (docs/04):** the train day's in-sample metric minus the
  test day's out-of-sample metric, per stock. Reported only: it mixes the
  parameters' staleness with the change in market between the two days.
- **Parameter stability:** for each stock and each pair of consecutive
  sample days, the ratio later / earlier of `h` (in ticks), `sigma`, `tau`,
  `gamma` and `kappa`, with the share of pairs outside [0.5, 2] (docs/04's
  "lurches > 2×" flag), by tick group. `gamma` moves with the price level
  through the cap in shares, which is stated beside it.
- The expanding window's numbers, beside the primary's.

**Reading, fixed before it runs:** the report says out-of-sample
calibration changes the Stage 3 result only if out-of-sample − in-sample on
the same test day has a universe interval (all but the stress case) that
excludes 0 for adverse selection / effective half-spread, or for the
realized half-spread. If so, it says in which direction; otherwise it says
the result does not depend on calibrating on the day itself. The key
conclusion's out-of-sample count is reported next to the in-sample one.
Every direction is reported either way.

**Tests (docs/06):**
- `walk_forward_plan` never puts a test day, or a later day, in its own
  training set;
- corrupting the test day's data leaves its out-of-sample parameters
  unchanged (they come from earlier days only);
- a "walk-forward" whose train day is the test day itself reproduces the
  in-sample run exactly (the records → parameters path is faithful);
- `pool_params` and `parameter_ratios` on hand-made inputs.

**One command:** `scripts/walk_forward.py` runs every test day with
results, under the heavy lock, then aggregates (universe report, report.md).
The regression check runs after Stage 6, as after every stage.

### Phase 4 additions (pre-registered 2026-12-14, committed before any of their results)

Additions, in this order of work: Stage 7, the December 2025 block,
queue-priority-aware quoting, then Stage 8. **Decisions (2026-12-14,
before any run):** Stage 7, the December block and queue-priority quoting
were approved as written. The fee scenario was DROPPED: results are from
pure market making only. Stage 8 was approved with one change, decided
before any run on mechanical grounds: the ×2 widening applies only to
stocks whose median spread on the training day is at least 3 ticks
(component 3 below). Each is an option,
OFF by default, with its tests in the same change. After each one,
`scripts/regression_check.py` must show the Stage 3 results unchanged. No
profitability gate; nothing is tuned on the data it is judged on. The
Phase 4 write-up starts by 2026-12-17 whatever is unfinished, and anything
unfinished goes to future work. An RL maker is built only if all four are
done with time to spare.

#### Stage 7 PRIMARY SPEC: square-root-law and propagator unwind cost

**Why:** the headline charges a flat `terminal_impact_bps` (1 bp) on the
final inventory `|q_T|`. Stage 7 replaces that flat charge with two
standard impact models (Bouchaud–Bonart–Donier, chs. 12–13) and compares
them against it.

**Option:** `sim.unwind_cost: linear` (the default and the headline) |
`sqrt` | `propagator`. It changes only `terminal_liq_cost` in
`attribute`. Quotes, fills, gross PnL and the Harris split are unchanged,
so the Stage 3 conclusion cannot change by construction; only net PnL
can. Both models charge the half-spread `h` (the day's median touch
half-spread) for crossing, because the unwind takes liquidity. Their
inputs come from the same stock-day: the record, and the converted data.

- **`sqrt`:**
  `cost = |Q| * (h + (2/3) * Y * sigma_D * sqrt(|Q| / V_D) * mid_T)`.
  - `Q = q_T`.
  - `sigma_D = sigma * sqrt(23400) / mid_T`: the day's return volatility
    from the calibrated sigma at the holding horizon (flat signature).
  - `V_D` is the stock's regular-session executed volume on Nasdaq in our
    data, visible plus hidden. Nasdaq is a fraction of consolidated
    volume, so this overstates `|Q|/V_D`. The cost is then an upper bound
    for the given `Y`: with consolidated volume it would be smaller by
    sqrt(V_Nasdaq / V_consolidated).
  - 2/3 is the mean cost of a metaorder relative to its peak square-root
    impact.
  - `Y = 1` is the primary (the book reports `Y` of order 1). `Y = 0.5`
    and `Y = 2` are reported as sensitivity.
- **`propagator`:** the transient-impact model in trade time,
  `m_n = m_0 + sum_{k<n} G(n-k) eps_k + noise`. `eps` is each visible
  execution's aggressor sign, and `m` is the mid just before it.
  - **Calibration, per stock-day:**
    - Measure the sign autocorrelation `C(l)` and the response
      `R(l) = E[eps_n (m_{n+l} - m_n)]` for `l = 1..L`, with
      `L = min(1000, trades/20)`.
    - Solve `R(l) = sum_{0<k<=l} G(k) C(l-k) + sum_{k>0} [G(k+l) - G(k)] C(k)`
      for `G(1..L)` by least squares, with `G(k) = G(L)` for `k > L`.
  - **Unwind:**
    - `|Q|` goes out in child market orders of the day's median execution
      size, at 10% participation: one child every 10 market trades.
    - Child `i` costs `v_i * (h + sum_{j<i} G(10*(i-j)))`: only our own
      earlier children move the price, and the market's flow is assumed
      unaffected by ours.

**Measured and reported, not gated:**
- Per stock-day:
  - `|q_T|` as a share of `V_D`;
  - the unwind cost under `linear`, `sqrt` (`Y` = 0.5, 1, 2) and
    `propagator`.
- Across stock-days, by tick group:
  - mean Δ net PnL per traded notional (model − linear, bps), with
    cluster-bootstrap intervals over stocks;
  - the number of stock-days whose net PnL changes sign.
- The fitted `G` for AAPL and MSFT on 2019-07-30, as a figure.

**Reading, fixed now:** an unwind model matters for net PnL only if its
Δ net PnL per traded notional has an interval (all but the stress case)
that excludes 0. The report gives the direction and size either way, and
says that the Stage 3 conclusion is unaffected by construction.

**Data:** the 2019–20 top-50 days with results. The December 2025 days
too, once processed.

**Tests:**
- The `sqrt` cost on hand values, and zero cost at `q_T = 0`.
- The `G` fit recovers a known kernel from signs and mids simulated by the
  model, with long-memory signs, within tolerance.
- A constant `G` (permanent impact) gives the closed-form cost of `N`
  children.
- The default config leaves every attribution number unchanged.

**Interface:**
- `mm_engine/impact.py`, pure functions:
  - `sqrt_unwind_cost(q, mid, half_spread, sigma, volume, Y=1.0)`;
  - `sign_autocorrelation(eps, L)`;
  - `response_function(eps, mid_before, L)`;
  - `fit_propagator(R, C)`;
  - `propagator_unwind_cost(q, G, half_spread, child_size, participation=0.1)`.
- `attribute(...)` gains `terminal_liq_cost=None`: when given, it replaces
  the linear charge.
- `scripts/robustness/unwind.py` runs it per stock-day.

**Clarifications (2026-12-14, written down while building, before any
Stage 7 run):**
- **Trades.** A trade is one aggressor's market order: consecutive
  executions in the frame with the same timestamp and sign merge into one
  trade (a sweep). These are the frame's market-order rows: visible
  executions, plus hidden prints the loader signs by the quote rule.
  - `eps`: the trade's sign.
  - `m`: the mid at the start of its first execution.
  - The child size is the median trade size.
- **Volume.** `V_D` is the frame's market-order volume: the same rows.
  Hidden prints at the mid are unsigned, so they are not counted.
- **Too few trades.** The propagator is fitted only if `L ≥ 10` (at least
  200 trades). Otherwise that stock-day is listed as not fitted.
- **Inventory.** `|q_T|` is the universe record's open quantity at the
  end. The module checks that the record's linear charge equals
  `|q_T| * mid_T * terminal_impact_bps * 1e-4`.
- **Config.** `sim.unwind_cost` (default `linear`) and the settings
  `robustness.unwind` (`Y`, `participation`, `max_lag`, `trades_per_lag`,
  `min_lag`) are added. `scripts/run_backtest.py` honours `sim.unwind_cost`.

#### Fee scenario: DROPPED (2026-12-14, before any run)

The fee scenario was proposed as a reported main scenario and dropped by
decision before any run. Every result is from pure market making, with no
rebate or fee income. Fees appear only in the existing sensitivity on the
13-stock basket (`scripts/robustness/realism.py`): assumed maker rebates
on every fill and a taker fee on the exit, labelled assumptions. No config
option is added.

#### December 2025 recent-era block

**Days:** the 8 sample days 2025-12-08, 09, 10, 11, 12, 16, 17 and 18.
2025-11-28, a half-day session, is skipped.
- They are downloaded and verified one at a time: byte count, then
  `gzip -t`.
- Each download starts only if 10 GB stays free after it.
- No raw file is deleted without the user's OK, file by file.
- Processing starts only after Stage 7 is done. The block is whatever days
  are processed by the freeze, 2026-12-17. (Moved to the end of 2026-12-18
  on 2026-12-15, before any December result: see "December strategy
  tests: one multiple-testing correction" below.)

**Stocks:** the 2019 fixed top-50 list (`scripts/make_top50_configs.py`).
- A renamed stock is mapped to its new ticker (FB → META). Any other
  rename is mapped only if that day's own stock directory shows the same
  company.
- The ticker map (`universe.ticker_map`; `RENAMES`, `DAY_RENAMES` in
  `scripts/make_top50_configs.py`) is only for renames of the same
  security, on every day, 2019–20 included. A name that is gone, merged or
  acquired is excluded with its reason (WP after its acquisition).
- **VXX (user decision 2026-12-15, from the record, not from results):**
  - The list's VXX, picked by 2019-07-30 trades, is the Series B note. It
    traded as VXXB until it took the VXX ticker on 2019-05-02. The original
    VXX note matured on 2019-01-30 and is not in that day's stock directory.
  - So on 2019-03-27, VXXB is mapped to VXX (`ticker_map: {VXXB: VXX}`),
    converted from that day's raw file and run through the same checks.
  - On 2019-01-30, VXX is excluded with a note
    (`universe.exclusion_notes`). VXXB was not checked: the raw file was
    deleted before the mapping decision, and no stock-directory scan of that
    day exists. It is not re-downloaded.
  - The 2019–20 numbers that move are regenerated. The report shows old
    against new.
- **FISV (checked 2026-12-16, after the 2025-12-08 run, from the public
  record):** FISV in December 2025 is Fiserv, the list's 2019 FISV. Fiserv
  had moved to the NYSE as FI and moved back to the Nasdaq Global Select
  Market under FISV on 2025-11-11, with its CUSIP unchanged (Fiserv's
  2025-10-29 release and 8-K, Nasdaq Trader notice DTN2025-32, Fiserv's
  FY2025 10-K). The ticker is the same on every day, so no mapping is
  needed and it runs as listed.
- Names gone by then are excluded and listed with the reason (`RETIRED`).
- A split keeps the ticker and needs no mapping, because quote size and
  cap are set in dollars at the day's open. Splits are listed for
  reference.

**Checks:** the same export checks and depth audit as 2019, with a
1-cent tick at $1 and above.
- **Half-cent flag:** count displayed orders priced at $1 or above that
  are off the 1-cent grid. The Rule 612 half-penny increment was not in
  force (compliance moved to November 2026), so the expected count is 0.
  A flagged stock-day is excluded and listed.

**Runs:** the same universe run (OFF headline, plus the cheap subset with
the Stage 4–5 options) and Stage 7.
- Reported as a separate "Recent era (December 2025)" block, never pooled
  with 2019–20.
- **Labelling:** every result evaluated on December days only is labelled
  **"preliminary (N days)"** in the report, with N the number of December
  days it uses. That covers the block itself, Stage 6 within it,
  queue-priority quoting and Stage 8. The December data may be only one or
  two days by the freeze.

**Stage 5 on the block, a secondary summary (added after the 2025-12-08
results, user request of 2026-12-16):**
- The primary stays the pre-declared mean over stock-days of each
  stock-day's adverse selection / effective half-spread.
- Beside it, labelled "secondary, added after the results": the ratio
  of sums, Σ adverse selection / Σ effective half-spread over the group's
  stock-days. Both are in bps of price, each stock-day counts once, and
  runs are differenced with the same cluster bootstrap over stocks.
  Renamed stocks take their list names, as in the universe report.
- Also shown: the stock-day that moves the primary most, described only.
- On 2025-12-08 that stock-day is CGNX: under the skew its effective
  half-spread is close to 0.
- The secondary is not a test, not a pass rule and not in any family.
  It is in `scripts/robustness/stage5_secondary.py`.

**Stage 6 within the block:**
- Each December day after the first is a test day trained on the previous
  December day. The gaps are 1 to 4 trading days.
- The Stage 6 rules apply unchanged: parameters from records, the
  median-of-earlier-days fallback (December days only), sizing at the
  test day's open, the same comparisons and the same reading.
- It is reported as day-to-day persistence, next to the main block's
  month-apart result. No 2019–20 day trains a December day.

#### December strategy tests: one multiple-testing correction (pre-registered 2026-12-15, before any December result)

User decision of 2026-12-15, approved as proposed. It was committed before
any December result existed: the first December day, 2025-12-08, was
still downloading.

**Why.** Several strategies are judged on the December block alone, which
will be one to three days by the freeze. Each pass rule asks for a 95%
interval that excludes 0. With many such rules, some would pass by chance.
One correction is fixed now, for all of them together.

**The family:** every pre-declared December pass comparison of every
strategy evaluated by the freeze.
- Queue-priority quoting, two comparisons: (a) sticky − placebo of
  adverse selection / effective half-spread; (b) sticky − OFF of net PnL
  per traded notional.
- Stage 8, three comparisons: net PnL per traded notional in each group
  (ETFs, large-tick, small-tick). The stress case is reported apart and is
  not in the family.
- Each new strategy's primary comparisons, as its own spec declares them,
  if it runs by the freeze: the Stage 8 variants (OFI fair value; Hawkes
  and resilience stay-out), the taker on extreme imbalance,
  imbalance-timed cancels and new-level joining, and the cross-entropy
  policy-search maker.
- **Amendment (2026-12-16, user decision, before any Stage 9 code or
  run, and after the 2025-12-08 results of queue priority and Stage 8):**
  Stage 9's two comparisons, S9-a and S9-b, join the family, which grows
  from 19 to 21 if every member runs. A larger family only makes every
  correction stricter. The report states the amendment and its date.
- Not in the family: the descriptive readings (the December headline,
  Stage 6 within the block, Stage 7, Stage 8 step 1), tick-group
  breakdowns, variants, and everything reported beside a pass rule. A
  strategy that has not run by the freeze is not in the family.

**p-values:** one-sided, in the direction of the pass rule, from the same
bootstrap replicates that give the pass rule's interval: the cluster
bootstrap over stocks (2000 replicates, seed 0), or, for a group under
the ETF rule, its 300-s block replicates.
- p = (1 + replicates on the wrong side of 0) / 2001. A replicate exactly
  at 0 counts as the wrong side.
- Example: Stage 8's rule asks for a mean above 0, so its wrong side is
  ≤ 0. Queue-priority (a) asks for a reduction, so its wrong side is ≥ 0.

**Correction:** Benjamini–Hochberg at q = 0.05 over the whole family.
- It is computed once, at the freeze (the end of 2026-12-18), on the
  December days processed by then.
- A strategy passes after correction only if every condition of its pass
  rule survives: for queue priority both (a) and (b); for Stage 8, per
  group, its one comparison.

**Reporting.** Beside each raw interval and raw verdict, the report gives
the p-value, the BH-adjusted p-value and the verdict after correction.
- The raw verdicts and the pass rules do not change.
- One table lists the family size m and every member.

**The freeze** moves to the end of 2026-12-18 (user decision of
2026-12-15, before any December result). 2026-12-19 is write-up only.
Whatever has not run and been tested by the freeze stays future work.

**Code and tests.** `mm_engine.informedness.benjamini_hochberg` (the step-up
rule the informedness map uses), plus a one-sided replicate p-value and
BH-adjusted p-values. Tests:
- BH on hand-computed examples: step-up, ties, adjusted p-values monotone
  and at most 1;
- the one-sided p from replicates, with ties at 0 counted against;
- the direction taken from each pass rule.

#### Queue-priority-aware quoting (designed on 2019 only; evaluated ONLY on the December 2025 block)

**Why:** on a large-tick book a quote's value is mostly its place in the
queue. Re-posting a quote whenever its target moves by a tick throws that
place away.

**Option:** `sim.queue_priority: false` (OFF). It acts only on decision
steps, with tick rounding and the freeze on. On a decision step, take each
side with an unfilled resting order at `p_old`. Let `p_new` be the price
OFF would post there, after tick rounding and post-only and before the
inventory cap. **Keep** the resting order (post `p_old` again, so the
queue model keeps its time priority) if all three hold:
1. `p_new` is quoted;
2. `p_old` is at most ONE tick less aggressive than `p_new`, and never
   more aggressive (bid: `p_new - tick <= p_old <= p_new`; ask:
   `p_new <= p_old <= p_new + tick`);
3. `p_old` is still passive (bid < best ask, ask > best bid).

Otherwise post `p_new`, as now. The inventory cap applies afterwards, as
now.

A kept quote is never more aggressive than OFF's, so inventory control is
never weakened. The rule trades time at the touch for queue priority. Its
single parameter, one tick, is fixed here, before any run.

**Placebo, "same rule, no priority":** the same rule. But whenever it
keeps an order that OFF would have moved, the queue model re-enters that
order at the same price at the back of its level, with `ahead` equal to
the displayed size there. The prices come from the same rule; only the
priority differs.

**Design data (2019 only):**
- The 13-stock basket on 2019-07-30 runs OFF, sticky and placebo.
- These runs check the mechanics: PnL reconciles, the cap holds, a kept
  order's queue is the order-mode FIFO's, and the placebo re-enters at
  the back.
- They are reported as design data, not evidence.
- A bug they reveal is fixed and committed before any December 2025
  result.

**Evaluation:** only on the December 2025 block, on all its processed
stock-days. OFF, sticky and placebo use the same calibration and fills.

**Pass rule, fixed now (all but any stress case; cluster bootstrap over
stocks):** sticky PASSES only if both of these hold.
- (a) Sticky − placebo lowers adverse selection / effective half-spread,
  with an interval excluding 0: the priority itself improves the fills.
- (b) Sticky − OFF raises net PnL per traded notional (no fees), with an
  interval excluding 0: the strategy as a whole improves.

The other outcomes:
- (a) alone: "priority helps, but the strategy does not".
- (b) alone: "the strategy gains, but not from priority".
- Neither: "no evidence".

Also reported, by tick group:
- fills, realized half-spread, adverse selection / effective;
- the share of decisions where the rule kept an order, and the time at
  the touch;
- the inventory half-life and the share of steps at the cap.

If no December day is processed by the freeze, the strategy is reported
as built and checked on 2019 mechanics only, NOT evaluated, and stays in
future work.

**Implementation notes (2026-12-15, with the code, before any run):**
- Code: `simulator.keep_resting` (the three conditions), the `sim` options
  `queue_priority` and `queue_priority_placebo`, and
  `QueueCarryFill.requeue`; the runs are `scripts/robustness/queue_priority.py`
  (per day) and the December pass rule in `universe_report.py`.
- "An unfilled resting order" is the simulator's own bookkeeping: the side
  posted a price on the previous step and its order has size left
  (`track_open_orders`). The rule uses only what the maker knows at the
  decision: the pre-state touch and its own orders.
- It needs `tick_size`, the freeze and `latency` 0 (the headline), and
  raises otherwise: with latency the order resting when a decision lands
  can differ from the one the decision saw, which the rule does not
  define.
- The placebo's re-entry keeps the order's unfilled size. In order mode
  it counts as placed just before the step's first message, with `ahead`
  the displayed size at its price in the step's pre-state (0 if it
  improves on the touch); the run audits every re-entry.
- "The share of decisions where the rule kept an order" is kept sides
  where OFF would have moved / all decision sides (bid and ask counted
  separately). "Time at the touch" is the clock-time share, both sides
  averaged, with our quote at or inside the step's pre-state touch.
- Mechanics checks reported on the design data, beside the table: PnL
  reconciles, the cap holds, the queue model's priority anomalies per run,
  and the placebo re-entries found at the back. A kept order is an order
  re-posted at an unchanged price, the queue model's existing path, which
  `tests/test_fill_queue.py` checks against a FIFO exchange replay.
- The pass rule's differences are per stock-day (sticky − placebo of
  adverse / effective; sticky − OFF of net PnL per traded notional), the
  cluster bootstrap over stocks as elsewhere (2000 replicates, seed 0),
  all non-stress December stock-days, both tick groups together; by tick
  group beside it.

**Tests:**
- OFF is unchanged (default).
- With the rule on, a kept quote is never more aggressive than OFF's
  (property).
- On a hand-built queue, a one-tick move of the target keeps the order at
  its old price with its old `ahead`; a two-tick move re-posts it.
- The placebo posts the same prices with `ahead` reset to the level's
  size.
- PnL reconciles, and the cap holds.

#### Avellaneda–Stoikov paper additions (pre-registered 2026-12-14; after Stage 7, before the December processing)

Three checks taken from the paper itself. None needs the December data.
Each is an option, OFF by default, and the regression check runs after
each.

**AS-1. Paper replication: our engine in the paper's own world.**
- **World:** `dS = sigma dW` as the paper simulates it: a binomial step of
  `±sigma sqrt(dt)`, with `sigma = 2`, `S0 = 100`, `T = 1`, `dt = 0.005`
  (200 steps).
  - Each side fills one share with probability `lambda(delta) dt`, where
    `lambda(delta) = A exp(-k delta)`, `A = 140`, `k = 1.5`, and `delta` is
    the quote's distance from `S`.
  - No tick grid, no inventory cap, no terminal penalty. PnL is
    `cash + q_T S_T`.
- **Runs:** 1000 seeded paths (seeds 0–999), with the same paths for every
  strategy. `gamma = 0.1` is the primary; `gamma` = 0.01 and 1 are also
  run, as in the paper's Tables 2 and 3.
  - The paper's "inventory" strategy is our `ASQuoter` in `finite` mode
    with `horizon = T`.
  - The paper's "symmetric" strategy quotes the inventory strategy's
    AVERAGE spread over the period, constant, centred on `S` (the paper's
    definition).
  - Corrected 2026-12-14, before any AS run, after reading the paper's
    text: the spec first said 0.5 and "the same spread".
- **Engine options this needs** (OFF by default):
  - `fill.intensity_probability: poisson` (now: `1 - exp(-lambda dt)`) |
    `linear` (the paper's `min(1, lambda dt)`);
  - a generator of the paper's paths, `synth.as_paper_paths`.
- **Reported:** mean spread, mean and std of PnL, mean and std of the
  final inventory, and the inventory distribution, for each strategy and
  `gamma`, beside the paper's published tables. Source: *Quantitative
  Finance* 8(3), 2008, Tables 1–3, read from the journal PDF's text, not
  from memory. Average spread / profit / std(profit) / final q /
  std(final q):

  | `gamma` | strategy | spread | profit | std(profit) | final q | std(final q) |
  |---|---|---|---|---|---|---|
  | 0.1 | inventory | 1.49 | 65.0 | 6.6 | 0.08 | 2.9 |
  | 0.1 | symmetric | 1.49 | 68.4 | 12.7 | 0.26 | 8.4 |
  | 0.01 | inventory | 1.35 | 68.6 | 8.7 | 0.12 | 5.1 |
  | 0.01 | symmetric | 1.35 | 68.8 | 12.8 | 0.09 | 8.7 |
  | 1 | inventory | 3.02 | 31.4 | 5.0 | 0.02 | 1.7 |
  | 1 | symmetric | 3.02 | 44.0 | 11.0 | 0.00 | 5.1 |

  The paper's parameters and table captions, quoted from the journal
  PDF's text (added 2026-12-15 at the user's request, before any AS run).
  Text extraction loses the PDF's Greek glyphs and its "=" glyph, so those
  are restored in brackets; the dropped symbols are fixed by context.
  - Section 3.3, "Numerical simulations": "As far as our simulation is
    concerned, we chose the following parameters: s [=] 100, T [=] 1,
    [σ] [=] 2, d t [=] 0.005, q [=] 0, [γ] [=] 0.1, k [=] 1.5 and
    A [=] 140."
  - Table 1: "1000 simulations with [γ] [=] 0.1."
  - Table 2: "1000 simulations with [γ] [=] 0.01."
  - Table 3: "1000 simulations with [γ] [=] 1."
  - So `gamma = 0.1` is the paper's main example: its parameter list and
    Table 1. It is our primary. The paper's text calls 0.01 "close to risk
    neutral" and 1 "very risk averse" (Tables 2 and 3). Every run starts
    flat (`q = 0`), as the paper's does.

  The paper's procedure, from its text: each side fills one share with
  probability `lambda(delta) dt`, at `s ± delta`; then the mid moves by
  `±sigma sqrt(dt)`. Our quotes read the clock of the last step already
  seen, so `T - t` lags by at most one step (`dt = 0.005`), stated beside
  the result.
- **Match rule, fixed now:**
  - Mean PnL and mean final inventory match the paper if they lie within
    `3 * sqrt(2) * std / sqrt(1000)` of the paper's value: two independent
    1000-path estimates.
  - The standard deviations of PnL and inventory match if they are within
    10%.
  - A miss is reported, with what differs.
- **Then:** the report states explicitly which of the paper's assumptions
  fail on real data, each beside our Stage 3 universe numbers:
  - fills independent of the next price move, against our adverse
    selection and realized half-spread;
  - fill probability depending only on the distance from the mid, against
    true queue position (the queue model's fill rate against
    IntensityFill's);
  - continuous prices, against the tick grid (large-tick stocks pinned at
    half a tick);
  - one share per fill, against $20,000 quotes and partial fills;
  - a constant `sigma`, against the volatility signature.

**AS-2. Exact quotes with an inventory limit (Guéant–Lehalle–Fernandez-Tapia 2013).**
- **Solution:** the exact solution of the CARA problem with exponential
  intensity and inventory bounds `|q| <= Q` (in lots of `Delta` shares).
  - `v(t) = exp(-M (T - t)) v(T)`, with `v(T) = 1` (no terminal penalty).
  - `M` is tridiagonal: `M[q,q] = alpha q^2` and `M[q,q±1] = -eta`, where
    `alpha = (k/2) gamma sigma^2 Delta` (q in lots; corrected from `Delta^2`
    before any run, see the clarifications below) and
    `eta = A (1 + gamma Delta / k)^-(1 + k / (gamma Delta))`.
  - Bid distance:
    `delta_b(t,q) = (1/k) ln(v_q / v_{q+1}) + (1/(gamma Delta)) ln(1 + gamma Delta / k)`;
    the ask is symmetric with `v_{q-1}`.
  - There is no bid at `q = Q` and no ask at `q = -Q`.
  - The `T -> inf` (ergodic) quotes use the ground-state eigenvector of `M`
    in place of `v`.
- **Option:** `quoter.model: as_approx` (the default, our closed form) |
  `glft_exact`.
- **Comparison against our closed form** (the same `gamma`, `k`,
  `sigma`, `A`, `Delta` and limit), with inventory behaviour and PnL
  reported in separate tables:
  1. **The simulated world:** the AS-1 world with an inventory limit of
     `Q = 5` shares, `Delta = 1`, `gamma = 0.1`, finite horizon `T = 1`.
     - `Q = 5` is about twice the paper's inventory std at `gamma = 0.1`,
       so the limit binds sometimes.
     - Our closed form is `finite` mode with the same limit: a side is
       pulled at the limit.
     - 1000 paths.
     - Reported: the quote tables `delta_b(t, q)` and `delta_a(t, q)` at
       `t = 0` and `t = T/2`; mean and std of PnL; the inventory
       distribution and the share of steps at the limit.
  2. **The 13-stock basket (2019-07-30):** each stock's in-sample
     calibration (`gamma`, `kappa`, `sigma`, `A`).
     - `Delta = quote_size` and `Q = cap / quote_size = 10`.
     - The ergodic exact quotes against the headline (infinite mode).
     - Both are rounded passively onto the tick grid by the simulator,
       with queue fills in order mode.
     - Reported per stock:
       - the share of decisions where the posted (rounded) quotes differ;
       - fills, realized half-spread, adverse selection / effective, and
         net PnL per traded notional;
       - inventory std, half-life, share of steps at the cap, and `|q_T|`.
- **Reading, fixed now:** the exact quotes change the result on the
  basket if exact − approximation has a cluster-bootstrap interval over
  the 12 non-stress stocks that excludes 0. This is checked for net PnL
  per traded notional, and separately for inventory std. Otherwise our
  closed-form approximation is adequate for the purpose.

**AS-3. Finite horizon against our infinite mode (13-stock basket, 2019-07-30).**
- **Finite mode:** `T` is the session (23,400 s), and the remaining
  horizon is `T - t`.
  - `gamma_f` and `kappa_f` are calibrated so that at mid-session
    (`T - t = T/2`) the skew and half-spread equal the headline's:
    `gamma_f = gamma * tau / (T/2)`, and `kappa_f` is backed out from `h`
    at `T/2`.
  - So at mid-session finite equals infinite by construction. Earlier in
    the day the inventory skew is up to twice as strong; toward the close
    it fades to 0, and the half-spread narrows to
    `(1/gamma_f) ln(1 + gamma_f / kappa_f)`.
  - This uses the existing `quoter.mode: finite`, with
    `calibration.finite_reference: half_session` (OFF by default).
- **Runs:** infinite (the headline) and finite, with the same fills (queue
  order mode) and tick grid.
- **Reported per stock, by hour of the day:**
  - fills, realized half-spread, adverse selection / effective, net PnL
    per traded notional;
  - inventory std, `|q_T|` and its notional, the share of steps at the
    cap.
- **Reading, fixed now:** finite changes the result if finite − infinite
  has a cluster-bootstrap interval over the 12 non-stress stocks that
  excludes 0. This is checked for net PnL per traded notional, and
  separately for `|q_T|` notional. Otherwise our infinite mode loses
  nothing material.

**AS-2 / AS-3 clarifications, recorded 2026-12-15 before any AS-2 or AS-3 run:**
- **`alpha` carries `Delta`, not `Delta^2`.** With fills of `Delta`
  shares, the substitution that makes the HJB linear is
  `theta(t,q) = (Delta/k) ln v_n` (`q = n Delta`). The inventory penalty
  `(sigma^2/2) gamma q^2` times `k/Delta` gives `(k/2) gamma sigma^2 Delta n^2`.
  This is the form whose `T -> inf` limit is Guéant's (2017) asymptotic quote
  `((2q + Delta)/2) sqrt(gamma sigma^2 / (2 A Delta k) (1 + gamma Delta/k)^(1 + k/(gamma Delta)))`.
  It matters only on the basket, where `Delta = quote_size`; the simulated
  world has `Delta = 1`. Tested two ways: against a brute-force backward
  integration of the HJB in shares, with the sup over `delta` taken
  numerically and `Delta = 2`; and against Guéant's asymptotic slope at
  `Delta` = 1 and 4.
- **`A` per second.** The calibrated `A` is per `fill.dt` unit. On the
  event-time frames that is one event (`dt = 1`), while `sigma` is per
  sqrt(second). The exact model takes `A × fill.dt × (events − 1) / span`,
  the day's mean events per second (`glft.intensity_per_time_unit`). In the
  simulated world, `dt` is the step length, so `A = 140` is unchanged.
- **Inventory between lots.** Partial fills leave `q` off the lot grid.
  Each side's distance is then interpolated linearly in `q` between the
  neighbouring lots. A side is pulled past its last defined lot (the
  simulator's cap pulls it there too).
- **What the exact quoter does not take.** It applies no toxicity widening
  and no `min_half_spread` floor: the floor is 0.002, below half a tick.
  The signal shift is as in `ASQuoter`; it is OFF in these runs.
- **"Share of decisions where the posted quotes differ"** is measured on
  the same states, so the two runs' different inventory paths do not enter
  it. It takes the headline's path (the inventory entering each step, the
  pre-state book), counted at the decisions (steps where the clock
  advances). Both quoters are capped and rounded as the simulator does;
  pulled equals pulled.
- **Pooling inventory std** across stocks uses the std as a share of the
  cap: the cap is the same in dollars, but not in shares.
- **AS-3's `T`** is the frame's span (first to last event, about
  23,400 s on a full day). With it, `t_frac = 1/2` is mid-session exactly
  on the simulator's clock. Only the quoter changes: the intensity fill
  keeps the headline calibration, and its `kappa` does not enter queue
  fills.
- **AS-3's hours** run 9:30–10:30, … 15:30–16:00; the last is half an
  hour. Each hour's PnL is the equity change over it, marked to the mid,
  before exit cost (as the time-of-day windows).
- **Commands:** `scripts/as_paper.py` (AS-1, and AS-2 in the simulated
  world); `scripts/robustness/run_all.py --tests as_exact,as_finite` (the
  basket half of AS-2, and AS-3; 2019-07-30 config). Outputs go to
  `outputs/robustness/as_paper/`, `as_exact/` and `as_finite/`.

**Tests (AS-1 to AS-3):**
- `linear` intensity on hand values;
- the paper paths' step distribution;
- the GLFT solver against a brute-force ODE integration;
- its quotes symmetric in `q`, and no bid at `q = Q`;
- the ergodic quotes equal the `T -> inf` limit of the finite ones;
- the finite calibration giving the headline's quotes at `T/2` exactly;
- every option OFF reproduces the headline.

#### Informedness map: descriptive, no strategy (pre-registered 2026-12-15, before any run)

**What:** which market orders carry information in the 2019–20
universe. This is a description only: nothing is a strategy and nothing
is tuned. **No quoting rule may use any result here until that rule is
pre-registered and tested on held-out December 2025 data.**

**Data:**
- Every stock-day of the 2019–20 top-50 universe whose universe record is
  `ok`: the 7 days, plus 2020-01-30 once its pipeline has run. The
  stress stocks are reported separately.
- The converted LOBSTER files (`D:/mmdata/<date>`), 9:30–16:00: the frame
  from `lob.load_lobster` (`bin_events = 1`), and the message file for
  execution types and sizes.

**Market orders** use the Stage 7 definition (`impact.trades_from_frame`):
consecutive executions with the same timestamp and sign are merged into
one market order.
- Visible executions are signed by the side of the order they hit
  (exact). Hidden ones are signed by the quote rule, as the engine signs
  them; unsigned hidden executions (at the mid) are dropped.
- Also reported: the share of market-order volume from hidden executions.

**Markouts:**
- For an order at `t` with sign `s` (+1 buy), let `m0` be the pre-trade
  mid (the frame's pre-state at its first execution), and `m_h` the mid
  after every event up to `t + h` (the engine's markout convention).
- `markout_h = s (m_h - m0) / m0`, in bps, for `h` in {1, 5, 60} s. 60 s
  is the primary horizon (the engine's markout).
- An order whose `t + h` passes 16:00 is dropped at that horizon.

**Cuts** (each a separate table, by tick group: large-tick and small-tick,
with the stress stocks apart):
1. **Size:** notional at `m0`, in four buckets: < $2,000,
   $2,000–10,000, $10,000–50,000, and ≥ $50,000. A secondary line
   compares odd lots (< 100 shares) with the rest.
2. **Sweep:** whether the order's visible executed size is ≥ the
   pre-trade displayed depth at the touch on its side (it took the whole
   level, or more), or less.
3. **Time of day:** open (9:30–10:00), midday (10:00–15:30) and close
   (15:30–16:00).
4. **VPIN:** the Stage 4 tracker (`ToxicityEstimator`, window 50, warm-up
   1,000 values). Its percentile after every execution before the order,
   bucketed as < 50%, 50–90%, and ≥ 90% (Stage 4's trigger). Orders in
   the warm-up are reported, not compared.
5. **Index move:** the 5-s log mid change of the index input, ending
   strictly before `t`, signed by the order.
   - The input is Stage 8's: the mean of SPY and QQQ. SPY uses QQQ alone,
     QQQ uses SPY alone, and IWM uses the mean of both.
   - Buckets: with the order (`s × move > 0`), against it (< 0), none
     (= 0).

**Aggregation:**
- Per stock-day: the mean markout of the orders in each bucket, each
  order counting equally. A bucket needs at least 10 orders, or that
  stock-day's bucket is left out.
- Pooled per tick group: the mean over stock-days, each stock-day counting
  equally, so the most traded stocks do not dominate.
- Intervals: 95% cluster bootstrap resampling stocks with all their days
  (2000 reps, seed 0; `universe_report.cluster_bootstrap`).
- Volume-weighted means are reported beside, not read.

**Reading, fixed now:**
- In each cut and tick group, each bucket is compared with the cut's
  reference bucket: the smallest size, not swept, midday, VPIN < 50%, or
  no index move. The per-stock-day difference is pooled and
  cluster-bootstrapped.
- A bucket is **more informed** if the 60 s difference's interval lies
  above 0, and **less informed** if it lies below. The 1 s and 5 s
  differences are reported, not read.
- That is 10 comparisons per tick group, 20 in all, at the 95% level, so
  about one false positive is expected. The report says so and reads the
  pattern, not single cells.
- **Benjamini–Hochberg (added 2026-12-15 at the user's request, before any
  run):** alongside the raw intervals, the report marks which of the 20
  comparisons (60 s) survive a Benjamini–Hochberg correction at an FDR of
  5%, applied to all 20 together.
  - Each comparison's two-sided p-value comes from the same cluster
    bootstrap (the same resamples and seed):
    `p = min(1, 2 min((#{d* <= 0} + 1)/(B + 1), (#{d* >= 0} + 1)/(B + 1)))`
    with `B = 2000`.
  - The raw-interval reading above stays the pre-declared one; BH is
    reported beside it, and the summary says which comparisons pass both.
- The summary ranks the trade types by their 60 s markout per group.

**Per stock-day measures:**
- **Kyle's lambda:**
  - The OLS slope, with an intercept, of the 5-s log mid change (bps) on
    the 5-s signed market-order dollar volume (in $100,000).
  - Over non-overlapping 5-s intervals from 9:30, in bps per $100,000.
- **PIN** (Easley, Kiefer, O'Hara & Paperman 1996):
  - MLE with the stock-day's 26 fifteen-minute intervals as the periods.
    `B` and `S` are the counts of buyer- and seller-initiated market
    orders.
  - The Lin & Ke (2011) likelihood, maximized with L-BFGS-B from a fixed
    grid of starting values (deterministic). Bounds: `alpha` and `delta`
    in [0, 1]; `mu` and the two `eps` ≥ 0.
  - `PIN = alpha mu / (alpha mu + eps_b + eps_s)`.
  - Boundary solutions (`alpha` at 0 or 1) are counted and reported.
  - Caveat, stated with the result: intraday PIN with large counts is
    weakly identified, so it is descriptive only.
- **Correlation with our maker:**
  - The Spearman rank correlation across non-stress stock-days between
    lambda (and separately PIN) and the headline maker's adverse
    selection. That is the universe record's
    `backtest.queue.ours.adverse_selection` at 60 s, taken in bps of the
    open mid and, separately, as adverse / effective.
  - Pooled and per tick group, with cluster-bootstrap intervals over
    stocks.

**Command and outputs:**
- `scripts/informedness.py` writes `outputs/informedness/` (results.json,
  summary.md).
- It runs one stock-day at a time under the lock. It only reads data and
  records; no backtest is run.
- The pure functions are in `mm_engine/informedness.py`.
  `lob.kept_step_messages` maps each frame row to its message, which gives
  the visible/hidden type; it uses the same steps and drops as the frame.
- It runs after the A–S checks and before the December processing, or in
  gaps between heavy jobs.

**Tests:**
- The markout's sign and horizon on a hand-made frame.
- The sweep flag.
- Index alignment: only index events strictly before `t` (no look-ahead).
- The VPIN percentile equals the Stage 4 tracker's.
- The BH step-up rule on hand-made p-values, and the bootstrap p-value.
- Kyle's lambda recovers a planted slope.
- The PIN MLE recovers planted parameters on simulated counts.

#### Stage 8 PRIMARY SPEC: profitability attempt, pure market making (pre-registered 2026-12-14; designed on 2019–20 only; evaluated ONLY on the December 2025 block)

**Why:** Stages 3–5 show a plain maker loses to adverse selection. Stage 8
is one pre-declared attempt to make pure market making profitable. It has
no rebates and no fee income of any kind, three components fixed in
advance, and a pass rule judged on data not used to design it. It runs
after Stage 7, the December block and queue-priority
quoting. If time runs out it is reported as not evaluated, and it stays in
future work.

**Options** (all OFF by default; Stage 8 = all three ON together):
`sim.cross_asset: false`, `sim.selective: false`, `sim.widen_factor: 1.0`.
Tick rounding, post-only, the freeze, the inventory cap, the calibration
and the queue fills are as in the headline. The terminal unwind is the
headline's linear 1 bp. Stage 7's `sqrt` cost is reported beside it. Fees
are 0.

**1. Cross-asset fair value.**
- **Input:** at a decision, `x` is the log change of the ETF mid over the
  last `w = 5` s.
  - The mids are as of the decision's information time, no later (an
    as-of join on timestamps).
  - The ETF is the mean of SPY's and QQQ's changes. SPY uses QQQ's, and
    QQQ uses SPY's. Every other instrument, IWM included, uses the mean of
    SPY's and QQQ's 5-s log mid changes; IWM's own mid is never an input
    to its fair value.
- **Shift:** the reservation price (both quotes) moves by
  `beta_i * x * mid_i`.
- **beta_i:** the OLS slope, through 0, of the stock's log mid change over
  the next `H = 5` s on `x`. It is sampled on a 1-s clock from 10:00 to
  15:50 on the PREVIOUS sample day: never the test day. If a stock lacks
  that day, it takes the median of its earlier days; if it has none, it
  is excluded and listed.
- For the first December day the previous sample day is 2020-01-30, about
  6 years earlier. That is stated beside the result.
- `w`, `H` and the ETF choice are fixed here, not tuned.
- **Step 1, predictive power (reported FIRST, like Stage 5 step 1):**
  - At horizons 1, 5, 10, 30 and 60 s, report the stock's forward log
    change regressed on `x` (in-day slope), and the out-of-sample hit rate
    of `sign(beta_prior * x)` against the forward mid move, over decisions
    with `x != 0` and a move.
  - **Time-shifted placebo:** `x` taken 10 minutes earlier.
  - Data: the 2019–20 days (design data, with `beta` from the previous
    sample day) and the December 2025 days (evaluation).
  - Reading: the signal predicts out of sample if the hit rate's interval
    (cluster bootstrap over stocks) excludes 50% and exceeds the
    placebo's. Step 2 runs either way.

**2. Selective quoting.** The maker quotes only while both conditions hold;
otherwise both sides are pulled (it stays out) and any inventory is
carried.
- **(i) Spread:** the touch spread is at or above its median over the
  previous 5 minutes (1-s clock).
- **(ii) Volatility:** the realized volatility of the mid over the last
  60 s (root mean square of its 1-s changes) is at or below its median
  over the previous 30 minutes.

Both use only data before the decision. Before 10:10 there is too little
history, so the maker stays out (the same start for the placebo; see
below). The thresholds are fixed: the medians themselves. On a one-tick
book the spread condition is nearly always true, so there the volatility
condition does the selecting.

**3. Wider quotes.** For a stock whose median touch spread on the
TRAINING day (the day that gives its `beta`) is at least 3 ticks, the
calibrated half-spread `h` is multiplied by `widen_factor = 2`, before tick
rounding. The inventory skew `k` is unchanged.
- **Factor 1 (no widening) for every other stock and for the ETFs (SPY,
  QQQ, IWM).** The training day's spread is `2 * target_half_spread` from
  its record, in ticks.
- Reason (decided 2026-12-14, before any run, on mechanical grounds, not
  from any result): on a one-tick book `h` is half a tick, so any factor
  above 1 just moves the quote one tick behind the touch, where it leaves
  the queue at the touch. It does not quote a wider spread.
- Factor 2 is a round number, the same widening as the 2019 robustness run
  (kappa × 0.5), and not chosen by any result.

**Runs on each December 2025 stock-day** (same calibration and fills):
- the plain Stage 3 maker (OFF);
- Stage 8;
- **the time-shifted placebo:** Stage 8 with `x` AND both selection
  conditions taken from 10 minutes earlier, and the same widening. It
  quotes about as often, as wide, with a fair-value shift of the same
  size, but without timely information. It also stays out before 10:10.

**Groups, reported separately:**
- ETFs: SPY, QQQ, IWM;
- large-tick stocks;
- small-tick stocks;
- the stress case, if any, apart.

**PASS RULE, fixed now (per group, NO rebates or fees):** Stage 8 passes
in a group if the group's mean net PnL per traded notional (bps) is above
0 with a 95% interval that excludes 0.
- The mean is over stock-days with at least 30 fills. Stock-days with
  fewer are listed, and their PnL enters the ratio of sums reported
  beside the mean.
- The interval is a cluster bootstrap over stocks (2000 replicates,
  seed 0) for a group with 10 or more stocks.
- For the ETF group (3 stocks), resample 300-s blocks within each
  stock-day (2000 replicates, seed 0) and recompute the group mean.

**Reported beside the pass rule:**
- Stage 8 − OFF and Stage 8 − placebo on net PnL per traded notional,
  realized half-spread, adverse selection / effective half-spread and
  fills, with paired intervals;
- the share of time quoting;
- dollar PnL and maximum drawdown;
- the result with Stage 7's `sqrt` unwind.

If Stage 8 passes in a group but the placebo also has an interval above 0
there, the report says the profit does not come from the timing of the
signal or the conditions.

**Design data (2019–20 only):** the step 1 report above, plus OFF, Stage 8
and placebo on the 13-stock basket on 2019-07-30. These check the
mechanics: no look-ahead in `x` or the conditions, PnL reconciles, the
cap holds, stays out before 10:10. They are reported as design data, not
evidence. A bug they reveal is fixed and committed before any December
2025 result.

**Tests:**
- No look-ahead: changing ETF or stock data after a decision changes
  neither `x` nor the conditions at that decision.
- The as-of join on hand-made timestamps.
- `beta` on a simulated lead-lag pair recovers the true slope.
- The selection mask on hand-made spread and volatility paths.
- `widen_factor = 1`, with the other two OFF, reproduces OFF exactly.

**Implementation notes (2026-12-15, with the code, before any Stage 8 run):**
- Code: `mm_engine/cross_asset.py` (pure functions: the as-of join,
  `x`, `beta`, the 1-s conditions, the selection mask, the widening rule)
  and two optional inputs of `simulator.run`: `shift` (a per-step price
  added to both quotes of the decision made at that step, before tick
  rounding: the reservation price moves) and `active` (a per-step mask; a
  decision where it is False pulls both sides). The runner builds them
  per stock-day when `sim.cross_asset` / `sim.selective` are on; the
  widening is the simulator's existing per-step widening schedule at
  `widen_factor - 1` (the A-S half-spread times `1 + w`, so the calibrated
  `h` times the factor; `k` unchanged).
- **Information time:** the decision at step `t` sees the state at
  `time[t-1]`. Every input is read as of that time with `schema.mid_asof`
  (the book of the first row whose step happens after it).
- **`x`:** `log mid(T) - log mid(T - 5 s)` of each ETF, both as of their
  clock times. The shift is `beta_i * x * mid_i`, with `mid_i` the stock's
  mid at the decision; NaN `x` (no ETF quote yet) shifts nothing.
- **`beta`:** on the training day, the 1-s clock runs from 10:00:00 to
  15:50:00 inclusive; `x` at each second as above, `y = log mid(s + 5) -
  log mid(s)`. The training day is the previous sample day in date order
  over all sample days (2019–20, then December), so 2020-01-30 trains
  2025-12-08. Without that day, the median of the stock's betas on its
  earlier days.
- **The conditions:** a 1-s clock of the stock's touch spread and mid, as
  of each whole second from the first. At second `k`: the spread's median
  over seconds `k-299..k`; `rv_k` = the root mean square of the 60 1-s mid
  changes ending at `k`; its median over `rv_{k-1799..k}`. A decision at
  time `T` reads them at the last whole second `<= T` and compares the
  touch spread in effect at `T` with that median. A condition with too
  little history (a NaN median) keeps the maker out. Before 10:10 by `T`
  it stays out.
- **The placebo:** `x`, the spread and both conditions read at `T - 600 s`
  instead of `T`; the same widening; it also stays out while `T` is before
  10:10.
- **Step 1, "decisions":** the steps of the day where the clock advances
  (one decision per new timestamp, as in the simulator), with `T` from
  10:10 to 15:50. Forward moves are `log mid(T + h) - log mid(T)`. The
  in-day slope is through 0, like `beta`. The hit rate is per stock-day
  over decisions with `x != 0`, a finite non-zero `beta_prior` and a
  non-zero forward move; groups pool stock-days by the cluster bootstrap
  over stocks (2000 replicates, seed 0).
- **Step 1 reading:** at `h = 5 s`, beta's own horizon (the other
  horizons are reported beside it). "Exceeds the placebo's" means the
  per-stock-day difference hit − placebo hit has an interval above 0.
- **The runner:** `scripts/robustness/stage8.py`. `--day-pass` writes a
  day's beta table (each stock on its own data, for use as a training
  day) and step 1; days run in date order. The default mode runs OFF,
  Stage 8 and the placebo per stock with the headline's calibration
  (in-sample, as in the headline); `--pool` applies the pass rule.
- **A group with fewer than 10 stocks** (the ETFs, and any other) uses the
  ETF rule: each stock-day's 300-s block replicates of its net PnL per
  traded notional (2000, seed 0), averaged over the group's stock-days
  with at least 30 fills, replicate by replicate.
- **Mechanics checks reported with every run:** PnL reconciles, the cap
  holds, and Stage 8 and the placebo hold no quote and take no fill on any
  step stamped at or before 10:10.
- The placebo's inputs are the strategy's inputs shifted by 600 s.
- PnL reconciles, and the cap holds.

#### Stage 8a: order-flow imbalance (OFI) as the fair value (pre-registered 2026-12-15, before any run; designed on 2019–20 only; evaluated ONLY on the December 2025 block)

**Why:** Stage 8's fair value comes from another instrument (SPY/QQQ). A
stock's own order flow at the touch is the other standard short-horizon
predictor. Cont, Kukanov and Stoikov (2014) find that the mid's change over
a short interval is roughly linear in the order-flow imbalance at the best
quotes over that interval, divided by the touch depth. Stage 8a asks
whether that imbalance, taken over the last 5 s and acted on through the
reservation price, makes Stage 8's maker profitable. It is item 1a of the
pre-submission plan (2026-12-15). Everything except the fair-value input
is Stage 8 unchanged.

**Option** (OFF by default): `sim.fair_value: etf` is Stage 8's default
input. `ofi` replaces it with the OFI input (the primary). `etf+ofi` uses
both (a variant, reported only). It is read only when `sim.cross_asset`
is on. Selective quoting, the widening rule, calibration, fills, the
linear 1 bp unwind and zero fees are Stage 8's.

**OFI (level 1, Cont–Kukanov–Stoikov 2014).**
- For two consecutive book states, n − 1 → n (consecutive rows of the
  frame; row t is the book before step t), with best bid b, best ask a and
  touch sizes qb, qa:
  `e_n = 1{b_n >= b_{n-1}} qb_n - 1{b_n <= b_{n-1}} qb_{n-1} - 1{a_n <= a_{n-1}} qa_n + 1{a_n >= a_{n-1}} qa_{n-1}`.
  `e_n = 0` if either state has an empty side or a crossed or locked touch.
- The cumulative OFI `C(T)` is the sum of `e_n` over the book states up to
  clock T. That state is the row `schema.mid_asof` uses at T: the first
  row whose step happens after T.
- **Input:** `x(T) = (C(T) - C(T - 5 s)) / D(T)`.
  - `D(T)` is the median touch depth, `(qb + qa) / 2`, over the previous
    300 s on the 1-s clock, as of each whole second. This is the same
    clock and window as Stage 8's spread condition.
  - If `D(T)` is NaN or 0, `x` is NaN and shifts nothing.
  - The 5-s window and the 300-s depth window are fixed here, not tuned:
    5 s is Stage 8's `w`, and 300 s its spread window.
- **Shift:** the reservation price (both quotes) moves by
  `beta_i * x * mid_i`, Stage 8's form.
- **beta_i:** Stage 8's estimator unchanged, applied to the OFI input. It
  is the OLS slope, through 0, of `log mid(s + 5) - log mid(s)` on
  `x(s)`, on the 1-s clock from 10:00:00 to 15:50:00 of the previous
  sample day. If that day is missing, it is the median of the stock's
  earlier days; with none, the stock is excluded and listed.
  - 2020-01-30 trains 2025-12-08, about six years earlier. That is stated
    beside the result.
  - The sign of beta is whatever the training day gives. If the lagged
    imbalance reverts, the shift leans against it.
- **ETFs** use their own OFI, like every other stock.
- **The `etf+ofi` variant:** `(beta_etf * x_etf + beta_ofi * x_ofi) * mid`,
  with the two betas from one two-regressor OLS through 0 on the same
  clock and training day.

**Step 1, predictive power (reported first, like Stage 8 step 1).**
- At horizons 1, 5, 10, 30 and 60 s:
  - the in-day slope of the forward log mid change on `x`;
  - the out-of-sample hit rate of `sign(beta_prior * x)` against the
    forward mid move, over decisions from 10:10 to 15:50 with `x != 0`, a
    finite non-zero `beta_prior` and a non-zero move.
- The placebo is `x` taken 10 minutes earlier. There is a cluster
  bootstrap over stocks (2000 replicates, seed 0).
- Reading, at `h = 5 s`: the signal predicts out of sample if the hit
  rate's interval excludes 50% and the per-stock-day difference hit −
  placebo hit has an interval above 0. Step 2 runs either way.
- Data: the 2019–20 days as design data (each day's beta from the
  previous sample day), and the December days as the evaluation.

**Runs on each December 2025 stock-day** (same calibration and fills as
OFF and Stage 8):
- Stage 8a (`sim.fair_value: ofi`);
- **its time-shifted placebo:** Stage 8a with `x` and both selection
  conditions taken 10 minutes earlier, and the same widening. It stays
  out before 10:10.
- The `etf+ofi` variant (reported only).
- OFF and Stage 8 come from Stage 8's runs on the same stock-days.

**Groups:** ETFs (SPY, QQQ, IWM), large-tick, small-tick; the stress
case apart. These are Stage 8's groups.

**PASS RULE, fixed now (per group, no rebates or fees): Stage 8's rule
unchanged.** Stage 8a passes in a group if the group's mean net PnL per
traded notional (bps) is above 0 with a 95% interval that excludes 0.
- The mean is over stock-days with at least 30 fills.
- The interval is the cluster bootstrap over stocks (2000 replicates,
  seed 0), or Stage 8's ETF rule for a group with fewer than 10 stocks.
- **Multiple testing:** these three group comparisons join the December
  family (one Benjamini–Hochberg at q = 0.05 at the freeze, pre-registered
  above). The `etf+ofi` variant is not in the family.

**Reported beside the pass rule:**
- Stage 8a − placebo, Stage 8a − Stage 8 and Stage 8a − OFF, each on:
  - net PnL per traded notional;
  - the realized half-spread;
  - adverse selection / effective half-spread;
  - fills, with paired intervals.
- The share of time quoting, dollar PnL and maximum drawdown, and the
  result with Stage 7's `sqrt` unwind.
- If Stage 8a passes in a group but its placebo also has an interval
  above 0 there, the report says the profit does not come from the
  timing of the signal.

**Design data (2019–20 only):**
- step 1 on the eight 2019–20 days;
- OFF, Stage 8a and its placebo on the 13-stock basket on 2019-07-30.

These check the mechanics:
- no look-ahead in `x`;
- PnL reconciles and the cap holds;
- it stays out before 10:10.

They are reported as design data, not evidence. A bug they reveal is fixed
and committed before any December result of Stage 8a.

**Tests:**
- `e_n` on hand-made book pairs, one per case: bid up, bid unchanged with
  a size change, bid down, the same three for the ask, and an invalid
  book.
- `C(T)` and `x(T)` on a hand-made frame, including events that share a
  timestamp.
- No look-ahead: changing the book after T changes neither `x(T)` nor
  `D(T)`.
- beta recovers the true slope on a simulated pair.
- `sim.fair_value: etf` reproduces Stage 8 exactly, and with
  `sim.cross_asset` off the option changes nothing (OFF exactly).
- PnL reconciles, and the cap holds.

**Code:** `mm_engine/ofi.py` (pure functions: `e_n`, the cumulative OFI,
the as-of input `x`, the rolling depth), and the input switch in the
Stage 8 runner (`scripts/robustness/stage8.py`). The simulator is
unchanged: the OFI input arrives through Stage 8's existing `shift`.

**Implementation notes (2026-12-16, with the code, before any Stage 8a
run):**
- The switch is a separate runner, `scripts/robustness/stage8a.py`, that
  imports Stage 8's runner and does not change it. The queued December
  Stage 8 runs therefore execute an unchanged file. It reuses Stage 8's
  mask, widening, evaluation, pass rule and step-1 pooling.
- `sim.fair_value` is in `config.yaml.example`. The per-day configs gain
  it at their next regeneration; their default `etf` is Stage 8's input.
  They are not regenerated while runs read them.
- Stage 8a's runs are Stage 8a, its placebo and the `etf+ofi` variant.
  OFF and Stage 8 are read from Stage 8's runs on the same stock-days and
  joined by date and stock.
- The training day's spread in ticks, for the widening rule, is computed
  in the Stage 8a day pass exactly as in Stage 8's (twice the calibrated
  half-spread, in ticks).
- The pool also writes each group's one-sided p-value for the December
  family. It comes from the replicates that give the pass rule's interval:
  `pass_rule_p`, with `multiple_testing.cluster_replicates`, or the ETF
  rule's averaged block replicates.

#### Stage 8b: stay out when order flow is self-exciting or the book is shocked (pre-registered 2026-12-16, before any run; designed on 2019–20 only; evaluated ONLY on the December 2025 block)

**Why:** A maker's worst fills come in bursts. Market orders trigger more
market orders, and a shock that empties the touch takes time to refill.
Stage 8b asks whether staying out at those moments makes Stage 8's maker
profitable. It uses two standard descriptions of those states: the
branching ratio of a Hawkes process fitted to market-order arrivals, and
the book's recovery after a spread or depth shock. It is item 1b of the
pre-submission plan (2026-12-15). Stage 8b is Stage 8 plus the two
stay-out conditions below, so it stays out whenever Stage 8 does and
also when either condition triggers. Everything else is Stage 8's: the
SPY/QQQ fair value, selective quoting, the widening, calibration, fills,
the linear 1 bp unwind and zero fees.

**Option** (OFF by default): `sim.stay_out: none`. `both` is Stage 8b
(the primary). `hawkes` and `shock` use one condition each (variants,
reported only). It is read only when `sim.selective` is on.

**Condition 1, self-exciting order flow (Hawkes branching ratio).**
- **Events:** the distinct timestamps of the steps with market-order
  volume (`mo_buy_vol + mo_sell_vol > 0`), both sides pooled.
- **Model:** a univariate Hawkes process with an exponential kernel,
  `lambda(t) = mu + sum over t_i < t of alpha * beta * exp(-beta (t - t_i))`.
  The branching ratio is `alpha`, the expected number of events each event
  triggers (0 ≤ alpha < 1).
- **Fit:** maximum likelihood on the events in the last 300 s, `(T - 300,
  T]`, at every whole minute T of the day from 9:35.
  - Events before the window are ignored.
  - The fit uses the exact log-likelihood with the usual recursion, and
    starts from a fixed grid of three points.
  - The bounds are mu > 0, 0 ≤ alpha ≤ 0.999 and 0.01 ≤ beta ≤ 1000 per
    second.
  - A window with fewer than 50 events, or a fit that does not converge,
    gives NaN.
- **Trigger:** at a decision at time T, read the latest fit at a whole
  minute ≤ T. Stay out if its alpha is at or above the 90th percentile
  of all that day's fits up to and including it.
  - At least 30 earlier finite fits are needed.
  - A NaN fit never triggers and does not enter the percentile.
  - This is Stage 4's "top 10% of the day so far" form. The 300 s, the
    minute, the 90th percentile and the 30 fits are fixed here, not tuned.

**Condition 2, a book shock and its recovery (resilience).**
- **Shock:** on the 1-s clock, at whole second k, either of these holds:
  - the touch spread is at least 2 × its median over seconds k−300..k−1;
  - the touch depth `(qb + qa) / 2` is at most 0.5 × its median over the
    same seconds.
  These are Stage 8's spread window and Stage 8a's depth. A second with
  an empty side counts as a shock.
- **Trigger:** at a decision at time T, stay out if a shock held at any
  whole second in `[T - 30 s, T]`. So the maker waits 30 s after the last
  shocked second for the book to recover.
- 2 ×, 0.5 × and 30 s are round numbers fixed here, not tuned. On a
  one-tick book, a spread of two ticks or more is a shock.

**No look-ahead:** both conditions use only data at or before T: events
up to T, and the 1-s clock as of whole seconds ≤ T.

**Runs on each December 2025 stock-day** (same calibration and fills):
- Stage 8b (`sim.stay_out: both`);
- **its time-shifted placebo:** Stage 8b with every input taken 10
  minutes earlier: `x`, Stage 8's two conditions and both stay-out
  conditions. It has the same widening and also stays out before 10:10.
- The variants `hawkes` and `shock` (reported only).
- OFF and Stage 8 come from Stage 8's runs on the same stock-days.

**Groups:** Stage 8's groups (ETFs, large-tick, small-tick; the stress
case apart).

**PASS RULE, fixed now (per group, no rebates or fees): Stage 8's rule
unchanged.**
- Stage 8b passes in a group if the group's mean net PnL per traded
  notional (bps) is above 0 with a 95% interval that excludes 0.
- The mean is over stock-days with at least 30 fills, with the cluster
  bootstrap over stocks or Stage 8's ETF rule.
- These three group comparisons join the December Benjamini–Hochberg
  family. The two variants are not in it.

**Reported beside the pass rule:**
- Stage 8b − placebo, Stage 8b − Stage 8 and Stage 8b − OFF, each on net
  PnL per traded notional, the realized half-spread, adverse selection /
  effective half-spread and fills, with paired intervals.
- The share of time quoting, and the share of decisions each condition
  keeps the maker out.
- The distribution of the fitted branching ratio per stock-day (median,
  10th and 90th percentiles; the share of fits that are NaN).
- Dollar PnL and maximum drawdown, and the result with Stage 7's `sqrt`
  unwind.
- If Stage 8b passes in a group but its placebo also has an interval
  above 0 there, the report says the profit does not come from the timing
  of the conditions.

**Design data (2019–20 only):** OFF, Stage 8b and its placebo on the
13-stock basket on 2019-07-30, with the branching-ratio distribution and
the stay-out shares. These check the mechanics:
- no look-ahead in either condition;
- PnL reconciles and the cap holds;
- it stays out before 10:10.

They are reported as design data, not evidence. A bug they reveal is fixed
and committed before any December result of Stage 8b.

**Tests:**
- **Hawkes:**
  - the log-likelihood equals a direct double-sum computation on a small
    hand-made sample;
  - on a long simulated path (Ogata thinning, seeded) with a known
    `(mu, alpha, beta)`, the fit recovers `alpha` to within 0.05;
  - a Poisson path gives an alpha near 0;
  - a window with fewer than 50 events gives NaN.
- **The trigger:** on hand-made fit sequences: the 90th percentile of the
  day so far, the 30-fit minimum, NaN handling, and reading the latest
  fit at a whole minute ≤ T.
- **The shock:** on hand-made 1-s paths: the 2 × and 0.5 × thresholds,
  the trailing 300-s median excluding the current second, the 30-s wait,
  and an empty side.
- **No look-ahead:** changing events or the book after T changes neither
  condition at T.
- `sim.stay_out: none` reproduces Stage 8 exactly.
- PnL reconciles, and the cap holds.

**Code:** `mm_engine/hawkes.py` (the log-likelihood, the fit and Ogata
simulation for the tests) and `mm_engine/stay_out.py` (rolling fits, the
trigger, the shock condition and the mask), written from scratch. There is
a separate runner, `scripts/robustness/stage8b.py`, that imports Stage 8's
and Stage 8a's runners unchanged. The simulator is unchanged: the extra
conditions are combined with Stage 8's `active` mask.

**Implementation notes (2026-12-16, with the code, before any Stage 8b
run):**
- The two conditions are built once per stock-day (`stay_out.StayOut`)
  and read at the decision times: at `T` for Stage 8b and the variants,
  and at `T - 600 s` for the placebo.
- Stage 8b's `active` is Stage 8's `active` (lagged with it in the
  placebo) AND NOT the conditions.
- The shift, the widening, beta and the training day are Stage 8's
  (`stage8.prior`, `stage8.inputs`).
- The log-likelihood's excitation sum is vectorized in segments where
  `beta * dt < 500`, so `exp` cannot overflow, and checked against the
  direct double sum.
- A fit takes about 0.13 s on a 300-s window of about 1,500 events (a
  synthetic timing), about 50 s for a busy stock-day's 386 fits. Each
  stock-day records its build time.
- The "share each condition keeps out" is measured among the decisions
  where Stage 8 quotes.
- The pool is Stage 8a's generic pool (`stage8a.pool` with Stage 8b's
  names). It writes each group's one-sided p for the December family.

#### Taker on extreme imbalance: a separate strategy, not market making (pre-registered 2026-12-16, before any run; designed on 2019–20 only; evaluated ONLY on the December 2025 block)

**Why:** Stage 5 shows the touch imbalance predicts the next mid change
(60.6% of steps), yet a maker cannot profit from it from the queue.
VisualHFT's R-002 finds that a taker who crosses on every reading pays
more than the reading predicts. This test asks whether a taker who
crosses only at extreme readings, paying the full spread both ways, makes
money. It is item 2 of the pre-submission plan (2026-12-15). It is a
separate strategy. It never quotes, and it uses neither the simulator nor
the queue model.

**Signal:** the touch imbalance `I = (qb - qa) / (qb + qa)` of the book in
effect at the decision time (`schema.mid_asof`'s row). A book with an
empty side, or a locked or crossed touch, gives no signal.

**Decisions:** every distinct timestamp `u` of the stock-day from 10:10
to 15:50. This is Stage 8 step 1's window, so the placebo has 10 minutes
of history.

**Trades** (one position at a time, fixed in advance):
- **Entry:** when flat at decision `u` and `|I(u)| >= 0.8`, buy at the
  best ask in effect at `u` if `I > 0`, or sell at the best bid if
  `I < 0`. Execution is at `u`'s touch with zero latency, the best case
  for the taker, as in the headline.
- **Size:** $20,000 at the decision's mid (the maker's quote size),
  rounded down to whole shares, and capped at the displayed size on the
  touch side that is taken. The frame is level 1, so the taker never
  walks the book.
- **Exit:** 5 s later (Stage 8's horizon). It crosses back at the touch
  in effect at `u + 5 s`: sell at the bid, or buy at the ask. The
  position is the same size, with no cap at the exit; that is a
  limitation, stated. If `u + 5 s` is past the frame's last step, there
  is no entry.
- The next entry can come at the first decision after the exit.
- **Costs:** the full spread, both ways, as above. No rebates. No fees: a
  typical taker fee of about 0.3 cents a share would make the result
  worse, so the test favors the taker.
- 0.8, $20,000 and 5 s are fixed here, not tuned.

**Placebo:** the same taker, but the entry decision and its direction
come from `I(u - 600 s)`, the reading 10 minutes earlier. The execution
prices are `u`'s and `u + 5 s`'s, as for the strategy.

**A variant (reported only):** exit at the first mid change after the
entry, or at 5 s if the mid has not changed by then.

**Per stock-day:**
- the number of round trips;
- net PnL per traded notional, in bps of the entry notional (a ratio of
  sums within the stock-day);
- its two parts: the mid's move in the trade's direction, and the
  half-spreads paid at entry and exit;
- the hit rate (share of round trips where the mid moved the trade's
  way).

**Groups:** large-tick and small-tick (the ETFs by their tick type); the
stress case apart.

**PASS RULE, fixed now (per group, no rebates or fees):** the taker passes
in a group if the group's mean net PnL per traded notional is above 0
with a 95% interval that excludes 0.
- The mean is over stock-days with at least 30 round trips.
- The interval is the cluster bootstrap over stocks (2000 replicates,
  seed 0).
- **Multiple testing:** these two group comparisons join the December
  Benjamini–Hochberg family. The variant is not in it.

**Reported beside the pass rule:**
- taker − placebo, paired per stock-day, on net PnL per traded notional,
  the mid move, the spread paid and round trips;
- the hit rates;
- dollar PnL.
- If the taker passes in a group but its placebo also has an interval
  above 0 there, the report says the profit does not come from the
  timing of the signal.

**Design data (2019–20 only):** the taker and its placebo on the 13-stock
basket on 2019-07-30. These check the mechanics: no look-ahead, one
position at a time, entries only in the window, and PnL that equals the
sum of its parts. They are reported as design data, not evidence. A bug
they reveal is fixed and committed before any December result.

**Tests:**
- the imbalance and the invalid books;
- on a hand-made frame: entries only at `|I| >= 0.8` in the window, the
  direction, prices from the state in effect at `u` and `u + 5 s` (with
  events sharing a timestamp), the size and its cap, one position at a
  time, and no entry whose exit is past the last step;
- PnL equals the mid move minus the half-spreads;
- no look-ahead: changing the book after `u` does not change the
  decision at `u`;
- the placebo reads `I(u - 600 s)`;
- the variant's exit at the first mid change.

**Code:** `mm_engine/taker.py` (pure functions) and
`scripts/robustness/taker.py`. Nothing in the market-making engine
changes.

#### Imbalance-timed cancels and joining newly formed levels (pre-registered 2026-12-16, before any run; designed on 2019–20 only; evaluated ONLY on the December 2025 block)

**Why:** two passive uses of the book that Stage 5 left open. Our own
exploratory data do not support either one; that evidence is stated here
before any run.
- **(4a) Imbalance-timed cancels.** Pull the quote on the side the touch
  imbalance leans against, and re-post when it eases. Stage 5b would have
  tested this; it was dropped. The Stage 5 diagnostic's exploratory
  tables found that a front-of-queue fill on a large-tick stock was not
  more adversely selected when the book leaned against our side at the
  last decision (OFF: +3.55 bps against, +3.78 bps not).
- **(4b) Joining newly formed levels.** When a new best price forms on a
  side, join it at once, near the front of its queue. The same
  exploratory tables found that orders placed alone on a new or empty
  level filled worse than orders joining an existing queue: back − front
  at placement −1.03 bps [−1.73, −0.29] in OFF, across all but the
  stress case.

This is item 4 of the pre-submission plan (2026-12-15). Both tests start
from the headline maker (OFF) with its calibration and queue fills.

**Engine options** (both OFF by default; `simulator.run` arguments the
runner builds, like Stage 8's):
- `active` also accepts a per-side `(len(df), 2)` mask. A decision where
  a side's entry is False pulls that side only. The `(len(df),)` form is
  unchanged.
- `join`: an optional per-side `(len(df), 2)` bool array. At a decision
  where a side's entry is True, that side is quoted at the touch price
  of the decision's pre-state (row t's best bid or best ask), but only if
  OFF's own quote for that side is at most one tick less aggressive than
  it and is still quoted. It is never more than one tick more aggressive
  than OFF's quote. The inventory cap applies after it.
  - It needs `tick_size`, `freeze_within_timestamp` and latency 0, and it
    is refused together with `queue_priority`.

**(4a) Cancels** (`sim.imbalance_cancel`, OFF by default).
- At each decision, `I = (qb - qa) / (qb + qa)` of the decision's
  pre-state (row t, seen at `time[t-1]`).
  - If `I >= 0.8`, pull the ask: buyers are heavy and the price is likely
    to rise through it.
  - If `I <= -0.8`, pull the bid.
  - Otherwise both sides are quoted as OFF.
  - A pulled side re-posts at the next decision where the condition no
    longer holds, at the back of its level, as any new order.
  - 0.8 is the taker's threshold, fixed here, not tuned. An invalid book
    pulls nothing.
- **Placebo:** the same rule with `I` read 10 minutes earlier (as of
  `time[t-1] - 600 s`).
- **PASS RULE** (fixed now; all but the stress case; cluster bootstrap
  over stocks): cancels PASS only if both of these hold.
  - (a) cancel − placebo lowers adverse selection / effective half-spread,
    with an interval excluding 0.
  - (b) cancel − OFF raises net PnL per traded notional (no fees), with an
    interval excluding 0.

**(4b) Joining new levels** (`sim.join_new_levels`, OFF by default).
- A level is new on the bid at decision t if row t's best bid is above
  the best bid of the previous decision's pre-state. It is new on the ask
  if row t's best ask is below that state's best ask. It is the price
  someone has just improved to.
- `join` is True on that side at that decision. Joining keeps OFF's other
  side as it is.
- **Placebo, a random-timing control** (Stage 4's form, seeded, seed 0):
  - The same number of join flags per side, placed at decisions drawn at
    random among those where that side's level is not new.
  - The order joins the existing touch, so only "the level is new"
    differs.
- **PASS RULE** (fixed now; all but the stress case; cluster bootstrap
  over stocks): joining PASSES only if both of these hold.
  - (a) join − placebo lowers adverse selection / effective half-spread,
    with an interval excluding 0.
  - (b) join − OFF raises net PnL per traded notional, with an interval
    excluding 0.

**Multiple testing:** the four conditions, (a) and (b) for each test,
join the December Benjamini–Hochberg family.

**Runs on each December 2025 stock-day:** OFF, cancel, cancel placebo,
join and join placebo, with the same calibration and fills.

**Reported beside each pass rule, by tick group:**
- the differences on the realized half-spread, adverse selection /
  effective half-spread, net PnL per traded notional and fills;
- the share of decisions with a side pulled (4a);
- the number of joins actually made: the flag set and OFF's quote within
  a tick (4b);
- the share of fills at the front of the queue, if the queue position is
  recorded.

**Design data (2019–20 only):** the five runs on the 13-stock basket on
2019-07-30. These check the mechanics:
- PnL reconciles and the cap holds;
- a pulled side holds no order;
- a join never sits more than one tick from OFF's quote;
- the placebo flags never fall on a new level.

They are reported as design data, not evidence.

**Regression check:** with both options off, `scripts/regression_check.py`
reproduces Stage 3 exactly.

**Tests:**
- **Engine:**
  - a `(n, 2)` mask pulls only its side; the `(n,)` form behaves as
    before;
  - `join` moves a side to the touch only within one tick of OFF's
    quote, never into a pulled side, and before the cap;
  - `join` is refused with `queue_priority`;
  - with both options absent, OFF exactly.
- **Rules:**
  - new levels on a hand-made book sequence, events sharing a timestamp
    included;
  - the cancel rule's sides and threshold;
  - the placebo flags are never on a new level and their count matches;
  - no look-ahead.
- PnL reconciles, and the cap holds.

**Code:** the two simulator options, `mm_engine/book_rules.py` (new
levels, the cancel mask, the placebo flags) and
`scripts/robustness/book_rules.py`.

**Implementation notes (2026-12-16, with the code, before any item 4
run):**
- Decisions are the first step of each timestamp (the freeze, latency 0,
  no requote interval): `book_rules.decision_rows`. The masks are read
  only there.
- The cancel placebo reads nothing where `time[t-1] - 600 s` is before the
  first event, the session's first 10 minutes. This is Stage 5's
  lagged-signal convention (`signals.lagged_signal`). There the placebo
  pulls nothing, while the cancel rule already acts.
- A level is new, or a placebo candidate, only where row `t`'s book and
  the previous decision's are both valid (both sides present, bid <
  ask). Prices are compared in whole ticks. The first decision is
  neither.
- The placebo draws its flags with one seeded generator (seed 0) per
  stock-day, the bid side first, without replacement. It takes every
  candidate if there are fewer than the new levels (not expected).
- The join price is the touch on the tick grid
  (`simulator.join_price`). It is applied at the decision, after
  `active`, then the opening hold and the cap. The result's
  `attrs["join"]` counts the flagged decision sides, those joined
  (`made`: the flag set and OFF's quote within a tick, counted before the
  cap) and those whose price moved from OFF's (`moved`).
- The runner names its runs with sim flags: `imbalance_cancel` and
  `join_new_levels`, and for the placebos `imbalance_cancel_placebo` and
  `join_new_levels_placebo`. It builds the arrays from them;
  `simulator.run` never reads these keys.
- Every run uses the Stage 5 diagnostic's `QueueTrace`, whose fills are
  tested identical to the queue model's. "Front of the queue" is the
  volume share, over fills with a full markout and a known position, of
  those with less than 1/3 of the level ahead at the last decision before
  the fill. "Placed alone" is the share placed with nothing ahead.
- The mechanics check recomputes OFF's quote at every decision from the
  quoter's own output (`quote_on_grid` on the decision's book). It counts
  three kinds of violation: a pulled side holding an order; a flagged
  side at neither OFF's price nor the touch with OFF's quote at most one
  tick behind it; any other side not at OFF's price.
- The pool (`--pool`) applies the queue-priority pass rule to the
  non-stress stock-days. A condition needs at least 2 stocks; its
  interval comes from the cluster bootstrap with the config's
  replications and seed. It writes each condition's one-sided p
  ((a) below 0, (b) above 0) for the December family.

#### Cross-entropy policy-search maker: a learned linear quoting policy (pre-registered 2026-12-16, before any code or run; trained on 2019–20 only; evaluated ONLY on the December 2025 block)

**What it is, and what it is not.** A cross-entropy method (CEM) search
over the six parameters of a linear quoting policy, trained in our
simulator with true queue fills. There is no neural network and no
value function. The report calls it exactly that: "a cross-entropy
policy search over a six-parameter linear quoting policy", never deep
RL. This is item 3 of the pre-submission plan (2026-12-15), the last
item. User decision of 2026-12-15: CEM over a small linear policy, its
budget, reward and state fixed here.

**Why:** Stages 4 and 5 hand-designed the use of toxicity and of the
microprice, and neither helped. This asks whether a search over a small
policy family, rewarded by net PnL, finds anything better than plain
A–S that survives out of sample.

**State** at a decision (the pre-state of row `t`, seen at `time[t-1]`;
the `quotes_for_book` hook, so nothing beyond the book, `q` and `seen`):
- `x = q / cap`, the inventory as a share of the cap;
- `I = (qb - qa) / (qb + qa)`, the touch imbalance of row `t`'s book; 0
  for an invalid book (an empty side, or bid ≥ ask).

**Policy:** six parameters `theta`, in units of `h`, the stock-day's
calibrated half-spread (the median touch half-spread):
- centre `c = h * (theta0 + theta1 * x + theta2 * I)`;
- half-width `w = h * max(0, 1 + theta3 + theta4 * |x| + theta5 * |I|)`;
- `bid = mid + c - w`, `ask = mid + c + w`. The engine then applies, as
  for every maker, the tick rounding (passive), post-only, the opening
  hold and the inventory cap.
- Plain A–S under calibration is the point `theta_AS = (0, -4 S, 0, 0,
  0, 0)`, with `S = calibration.skew_spreads_at_half_cap`: centre `-k q`
  with `k = 4 S h / cap`, half-width `h`. So the family contains OFF.

**Reward:** the stock-day's net PnL in dollars, with the headline
accounting: marked to the mid at the close, minus the flat exit cost
on `|q_T|`, no fees and no rebates. The training reward of a policy is
its mean over the training stock-days. Sizing is in dollars ($20,000
quotes, $200,000 cap), so stocks are on one scale. There is no
inventory penalty beyond the cap.

**Training data (2019–20 only):**
- Stocks: the two large-tick and the two small-tick non-ETF stocks of
  the 13-stock basket (stress case excluded) with the most steps on
  2019-07-30. These are AAPL, MSFT, FB and TSLA.
- Days: 2019-07-30, 2019-10-30 and 2019-12-30, so 12 training
  stock-days.
- Each stock-day keeps its headline calibration (`h`, `cap`, tau and
  sizing from the universe run's two passes) and its order-mode queue
  fills. These are computed once, before the search.
- Held out for a design check (not evidence): the same four stocks on
  2020-01-30.

**Search (fixed budget):**
- Start: mean `theta_AS`, standard deviation 0.5 for every parameter.
- 10 iterations of 16 candidates drawn from `N(mean, diag(sd^2))` with
  one generator (seed 0). Every candidate runs on all 12 training
  stock-days.
- Each iteration's elite is the 4 best candidates by training reward
  (ties by draw order). The new mean is the elite's mean and the new sd
  the elite's sd (ddof 0), floored at 0.05. There is no smoothing and no
  extra noise.
- The learned policy is the mean after iteration 10, not the best single
  candidate.
- The budget is 160 candidates × 12 stock-days = 1,920 backtests, plus
  the start and end evaluations. On the 2019-07-30 timings, a full-day
  run takes 2.8 to 7.4 s on these stocks, about 3 hours in all. It is
  not extended or tuned after seeing a result. If it cannot finish by
  the freeze, the item stays future work.
- The learned `theta` and the training curve are committed before any
  December evaluation runs.

**Placebo:** the learned policy with `I` read 10 minutes earlier: the
book in effect at `time[t-1] - 600 s`, and `I = 0` where that is before
the first event (Stage 5's lagged-signal convention). `x` stays current.

**Runs on each December 2025 stock-day** (every stock-day processed by
the freeze, the stress case reported apart; the four training stocks
also shown on their own):
- OFF (plain A–S, the headline maker);
- CEM (the learned policy);
- the placebo.
All three use the same calibration and queue fills.

**PASS RULE** (fixed now; all but the stress case; per stock-day
differences, cluster bootstrap over stocks). The CEM maker PASSES only
if both of these hold:
- (a) CEM − OFF raises net PnL (dollars per stock-day), with an interval
  excluding 0;
- (b) CEM − placebo raises net PnL (dollars per stock-day), with an
  interval excluding 0.
Outcomes: (a) alone, "the learned policy beats A–S, but not through the
imbalance"; (b) alone, "the imbalance term helps, but the policy does
not beat A–S"; neither, "no evidence".

**Multiple testing:** (a) and (b) join the December Benjamini–Hochberg
family.

**Reported beside the pass rule, by tick group:**
- net PnL per traded notional;
- the realized half-spread and adverse selection / effective
  half-spread;
- fills, the inventory standard deviation and half-life, and the share
  of steps at the cap;
- the learned `theta` and the training curve (mean and elite reward per
  iteration).

**Design data (2019–20, not evidence):**
- the training curve and the in-sample CEM − OFF;
- the held-out 2020-01-30 runs (OFF, CEM, placebo on the four stocks).
Mechanics checks:
- PnL reconciles and the cap holds;
- the policy at `theta_AS` reproduces OFF's quotes at every decision,
  up to tick-rounding ties, which are counted and reported.

**Regression check:** the engine does not change (the policy is a
`quotes_for_book` quoter). `scripts/regression_check.py` is run after
anyway.

**Tests:**
- the policy at `theta_AS` equals the calibrated A–S quotes;
- the features use row `t`'s book only (no look-ahead), and the
  placebo's lagged `I` is before `t`;
- the CEM update on a hand-made reward (elite mean and sd, the floor,
  seeded draws reproducible);
- a toy search moves toward a known optimum;
- PnL reconciles, and the cap holds.

**Code:** `mm_engine/cem.py` (the policy, its features and the CEM
update) and `scripts/robustness/cem_maker.py` (training on the design
days, the December runs, the pool with the pass rule and its one-sided
p).

**Implementation notes (2026-12-16, with the code, before any CEM run):**
- Each training stock-day is prepared once, with the universe run's two
  calibration passes. Only its calibration and sizing are kept. The
  search reloads its frames once per iteration and runs all 16
  candidates on it, one stock-day in memory at a time.
- The reward of a run is `attribution.attribute(...)["total_pnl_net"]`
  with the config's costs, the same number as the robustness
  evaluation's `pnl_net`.
- The theta_AS check compares the posted quotes at every step, a
  superset of the decisions. On synthetic data the policy at theta_AS
  reproduces the calibrated A–S run exactly (a test).
- Outputs:
  - training (design data): `outputs/robustness/cem_maker_training/`
    (`policy.json`, `heldout.json`, `summary.md`);
  - December days: each day config's robustness `out_dir/cem_maker`;
  - the pool (`--pool`): `outputs/robustness/cem_maker_december`.
- `policy.json` keeps every candidate's reward on every training
  stock-day, so the curve and the elites can be re-derived.
- **User clarifications (2026-12-16, at the spec's approval, before any
  December run):**
  - **Units of the floor:** `theta` is in units of `h` (dimensionless),
    and the 0.05 floor is on the search distribution's standard deviation
    in those units. It is not dollars, and it does not bound the quoted
    spread.
    - On a one-cent stock with a one-tick spread, `h = $0.005`, so the
      floor is `$0.00025`.
    - The policy can quote at the touch there. At `theta_AS` with
      `q = 0` it posts exactly the touch (mid 100.005 gives 100.00 /
      100.01). A zero half-width rounds passively out to the touch.
  - **Secondary metric:** beside the dollar pass rule, the pool reports
    CEM − OFF and CEM − placebo of net PnL per traded notional (bps),
    paired per stock-day, with the same cluster bootstrap. It is not part
    of the pass rule and not in the Benjamini–Hochberg family
    (`cem_maker.secondary_bps`).
- **Resumable training (2026-12-16, after the spec's approval and before
  any CEM run; scheduling only, so a December day's chain never waits
  for the lock):**
  - Each (iteration, stock-day) row of 16 rewards is saved to
    `checkpoint.json` as soon as it is computed.
  - `--pause-file PATH` stops the run at the next stock-day boundary once
    PATH exists (exit 3). A rerun resumes: the seeded search draws the
    same candidates (checked exactly against the saved ones) and replays
    the saved rewards.
  - The learned policy is therefore the uninterrupted run's (a test pauses
    a toy search twice and gets the same mean, sd, draws and rewards, each
    row computed once).
  - The search, budget, reward, state and seed do not change. The
    checkpoint is removed once `policy.json` is written.

#### Stage 9: universe selection by where passive liquidity earns (pre-registered 2026-12-16, before any code or run; selected on 2019–20 only; evaluated ONLY on the December 2025 block)

User request and approval of 2026-12-16, as proposed. It was committed after
the 2025-12-08 results of the block, queue priority and Stage 8, and before
any Stage 9 code, scan or run.

**Question.** The plain maker loses on the top-50 list chosen by trade
count. Does it make money on the stocks where the market's own resting
orders earn, picked on 2019–20 data and run on December 2025?

**Design data seen before this spec (descriptive, 2019–20 top 50,
381 stock-days, BYND left out):**
- The market's realized half-spread at 60 s correlates +0.70 with our
  net PnL per traded notional across stock-days.
- Its per-symbol median ranks persist: Spearman +0.73 between the first
  four and the last four design days (48 symbols).
- On the 60 stock-days where the market's realized half-spread was above
  0, our net PnL averaged −0.90 bps, and 5 were above 0. Only AMZN
  (+0.06 bps) has a median above 0. Our fills trail the market by about
  0.9 bps, so the selected names likely need the market to earn about
  +1 bp or more.

**Design days: the 6 whose raw files are on disk.** 2019-03-27,
2019-08-30, 2019-10-18, 2019-10-30, 2019-12-30 and 2020-01-30. The raw
files of 2019-01-30 and 2019-07-30 were deleted earlier, so those days are
left out. This choice depends on the files on disk, not on any result.

**Eligible symbols:** on every one of the 6 days, both:
- at least 1,000 displayed executions (ITCH `E`, and `C` with
  Printable = 'Y') between 09:30 and 16:00;
- a mean execution price of at least $5 (unweighted mean over those
  executions).
- Test issues (stock directory flag) are left out. ETPs are allowed.

**The measure: the market's realized half-spread at 60 s, per
symbol-day.**
- It uses the same timing, provider price and markout as the engine's
  `adverse_selection.market_spread_decomposition` on the canonical frame.
  - Each execution is booked from the resting side at the pre-message
    touch: an execution against an ask is a provider sale at the best ask,
    one against a bid a provider purchase at the best bid. Effective
    uses the pre-message mid.
  - Realized uses the mid in effect 60 s later (`schema.mid_asof`: the
    book after every message timestamped at or before t + 60 s).
  - Continuous trading only. Executions whose t + 60 s is past 16:00, and
    steps with a one-sided or crossed touch, are left out, as in the
    frame.
- **Selection variant (approved wording: displayed resting orders, no
  hidden prints):** displayed executions only. That is the frame's
  visible executions, with off-grid prints (a non-display price at $1 or
  more) left out, as `lob.classify_flows` does.
  - The engine's own market measure also counts hidden executions,
    signed by the quote rule and booked at the touch. The scanner
    computes that variant too, but only for the validation gate below. It
    is not used for selection.
- Units: each execution's realized half-spread in bps of its pre-message
  mid, volume-weighted over the symbol-day.

**Scanner and validation gate.**
- `scripts/data/mktscan.c`, written from scratch (an extension of
  `itchscan.c`). One pass over a day's raw ITCH stream, piped from
  `gzip -dc` outside `data/`. It tracks every symbol's displayed book and
  touch and records each execution's markout 60 s later.
- It writes, per symbol-day and per 5-minute block of 09:30–16:00, for
  each variant: the summed volume, the summed volume × realized (bps), the
  summed volume × realized (price units), and counts. It also writes the
  eligibility counts and the mean price.
- **Gate, before any selection:** on each design day, for every top-50
  stock-day with saved results, the scanner's engine variant (visible
  plus signed hidden executions) must match the saved
  `backtest.market.curve` realized half-spread at 60 s within 0.05 bps
  (both in price units, converted with that stock-day's saved open mid).
  - If any stock-day misses, nothing is selected. The mismatches are
    reported to the user before any change.
- Tests: on a hand-built ITCH stream, the touch through adds, cancels,
  replaces and executions; the 60-s markout's as-of rule at the boundary;
  the off-grid, hidden and cross filters; the 5-minute blocks; and one
  symbol's numbers equal to the Python measure on the same messages.

**Selection.**
- Rank eligible symbols by the median, across the 6 days, of the
  per-day measure.
- **Interval:** the mean of the 6 per-day measures (each day weighted
  equally). It uses a block bootstrap that resamples the 5-minute blocks
  within each day separately (a day's measure is Σ v·r / Σ v over its
  resampled blocks). 2000 replicates, seed 0, percentile 95%.
- **Selected:** the top K = 30 by median, among symbols with a median
  above 0 and the lower end of the interval above 0. If fewer than 30
  qualify, all that qualify are selected.
- **Identity in December:** a selected ticker that is missing from the
  December day's stock directory, or that names a different security
  there, is dropped and replaced by the next qualifying symbol in rank.
  - It is checked from the public record before any December run,
    following the ticker-map rule (renames of the same security only).
  - The dropped tickers and their reasons are listed.
- **Descriptive (user request):** the number of eligible symbols whose
  median measure is above +1 bp, about the gap our fills trail the market
  by on the top 50. It is reported with the distribution of medians. It
  is not a selection rule and not a test.

**Evaluation (December 2025 only).**
- The plain Stage 3 maker: the headline settings, with true queue fills,
  in-sample calibration per stock-day, and quote size and cap set in
  dollars at the day's open, as in the universe. The same export checks
  and exclusions as the December block apply.
- Stock-days with at least 30 fills are in the pass rule. The rest are
  listed.
- **Pass rule (comparison S9-a):** the mean over stock-days of net PnL per
  traded notional (bps) is above 0, and its 95% cluster-bootstrap
  interval over stocks (2000 replicates, seed 0) excludes 0.
- **Comparison S9-b:** the selected universe's mean minus the original
  top-50's (all but the stress case), on the same December days. It uses
  a two-sample cluster bootstrap that resamples stocks within each set
  separately, 2000 replicates, seed 0. It passes if the interval's lower
  end is above 0.
- Each gives a one-sided p (wrong side: ≤ 0), as in the family section.
- **Reported beside them, not tested:** the selected names' market
  realized half-spread at 60 s in December (did the selection persist?),
  their fills, adverse selection / effective half-spread, and the
  large-tick / small-tick split.
- Labelled "preliminary (N days)", like every December result.

**Multiple testing.** S9-a and S9-b join the December Benjamini–Hochberg
family, which grows from 19 to 21 if every member runs (a dated amendment;
see the family section).

**Limitations, stated in advance.**
- Six years separate selection and evaluation. Names drop out
  (survivorship), and tick sizes, fees and market structure change.
- The selected names will probably be less liquid. Fewer fills means
  wider intervals.
- Rebates stay out, as everywhere.

**Order (user approval of 2026-12-16).** The scan runs under the heavy
lock after the design runs and the cross-entropy training. The December
runs go after the December runs of Stages 8a and 8b, the taker, and
cancels and joins, and before the cross-entropy maker's December runs.
Nothing starts after the freeze.

## Config (`config.yaml`)
See `config.yaml.example`. Sections:
- `data`: source + per-source params. `data.lobster` adds `tick_size`; relative
  data paths resolve against the repo root.
- `quoter`: gamma, kappa, sigma, horizon (time units), mode, signal_coef,
  min_half_spread, and `model` ∈ {as_approx (default), glft_exact} (AS-2).
- `calibration`: `enabled`, `skew_spreads_at_half_cap`, and
  `finite_reference` ∈ {none (default), half_session} (AS-3). When enabled,
  the backtest overwrites quoter sigma, gamma and kappa and the intensity A
  and kappa.
- `fill`: fill_model ∈ {intensity, queue}, `queue_mode` ∈ {auto, orders,
  proportional} (auto: order ids when the source has them), seed, intensity
  params with `intensity_probability` ∈ {poisson (default), linear} (AS-1),
  and the order-mode realism options `post_only_share` (1.0) and
  `hidden_fills` (false).
- `sim`: quote_size, max_inventory, round_to_tick, freeze_within_timestamp,
  latency (0), requote_interval (0), flags, toxicity_window,
  terminal_impact_bps, and `unwind_cost` ∈ {linear (default), sqrt,
  propagator} (Stage 7).
- `fees` (optional): `maker_rebate_per_share`, `taker_fee_per_share`; ASSUMED
  values, 0 = off (`config.attribution_kwargs`).
- `eval`: markout_horizon (time units), markout_curve, and `acceptance` (the
  Stage 2 thresholds, `max_holding_tau_ratio` for the holding-time line, and
  `stage3_min_z`).
- `stylized_facts`: max_lag, fit window, signature_intervals, plot_path.

`config.time_unit(data_cfg)` names the unit, and `config.sim_config(cfg)`
builds the simulator's cfg with the tick size.
Mind the calibration cheatsheet in `CLAUDE.md` when setting gamma/kappa/sigma.

`config.yaml` is git-ignored. The committed `config.yaml.example` must always
run at the current stage, and `scripts/run_backtest.py` falls back to it.
`mm_engine/config.py` holds `load_config`, `resolve_config_path`,
`load_market_data`, `data_tick_size`, `describe_data`, `time_unit`, `sim_config`,
`attribution_kwargs`, `make_quoter`,
`load_order_flow`, `queue_mode`, `flows_observed` and
`make_fill_model(fill_cfg, order_flow=None, observed=True)`, so scripts and
tests build objects the same way. With the queue model,
`scripts/run_backtest.py` also runs the IntensityFill baseline on the same data
and quoter and prints the Stage 3 verdicts.
