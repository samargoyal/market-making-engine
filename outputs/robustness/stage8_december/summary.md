# Stage 8: profitability attempt, pure market making (December 2025, preliminary (1 day))

Pre-registered in docs/02 ("Stage 8 PRIMARY SPEC"); `scripts/robustness/stage8.py`. Stage 8 = the cross-asset fair value + selective quoting + h × 2 on stocks ≥ 3 ticks wide on the training day; the placebo takes x and both conditions from 10 minutes earlier. No rebates or fees. Days: 2025-12-08.

## Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | ratio of sums (bps) | passes |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 3 (3) | off | -0.081 [-0.090, -0.072] | 300-s blocks within each stock-day | -0.068 | no |
| ETFs (SPY, QQQ, IWM) | 3 (3) | stage8 | -0.079 [-0.102, -0.056] | 300-s blocks within each stock-day | -0.066 | no |
| ETFs (SPY, QQQ, IWM) | 3 (3) | placebo | -0.070 [-0.087, -0.053] | 300-s blocks within each stock-day | -0.057 | no |
| large-tick stocks | 13 (13) | off | -2.080 [-3.669, -0.824] | cluster bootstrap over stocks | -0.393 | no |
| large-tick stocks | 13 (13) | stage8 | -3.097 [-5.713, -0.780] | cluster bootstrap over stocks | -0.251 | no |
| large-tick stocks | 13 (13) | placebo | -1.646 [-4.122, +0.961] | cluster bootstrap over stocks | -0.542 | no |
| small-tick stocks | 25 (25) | off | -1.605 [-2.039, -1.226] | cluster bootstrap over stocks | -0.804 | no |
| small-tick stocks | 25 (25) | stage8 | -2.318 [-4.536, -0.233] | cluster bootstrap over stocks | -1.216 | no |
| small-tick stocks | 25 (25) | placebo | +0.146 [-3.404, +3.590] | cluster bootstrap over stocks | -0.623 | no |
| stress case | 1 (1) | off | -12.649 [-27.198, +0.158] | 300-s blocks within each stock-day | -12.649 | no |
| stress case | 1 (1) | stage8 | n/a | 300-s blocks within each stock-day | n/a | no |
| stress case | 1 (1) | placebo | n/a | 300-s blocks within each stock-day | n/a | no |

**Verdicts:** ETFs (SPY, QQQ, IWM): does not pass; large-tick stocks: does not pass; small-tick stocks: does not pass; stress case: does not pass.

## Stage 8 − OFF and Stage 8 − placebo (paired per stock-day; cluster bootstrap over stocks)

| group | comparison | net PnL (bps of notional) | realized (bps) | adverse / effective | fills |
|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | Stage 8 − off | +0.001 [-0.002, +0.004] | +0.009 [-0.004, +0.026] | -0.035 [-0.129, +0.066] | -16,608 [-20,647, -9,620] |
| ETFs (SPY, QQQ, IWM) | Stage 8 − placebo | -0.009 [-0.013, -0.006] | -0.003 [-0.016, +0.006] | +0.068 [-0.031, +0.227] | -1,200 [-1,812, -614] |
| large-tick stocks | Stage 8 − off | -1.017 [-2.653, +0.558] | +0.863 [-0.081, +2.167] | -0.258 [-0.654, +0.105] | -13,406 [-28,690, -2,398] |
| large-tick stocks | Stage 8 − placebo | -1.451 [-2.941, -0.298] | +0.258 [-0.718, +1.397] | -0.084 [-0.489, +0.337] | -163 [-390, -14] |
| small-tick stocks | Stage 8 − off | +5.780 [-1.056, +15.096] | -0.095 [-1.180, +0.902] | -0.380 [-0.732, -0.026] | -3,167 [-4,969, -1,845] |
| small-tick stocks | Stage 8 − placebo | +3.815 [-2.931, +12.487] | +0.536 [-0.465, +1.642] | -0.287 [-0.736, +0.100] | -24 [-53, +2] |
| stress case | Stage 8 − off | n/a | n/a | n/a | -536 [n/a, n/a] |
| stress case | Stage 8 − placebo | n/a | n/a | n/a | +0 [n/a, n/a] |

## Beside the pass rule

| group | run | fills | share of time quoting | dollar PnL (sum) | max drawdown (median) | net PnL with the sqrt unwind (bps, mean) |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | off | 82,206 | 0.998 | -9,156 | 3,304 | -0.081 |
| ETFs (SPY, QQQ, IWM) | stage8 | 32,381 | 0.517 | -3,423 | 1,178 | -0.079 |
| ETFs (SPY, QQQ, IWM) | placebo | 35,981 | 0.531 | -3,318 | 1,237 | -0.070 |
| large-tick stocks | off | 193,103 | 0.998 | -31,682 | 901 | -2.102 |
| large-tick stocks | stage8 | 18,828 | 0.472 | -1,863 | 334 | -3.195 |
| large-tick stocks | placebo | 20,949 | 0.486 | -4,516 | 283 | -1.676 |
| small-tick stocks | off | 84,397 | 0.998 | -46,624 | 1,654 | -1.619 |
| small-tick stocks | stage8 | 5,233 | 0.267 | -4,007 | 233 | +3.938 |
| small-tick stocks | placebo | 5,832 | 0.281 | -2,358 | 132 | +0.128 |
| stress case | off | 536 | 0.998 | -975 | 1,297 | -14.193 |
| stress case | stage8 | 0 | 0.771 | +0 | 0 | n/a |
| stress case | placebo | 0 | 0.768 | +0 | 0 | n/a |

## Step 1: does sign(beta_prior · x) predict the mid?

Per stock-day over decisions from 10:10 to 15:50; beta from the training day. Hit rate: sign(beta_prior · x) against the forward mid move (decisions with x ≠ 0 and a move); the placebo uses x from 10 minutes earlier. Means over stock-days, cluster bootstrap over stocks.

| horizon (s) | in-day slope | hit rate | placebo hit rate | hit − placebo |
|---|---|---|---|---|
| 1 | +0.090 [+0.043, +0.144] | 0.5278 [0.5136, 0.5442] | 0.4975 [0.4925, 0.5024] | +0.0303 [+0.0147, +0.0484] |
| 5 | +0.132 [+0.060, +0.206] | 0.5247 [0.5108, 0.5413] | 0.4999 [0.4954, 0.5042] | +0.0248 [+0.0086, +0.0448] |
| 10 | +0.150 [+0.071, +0.233] | 0.5186 [0.5060, 0.5342] | 0.4996 [0.4959, 0.5035] | +0.0189 [+0.0046, +0.0369] |
| 30 | +0.191 [+0.097, +0.291] | 0.5078 [0.4985, 0.5190] | 0.5048 [0.5015, 0.5086] | +0.0030 [-0.0066, +0.0150] |
| 60 | +0.229 [+0.086, +0.392] | 0.5080 [0.5005, 0.5174] | 0.5038 [0.5002, 0.5077] | +0.0042 [-0.0043, +0.0137] |

**Reading (h = 5 s, beta's horizon):** the signal PREDICTS out of sample (hit-rate interval excluding 50% and above the placebo's).


## Mechanics checks

PnL reconciles in 126 of 126 runs; |q| within the cap in 126 of 126; Stage 8 and the placebo hold no quote and take no fill up to 10:10 in 84 of 84 runs. Stock-days without a beta: none.

Training days used for beta: 2020-01-30: 42 stock-days. Widened (h × 2): AAPL, AMZN, BABA, BYND, CGNX, COF, EA, FB, FIS, FISV, JPM, NFLX, NVDA, NXPI, PG, PYPL, SSNC, TSLA, TXN, V.

Stage 8 stock-days with fewer than 30 fills (left out of the mean, in the ratio of sums): 2025-12-08 BABA (4 fills); 2025-12-08 BYND (0 fills); 2025-12-08 CGNX (18 fills); 2025-12-08 COF (22 fills); 2025-12-08 EA (2 fills); 2025-12-08 FB (28 fills); 2025-12-08 FIS (28 fills); 2025-12-08 NXPI (25 fills); 2025-12-08 PG (16 fills); 2025-12-08 SSNC (27 fills).

