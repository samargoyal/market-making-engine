# Stage 8b: stay out when order flow is self-exciting or the book is shocked (December 2025, preliminary (1 day))

Pre-registered in docs/02 ("Stage 8b"); `scripts/robustness/stage8b.py`. Stage 8b = Stage 8 + out while the Hawkes branching ratio of market-order arrivals is in the day's top 10% so far, or within 30 s of a book shock (spread ≥ 2× or depth ≤ 0.5× its trailing 5-min median); the placebo takes every input 10 minutes earlier. No rebates or fees. Days: 2025-12-08.

## Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | ratio of sums (bps) | passes | one-sided p |
|---|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 3 (3) | stage8b | +0.187 [-0.922, +1.239] | 300-s blocks within each stock-day | -0.107 | no | 0.3698 |
| ETFs (SPY, QQQ, IWM) | 3 (3) | placebo | +0.399 [-0.734, +1.487] | 300-s blocks within each stock-day | -0.081 | no | 0.2479 |
| ETFs (SPY, QQQ, IWM) | 3 (3) | hawkes | -0.083 [-0.107, -0.058] | 300-s blocks within each stock-day | -0.069 | no | 1.0000 |
| ETFs (SPY, QQQ, IWM) | 3 (3) | shock | -0.080 [-0.868, +0.660] | 300-s blocks within each stock-day | -0.096 | no | 0.5802 |
| large-tick stocks | 13 (13) | stage8b | -2.380 [-5.508, +0.353] | cluster bootstrap over stocks | -0.970 | no | 0.9525 |
| large-tick stocks | 13 (13) | placebo | -2.064 [-4.685, +0.163] | cluster bootstrap over stocks | -0.710 | no | 0.9530 |
| large-tick stocks | 13 (13) | hawkes | -3.187 [-5.871, -0.880] | cluster bootstrap over stocks | -0.347 | no | 0.9990 |
| large-tick stocks | 13 (13) | shock | -2.081 [-5.232, +0.652] | cluster bootstrap over stocks | -0.566 | no | 0.9210 |
| small-tick stocks | 25 (25) | stage8b | -2.746 [-9.750, +5.407] | 300-s blocks within each stock-day | -1.185 | no | 0.7536 |
| small-tick stocks | 25 (25) | placebo | +0.848 [-3.851, +5.439] | 300-s blocks within each stock-day | -0.102 | no | 0.3653 |
| small-tick stocks | 25 (25) | hawkes | -3.975 [-8.397, -0.658] | cluster bootstrap over stocks | -1.427 | no | 0.9950 |
| small-tick stocks | 25 (25) | shock | -2.695 [-9.669, +5.411] | 300-s blocks within each stock-day | -0.963 | no | 0.7521 |
| stress case | 1 (1) | stage8b | n/a | 300-s blocks within each stock-day | n/a | no | n/a |
| stress case | 1 (1) | placebo | n/a | 300-s blocks within each stock-day | n/a | no | n/a |
| stress case | 1 (1) | hawkes | n/a | 300-s blocks within each stock-day | n/a | no | n/a |
| stress case | 1 (1) | shock | n/a | 300-s blocks within each stock-day | n/a | no | n/a |

**Verdicts (raw; the Benjamini–Hochberg correction over the December family is applied once, at the freeze):** ETFs (SPY, QQQ, IWM): does not pass; large-tick stocks: does not pass; small-tick stocks: does not pass; stress case: does not pass. `hawkes`, `shock` reported only.

## Stage 8b − placebo, − Stage 8, − OFF (paired per stock-day; cluster bootstrap over stocks)

| group | comparison | net PnL (bps of notional) | realized (bps) | adverse / effective | fills |
|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | Stage 8b − placebo | -0.212 [-0.583, -0.015] | -0.196 [-0.472, +0.017] | +2.537 [-0.085, +5.886] | -62 [-137, +36] |
| ETFs (SPY, QQQ, IWM) | Stage 8b − stage8 | +0.267 [-0.036, +0.856] | -0.192 [-0.522, +0.011] | +2.461 [-0.057, +6.556] | -9,641 [-14,351, -3,230] |
| ETFs (SPY, QQQ, IWM) | Stage 8b − off | +0.268 [-0.038, +0.860] | -0.182 [-0.515, +0.037] | +2.426 [-0.186, +6.513] | -26,250 [-33,909, -12,850] |
| large-tick stocks | Stage 8b − placebo | -1.596 [-3.569, +0.490] | -0.356 [-2.119, +1.322] | +0.612 [-0.437, +2.237] | -103 [-248, -2] |
| large-tick stocks | Stage 8b − stage8 | -1.720 [-6.016, +1.052] | -0.786 [-2.227, +0.116] | +0.480 [-0.073, +1.377] | -1,143 [-2,155, -345] |
| large-tick stocks | Stage 8b − off | -2.736 [-8.524, +1.176] | +0.077 [-1.978, +1.930] | +0.222 [-0.484, +1.267] | -14,548 [-30,746, -2,798] |
| small-tick stocks | Stage 8b − placebo | -1.292 [-14.668, +14.769] | -0.168 [-2.707, +2.604] | +0.442 [-0.499, +1.475] | +2 [-1, +6] |
| small-tick stocks | Stage 8b − stage8 | +1.462 [-7.479, +13.922] | +1.066 [-0.146, +2.289] | -0.692 [-2.089, +0.255] | -177 [-282, -89] |
| small-tick stocks | Stage 8b − off | +3.996 [-7.598, +17.751] | +1.052 [-0.302, +2.511] | -1.030 [-2.338, -0.152] | -3,344 [-5,213, -1,983] |
| stress case | Stage 8b − placebo | n/a | n/a | n/a | +0 [n/a, n/a] |
| stress case | Stage 8b − stage8 | n/a | n/a | n/a | +0 [n/a, n/a] |
| stress case | Stage 8b − off | n/a | n/a | n/a | -536 [n/a, n/a] |

## Beside the pass rule

| group | run | fills | share of time quoting | dollar PnL (sum) | max drawdown (median) | net PnL with the sqrt unwind (bps, mean) |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | off | 82,206 | 0.998 | -9,156 | 3,304 | -0.081 |
| ETFs (SPY, QQQ, IWM) | stage8 | 32,381 | 0.517 | -3,423 | 1,178 | -0.079 |
| ETFs (SPY, QQQ, IWM) | stage8b | 3,457 | 0.090 | -581 | 288 | +0.195 |
| ETFs (SPY, QQQ, IWM) | placebo | 3,644 | 0.092 | -469 | 211 | +0.405 |
| ETFs (SPY, QQQ, IWM) | hawkes | 29,072 | 0.466 | -3,253 | 1,141 | -0.083 |
| ETFs (SPY, QQQ, IWM) | shock | 4,174 | 0.103 | -634 | 288 | -0.072 |
| large-tick stocks | off | 193,103 | 0.998 | -31,682 | 901 | -2.102 |
| large-tick stocks | stage8 | 18,828 | 0.472 | -1,863 | 334 | -3.195 |
| large-tick stocks | stage8b | 3,975 | 0.268 | -1,425 | 191 | -4.920 |
| large-tick stocks | placebo | 5,312 | 0.273 | -1,480 | 180 | -3.254 |
| large-tick stocks | hawkes | 17,204 | 0.451 | -2,367 | 294 | -3.282 |
| large-tick stocks | shock | 4,277 | 0.276 | -883 | 191 | -4.643 |
| small-tick stocks | off | 84,397 | 0.998 | -46,624 | 1,654 | -1.619 |
| small-tick stocks | stage8 | 5,233 | 0.267 | -4,007 | 233 | +3.938 |
| small-tick stocks | stage8b | 796 | 0.075 | -500 | 107 | +1.945 |
| small-tick stocks | placebo | 740 | 0.081 | -40 | 68 | +1.936 |
| small-tick stocks | hawkes | 4,972 | 0.257 | -4,469 | 254 | +3.312 |
| small-tick stocks | shock | 838 | 0.078 | -424 | 111 | -0.626 |
| stress case | off | 536 | 0.998 | -975 | 1,297 | -14.193 |
| stress case | stage8 | 0 | 0.771 | +0 | 0 | n/a |
| stress case | stage8b | 0 | 0.725 | +0 | 0 | n/a |
| stress case | placebo | 0 | 0.723 | +0 | 0 | n/a |
| stress case | hawkes | 0 | 0.771 | +0 | 0 | n/a |
| stress case | shock | 0 | 0.725 | +0 | 0 | n/a |

## The two conditions

Per stock-day: the fitted branching ratio's 10th percentile, median and 90th percentile over the day's fits (every whole minute from 9:35, last 300 s), the share of fits that are NaN (fewer than 50 events or no convergence), the share of seconds shocked, and, of the decisions where Stage 8 quotes, the share each condition keeps out. Means over stock-days.

| group | stock-days | alpha p10 | alpha median | alpha p90 | NaN fits | shocked seconds | out: Hawkes | out: shock | out: both |
|---|---|---|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 3 | 0.335 | 0.383 | 0.456 | 0.000 | 0.144 | 0.079 | 0.810 | 0.830 |
| large-tick stocks | 13 | 0.408 | 0.499 | 0.603 | 0.455 | 0.099 | 0.053 | 0.464 | 0.481 |
| small-tick stocks | 25 | 0.453 | 0.557 | 0.660 | 0.237 | 0.242 | 0.043 | 0.725 | 0.737 |
| stress case | 1 | 0.617 | 0.620 | 0.624 | 0.995 | 0.068 | 0.000 | 0.063 | 0.063 |

## Mechanics checks

PnL reconciles in 168 of 168 runs; |q| within the cap in 168 of 168; no quote and no fill up to 10:10 in 168 of 168. Stock-days without a beta: none.

Training days used for beta: 2020-01-30: 42 stock-days. Widened (h × 2): AAPL, AMZN, BABA, BYND, CGNX, COF, EA, FB, FIS, FISV, JPM, NFLX, NVDA, NXPI, PG, PYPL, SSNC, TSLA, TXN, V.

