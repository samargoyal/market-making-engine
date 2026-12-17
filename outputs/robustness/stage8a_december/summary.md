# Stage 8a: the order-flow imbalance as the fair value (December 2025, preliminary (1 day))

Pre-registered in docs/02 ("Stage 8a"); `scripts/robustness/stage8a.py`. Stage 8a = Stage 8 with the touch order-flow imbalance over the last 5 s, divided by the 5-min median touch depth (Cont–Kukanov–Stoikov, level 1), in place of the SPY/QQQ move; selective quoting, the widening, the placebo and the pass rule are Stage 8's. No rebates or fees. Days: 2025-12-08.

## Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | ratio of sums (bps) | passes | one-sided p |
|---|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 3 (3) | stage8a | -0.076 [-0.102, -0.048] | 300-s blocks within each stock-day | -0.063 | no | 1.0000 |
| ETFs (SPY, QQQ, IWM) | 3 (3) | placebo | -0.063 [-0.081, -0.044] | 300-s blocks within each stock-day | -0.048 | no | 1.0000 |
| ETFs (SPY, QQQ, IWM) | 3 (3) | etf_ofi | -0.085 [-0.110, -0.059] | 300-s blocks within each stock-day | -0.065 | no | 1.0000 |
| large-tick stocks | 13 (13) | stage8a | -2.726 [-4.779, -0.901] | cluster bootstrap over stocks | -0.036 | no | 1.0000 |
| large-tick stocks | 13 (13) | placebo | -2.767 [-5.063, -0.853] | cluster bootstrap over stocks | -0.558 | no | 1.0000 |
| large-tick stocks | 13 (13) | etf_ofi | -3.057 [-5.757, -0.694] | cluster bootstrap over stocks | -0.037 | no | 0.9995 |
| small-tick stocks | 25 (25) | stage8a | -2.773 [-4.717, -1.203] | cluster bootstrap over stocks | -1.197 | no | 1.0000 |
| small-tick stocks | 25 (25) | placebo | -1.718 [-5.375, +1.107] | cluster bootstrap over stocks | -0.867 | no | 0.8421 |
| small-tick stocks | 25 (25) | etf_ofi | -2.589 [-4.753, -0.684] | cluster bootstrap over stocks | -1.117 | no | 0.9970 |
| stress case | 1 (1) | stage8a | n/a | 300-s blocks within each stock-day | n/a | no | n/a |
| stress case | 1 (1) | placebo | n/a | 300-s blocks within each stock-day | n/a | no | n/a |
| stress case | 1 (1) | etf_ofi | n/a | 300-s blocks within each stock-day | n/a | no | n/a |

**Verdicts (raw; the Benjamini–Hochberg correction over the December family is applied once, at the freeze):** ETFs (SPY, QQQ, IWM): does not pass; large-tick stocks: does not pass; small-tick stocks: does not pass; stress case: does not pass. `etf_ofi` reported only.

## Stage 8a − placebo, − Stage 8, − OFF (paired per stock-day; cluster bootstrap over stocks)

| group | comparison | net PnL (bps of notional) | realized (bps) | adverse / effective | fills |
|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | Stage 8a − placebo | -0.014 [-0.024, -0.003] | -0.007 [-0.013, +0.002] | +0.064 [-0.008, +0.136] | -967 [-1,201, -701] |
| ETFs (SPY, QQQ, IWM) | Stage 8a − stage8 | +0.003 [-0.002, +0.011] | +0.001 [-0.015, +0.018] | -0.043 [-0.200, +0.075] | +822 [+494, +1,159] |
| ETFs (SPY, QQQ, IWM) | Stage 8a − off | +0.004 [+0.000, +0.008] | +0.011 [-0.003, +0.024] | -0.078 [-0.243, +0.064] | -15,786 [-19,488, -9,126] |
| large-tick stocks | Stage 8a − placebo | +0.041 [-1.321, +1.105] | +0.293 [-0.587, +1.459] | -0.023 [-0.329, +0.255] | +8 [-240, +307] |
| large-tick stocks | Stage 8a − stage8 | +0.371 [-0.721, +1.418] | -0.181 [-0.542, +0.130] | +0.071 [-0.126, +0.274] | +787 [+62, +2,093] |
| large-tick stocks | Stage 8a − off | -0.646 [-1.694, +0.264] | +0.682 [-0.186, +1.951] | -0.187 [-0.451, +0.037] | -12,619 [-26,817, -2,231] |
| small-tick stocks | Stage 8a − placebo | +3.521 [-3.353, +12.569] | +0.775 [-0.225, +1.928] | -0.226 [-0.605, +0.163] | -18 [-46, +7] |
| small-tick stocks | Stage 8a − stage8 | -0.309 [-1.022, +0.334] | +0.050 [-0.302, +0.380] | +0.192 [-0.090, +0.536] | +7 [-16, +26] |
| small-tick stocks | Stage 8a − off | +5.471 [-1.279, +14.652] | -0.045 [-1.093, +0.998] | -0.188 [-0.601, +0.220] | -3,160 [-4,969, -1,830] |
| stress case | Stage 8a − placebo | n/a | n/a | n/a | +0 [n/a, n/a] |
| stress case | Stage 8a − stage8 | n/a | n/a | n/a | +0 [n/a, n/a] |
| stress case | Stage 8a − off | n/a | n/a | n/a | -536 [n/a, n/a] |

## Beside the pass rule

| group | run | fills | share of time quoting | dollar PnL (sum) | max drawdown (median) | net PnL with the sqrt unwind (bps, mean) |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | off | 82,206 | 0.998 | -9,156 | 3,304 | -0.081 |
| ETFs (SPY, QQQ, IWM) | stage8 | 32,381 | 0.517 | -3,423 | 1,178 | -0.079 |
| ETFs (SPY, QQQ, IWM) | stage8a | 34,847 | 0.517 | -3,390 | 1,311 | -0.076 |
| ETFs (SPY, QQQ, IWM) | placebo | 37,748 | 0.531 | -2,883 | 1,139 | -0.063 |
| ETFs (SPY, QQQ, IWM) | etf_ofi | 32,061 | 0.517 | -3,307 | 1,161 | -0.085 |
| large-tick stocks | off | 193,103 | 0.998 | -31,682 | 901 | -2.102 |
| large-tick stocks | stage8 | 18,828 | 0.472 | -1,863 | 334 | -3.195 |
| large-tick stocks | stage8a | 29,060 | 0.472 | -467 | 324 | -2.839 |
| large-tick stocks | placebo | 28,958 | 0.486 | -6,965 | 345 | -2.904 |
| large-tick stocks | etf_ofi | 19,088 | 0.472 | -264 | 298 | -3.157 |
| small-tick stocks | off | 84,397 | 0.998 | -46,624 | 1,654 | -1.619 |
| small-tick stocks | stage8 | 5,233 | 0.267 | -4,007 | 233 | +3.938 |
| small-tick stocks | stage8a | 5,401 | 0.267 | -4,165 | 240 | +3.614 |
| small-tick stocks | placebo | 5,853 | 0.281 | -3,273 | 182 | +0.107 |
| small-tick stocks | etf_ofi | 5,269 | 0.267 | -3,728 | 218 | +4.223 |
| stress case | off | 536 | 0.998 | -975 | 1,297 | -14.193 |
| stress case | stage8 | 0 | 0.771 | +0 | 0 | n/a |
| stress case | stage8a | 0 | 0.771 | +0 | 0 | n/a |
| stress case | placebo | 0 | 0.768 | +0 | 0 | n/a |
| stress case | etf_ofi | 0 | 0.771 | +0 | 0 | n/a |

## Step 1: does sign(beta_prior · x) predict the mid, with the OFI x?

Per stock-day over decisions from 10:10 to 15:50; beta from the training day. Hit rate: sign(beta_prior · x) against the forward mid move (decisions with x ≠ 0 and a move); the placebo uses x from 10 minutes earlier. Means over stock-days, cluster bootstrap over stocks.

| horizon (s) | in-day slope | hit rate | placebo hit rate | hit − placebo |
|---|---|---|---|---|
| 1 | +0.000 [+0.000, +0.000] | 0.5453 [0.5188, 0.5764] | 0.5041 [0.4985, 0.5099] | +0.0412 [+0.0140, +0.0719] |
| 5 | +0.000 [+0.000, +0.000] | 0.5452 [0.5220, 0.5724] | 0.5001 [0.4943, 0.5059] | +0.0451 [+0.0197, +0.0760] |
| 10 | +0.000 [+0.000, +0.000] | 0.5390 [0.5186, 0.5635] | 0.4997 [0.4932, 0.5059] | +0.0394 [+0.0185, +0.0657] |
| 30 | +0.000 [+0.000, +0.000] | 0.5243 [0.5086, 0.5435] | 0.4997 [0.4938, 0.5050] | +0.0246 [+0.0066, +0.0477] |
| 60 | +0.000 [+0.000, +0.000] | 0.5203 [0.5079, 0.5353] | 0.5023 [0.4973, 0.5072] | +0.0180 [+0.0034, +0.0360] |

**Reading (h = 5 s, beta's horizon):** the signal PREDICTS out of sample (hit-rate interval excluding 50% and above the placebo's).


## Mechanics checks

PnL reconciles in 126 of 126 runs; |q| within the cap in 126 of 126; no quote and no fill up to 10:10 in 126 of 126. Stock-days without a beta: none.

Training days used for beta: 2020-01-30: 42 stock-days. Widened (h × 2): AAPL, AMZN, BABA, BYND, CGNX, COF, EA, FB, FIS, FISV, JPM, NFLX, NVDA, NXPI, PG, PYPL, SSNC, TSLA, TXN, V.

