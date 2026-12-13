# 06 — Testing plan ("how I test my bot")

Testing a market maker is NOT one in-sample PnL number. It's a stack of checks,
from unit tests up to out-of-sample validation. `pytest tests/` is the gate for
every commit.

## Level 1 — Unit tests (per module)
- `test_avellaneda_stoikov.py`: reservation price moves down when long / up when
  short; half-spread matches the closed form; `infinite` vs `finite` tau behavior;
  signal skew and toxicity widening have the right sign and magnitude.
- `test_signals.py`: microprice sits between bid and ask and moves toward the
  heavier side; imbalance in [-1,1]; `microprice_signal` has the right sign.
- `test_adverse_selection.py` (Stage 2 part):
  - Harris's split by hand, for our fills and the market's.
  - The market's adverse selection is > 10 s.e. on informed synthetic flow,
    and within 3 s.e. of 0 on uninformed flow.
  - Our flow-blind `IntensityFill` fills show none even on informed flow:
    the reason "our effective > realized" waited for Stage 3's queue model,
    where it is reported (and the gap against IntensityFill is gated).
  - The markout curve is the split at each horizon. The realized zero
    crossing is interpolated by hand, with NaN points skipped.
  - The block-bootstrap s.e. is seeded; on independent data it matches the
    i.i.d. s.e.; with markouts shared inside 5-minute blocks it is many times
    the i.i.d. one (one block = one observation); it weights by volume.
- `test_calibration.py`:
  - `mid_asof` follows the timing convention.
  - `sigma_at_horizon` recovers a clock-time sigma, and ignores flicker that
    inflates the per-event estimate more than 3×.
  - The signature is flat for a diffusion and falls with flicker.
  - gamma, kappa and A each round-trip through the object they parameterise:
    skew at half the cap, AS half-spread == the market's, touch fill
    probability == the empirical hit rate.
  - Calibrated quotes are exactly `mid - k*q ∓ h` (the median half-spread and
    a linear skew) for any tau: sigma and tau cancel.
- `test_attribution.py`: the reconciliation identity
  `total == spread_capture + inventory_holding_pnl` holds to ~0 on random inputs,
  and fails when a fill is booked at the wrong price (the check has teeth).
  Assumed fees sit outside the identity. No Sharpe ratio is reported. The cap
  share counts the steps on which the cap pulls a side, below the cap too.
- `test_synth.py`: exact schema, determinism, tick grid, realised vol ≈ sigma,
  and informed flow predicts the next mid move only when `info_strength > 0`.
- `test_fill_intensity.py`: closed-form fill probability, empirical frequency,
  pulled sides never fill, and flow-blindness (the baseline's known weakness).
- `test_simulator.py`:
  - Bookkeeping matches fills at quoted prices.
  - The inventory cap binds and holds, contract violations are caught, and
    **no look-ahead**.
  - Stage 2: quotes are on the tick grid, rounded passively, post-only. The
    quote clock reads the last seen event, and finite-horizon tau follows the
    clock, not the step count.
  - Stage 3: inside one timestamp the posted quotes are kept and the quoter
    is not called; a side whose order filled in full stays down until the
    clock advances, but a partly filled one keeps resting; the cap still
    pulls a side, which is not re-posted.
- `test_attribution.py` (Stage 2 part): inventory on a clock uses end-of-step
  positions; AR(1) recovers a known reversion rate; reversion is measured
  toward ZERO, so a position stuck at a level fails. FIFO holding times by
  hand (long, short, same-step, open at the end). On random paths that end
  flat, mean holding time × quantity == the time integral of `|q|`.
- `test_lob.py`: a hand-computed LOBSTER day row by row; **no row depends on
  its own post-state** (perturbation tests, B = 1 and 3); exact touch
  accounting on random days, which fails when flows shift by one row. Input
  files come from an independent reference book in `tests/lobster_fixture.py`.
  A replace needs identical level-1 rows (a same-instant delete and add with
  different rows are two steps). Steps up to the opening cross's instant and
  through a halt's resume are dropped; a file that starts after the open is
  not trimmed.
- `test_lob_hand_excerpt.py`: fictional hand-made LOBSTER rows (tests/data)
  covering the open's thin book, hidden trades signed by the quote rule and
  at the mid, a replace, and a price-to-comply execution; every row derived
  by hand. `test_lob_real_excerpt.py` runs the same checks on real rows,
  only when the licensed file is present locally.
- `test_lob_order_flow.py` (Stage 3): `OrderFlow` is aligned row for row with
  the frame (times, steps, pre-state books); each step holds exactly its
  visible-book messages in order; births and displayed prices come from the
  add, print prices from the message; a dropped step's events join the
  preceding kept step; duplicate or out-of-order ids raise; `size_at` by
  hand. Days come from `tests/order_book_fixture.py`, a FIFO exchange with
  order ids and price-to-comply orders.
- `test_config.py` (Stage 3): `queue_mode` picks order ids when the source has
  them and refuses impossible requests; `flows_observed`; `make_fill_model`
  builds each model and mode.
- `test_realism.py` (Phase 2 fixes and realism options, all OFF by default):
  a halt resets resting orders; the opening cross is trimmed; with
  `frozen=True` nothing new is placed (both modes); proportional mode drops a
  locked or crossed order with no fill; `post_only_share` (1 → 0 fills, 0 and
  0.25 by hand), and an add that does not reach us never fills; hidden fills
  by hand, without jumping the queue; latency and requote timing step by
  step, and a filled side is not re-posted while a decision is in flight.
- `test_stylized_facts.py`: the long-memory verdict is tested as RATES on
  sign processes with known memory. Pareto order splitting must be detected;
  short-memory and i.i.d. signs must never be called long memory.
- `test_validation.py`: `calibrate_sigma` recovers a known sigma, and the
  mismatch warning fires outside 2× and names what it compares against.
  Stage 2: every gated acceptance check fails on its own bad input, and INFO
  lines never gate. A negative market realized half-spread passes; the
  holding-time line flags a mismatch outside 2×. Our realized half-spread is
  no longer gated. Stage 3: each gate fails on its own; the adverse-selection
  gate is strict at the z margin and measured against the baseline's own
  adverse selection; a losing run passes; no fills fail without crashing.

## Level 2 — Property / acceptance tests (the ones that catch fakery)
- **No look-ahead:** build a test that corrupts data at `t+1…` and asserts the
  signal/quote at `t` is unchanged. This is the most important test in the repo.
  It lives in `test_simulator.py` and covers the whole loop. Stages 4–5 must
  extend it to toxicity and signals: `test_toxicity.py` repeats it with
  toxicity on, checks the toxicity at `t` equals an estimator fed steps
  `< t` only, and corrupts one step's own trades to show they reach the next
  step's quotes, never their own.
  `test_signals.py` repeats it with the signal on (primary, placebo and
  thresholded): every row after `t` and step `t`'s own flows are corrupted,
  and the quotes at `t` do not move; the placebo's lagged book is shown to
  be an earlier row, and coefficient 0 quotes exactly as OFF.
- **Fill model (`test_fill_queue.py`):** the six acceptance tests in
  `03-spec-fill-model.md`, including the regression that `QueueCarryFill` gives a
  lower fill-rate and higher adverse selection than the naive model.
  - Tests 1–5 in both modes, with hand-computed queues. Proportional mode
    also checks cancels apportioned over the others only, the level reset,
    and the net-size fallback.
  - Order mode, on scripted days: pre-file orders, deeper levels, sweeps,
    hidden executions, price-to-comply orders, crossing quotes, and
    misalignment raising.
  - **Exactness:** on random days, order mode's fills and queue ahead equal a
    FIFO exchange that replays the day with our order really in the book,
    with 0 priority anomalies.
  - Test 6 on synthetic informed flow, with an uninformed control where the
    adverse-selection gap must vanish.
  - The suite was mutation-checked: 32 of 33 planted bugs fail it. The
    survivor is equivalent (net-size inference on a moved touch, which the
    level reset always overwrites).
- **Inventory cap:** inventory never exceeds `max_inventory` in any run.
- **Determinism:** same seed ⇒ identical results.

## Level 3 — Integration / smoke
- `test_smoke.py`: a short synthetic backtest runs end-to-end, produces fills,
  reconciles PnL to ~0, and respects the inventory cap. Fast (<2s), no network.
- `test_tour_script.py`: `scripts/tour.py` (read-only figures and a one-fill
  walkthrough, real data only) re-derives the posted quote, every filled
  order's queue, the PnL paths and the markout means, and stops if one differs
  from the engine. The tests run those checks on FIFO-exchange fixture days,
  show each one fires on corrupted engine state, and run the tour end to end
  on a LOBSTER-format fixture day.
- `test_run_universe.py`: `scripts/run_universe.py` (a basket of stocks from one
  ITCH day).
  - Its export checks pass on FIFO-exchange days and on a hand-written halt.
  - Each of 15 corruptions trips its own check.
  - A locked book passes inside a halt and fails after it, and sub-penny
    prices below $1 are legal.
  - A visible execution at the midpoint of a one-tick spread (a half cent)
    passes; an off-grid print elsewhere still fails. `test_fill_queue.py`
    checks that such a print never fills our bid and reads as a cancel at the
    touch, not a market order.
  - Dollar sizing, the tick-type rule and the extrapolation are right by hand.
  - The worker runs the whole pipeline on a fixture day; a stock failing the
    checks is skipped with the reason; the parent runs workers in child
    processes and writes the summary.

## Level 4 — Statistical / behavioral validation
- **Stylized facts:** on real (LOBSTER/Databento) data, reproduce Bouchaud's
  regularities — spread/depth distributions and slowly-decaying order-sign
  autocorrelation (long memory). A script, with a plot, under `scripts/`.
  `scripts/stylized_facts.py` also runs the exact row-alignment audit on
  LOBSTER data and exits non-zero on any violation in event time.
- **Ablations (the headline results):**
  - toxicity ON vs OFF (Stage 4, `scripts/robustness/toxicity.py`): the change
    in adverse selection, realized half-spread, net PnL and max drawdown, with
    paired block-bootstrap intervals per stock-day and a cluster bootstrap
    across the universe (`universe_report.py`). Measured, not gated: no
    direction is required. No intraday Sharpe (`attribution.metrics`).
  - the microprice skew (Stage 5, `scripts/robustness/signal_power.py`, then
    `scripts/robustness/microprice.py`): first the signal's predictive power
    for the mid (slope, correlation, hit rate at 1–60 s, with a 10-min
    lagged placebo), then signal / placebo / thresholded / toxicity /
    signal + toxicity runs against OFF with paired intervals, the PnL split,
    each side's presence at the touch, and fill counts beside every
    adverse-selection number. Measured, not gated; the reading (signal −
    placebo) is fixed in docs/02.
  Each ablation is one robustness script (`--config`), so it runs per
  stock-day on the whole universe; the numbers are generated, never typed.
- **Sanity targets:**
  - fill rate ~5–20%, reported per step and per second (docs/07, Stage 2);
  - inventory mean-reverts around 0;
  - the market's effective ≥ realized half-spread, with its realized level and
    zero crossing reported;
  - our effective > realized from Stage 3 (reported, with the queue model's
    gap against IntensityFill gated);
  - holding time near `tau`.

- **Robustness (Phase 2, on the Stage 3 headline):** `scripts/robustness/`
  re-runs the headline with one change at a time and block-bootstrap
  intervals: bootstrap CIs, parameter sensitivity, baselines (join-the-touch,
  a random-side placebo, IntensityFill), realism options, time of day,
  proportional vs true queue, and out of sample on the next day. Outputs in
  `outputs/robustness/<test>/summary.md`; `tests/test_robustness.py` runs every
  test end to end on a fixture day. Each summary is written from its saved
  `results.json`, so `run_all.py --summaries-only` rewrites it without a re-run;
  the test checks the rebuild is byte-identical, and that a no-fill row prints
  `n/a`. `--merge --symbols X` runs only X and folds it into the saved
  results (rows in basket order; stocks the universe no longer passes are
  dropped), tested by hand.
- **Across the universe (Phase 3):** `scripts/robustness/universe_report.py`
  aggregates each top-50 day's saved results per block of days (cluster
  bootstrap over stocks); `tests/test_universe_report.py` checks the
  bootstrap and the grouping (stress case apart).

## Level 5 — Out-of-sample (the defensible result)
- **Walk-forward** (`04-spec-walkforward.md`): fit on train days, evaluate on
  held-out days; report per-day table, train−test gap, parameter stability.
- Never report a single cherry-picked in-sample number as "the result".

## "Live" testing (optional stretch)
The equity project is a historical-data backtest. For a live feel, wire a crypto
paper-trading loop (Roostoo / an exchange testnet) that reuses the same quoter and
fill-aware logic against a live L2 feed. Keep it separate from the backtest; it's
a demo, not the validation.

## Commands (Claude Code should wire these)
```
pytest tests/ -q                         # all gates
python scripts/stylized_facts.py         # Level 4 stylized facts
python scripts/run_backtest.py           # single backtest + attribution
python scripts/run_backtest.py --ablation
python scripts/walk_forward.py           # Level 5 out-of-sample
```

## Definition of "tested" for a stage
Its unit + acceptance tests pass, the smoke test still passes, and its headline
result is reproducible from one command. Only then mark the stage done.
