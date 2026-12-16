# 07 — Roadmap: build order, milestones, definition of done

Work the stages in order. Each stage: build to the spec, write its tests, keep
the smoke test green, commit. A stage is DONE only when its result is
reproducible from one command and its tests pass.

## Stage 0 — Scaffold + synthetic generator  ✅ DONE
- `mm_engine/` package skeleton, `config.yaml`, `synth.py` (informed-flow LOB),
  `simulator.py`, `attribution.py`, `tests/test_smoke.py`.
- Pulled forward from Stage 2 (the loop can't run without them):
  `avellaneda_stoikov.ASQuoter` and `fill_model.IntensityFill`, exactly per
  docs/02, with their unit tests.
- **Done when:** `pytest tests/` passes and `scripts/run_backtest.py` runs on
  synthetic data and reconciles PnL to ~0.

## Stage 1 — Real data in + stylized facts  🔶 ACCEPTED: loader done and verified; BX long-memory caveat
- `lob.py::load_lobster` (+ `databento.py::load_databento_mbo` when ready);
  `stylized_facts` + `scripts/stylized_facts.py`.
- Built: the loader with real add/cancel columns, the exact row-alignment
  audit, `stylized_facts.py`, `validation.calibrate_sigma` (from Stage 6),
  and sigma-mismatch warnings in both scripts. Tested on LOBSTER-format files
  produced by a reference order book.
- **Done when:** a free LOBSTER sample loads into the canonical schema and the
  stylized facts look right (slow order-sign ACF decay). Re-estimate `sigma`.
- Real run: the Nasdaq BX sample day 2019-07-30, AAPL and MSFT, converted by
  itch-book (docs/05, Tier 1.5).
  - The export was checked against the loader's contract message by message.
  - The exact depth audit has 0 violations on both symbols.
  - `tests/test_lob_hand_excerpt.py` pins hand-derived values on fictional
    rows built to cover the same edge cases; `tests/test_lob_real_excerpt.py`
    does it on real rows when the licensed file is present locally.
  - Reproduce: set `data.source: lobster` and the paths, then run
    `scripts/stylized_facts.py`.
- Open:
  - **Long memory** clears the bar on AAPL, narrowly, and not on its
    afternoon half alone. It does not clear it on MSFT. One BX symbol-day has
    only about 2k market orders, too few to separate a lag-100 ACF from noise.
  - **Main Nasdaq book, same day** (2026-12-03):
    - AAPL clears it: 31.2k market orders, gamma 0.83, R² 0.973 (shuffled
      signs: R² 0.07).
    - MSFT still does not: 16.6k orders, gamma 0.53, R² 0.52. That is no
      better than its own shuffled signs (R² 0.52).
    - **Power, on matched synthetic signs.** A true gamma = 0.5
      order-splitting process with AAPL's ACF level passes 13 of 20 seeds at
      AAPL's size, with a median fitted gamma of 0.84. At MSFT's size it
      passes 5 of 20. Short memory plus AAPL's hourly buy-share drift
      (0.62 → 0.51) passes 0 of 20. So AAPL's pass is not a drift artifact,
      and MSFT's fail is what one venue-day of MSFT gives even with long
      memory.
    - Settling MSFT needs more days. The verdict and its fit window stay as
      they are.
- Carry into Stage 2:
  - **Sigma.** BX's thin book flickers: a touch empties and the mid jumps for
    an instant. The volatility signature falls about tenfold from 1-second to
    30-minute sampling. So `calibrate_sigma` on raw event-time steps measures
    microstructure noise, not diffusive volatility. Calibrate sigma at a
    coarser scale (the signature plateau) before quoting.

## Stage 2 — AS quoter + intensity fill: calibration + acceptance  ✅ acceptance passed on the main Nasdaq book (AAPL, MSFT)
- The code was built in Stage 0; this stage calibrates it to the real data and
  meets the acceptance bar below. One command:
  `scripts/run_backtest.py` with `calibration.enabled: true`.
- Built (`calibration.py`):
  - **Units:** sigma per sqrt(second), estimated from clock-sampled mid changes
    over exactly `tau` = `quoter.horizon` = 60 s. So `q*gamma*sigma^2*tau` is a
    real price shift.
  - **kappa** solves the AS half-spread formula for the market's median touch
    half-spread. Under AS it is the market's intensity decay, so
    `IntensityFill` gets the same value.
  - **gamma:** the reservation price moves one spread at half the cap.
  - **A:** a quote at the touch fills at the empirical per-event probability
    that a market order hits that side.
  - **Fitting is in-sample.** Stage 6 fits on train days only.
  - **What calibration reduces the quotes to.** Under calibration, the quotes are the mid ± the day's median touch half-spread `h`, with a linear inventory skew: `bid, ask = mid - k*q ∓ h`, `k = 4*S*h / cap` (`S = skew_spreads_at_half_cap`), then rounded passively onto the tick grid, kept post-only and capped. kappa is backed out so the AS half-spread is exactly `h`, and gamma so that `q = cap/2` moves the reservation price `S` spreads, so sigma and tau cancel out of the posted quotes. The Avellaneda–Stoikov machinery only sets those two numbers. It adds no information about where to quote beyond the median spread and the cap.
- Also built:
  - **Quotes:** passive tick rounding plus post-only (`simulator.quote_on_grid`).
  - **Clock:** finite-mode `t_frac` uses the clock of the last seen event.
  - **Harris split pulled forward from Stage 4:** `spread_decomposition` for
    our fills and `market_spread_decomposition` for the market's trades, at
    the 60 s markout plus a 1–300 s markout curve.
  - **Inventory dynamics:** AR(1) toward zero on a 60 s clock grid, and the
    share of steps at the cap.
  - **Holding time:** FIFO lot matching of our fills, compared with `tau`.
- Decisions (2026-12-03):
  - **Step size:** event-time steps (`bin_events: 1`). The fill rate is
    reported per step and per second, and is not tuned into 5–20%.
  - **Horizon:** `tau` = 60 s at first. Since the refinements below, `tau` is
    the measured holding time.
  - **Quotes:** on the tick grid, post-only.
  - **Our effective > realized** moves to Stage 3. `IntensityFill` is
    flow-blind, so its gap is noise by construction. Stage 2 checks the
    MARKET's split instead. (At Stage 3 it became report-only; the gate there
    compares the queue model's adverse selection with IntensityFill's.)
- Refinements (2026-12-03):
  - **The market check is split.** Effective ≥ realized is gated: that is the
    decomposition's sign being right. The realized level is reported, not
    gated, with the 1–300 s markout curve and the horizon where realized
    reaches zero. The 60 s markout horizon is never moved to make a check
    pass.
  - **Our realized > 0** stays as a Stage 2 sanity gate, flagged for removal
    at Stage 3.
  - **Holding time:** the backtest reports the FIFO holding time against
    `tau`. If it is outside 2×, sigma is re-estimated at the holding time and
    the run is repeated. Under the skew-target gamma, `gamma*sigma^2*tau` is
    pinned, so only gamma changes; the quotes do not.
- Dev check on BX AAPL 2019-07-30 (thin venue; not the acceptance run):
  - every gated check passes;
  - the market's realized half-spread is −0.045 at 60 s and reaches zero at
    ~30 s; effective 0.089 ≥ realized;
  - the maker holds a mean of 16.6 s (median 9.6 s), against `tau` = 60 s;
  - at `tau` = 16.6 s: sigma 0.0937 (0.0661 at 60 s), gamma 9.6e-4 (5.3e-4),
    kappa unchanged. Quotes, fills, inventory and PnL are bit-identical, and
    the holding time comes back at 16.6 s;
  - so `tau` only matters once gamma is held fixed across days (Stage 6).
    There, `tau` should be the measured holding time.
- **Acceptance run: the main Nasdaq book, 2019-07-30** (2026-12-03). One
  command: `scripts/run_backtest.py` with `config.yaml` pointing at
  `data/raw/lobster/nasdaq/AAPL_…` and `quoter.horizon: 1.5`. MSFT: the same
  with its files and 2.2.
  - **The book** (`scripts/stylized_facts.py`):
    - AAPL: median spread 1 tick (56% of events at 1 tick, mean 1.58);
      median touch depth 230 / 235 shares.
    - MSFT: median spread 1 tick (78% of events at 1 tick, mean 1.26);
      median touch depth 500 / 500 shares.
    - BX, for comparison: median spreads of 7 and 6 ticks, and touch depth
      of 30 and 100 shares.
    - The volatility signature is flat, so there is no BX-style flicker.
      Sigma per sqrt(s) at 1 s / 60 s / 30 min:
      AAPL 0.0113 / 0.0116 / 0.0112 (about $1.75 over the session);
      MSFT 0.0075 / 0.0069 / 0.0065 ($1.14 → $0.99).
  - **Every gated check passes on both symbols**, at `tau` = 60 s and at
    `tau` = the holding time. Reconciliation residuals are 2.6e-10 and
    4.4e-10.
  - **Holding time:** AAPL holds a mean of 1.5 s (median 0.8 s), MSFT 2.2 s
    (median 1.2 s). Both are far below 60 s, so sigma was re-estimated at the
    holding time and `tau` set to it:
    - AAPL: sigma 0.0115, gamma 0.10 (it was 0.0025 at 60 s);
    - MSFT: sigma 0.0076, gamma 0.16 (it was 0.0071 at 60 s).
    - Quotes are unchanged. kappa's finite-gamma term moves it by 0.03%
      (200.40 → 200.35). That shifts `IntensityFill`'s odds for a quote one
      tick off the touch. On AAPL that flips one fill at step 655,346 (54% of
      the day), and the paths differ for 640 steps before they re-merge:
      29,940 → 29,942 fills, PnL +3. MSFT is bit-identical.
    - On a `tau` clock grid, inventory half-lives are 2.1 s (AAPL) and 2.6 s
      (MSFT). On a 60 s grid inventory is already decorrelated (phi < 0).
  - **Inventory:** |time-weighted mean| ≤ 0.2% of the cap; never at the cap;
    |q| ≤ 600 shares against the 1000-share cap.
  - **The market's split at 60 s** (effective ≥ realized passes):
    - AAPL: effective 0.0077, realized −0.0002, adverse selection
      0.0080 ± 0.0006. Realized is ≤ 0 from 1 s to 60 s (about −0.004 at
      1–15 s) and +0.0046 by 300 s, so the impact partly reverts.
    - MSFT: effective 0.0062, realized −0.0039, adverse selection
      0.0101 ± 0.0005. Realized is ≤ 0 at every markout from 1 s to 300 s.
  - **Our fills (flow-blind):**
    - AAPL: effective 0.0066 ≈ realized 0.0066; adverse selection
      −0.00003 ± 0.00065.
    - MSFT: effective 0.0061 ≈ realized 0.0062.
    - Net PnL is 19,797 (AAPL) and 11,107 (MSFT): not evidence of edge.
  - **Fill rate:** 1.2% (AAPL) and 0.8% (MSFT) per event step. Per second,
    our touch quotes fill 0.64 and 0.39 times a side, against market-order
    hits of 0.93–1.28 and 0.58–0.63. That is 50–70% of all touch hits,
    although 230–500 shares rest ahead of us: `IntensityFill` puts us at the
    front of the queue. Stage 3's queue model is the fix.
- **Done when:**
  - reconciliation ~0;
  - inventory around zero (|time-weighted mean| ≤ 10% of the cap);
  - the cap not pinned (≤ 5% of steps);
  - inventory mean-reverting (half-life ≤ 30 min);
  - our realized half-spread > 0 (sanity gate; removed at Stage 3);
  - the market's effective ≥ realized;
  - all of the above on a liquid main-venue book. ✅ Met on main-venue AAPL
    and MSFT.
  - Reported as INFO: the fill rate, our effective − realized, the market's
    realized level and markout zero crossing, the holding time vs `tau`, and
    PnL.

## Stage 3 — Queue-carry fill model  ✅ acceptance passed on the main Nasdaq book (AAPL, MSFT)
- `fill_model.QueueCarryFill` per `03-spec-fill-model.md`; add/cancel columns in
  loaders; `tests/test_fill_queue.py`.
- Built:
  - **Order mode: TRUE queue position** from order ids (`lob.OrderFlow`, the
    docs/05 hook). A hypothetical order placed at step `t` has ahead of it
    exactly the displayed size at its price. That size is depleted by the real
    cancels and executions of those orders, at any visible level, so priority
    is real.
  - **Proportional mode**, the fallback without ids (docs/03). It
    includes the net-size fallback when add/cancel volumes are absent
    (synthetic data).
  - **Price-to-comply orders** display at `p` but rank and print a tick
    better. "Did the aggressor reach us" is decided on the print price;
    ahead is kept on the displayed price. Deciding it on the displayed price
    gave AAPL 249 false priority anomalies and 86 false fills (5,420 shares).
    Now there are 0 anomalies on both symbols.
  - **Inside one matching event** (`sim.freeze_within_timestamp`; about 40% of
    visible executions continue a same-timestamp sweep):
    - quotes stay frozen;
    - a side filled in full is not replaced until the clock advances;
    - the cap still pulls.
  - **`validation.stage3_acceptance`.** `run_backtest.py` runs the
    IntensityFill baseline on the same data and quoter, and prints both
    markout curves next to the market's.
  - **Tests:** `tests/test_fill_queue.py` and `tests/test_lob_order_flow.py`.
    Order mode reproduces, exactly, a FIFO exchange that replays random days
    with our order really in the book. Mutation-checked (docs/06).
- Decisions (2026-12-03):
  - Freeze within a timestamp, for both fill models.
  - Hidden executions never fill our displayed order.
  - Order mode keeps true priority at any visible level. Proportional mode
    keeps docs/03's touch-only rule.
  - docs/03 item 7 (our adverse selection beyond its own s.e.) is reported,
    not gated.
  - Stage 2's "our realized > 0" gate is removed. There is no profitability
    gate.
  - Spec gaps fixed: proportional cancels are apportioned over the OTHER
    orders only (docs/03 divided by a total that included ours), and the
    level reset is spelled out.
  - The adverse-selection comparison needs z > `stage3_min_z` = 2. docs/03
    asked only for the direction.
- **Acceptance run: the main Nasdaq book, 2019-07-30** (2026-12-03). One
  command: `scripts/run_backtest.py` with `config.yaml` at
  `data/raw/lobster/nasdaq/AAPL_…`, `fill.fill_model: queue`,
  `queue_mode: auto` and `quoter.horizon: 6.7`. MSFT: the same with its files
  and 9.0. Order mode; reconciliation residuals 4.5e-13 and 3.6e-12.
  - **Both gates pass on both symbols:**

    | | AAPL queue | AAPL intensity | MSFT queue | MSFT intensity |
    |---|---|---|---|---|
    | fill rate per quoted side-step | 0.32% | 1.23% | 0.16% | 0.77% |
    | fills per second | 0.33 | 1.27 | 0.16 | 0.78 |
    | adverse selection, 60 s | 0.0102 ± 0.0016 | 0.0000 ± 0.0006 | 0.0111 ± 0.0015 | −0.0001 ± 0.0005 |
    | gap z | 5.9 | | 7.0 | |

  - **Fill rate collapsed, as expected.** Our touch quotes now take 13–17%
    of the market's touch hits per side (AAPL 0.16 of 0.93 and 0.17 of 1.28
    per second; MSFT 0.08 of 0.58 and 0.63). IntensityFill took 50–70%,
    because it put us at the front of a 230–500 share queue.
  - **Our effective vs realized at 60 s** (reported):
    - AAPL: effective 0.0065, realized −0.0037; adverse selection z = 6.4
      against its own s.e.
    - MSFT: effective 0.0055, realized −0.0056; z = 7.2.
  - **Markout curves, realized half-spread, 1 / 5 / 15 / 60 / 300 s:**

    | | 1 s | 5 s | 15 s | 60 s | 300 s |
    |---|---|---|---|---|---|
    | AAPL ours | −0.0040 | −0.0046 | −0.0042 | −0.0037 | −0.0042 |
    | AAPL market | −0.0040 | −0.0044 | −0.0035 | −0.0002 | +0.0046 |
    | MSFT ours | −0.0041 | −0.0050 | −0.0064 | −0.0056 | −0.0057 |
    | MSFT market | −0.0041 | −0.0055 | −0.0061 | −0.0039 | −0.0008 |

    - Ours is ≤ 0 at every markout. IntensityFill's stays at +0.006 to
      +0.007.
    - The market's AAPL impact partly reverts by 300 s; ours does not. A
      queue fill is the trade that ate through the queue, the most informed
      slice of the flow.
  - **Holding time lengthened**, as expected with rarer offsetting fills:
    AAPL mean 6.7 s (median 3.7 s), against 1.5 s under IntensityFill; MSFT
    9.0 s (median 5.2 s), against 2.2 s. That is 4.5× and 4.1× tau, outside
    2×.
    - So sigma was re-estimated at the holding time and tau set to it
      (AAPL 6.7 s: sigma 0.0116, gamma 0.100 → 0.022; MSFT 9.0 s: sigma
      0.0080, gamma 0.159 → 0.035).
    - The queue runs are bit-identical: same fills, PnL and holding time, so
      tau = holding time is self-consistent at once.
    - With the queue model kappa never enters the fills. The quotes, pinned by
      `gamma*sigma^2*tau` and the half-spread target, do not move.
    - **Verdict: recalibrate tau to the queue-model holding time** (done in
      the configs) for consistency. It changes nothing in-sample, and starts
      to matter at Stage 6 when gamma is held fixed across days.
  - **Inventory:** |time-weighted mean| 2.4% (AAPL) and 0.6% (MSFT) of the
    cap; never at the cap. Half-lives on the tau grid are 8.9 s and 6.0 s.
    Positions now swing wider: |q| reaches 975 and 986 against the 1000 cap,
    up from 600 under IntensityFill.
  - **PnL** (reported, never gated):
    - AAPL: net −1,677; spread capture 3,048, inventory holding −4,717.
    - MSFT: net −1,389; spread capture 1,404, inventory holding −2,792.
    - IntensityFill's +19,536 and +11,041 were the flow-blind artifact.
  - **Proportional mode** (diagnostic, same data):
    - it fills 1.6× as often as true queue position (AAPL 12,049 vs 7,663
      fills; MSFT 6,148 vs 3,720), with slightly less adverse selection
      (0.0096 and 0.0109);
    - uniform cancellation advances the queue too fast. It also passes both
      gates.
  - **The freeze also changes the IntensityFill baseline slightly**: AAPL net
    19,797 → 19,536 and MSFT 11,107 → 11,041, against Stage 2's numbers.
- Synthetic example (`config.yaml.example`, the fallback command):
  - The fill-rate gate passes (6.6% vs 49% per quoted side-step).
  - The adverse-selection gate FAILS: z = 1.1 at the fixed 60-step markout.
    The synthetic flow's information covers about one step, and 60 steps of
    diffusion swamp it.
  - The markout is not moved to pass. The regression on synthetic flow is
    proven in `tests/test_fill_queue.py` instead (5-step markout, 3 seeds,
    with an uninformed control).
- **Done when:** the six acceptance tests pass, including the regression vs
  `IntensityFill` as the naive baseline (lower fill-rate, higher adverse
  selection), and the same regression holds on main-venue data. ✅ Met on
  main-venue AAPL and MSFT.
  - Moved here from Stage 2: OUR effective half-spread > realized at the
    markout horizon. By decision it is reported, not gated (z = 6.4 and 7.2).
  - Stage 2's "our realized > 0" sanity gate is removed: adverse selection
    on our fills is expected and real, so our realized half-spread is
    reported, not gated.

## Stages 4–7 (built from 2026-12-13)

Rules for every stage below (the user's, 2026-12-13): each starts only after
the previous one is finished, tested and committed; every new feature is a
config option, OFF by default; after each stage `scripts/regression_check.py`
re-runs the Stage 3 robustness tests and must find their results.json
identical, value for value; tests per docs/06; no profitability gates and
no tuning to make results look good. The original "ON beats OFF" and "mean
test-day PnL positive" bars are replaced by "measured and reported, with
intervals".

## Stage 4 — Toxicity-aware quoting + ablation
- `adverse_selection.ToxicityEstimator` (VPIN-style imbalance over the last
  50 trades, with its causal running percentile) and `toxicity_widening`;
  `sim.use_toxicity` widens the half-spread by `1 + toxicity` while the
  toxicity is at or above its running 0.9 percentile (docs/02 explains why a
  plain `1 + toxicity` would only quote a tick back all day). Window and
  trigger are fixed in advance (docs/02 default; VPIN's CDF > 0.9 rule).
- **Done when:** the estimator and the simulator's causality are tested
  (`tests/test_toxicity.py`, the no-look-ahead test extended); the ablation
  (`scripts/robustness/toxicity.py`) has run on the 13-stock headline and on
  every top-50 day with results, aggregated by `universe_report.py` with
  cluster-bootstrap intervals; the regression check passes.
- **Status (2026-12-13): done.** Regression check: 4 of 4 Stage 3 tests
  identical on the 13 stocks. The ablation ran on the 13-stock basket (with
  the grid) and on every top-50 day with results (7 days, 333 stock-days);
  the numbers are in `outputs/robustness/toxicity/` and the universe summary.
  The random-timing control (docs/02; added after the results at review,
  labelled post-hoc, design and reading committed before it ran) ran on all
  of them. Its pre-declared reading: no evidence that the timing matters.
  Timed − random is indistinguishable from 0 on adverse selection, realized
  half-spread and PnL. The regression check passed again with it (4 of 4
  identical), and every earlier Stage 4 number re-ran byte-identical.
- **2026-12-15:** 2020-01-30 added: 8 days, 380 stock-days. Both readings
  unchanged (Δ realized +0.004 bps [−0.020, +0.038]; timed − random Δ
  adverse/effective −0.002 [−0.010, +0.005]).

## Stage 5 — Microstructure signal + skew
- `signals.microprice_signal` → reservation-price skew; its own ablation.
  The spec (primary, placebo, variant, grid, comparisons and reading) is
  pre-registered in docs/02 and was committed before any Stage 5 run.
- **Done when:** the no-look-ahead test covers the signal (and its placebo);
  step 1 (`signal_power.py`, the predictive power) has run and been reported
  before step 2 (`microprice.py`, the trading ablation); both ran on the
  13-stock basket and every top-50 day with results, aggregated with
  cluster-bootstrap intervals; the regression check passes.
- **Status (2026-12-14): done.** The regression check passed with the Stage 5
  code in place: 4 of 4 Stage 3 tests identical. Step 1 ran and was
  committed before any trading run. The signal predicts the mid at 1–60 s on
  333 stock-days, and the 10-minute placebo is about 0. Step 2 then ran on
  the 13-stock basket, with the coefficient grid, and on all 7 top-50 days.
  Coefficient 0 quotes exactly as OFF on all 13 stocks, and PnL reconciles on
  every run. The pre-declared reading: there is no evidence that the skew
  improves the maker's fills. Signal − placebo raises adverse selection /
  effective half-spread, with a universe interval that excludes 0 on the
  side of worse fills. It cuts fills by about half. Dollar PnL improves on
  large-tick stock-days only because fewer losing fills are taken. Numbers:
  `outputs/robustness/report.md` and the universe summary.
- **2026-12-15:** 2020-01-30 added: 8 days, 380 stock-days. Reading
  unchanged: signal − placebo adverse/effective +0.30 [+0.19, +0.42]. The
  queue-position diagnostic stays on its 7 declared days.
- **Diagnostic (2026-12-14, descriptive, after the results; pre-declared
  reading in docs/02):** the queue position of every OFF and signal fill on
  the 7 days. On large-tick stocks the skew moves fills to the back of the
  queue (+15 points [+13, +18]), but back fills are not more adversely
  selected than front fills (back − front −0.46 bps [−3.17, +1.08] under the
  signal). The explanation stays a hypothesis, partly supported. The shift
  to the back accounts for about 0.15 of the signal's 0.70 bps rise in
  adverse selection. In the point estimates most of the worsening is in
  front-of-queue fills (+5.00 vs +3.61 bps), and it is unexplained.
  EXPLORATORY (not pre-declared): an order that started alone on an empty
  or new price level fills worse than one that joined a queue, −1.03 bps
  [−1.73, −0.29] across all but the stress case. This is not significant on
  large-tick stocks alone.
- **Stage 5b dropped (2026-12-14).** It was to be proposed only if the
  diagnostic supported the explanation, and it did not. 2020-01-30, held out
  for it, was released as an ordinary day: it runs in the universe pipeline
  and is a Stage 6 test day trained on 2019-12-30.

## Stage 6 — Walk-forward validation
- `validation.py` + `scripts/walk_forward.py` per the Stage 6 primary spec
  in docs/02 (pre-registered 2026-12-14; it supersedes docs/04's grid and
  objective), across the top-50 days we have: calibrate on prior days only,
  test on the next. The days are 12 to 125 days apart, so this tests
  stability across different markets.
- **Done when:** per-day out-of-sample table with train−test gap and parameter
  stability, measured and reported (no sign required of test-day PnL).
- ✅ **Done 2026-12-15** on all 7 test days (2019-03-27 … 2020-01-30, each
  trained on the previous sample day): 337 out-of-sample stock-days, and
  all 340 in-sample runs reproduce their records (336 and 339 before the
  VXXB mapping, see "Data correction" below).
  - Pre-declared reading: out-of-sample calibration CHANGES the result in
    one measure, against the maker. All but the stress case: Δ
    adverse/effective +0.038 [+0.013, +0.064]; Δ realized +0.002 bps
    [−0.063, +0.067] and Δ net PnL −0.031 bps [−0.137, +0.068] do not move.
  - On the first 6 test days the adverse interval just included 0
    (+0.025 [−0.001, +0.052], computed before the VXXB mapping); the
    seventh, 2020-01-30, moved it.
  - Small-tick alone: Δ adverse/effective +0.074 [+0.041, +0.107].
  - Report: `outputs/robustness/report.md`, Stage 6.

## Stage 7 — Square-root-law + propagator inventory unwind
- Replace the linear terminal impact (`terminal_impact_bps`) with a
  square-root-law + propagator unwind cost, as an option, compared against the
  linear version. Spec pre-registered in docs/02 ("Phase 4 additions").
- ✅ **Done 2026-12-15** on 387 stock-days (8 days), accounting only.
  - Every model lowers net PnL with an interval excluding 0 (the
    pre-declared "matters"), but by little: Y = 1 gives −0.029 bps
    [−0.055, −0.011] against a headline of −1.69. The propagator gives
    −0.034.
  - No sign flips under Y = 1 or the propagator; two under Y = 2.
  - The headline stays linear.
  - Report: `outputs/robustness/report.md`, Stage 7.

## Data correction (2026-12-15): VXXB mapped to VXX on 2019-03-27
- **The rule.** The ticker map is only for renames of the same security
  (docs/02). The list's VXX is the Series B note, which traded as VXXB
  until it took the VXX ticker on 2019-05-02. So on 2019-03-27 VXXB is
  mapped to VXX. The user decided this from the record, before any rerun.
- **Code first.** The rule and its code were committed first (9891e34):
  `DAY_RENAMES` and `EXCLUSION_NOTES` in `make_top50_configs.py`, with the
  informedness map clustering on the fixed-list name.
- **The checks.**
  - VXXB on 2019-03-27 passes the same checks: export checks clean and 0
    depth-audit violations on 4,374,050 steps.
  - A fresh conversion from the raw file equals the archive, content for
    content.
- **What was added.** The stock-day went into every per-day test of the
  day, Stage 6 and Stage 8 step 1. In both, VXX on 2019-07-30 now trains
  on 2019-03-27. It also went into the informedness map.
- **What did not change.**
  - Every other stock's rows are identical to before.
  - VXX's previous-day Stage 6 runs on the later days are identical too;
    only its expanding window gained a day.
- **The new figures.** 387 stock-days (381 non-stress); Stage 6 has 337
  out-of-sample stock-days. No pre-declared reading changed. Old against
  new: `outputs/robustness/mapping_change/summary.md`, and the report's
  "Data correction" section.
- **2019-01-30.** VXX stays excluded there, with a note: VXXB was not
  checked, because the raw file had been deleted before the decision. It
  is not re-downloaded.

## Phase 4 additions (pre-registered 2026-12-14 in docs/02, in this order)
1. Stage 7 (above).
2. ~~Fee scenario~~ **dropped** (2026-12-14, before any run): results are
   pure market making only. Fees stay only in the existing realism
   sensitivity on the 13-stock basket.
3. **December 2025 recent-era block:** the 8 days 2025-12-08 to 12-18
   (11-28, a half-day, skipped). They are downloaded and verified one at a
   time within disk limits, and processed only after Stage 7. The same
   checks, the 2019 list with renames mapped, a half-cent tick flag, and
   Stage 6 day-to-day within the block. Reported separately; any
   December-only result is labelled "preliminary (N days)".
4. **Queue-priority-aware quoting** (`sim.queue_priority`): keep a resting
   order when the new target is at most one tick more aggressive. It is
   designed and checked on 2019 data only, and evaluated ONLY on the
   December 2025 block, with a "same rule, no priority" placebo and the
   pass rule fixed in docs/02.
   - 🔶 **Built 2026-12-15, design data run; evaluation waits for December.**
     The design runs (2019-07-30 basket, OFF / sticky / placebo) pass every
     mechanics check: PnL reconciles 39/39, the cap 39/39, every placebo
     re-entry at the back (7,874,667), 0 priority anomalies. On large-tick
     stocks sticky keeps an order where OFF would move it on about 35% of
     decision sides, and its time at the touch falls from about 0.55 to
     0.30. Design data, not evidence. Regression check passes.
4b. **Avellaneda–Stoikov paper checks** (after Stage 7, before the December
   processing; they need no December data):
   - AS-1, the paper's own simulation, replicated with our engine;
   - AS-2, exact inventory-limited quotes (Guéant–Lehalle–Fernandez-Tapia)
     against our closed form, simulated and on the 13-stock basket;
   - AS-3, finite horizon against our infinite mode on the basket.
   - ✅ **Done 2026-12-15.**
     - AS-1 matches all six rows of the paper's Tables 1–3.
     - AS-2: the exact quotes do not change the basket result. Δ net PnL
       is −0.253 bps [−0.710, +0.134], with large-tick fills falling
       because the exact quotes sit just beyond half a tick.
     - AS-3: finite mode leaves net PnL unchanged but ends the day with
       more inventory: +$83,673 [+53,590, +111,189].
     - Report: `outputs/robustness/report.md`, "The Avellaneda–Stoikov
       paper checks".
4c. **Informedness map** (descriptive, no strategy; after the A–S checks):
   markouts of every 2019–20 market order at 1/5/60 s, by size, sweep,
   time of day, VPIN bucket and prior SPY/QQQ move, per tick group. Also
   Kyle's lambda and PIN per stock-day, and their correlation with our
   maker's adverse selection. No strategy may use it until a rule is
   pre-registered and tested on held-out December data.
   - ✅ **Done 2026-12-15** on the 8 days (381 stock-days, 4.7 million
     market orders). 14 of the 20 comparisons exclude 0, and all 14
     survive Benjamini–Hochberg. More informed: larger orders, sweeps, the
     open. High VPIN is not (large-tick: slightly less informed).
   - Report: `outputs/robustness/report.md`, "The informedness map".
4d. **Stage 5 signal delay** (descriptive, report only; pre-registered in
   docs/02 on 2026-12-15, after the Stage 5 results, at the user's
   request): the microprice signal's hit rate and slope for the next mid
   change and over 1 s / 5 s when acted on 0, 1, 10 or 100 ms after the
   book changes, on the 2019–20 universe, against step 1's 10-minute
   placebo. No strategy changes on its result.
   - ✅ Run 2026-12-16 on all 8 days (387 stock-days; results 4b73949).
     Reading (pre-declared): the signal still predicts at every delay, in
     every group and for every target. Every delay costs predictive power,
     most of it by 1 ms (54–60% of the 0 ms edge left at 1 ms; 32–42% at
     100 ms, all but the stress case). Small-tick stocks lose more. The mid
     had already moved within 1 ms in 27% of decision points (reported
     only). No strategy changes.
5. **Stage 8: profitability attempt, pure market making, no rebates or fee
   income.** Three components, all fixed in docs/02 and designed on
   2019–20 only:
   - a cross-asset fair value from the last 5 s of SPY/QQQ (beta from
     earlier days; its predictive power reported first, with a 10-minute
     placebo);
   - selective quoting (spread ≥ its 5-minute median, volatility ≤ its
     30-minute median);
   - quotes widened ×2, only for stocks with a median spread of at least 3
     ticks on the training day (factor 1 on one-tick stocks and the ETFs).

   It is evaluated ONLY on the December 2025 block, against the plain
   maker and a time-shifted placebo. It passes per group (ETFs,
   large-tick, small-tick) only if net PnL per traded notional is above 0
   with an interval excluding 0.
   - 🔶 **Built 2026-12-15, design data run; evaluation waits for December.**
     Design data (2019–20 only): step 1 on the 2019–20 days, each with
     beta from the previous sample day, gives a 5-s hit rate of
     sign(beta_prior · x) of 0.541 [0.535, 0.547] against the placebo's
     0.499. The 2019-07-30 basket runs pass every mechanics check (PnL
     36/36, cap 36/36, out until 10:10 in 24/24). On the widened
     small-tick stocks Stage 8 fills fall to a handful (6, 7, 29 on three
     of the four), so a December group can rest on few stock-days with 30
     fills. Design data, not evidence. Regression check passes.
6. An RL market maker only if 1–5 are done with time to spare.
   (Superseded on 2026-12-15 by the pre-submission plan below, item 3.)

The Phase 4 write-up starts by 2026-12-17 regardless. Anything unfinished
stays in future work. (Superseded on 2026-12-15: runs freeze at the end of
2026-12-18, and 2026-12-19 is write-up only.)

## Pre-submission plan (user decision of 2026-12-15)

Future-work items built before submission, in the order 0 → 1a → 1b → 2 →
4 → 3. Each: spec committed to docs/02 before any run, OFF by default,
designed on 2019–20 data only, evaluated ONLY on the December 2025 block,
regression check after, tests per docs/06, a commit after each. Rebates
stay out. The December chain and the signal-delay run keep their place in
the queue; these runs queue after them. Runs freeze at the end of
2026-12-18; 2026-12-19 is write-up only (README, report, cleanup, tag
v1.0). Whatever has not run and been tested by the freeze stays future
work.
0. **One multiple-testing correction** over every December pass
   comparison: Benjamini–Hochberg at q = 0.05, computed once at the
   freeze. Spec `64978d6` (before any December result); code `e290473`.
1a. **Stage 8a, OFI as the fair value.** Spec `143578e`; code `399d6f9`.
1b. **Stage 8b, Hawkes and book-shock stay-out.** Spec `db8a2c1`; code
   `622b2ea`.
2. **A taker on extreme imbalance** (a separate strategy). Spec
   `3d3752a`; code `7dc5433`.
4. **Imbalance-timed cancels and joining newly formed levels.** Spec
   `3d3752a`; code `c672132` (simulator options), merged into main on
   2026-12-16 after the queued runs that import the simulator ended; the
   regression check passes (4 of 4 tests identical).
3. **A cross-entropy policy search over a six-parameter linear quoting
   policy** (user decision: CEM, described as exactly that, not deep RL).
   Spec `d1546e6`; code `87216bf`.

🔶 All built and tested, none run on data yet. Each spec waits for the
user's approval before its design run.

## Final title (decided 2026-12-14, after Stage 5, from what landed)
*Avellaneda–Stoikov Market Making on Nasdaq Order-Book Data: Queue-Position
Fills, Adverse Selection, and the Limits of Toxicity and Microprice Signals.*
The earlier default ("Inventory- and Adverse-Selection-Aware ... with
Microstructure Signals") was dropped. It would have claimed that the signals
made the maker adverse-selection aware, and Stages 4–5 found no evidence
that they do.

## Future work (not built)
Ideas that Stages 4–5 point to. None is built or scheduled here. Each would
need its own pre-registered spec in docs/02, and an evaluation on data not
used to design it.
- **Imbalance-timed cancels.** (Now pre-submission item 4, docs/02.) Use the order-book imbalance to decide when to
  CANCEL a resting order (its level is about to break), instead of which side
  to quote. Stage 5's skew moved the quote away from the thin side and kept
  the fills it should have avoided. A cancel acts on the order already in the
  queue, at the moment the signal says the level is going. **Cancelling at
  the front when the book leans against us is NOT supported by our
  exploratory data** (Stage 5 diagnostic, not pre-declared). On large-tick
  stocks, front fills taken when the book leaned against our side were no
  more adversely selected than the other front fills: +3.55 vs +3.78 bps in
  OFF, +4.47 vs +4.74 bps under the signal. A cancel keyed on that state
  would drop fills no worse than the ones it keeps. Another trigger would
  need its own evidence first.
- **Queue-priority-aware quoting.** Keep resting orders instead of
  re-posting them. On a large-tick book, the value of a quote is mostly its
  place in the queue. (The keep-resting half is now Phase 4 item 4.) **Joining newly formed price levels early is NOT
  supported by our exploratory data** (Stage 5 diagnostic, not
  pre-declared). An order that started alone on an empty or new level was
  more adversely selected than one that joined an existing queue: −1.03 bps
  [−1.73, −0.29] across all but the stress case, and −1.57 bps on
  small-tick stocks. Being first at a new level buys priority on fills that
  are worse, not better. On large-tick stocks alone the difference is not
  significant, so the data there do not favour joining early either.
- **Taking on extreme imbalance.** (Now pre-submission item 2, docs/02.) Cross the spread only when the imbalance
  is extreme: a taker strategy, different from market making, and kept
  separate from it. Step 1's predictive power is the input it would use.
- **Maker rebates.** Treat exchange rebates as a core part of large-tick
  economics, not an afterthought. On a one-tick stock the half-spread is
  half a cent per share, the same order as a maker rebate, so the rebate is
  a large part of what a fill can earn. The headline runs with no fees
  (`docs/03`); a rebate scenario would need its own assumptions about the fee
  tier.
- **An RL market maker** (from Stage 7's scope).
