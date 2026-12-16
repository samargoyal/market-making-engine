# Stage 8b: stay out when order flow is self-exciting or the book is shocked (design data, 2019-07-30 basket; not evidence (1 day))

Pre-registered in docs/02 ("Stage 8b"); `scripts/robustness/stage8b.py`. Stage 8b = Stage 8 + out while the Hawkes branching ratio of market-order arrivals is in the day's top 10% so far, or within 30 s of a book shock (spread ≥ 2× or depth ≤ 0.5× its trailing 5-min median); the placebo takes every input 10 minutes earlier. No rebates or fees. Days: 2019-07-30.

## Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | ratio of sums (bps) | passes | one-sided p |
|---|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 2 (2) | stage8b | -0.168 [-0.393, +0.077] | 300-s blocks within each stock-day | -0.163 | no | 0.9150 |
| ETFs (SPY, QQQ, IWM) | 2 (2) | placebo | -0.120 [-0.360, +0.095] | 300-s blocks within each stock-day | -0.110 | no | 0.8436 |
| ETFs (SPY, QQQ, IWM) | 2 (2) | hawkes | -0.181 [-0.232, -0.137] | 300-s blocks within each stock-day | -0.148 | no | 1.0000 |
| ETFs (SPY, QQQ, IWM) | 2 (2) | shock | -0.161 [-0.504, +0.184] | 300-s blocks within each stock-day | -0.145 | no | 0.8296 |
| large-tick stocks | 6 (6) | stage8b | -0.212 [-1.017, +0.651] | 300-s blocks within each stock-day | -0.525 | no | 0.6682 |
| large-tick stocks | 6 (6) | placebo | -0.384 [-0.631, -0.127] | 300-s blocks within each stock-day | -0.557 | no | 0.9985 |
| large-tick stocks | 6 (6) | hawkes | -0.534 [-0.688, -0.388] | 300-s blocks within each stock-day | -0.490 | no | 1.0000 |
| large-tick stocks | 6 (6) | shock | -0.198 [-0.969, +0.623] | 300-s blocks within each stock-day | -0.575 | no | 0.6592 |
| small-tick stocks | 4 (4) | stage8b | n/a | 300-s blocks within each stock-day | -1.594 | no | n/a |
| small-tick stocks | 4 (4) | placebo | n/a | 300-s blocks within each stock-day | +31.456 | no | n/a |
| small-tick stocks | 4 (4) | hawkes | +6.071 [+1.653, +10.614] | 300-s blocks within each stock-day | +4.924 | PASSES | 0.0025 |
| small-tick stocks | 4 (4) | shock | n/a | 300-s blocks within each stock-day | -1.594 | no | n/a |

**Verdicts (raw; the Benjamini–Hochberg correction over the December family is applied once, at the freeze):** ETFs (SPY, QQQ, IWM): does not pass; large-tick stocks: does not pass; small-tick stocks: does not pass. `hawkes`, `shock` reported only.

## Stage 8b − placebo, − Stage 8, − OFF (paired per stock-day; cluster bootstrap over stocks)

| group | comparison | net PnL (bps of notional) | realized (bps) | adverse / effective | fills |
|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | Stage 8b − placebo | -0.047 [-0.053, -0.042] | -0.152 [-0.288, -0.016] | +0.600 [+0.086, +1.114] | -54 [-74, -35] |
| ETFs (SPY, QQQ, IWM) | Stage 8b − stage8 | -0.023 [-0.023, -0.022] | -0.115 [-0.146, -0.084] | +0.538 [+0.508, +0.568] | -1,460 [-2,162, -757] |
| ETFs (SPY, QQQ, IWM) | Stage 8b − off | -0.072 [-0.098, -0.045] | -0.155 [-0.224, -0.086] | +0.698 [+0.525, +0.872] | -5,166 [-7,771, -2,560] |
| large-tick stocks | Stage 8b − placebo | +0.172 [-0.230, +0.608] | -0.129 [-0.531, +0.217] | +0.474 [-0.288, +1.638] | -120 [-264, -9] |
| large-tick stocks | Stage 8b − stage8 | +0.345 [+0.013, +0.756] | -0.059 [-0.372, +0.207] | +0.311 [-0.264, +1.175] | -792 [-1,237, -446] |
| large-tick stocks | Stage 8b − off | +0.385 [+0.037, +0.838] | -0.065 [-0.358, +0.172] | +0.308 [-0.285, +1.171] | -5,250 [-6,716, -3,911] |
| small-tick stocks | Stage 8b − placebo | -8.656 [n/a, n/a] | -1.544 [n/a, n/a] | +0.787 [n/a, n/a] | -2 [-6, +2] |
| small-tick stocks | Stage 8b − stage8 | +5.008 [+4.648, +5.368] | +1.473 [-1.940, +4.885] | -1.270 [-3.525, +0.985] | -20 [-36, -4] |
| small-tick stocks | Stage 8b − off | +1.533 [-8.961, +12.027] | +2.979 [-1.883, +7.841] | -3.309 [-7.065, +0.447] | -2,452 [-3,159, -2,031] |

## Beside the pass rule

| group | run | fills | share of time quoting | dollar PnL (sum) | max drawdown (median) | net PnL with the sqrt unwind (bps, mean) |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | off | 10,748 | 0.998 | -1,004 | 506 | -0.096 |
| ETFs (SPY, QQQ, IWM) | stage8 | 3,336 | 0.478 | -458 | 233 | -0.145 |
| ETFs (SPY, QQQ, IWM) | stage8b | 417 | 0.075 | -75 | 48 | -0.167 |
| ETFs (SPY, QQQ, IWM) | placebo | 526 | 0.075 | -68 | 51 | -0.117 |
| ETFs (SPY, QQQ, IWM) | hawkes | 2,948 | 0.422 | -438 | 221 | -0.181 |
| ETFs (SPY, QQQ, IWM) | shock | 489 | 0.086 | -80 | 52 | -0.157 |
| large-tick stocks | off | 35,489 | 0.998 | -13,081 | 1,909 | -0.597 |
| large-tick stocks | stage8 | 8,745 | 0.446 | -3,208 | 507 | -0.557 |
| large-tick stocks | stage8b | 3,991 | 0.246 | -1,229 | 254 | -0.212 |
| large-tick stocks | placebo | 4,714 | 0.247 | -1,604 | 367 | -0.386 |
| large-tick stocks | hawkes | 7,472 | 0.390 | -2,525 | 451 | -0.535 |
| large-tick stocks | shock | 4,749 | 0.287 | -1,590 | 415 | -0.196 |
| small-tick stocks | off | 9,815 | 0.998 | -12,023 | 3,048 | -1.101 |
| small-tick stocks | stage8 | 89 | 0.247 | +472 | 131 | +1.521 |
| small-tick stocks | stage8b | 9 | 0.050 | -13 | 32 | +0.402 |
| small-tick stocks | placebo | 15 | 0.053 | +579 | 53 | +34.771 |
| small-tick stocks | hawkes | 89 | 0.239 | +472 | 131 | +1.521 |
| small-tick stocks | shock | 9 | 0.052 | -13 | 32 | +0.402 |

## The two conditions

Per stock-day: the fitted branching ratio's 10th percentile, median and 90th percentile over the day's fits (every whole minute from 9:35, last 300 s), the share of fits that are NaN (fewer than 50 events or no convergence), the share of seconds shocked, and, of the decisions where Stage 8 quotes, the share each condition keeps out. Means over stock-days.

| group | stock-days | alpha p10 | alpha median | alpha p90 | NaN fits | shocked seconds | out: Hawkes | out: shock | out: both |
|---|---|---|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 2 | 0.251 | 0.352 | 0.490 | 0.032 | 0.143 | 0.127 | 0.844 | 0.866 |
| large-tick stocks | 6 | 0.338 | 0.434 | 0.535 | 0.051 | 0.075 | 0.127 | 0.430 | 0.516 |
| small-tick stocks | 4 | 0.399 | 0.485 | 0.563 | 0.000 | 0.155 | 0.033 | 0.800 | 0.807 |

## Mechanics checks

PnL reconciles in 48 of 48 runs; |q| within the cap in 48 of 48; no quote and no fill up to 10:10 in 48 of 48. Stock-days without a beta: 2019-07-30 BYND (none: no earlier day).

Training days used for beta: 2019-03-27: 12 stock-days. Widened (h × 2): AMZN, FB, NFLX, TSLA.

