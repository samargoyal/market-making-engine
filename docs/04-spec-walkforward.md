# 04 — Spec: walk-forward out-of-sample validation

> **Superseded in part (2026-12-14).** The Stage 6 primary spec in
> docs/02 ("Stage 6 PRIMARY SPEC") is what runs. It keeps this doc's
> structure (fit on earlier days only, test on the next, train − test gap,
> parameter stability). It drops the grid search, the objective and the
> "mean test-day PnL > 0" acceptance: since 2026-12-13 nothing is tuned and
> there are no profitability gates (docs/07).

**Why:** parameters fit on one day are overfit by construction. Any reader will
ask how the result was validated. This turns a single in-sample PnL into a defensible
out-of-sample result.

## Structure
- Order the available days `d_1 … d_N` (LOBSTER sample days, Databento days, or
  synthetic seeds while developing).
- For each test day `d_i`: fit on a **rolling or expanding window** of prior days,
  evaluate on `d_i`. The test day is NEVER touched during fitting.
- **Estimate, don't fit, the physical params:**
  - `sigma` = mid vol over the holding horizon, per sqrt(second), on the train
    days (`calibration.sigma_at_horizon(df, tau)`; not the per-event
    `calibrate_sigma`, which is flicker on a thin book).
  - `kappa` = backed out of the train days' median touch half-spread
    (`calibration.calibrate_kappa`), and `A` from their touch hit rate
    (`calibration.calibrate_intensity_A`), as in Stage 2 but out of sample.
- **Fit only the policy knobs** on the train window: `gamma`, `signal_coef`,
  `min_half_spread`. Any signal model is refit on train only (no look-ahead).
- **Objective** (pluggable): net PnL penalized by inventory variance, or daily
  Sharpe. Keep it a function so it's swappable.

## Report (this is the whole point)
Per test day: chosen params, train metric, test metric. Aggregate:
- mean / median daily PnL, Sharpe across days, worst day, % profitable days
- **train − test gap** (overfitting diagnostic)
- **parameter stability** across windows — if `gamma` lurches >~2× between
  adjacent windows, you're overfitting; flag it.

## Interface
```
calibrate_sigma(df) -> float
calibrate_kappa(fills) -> float          # optional
walk_forward(days, param_grid, fit_window, objective) -> pandas.DataFrame
  # one row per test day: {day, params, train_metric, test_metric, pnl, sharpe, ...}
```
`days` is a list of market-state DataFrames (or paths). `param_grid` is a dict of
lists for grid search; keep it small to start. `fit_window` is the number of
prior days (or `"expanding"`).

## Acceptance tests
- On ≥5 synthetic seeds, mean test-day PnL > 0 with a modest train−test gap.
- A deliberately look-ahead signal is caught (test that fitting cannot see the
  test day — e.g. corrupt the test day and confirm train metrics are unchanged).
- `calibrate_sigma` recovers the known sigma of a synthetic day within tolerance.

## Guardrails
- No test-day information leaks into feature construction, scaling, or parameter
  choice.
- Report results as a table, not a single cherry-picked number.
