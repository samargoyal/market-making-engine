# Cross-entropy policy-search maker (December 2025, preliminary (1 day))

Pre-registered in docs/02; `scripts/robustness/cem_maker.py`. A cross-entropy search over a six-parameter linear quoting policy, not deep RL, trained on 2019–20 only (AAPL, MSFT, FB, TSLA on three days). Learned theta: +0.710, -3.680, -0.015, +1.317, +0.980, +0.917. Days: 2025-12-08.

## Pass rule (fixed before any run; all but the stress case)

| condition | primary: net PnL difference, $ per stock-day [95% CI] | one-sided p | holds | secondary: net PnL difference, bps of traded notional [95% CI] |
|---|---|---|---|---|
| (a) CEM − OFF | +1,888 [+1,312, +2,603] | 0.0005 | yes | -2.215 [-6.446, +1.793] |
| (b) CEM − placebo | +34 [-11, +83] | 0.0770 | no | -1.059 [-3.933, +1.391] |

**Outcome (raw): the learned policy beats A–S, but not through the imbalance.** The Benjamini–Hochberg correction over the December family is applied once, at the freeze. The bps column is secondary (added at the user's request on 2026-12-16, before any December run): paired per stock-day like the primary, not part of the pass rule and not in the family.

## By tick group (beside the pass rule)

| group | stock-days (stocks) | run | fills | net PnL ($) | net PnL (bps of notional) | realized (bps) | adverse / effective | inventory std | steps at cap |
|---|---|---|---|---|---|---|---|---|---|
| large-tick stocks | 16 (16) | off | 275,309 | -2,552 [-4,220, -1,274] | -1.71 [-3.03, -0.65] | -1.58 [-2.87, -0.63] | 1.708 [1.640, 1.786] | 315 | 0.000 |
| large-tick stocks | 16 (16) | cem | 6,270 | -273 [-462, -103] | -5.04 [-14.00, +2.62] | -0.70 [-4.18, +3.16] | 1.976 [1.136, 2.981] | 100 | 0.000 |
| large-tick stocks | 16 (16) | placebo | 7,599 | -305 [-527, -104] | -2.50 [-14.86, +10.89] | -2.24 [-5.39, +0.30] | 2.168 [1.160, 3.418] | 113 | 0.000 |
| small-tick stocks | 25 (25) | off | 84,397 | -1,865 [-2,472, -1,346] | -1.60 [-2.05, -1.21] | -1.91 [-2.74, -1.28] | 2.089 [1.927, 2.266] | 116 | 0.000 |
| small-tick stocks | 25 (25) | cem | 3,454 | -227 [-463, -26] | -2.76 [-7.66, +1.54] | -2.57 [-4.60, -0.55] | 1.718 [1.235, 2.195] | 82 | 0.000 |
| small-tick stocks | 25 (25) | placebo | 4,341 | -263 [-504, -50] | -2.47 [-6.70, +2.05] | -2.91 [-5.06, -0.98] | 1.787 [1.332, 2.312] | 84 | 0.000 |
| stress case | 1 (1) | off | 536 | -975 [n/a, n/a] | -12.65 [n/a, n/a] | -9.33 [n/a, n/a] | 1.230 [n/a, n/a] | 6,849 | 0.000 |
| stress case | 1 (1) | cem | 0 | +0 [n/a, n/a] | n/a | n/a | n/a | 0 | 0.000 |
| stress case | 1 (1) | placebo | 0 | +0 [n/a, n/a] | n/a | n/a | n/a | 0 | 0.000 |
| training stocks (non-stress) | 3 (3) | off | 35,126 | -3,416 [-5,425, -2,084] | -0.37 [-0.43, -0.33] | -0.39 [-0.48, -0.33] | 1.806 [1.598, 1.961] | 36 | 0.000 |
| training stocks (non-stress) | 3 (3) | cem | 973 | -234 [-903, +527] | +0.51 [-2.02, +4.69] | -0.67 [-1.16, -0.19] | 1.612 [1.139, 2.174] | 44 | 0.000 |
| training stocks (non-stress) | 3 (3) | placebo | 1,438 | -296 [-1,014, +425] | +0.25 [-1.61, +3.08] | -0.42 [-0.81, +0.15] | 1.380 [0.883, 1.632] | 41 | 0.000 |

| group | CEM − OFF: net PnL (bps) | CEM − OFF: fills | CEM − placebo: net PnL (bps) |
|---|---|---|---|
| large-tick stocks | -4.262 [-13.065, +3.308] | -16,815 [-29,467, -6,653] | -2.538 [-10.172, +2.501] |
| small-tick stocks | -1.151 [-6.032, +3.190] | -3,238 [-5,030, -1,891] | -0.289 [-2.241, +1.816] |
| stress case | n/a | -536 [n/a, n/a] | n/a |
| training stocks (non-stress) | +0.880 [-1.694, +5.119] | -11,384 [-20,148, -5,391] | +0.259 [-0.423, +1.612] |

**Mechanics checks:** PnL reconciles in 126 of 126 runs; |q| within the cap in 126 of 126.

