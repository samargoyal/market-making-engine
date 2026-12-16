# CLAUDE.md — project context for Claude Code

> Claude Code reads this file automatically at the start of every session.
> It is the single source of truth for what we are building and how. Read the
> linked `docs/` files when you work on the matching stage. Keep this file
> updated as the project evolves.

## Project

**Title (final, 2026-12-14):** *Avellaneda–Stoikov Market Making on Nasdaq
Order-Book Data: Queue-Position Fills, Adverse Selection, and the Limits of
Toxicity and Microprice Signals* (decided after Stage 5; `docs/07-roadmap.md`).

**One-liner:** An equity market-making engine that quotes a two-sided market on
real Nasdaq limit-order-book data with Avellaneda–Stoikov inventory control,
fills its quotes against true queue position, measures the adverse selection
of those fills, and attributes its PnL honestly.

**Scope (2026-12-13):** every stage is built, in order, each only after the
previous one is finished, tested and committed: 4 toxicity-aware quoting,
5 microprice skew, 6 walk-forward, 7 a square-root-law + propagator inventory
unwind (deep RL is future work; a cross-entropy linear-policy maker is pre-submission item 3). Every new feature is a config option,
OFF by default; after each stage `scripts/regression_check.py` proves the
Stage 3 results unchanged. No profitability gates, no tuning to make results
look good. (From 2026-12-05 to 12-13 the scope was frozen at Stages 0–3 for
the robustness work in `outputs/robustness/` and the top-50 universe.)

**Why it exists:** a portfolio project about **pricing and risk control**, not
latency: quoting theory, realistic fills, adverse-selection measurement and
clean PnL attribution. See `docs/01-overview.md`.

**Reference books** (the intellectual backbone):
- Cartea–Jaimungal–Penalva, *Algorithmic and High-Frequency Trading* → the AS
  stochastic-control quoting policy.
- Harris, *Trading and Exchanges* → spread decomposition, dealer/inventory intuition.
- Bouchaud–Bonart–Donier, *Trades, Quotes and Prices* → LOB stylized facts,
  order-flow long memory, queue mechanics behind the fill model.

## Golden rules (read before writing any code)

1. **Small, pure, testable functions.** Each module does one thing. Write the
   pytest cases in the SAME change as the code they test.
2. **Stable interfaces.** The function signatures in `docs/02-architecture.md`
   are a contract. Don't change them without updating that doc and all callers.
3. **No look-ahead, ever.** A signal/feature at step `t` may only use information
   available up to and including `t`. This is the fastest way to a fake-good
   result; guard against it explicitly and test for it.
4. **Determinism.** Everything stochastic takes a seeded `numpy` RNG. Tests must
   be reproducible. No network access inside tests.
5. **Honest accounting.** The PnL attribution identity
   `total == spread_capture + inventory_holding_pnl` must reconcile to ~0
   (float). If it doesn't, the bug is in the accounting, not the market — stop
   and fix it. This reconciliation is a test, not a nicety.
6. **Never fabricate data or results.** If real data isn't present, run on the
   synthetic generator and say so. Don't hardcode numbers into the README.
7. **Calibrate parameters to scale** (see the cheatsheet below) — the AS formula
   is unit-sensitive and silently produces absurd spreads if mis-scaled.
8. **Untrusted downloaded data** goes in its own folder under `data/`; never
   execute anything from a data directory. Keep large data out of git.

## Parameter calibration cheatsheet (hard-won — do not re-learn the hard way)

Since Stage 2, `calibration.enabled` fits sigma, gamma, kappa and A to the
loaded data (`mm_engine/calibration.py`). These rules explain what it does,
and what goes wrong when the parameters are set by hand.

**What calibration reduces the quotes to.** Under calibration, the quotes are the mid ± the day's median touch half-spread `h`, with a linear inventory skew: `bid, ask = mid - k*q ∓ h`, `k = 4*S*h / cap` (`S = skew_spreads_at_half_cap`), then rounded passively onto the tick grid, kept post-only and capped. kappa is backed out so the AS half-spread is exactly `h`, and gamma so that `q = cap/2` moves the reservation price `S` spreads, so sigma and tau cancel out of the posted quotes. The Avellaneda–Stoikov machinery only sets those two numbers. It adds no information about where to quote beyond the median spread and the cap.

- **Units first.** Time is the frame's `time` column: seconds on LOBSTER, steps
  on synthetic data. `sigma` is price per sqrt(time unit), and `tau`
  (`quoter.horizon`) is in time units, so `sigma^2 * tau` is the variance of
  the mid over the holding horizon. Mixing a per-event sigma with a horizon in
  seconds silently mis-scales everything.
- **`sigma`:** estimate it over the holding horizon (`sigma_at_horizon`), not
  per event. On a thin book the per-event mid change is flicker that reverts:
  on BX, AAPL's 1-second sigma implies ~$43 a day against ~$4 real. On the
  main Nasdaq book the signature is flat (AAPL 0.0113–0.0116 per sqrt(s) from
  1 s to 30 min). Check it (`scripts/stylized_facts.py`); it should be flat by
  `tau`. Never leave sigma at a synthetic default on real data.
- **`kappa` scale:** the AS half-spread ≈ `1/kappa` (plus a small inventory
  term). A half-cent half-spread needs `kappa ~ 200` **per price unit**. A
  small kappa (e.g. 1.5) produces a ~$0.64 half-spread, so quotes never reach
  the touch and nothing fills. Calibration backs kappa out of the market's
  median touch half-spread.
- **`gamma` scale:** the inventory skew is `q * gamma * sigma^2 * tau`, so
  gamma's size depends on the units of q and sigma: there is no universal
  "O(1–10)". Calibration sets it so the reservation price moves
  `skew_spreads_at_half_cap` spreads at half the cap. Main-venue AAPL, in
  shares and $/sqrt(s), gives gamma ≈ 0.022 at its 6.7 s queue-model
  holding time (0.1 at 1.5 s, 0.0025 at 60 s). Too small → inventory is
  uncontrolled, rides trends to the position cap, and you bleed.
- **Sanity targets on real data:** inventory mean-reverting around 0 without
  pinning the cap. Our realized half-spread is NOT a target since Stage 3:
  queue fills are adversely selected for real (main-venue AAPL −0.0037 and
  MSFT −0.0056 at 60 s), and there is no profitability gate. The per-step
  fill rate depends on the step size, so compare fills per second with the
  market's order rate. The queue model takes 13–17% of the market's touch
  hits; IntensityFill's 50–70% was the flow-blind artifact of sitting at the
  front of the queue. The Stage 3 gate is relative: the queue model's fill
  rate below IntensityFill's, and its adverse selection above by z > 2.
- **Queue position needs order ids and print prices.** On LOBSTER/ITCH,
  `fill.queue_mode: auto` uses true queue position (`lob.OrderFlow`). Decide
  whether an aggressor reached us from the execution's PRINT price:
  price-to-comply orders display at p but trade a tick better, ahead of p's
  queue. Keep `sim.freeze_within_timestamp` on, so no order appears or is
  replaced inside a same-timestamp sweep.
- **The market's realized half-spread can be negative** at a 60 s markout
  (BX AAPL −0.045; main-venue MSFT −0.004, ≤ 0 from 1 s to 300 s). That is a
  fact about the market:
  report its level and zero crossing, gate only effective ≥ realized, and
  never move the markout horizon to make a check pass.
- **Holding time vs tau:** set `tau` to the maker's FIFO holding time, which
  the backtest reports. It depends on the fill model: main-venue AAPL holds
  6.7 s and MSFT 9.0 s under the queue model, against 1.5 s and 2.2 s under
  IntensityFill. Under the skew-target gamma, re-estimating sigma there
  changes gamma, and kappa by a hair through its finite-gamma term; the
  quotes do not change. Queue runs are bit-identical across tau (kappa never
  enters their fills); IntensityFill moves by a fill or two. tau starts to
  matter once gamma is held fixed across days (Stage 6).

## Architecture (full interfaces in `docs/02-architecture.md`)

| Stage | Module (`mm_engine/`) | Responsibility |
|------|-----------------------|----------------|
| 0 | `schema.py` | Canonical column lists, timing convention, `validate_market_state` |
| 0 | `config.py` | Load `config.yaml`; build data/quoter/fill model from it |
| 0 | `synth.py` | Synthetic informed-flow LOB so the engine runs with no data |
| 1→3 | `lob.py`, `databento.py` | Load real data → the canonical market-state frame; exact row-alignment audit; order-level `OrderFlow` for true queue position (3) |
| 1 | `stylized_facts.py` | Spread/depth distributions, order-sign long memory, touch flow (any loader) |
| 0→2 | `avellaneda_stoikov.py` | Reservation price + optimal spread (signal skew, toxicity widen) |
| 2 | `calibration.py` | sigma at the holding horizon, gamma, kappa, A from the data; volatility signature |
| 0→3 | `fill_model.py` | `IntensityFill` baseline (0) + **queue-carry** fills (3): true queue position from order ids, proportional without — NO free mid fills (`docs/03`) |
| 2→4 | `adverse_selection.py` | Harris effective/realized split, ours and the market's (2); VPIN-style toxicity (4) |
| 5 | `signals.py` | Microprice / order-book-imbalance fair-value signal |
| — | `simulator.py` | The backtest event loop; tick-grid post-only quotes (2); no acting inside one matching event (3) |
| 6 | `attribution.py` | PnL decomposition + risk metrics + inventory dynamics (2) |
| 1→6 | `validation.py` | sigma-mismatch warning (1); Stage 2 / Stage 3 acceptance verdicts (2, 3); walk-forward OOS validation (6, `docs/04`) |

**Canonical market-state schema** — every data loader MUST emit a DataFrame with
exactly these columns (level-1 / touch), one row per step:
```
time, mid, best_bid, best_ask, bid_sz, ask_sz, mo_buy_vol, mo_sell_vol,
bid_add_vol, bid_cancel_vol, ask_add_vol, ask_cancel_vol
```
(the four add/cancel columns power the queue-carry fill model; a loader that
can't produce them sets them to 0 and the model falls back to net-size estimate).

## Build order

Follow `docs/07-roadmap.md`. Short version (Stages 4–7 are built from
2026-12-13, each OFF by default, measured and reported rather than gated):
0. Scaffold + synthetic generator + smoke test (pipeline green end-to-end),
   including `ASQuoter` + `IntensityFill` (pulled forward from Stage 2). ✅
1. Real data loader (LOBSTER sample first, then Databento MBO) + stylized facts.
   🔶 Accepted: the loader is done and verified on the Nasdaq BX and main
   Nasdaq sample ITCH days (AAPL, MSFT) via itch-book, with 0 depth-audit
   violations. Caveat: long memory is confirmed on AAPL only, on both venues
   (`docs/07-roadmap.md`).
2. Calibrate the AS quoter + intensity fill on real data; meet the Stage 2 bar.
   ✅ Acceptance passed on the main Nasdaq book (2019-07-30, AAPL and MSFT):
   sigma at the holding time (1.5 s / 2.2 s), units consistent, kappa from the
   real half-spread, gamma for inventory control. Every gate passes on both;
   the market's realized half-spread is ≤ 0 at 60 s on both (reported, not
   gated). Main-venue long memory: AAPL passes, MSFT doesn't (low power,
   `docs/07-roadmap.md`).
3. **Queue-carry fill model** (`docs/03`) — the biggest realism jump. Its
   regression baseline is `IntensityFill`. The engine has exactly two fill
   models (no `flow` model). ✅ Acceptance passed on the main Nasdaq book
   (AAPL, MSFT), with true queue position from order ids. The fill rate is
   0.26× / 0.20× IntensityFill's, and adverse selection is 0.0102 / 0.0111 vs
   ~0 (z 5.9 / 7.0). Our realized half-spread is ≤ 0 at every markout from
   1 s to 300 s. tau = the queue-model holding time (6.7 s / 9.0 s).
4. Toxicity-aware quoting + the ON/OFF ablation (`sim.use_toxicity`, OFF by
   default; spec pre-registered in docs/02). ✅ Built, tested, measured on the
   13-stock basket and 381 top-50 stock-days (8 days); the regression check
   passes. Result: widening in the day's top 10% of VPIN-style toxicity cuts
   fills by 7.6% (8.9% large-tick, 4.3% small-tick) but leaves the per-fill
   split unchanged (Δ realized +0.004 bps [−0.020, +0.038] across
   stock-days); dollar PnL and drawdown improve only because fewer losing
   fills are taken (PnL per traded notional +0.006 bps, n.s.). A
   random-timing control (added after the results, labelled post-hoc)
   shuffles the same widening in time: timed − random is 0 on every measure
   (Δ adverse/effective −0.002 [−0.010, +0.005]), so there
   is no evidence the detector's timing matters. See
   `outputs/robustness/universe/summary.md`.
5. Microstructure signal + reservation-price skew + its ablation
   (`sim.use_signal`, OFF by default; spec pre-registered in docs/02). ✅
   Built, tested, measured on the 13-stock basket and 381 top-50 stock-days
   (8 days); the regression check passes. Step 1: the microprice predicts
   the mid (slope 0.17–0.41 at 1–60 s, event-time hit 60.6%; the 10-min
   lagged placebo is about 0). Step 2: the skew does not improve the fills.
   Signal − placebo raises adverse/effective by +0.30 [+0.18, +0.41] and
   lowers the realized half-spread by 0.60 bps, with fills 928k → 471k. The
   skew backs off the side the move is headed to. Its dollar PnL gain on
   large-tick stocks is only from fewer losing fills, and it loses on
   small-tick stocks. A descriptive queue-position diagnostic (after the
   results, reading pre-declared, on the 7 declared days): on large-tick
   stocks the skew moves fills
   to the back of the queue (+15 points), but back fills are not worse
   (back − front −0.42 bps [−3.11, +1.11]), so the "back of the queue"
   explanation stays a hypothesis, partly supported. The shift explains
   ~0.15 of the 0.69 bps rise. Most of the worsening is in front-of-queue
   fills and is unexplained. Stage 5b (imbalance-timed cancels) was dropped;
   2020-01-30 is an ordinary day.
6. **Walk-forward validation** (spec pre-registered in docs/02; supersedes
   `docs/04`'s grid). ✅ Built, tested, measured on all 7 test days (each
   trained on the previous sample day, 12 to 125 days earlier): 337
   out-of-sample stock-days, every in-sample run reproducing its record.
   Reading (pre-declared): out-of-sample calibration CHANGES the result in
   one measure, against the maker. On the 332 non-stress stock-days,
   out-of-sample − in-sample adverse/effective is +0.038 [+0.013, +0.064]
   (about 2% of its level); realized +0.002 bps [−0.063, +0.067] and net
   PnL −0.031 bps [−0.137, +0.068] do not move; the conclusion holds in
   320 / 332 (326 in sample). On the first 6 test days the interval just
   included 0 (+0.025 [−0.001, +0.052], before the VXXB mapping);
   2020-01-30, the seventh (declared
   in advance), moved it. Small-tick stocks alone: +0.074 [+0.041, +0.107],
   with more fills; large-tick unchanged. h is the stable parameter (median
   ratio 1.000); tau, gamma and sigma drift. LK and BYND were skipped on
   07-30, and VXX on 03-27 (run as VXXB; 01-30 not checked): no earlier
   calibration.
7. **Square-root-law + propagator inventory unwind** (`sim.unwind_cost`,
   accounting only, linear by default; spec pre-registered in docs/02). ✅
   Built, tested, measured on 387 stock-days (8 days). Every linear charge
   matches its record, and the propagator is fitted on every stock-day.
   Reading (pre-declared): every model matters, lowering net PnL with an
   interval excluding 0, but by little. The primary sqrt law (Y = 1) gives
   −0.029 bps of traded notional [−0.055, −0.011], about 2% of the
   headline's −1.69; the propagator gives −0.034. The maker ends nearly
   flat (median $8,808, 0.009% of the day's volume). No sign flips under
   Y = 1 or the propagator. The headline stays linear. An RL maker is
   future work.
- **A–S paper checks** (AS-1 to AS-3, spec pre-registered in docs/02; options
  `fill.intensity_probability`, `quoter.model: glft_exact`,
  `calibration.finite_reference`, all OFF by default). ✅ Run 2026-12-15.
  AS-1: in the paper's own world our engine matches all six rows of its
  Tables 1–3. On real data its fill assumption is the one that fails:
  flow-blind fills give adverse selection ≈ 0, queue fills 1.81× the
  effective half-spread. AS-2: the exact inventory-limited quotes (GLFT)
  do not change the basket result (Δ net −0.253 bps [−0.710, +0.134],
  Δ inventory std +0.010 [−0.017, +0.037]). With the closed form's κ they
  sit 5–9% beyond half a tick at q = 0, so on large-tick stocks they quote
  a tick behind the touch and fills fall 48–99%. AS-3: the finite horizon
  leaves net PnL unchanged (+0.015 [−0.022, +0.048]) but ends the day
  with more inventory (+$83,673 [+53,590, +111,189] of |q_T|), because
  its skew fades to 0 at the close. The headline keeps the closed-form,
  infinite-horizon quotes.
- **Queue-priority quoting** (`sim.queue_priority`, OFF; placebo
  `sim.queue_priority_placebo`) and **Stage 8** (`sim.cross_asset`,
  `sim.selective`, `sim.widen_factor`, all OFF; `mm_engine/cross_asset.py`,
  `scripts/robustness/stage8.py`): 🔶 built and tested 2026-12-15, design
  data run on 2019 only (every mechanics check passes; Stage 8 step 1 on
  2019–20: 5-s hit rate 0.541 vs placebo 0.499), regression check passes.
  Both are evaluated ONLY on the December 2025 block, labelled
  "preliminary (N days)" (`docs/07-roadmap.md`). First December day
  (2025-12-08, 42 stock-days) run 2026-12-16 (7b0ce03): queue priority
  passes (a) and fails (b); Stage 8 passes in no group. Their one-sided
  p-values join the Benjamini–Hochberg family at the freeze.
- **Informedness map** (descriptive, no strategy; spec pre-registered in
  docs/02). ✅ Run 2026-12-15 on the 8 days (381 stock-days, 4.7 million
  market orders). Market orders are informed on average (+3.07 / +2.02 bps
  at 60 s, large- / small-tick). 14 of the 20 pre-declared comparisons
  exclude 0 and all 14 survive Benjamini–Hochberg. More informed: larger
  orders, sweeps, the open. Not high VPIN: on large-tick stocks it is
  slightly less informed (−0.23 bps). Kyle's lambda ranks stock-days like
  our adverse selection in bps (ρ +0.78) but weakly as a share of the
  spread (+0.21); PIN barely. No strategy may use it until pre-registered
  and tested on held-out December data.
- **Data correction (2026-12-15, rule-based):**
  - The ticker map (renames of the same security only, docs/02) maps VXXB
    to VXX on 2019-03-27. VXXB took the VXX ticker on 2019-05-02.
  - The stock-day passes the same checks. Every 2019–20 number that moved
    was regenerated, and no pre-declared reading changed.
  - Old against new: the report's "Data correction" section and
    `outputs/robustness/mapping_change/summary.md`.
  - VXX stays excluded on 2019-01-30. VXXB was not checked there: the raw
    file was deleted before the decision, and it is not re-downloaded.
- **Stage 5 signal delay** (descriptive, report only; spec pre-registered
  in docs/02 on 2026-12-15, after the Stage 5 results, at the user's
  request; `mm_engine/signal_delay.py`, `scripts/signal_delay.py`). ✅
  Run 2026-12-16 on the 8 days (387 stock-days; 4b73949). It measures the
  microprice signal's hit rate and slope (next mid change, 1 s, 5 s) when
  acted on 0, 1, 10 or 100 ms after the book changes. Reading
  (pre-declared): it still predicts at every delay, and every delay costs
  predictive power, most of it by 1 ms (54–60% of the 0 ms edge left at
  1 ms, 32–42% at 100 ms, all but the stress case); small-tick stocks lose
  more. No strategy changes on its result.
- **Pre-submission plan (2026-12-15, user decision; `docs/07-roadmap.md`):**
  future-work items built before submission, order 0 → 1a → 1b → 2 → 4 → 3,
  each spec in docs/02 before any run, OFF by default, designed on 2019–20
  only, evaluated ONLY on December 2025; rebates stay out. Runs freeze at
  the end of 2026-12-18; 2026-12-19 is write-up only.
  - 0: one Benjamini–Hochberg (q = 0.05) over every December pass
    comparison, computed once at the freeze (`mm_engine/multiple_testing.py`).
  - 1a Stage 8a (OFI fair value, `sim.fair_value`), 1b Stage 8b (Hawkes and
    book-shock stay-out, `sim.stay_out`), 2 a taker on extreme imbalance
    (`mm_engine/taker.py`), 4 imbalance-timed cancels and new-level joins
    (`sim.imbalance_cancel`, `sim.join_new_levels`; per-side `active` and
    `join` in `simulator.run`), 3 a cross-entropy policy search over a
    six-parameter linear quoting policy (`mm_engine/cem.py`; never called
    deep RL).
  - 🔶 All built and tested; none run on data; each spec waits for approval.
    Item 4 merged into main 2026-12-16 (c672132); the regression check
    passes (4 of 4 tests identical). Items 1a, 1b, 2 and 3 change no
    engine file.
- **Report additions (2026-12-15):** a Related work section (VisualHFT
  R-002 on imbalance; Stage 5 as the passive test), Andersen–Bondarenko
  (2014, 2015) and VisualHFT R-003 on VPIN in Stage 4, and a
  pre-registration timeline appendix (`scripts/prereg_timeline.py`,
  checked from git).

A stage is DONE only when its tests pass AND its result is reproducible from a
single command. See `docs/06-testing.md`.

## Testing (full plan in `docs/06-testing.md`)

- `pytest tests/` is the gate. Every module ships with unit + property tests.
- Key invariants to assert: PnL reconciliation == 0; inventory within cap;
  no-look-ahead; queue model gives lower fill-rate + higher adverse selection
  than the naive `IntensityFill`; order-mode queues exactly equal a FIFO
  exchange replaying the day with our order in it; stylized facts in the
  right regime.
- "Testing the bot" = backtest on historical LOB data + the ablations +
  walk-forward out-of-sample, NOT a single in-sample PnL number.

## Conventions

- Python 3.11+, `numpy`/`pandas`/`scipy`/`pyyaml`/`matplotlib`. Deps in
  `requirements.txt`. Use a venv.
- Config lives in `config.yaml` (git-ignored); no magic numbers in code. The
  committed `config.yaml.example` must run at the current stage. Scripts fall
  back to it when `config.yaml` is missing.
- Venv at `.venv/`. Gate: `.venv/Scripts/python -m pytest -q`. One-command
  backtest: `.venv/Scripts/python scripts/run_backtest.py`.
- Package import root is the repo root; scripts add it to `sys.path`.
- Commit per stage with a message naming the stage and its test status.
