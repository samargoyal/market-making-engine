# Stage 8: profitability attempt, pure market making (December 2025, preliminary (2 days))

Pre-registered in docs/02 ("Stage 8 PRIMARY SPEC"); `scripts/robustness/stage8.py`. Stage 8 = the cross-asset fair value + selective quoting + h × 2 on stocks ≥ 3 ticks wide on the training day; the placebo takes x and both conditions from 10 minutes earlier. No rebates or fees. Days: 2025-12-08, 2025-12-09.

## Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | ratio of sums (bps) | passes |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 6 (3) | off | -0.076 [-0.087, -0.067] | 300-s blocks within each stock-day | -0.064 | no |
| ETFs (SPY, QQQ, IWM) | 6 (3) | stage8 | -0.076 [-0.091, -0.062] | 300-s blocks within each stock-day | -0.063 | no |
| ETFs (SPY, QQQ, IWM) | 6 (3) | placebo | -0.069 [-0.080, -0.058] | 300-s blocks within each stock-day | -0.057 | no |
| large-tick stocks | 27 (14) | off | -1.859 [-3.132, -0.817] | cluster bootstrap over stocks | -0.404 | no |
| large-tick stocks | 27 (14) | stage8 | -1.967 [-3.558, -0.796] | cluster bootstrap over stocks | -0.304 | no |
| large-tick stocks | 27 (14) | placebo | -1.971 [-4.059, -0.392] | cluster bootstrap over stocks | -0.419 | no |
| small-tick stocks | 49 (25) | off | -1.684 [-2.202, -1.254] | cluster bootstrap over stocks | -0.833 | no |
| small-tick stocks | 49 (25) | stage8 | -2.226 [-3.536, -0.989] | cluster bootstrap over stocks | -1.016 | no |
| small-tick stocks | 49 (25) | placebo | -0.794 [-2.938, +1.270] | cluster bootstrap over stocks | -0.659 | no |
| stress case | 2 (1) | off | -16.831 [-27.075, -7.269] | 300-s blocks within each stock-day | -17.760 | no |
| stress case | 2 (1) | stage8 | +7.169 [-17.152, +31.990] | 300-s blocks within each stock-day | +7.169 | no |
| stress case | 2 (1) | placebo | -23.714 [-52.594, -0.794] | 300-s blocks within each stock-day | -23.714 | no |

**Verdicts:** ETFs (SPY, QQQ, IWM): does not pass; large-tick stocks: does not pass; small-tick stocks: does not pass; stress case: does not pass.

## Stage 8 − OFF and Stage 8 − placebo (paired per stock-day; cluster bootstrap over stocks)

| group | comparison | net PnL (bps of notional) | realized (bps) | adverse / effective | fills |
|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | Stage 8 − off | +0.000 [-0.005, +0.005] | +0.004 [-0.001, +0.006] | -0.011 [-0.032, +0.025] | -15,047 [-18,774, -9,181] |
| ETFs (SPY, QQQ, IWM) | Stage 8 − placebo | -0.007 [-0.013, -0.002] | -0.007 [-0.015, +0.003] | +0.057 [-0.021, +0.116] | -1,252 [-1,760, -559] |
| large-tick stocks | Stage 8 − off | -0.108 [-1.077, +0.893] | +0.389 [-0.103, +1.008] | -0.151 [-0.364, +0.043] | -9,782 [-20,335, -2,143] |
| large-tick stocks | Stage 8 − placebo | +0.004 [-0.814, +0.923] | +0.154 [-0.301, +0.668] | -0.067 [-0.285, +0.157] | -292 [-492, -126] |
| small-tick stocks | Stage 8 − off | -0.260 [-5.180, +4.848] | +0.368 [-0.239, +0.997] | -0.560 [-0.784, -0.338] | -3,325 [-5,353, -1,939] |
| small-tick stocks | Stage 8 − placebo | +1.452 [-2.454, +6.532] | +0.077 [-0.596, +0.713] | -0.148 [-0.435, +0.115] | -10 [-27, +5] |
| stress case | Stage 8 − off | +28.182 [n/a, n/a] | +3.686 [n/a, n/a] | -0.081 [n/a, n/a] | -464 [n/a, n/a] |
| stress case | Stage 8 − placebo | +30.883 [n/a, n/a] | -2.599 [n/a, n/a] | +0.058 [n/a, n/a] | -20 [n/a, n/a] |

## Beside the pass rule

| group | run | fills | share of time quoting | dollar PnL (sum) | max drawdown (median) | net PnL with the sqrt unwind (bps, mean) |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | off | 146,727 | 0.998 | -15,510 | 2,368 | -0.076 |
| ETFs (SPY, QQQ, IWM) | stage8 | 56,444 | 0.517 | -5,777 | 969 | -0.076 |
| ETFs (SPY, QQQ, IWM) | placebo | 63,954 | 0.532 | -5,981 | 993 | -0.069 |
| large-tick stocks | off | 315,951 | 0.998 | -53,506 | 901 | -1.906 |
| large-tick stocks | stage8 | 51,846 | 0.474 | -6,895 | 234 | -2.066 |
| large-tick stocks | placebo | 59,734 | 0.489 | -11,103 | 333 | -2.120 |
| small-tick stocks | off | 173,293 | 0.998 | -96,944 | 1,534 | -1.700 |
| small-tick stocks | stage8 | 10,350 | 0.262 | -6,464 | 222 | -2.253 |
| small-tick stocks | placebo | 10,851 | 0.277 | -4,568 | 132 | -3.693 |
| stress case | off | 1,304 | 0.998 | -3,519 | 1,982 | -17.608 |
| stress case | stage8 | 377 | 0.743 | +363 | 297 | +6.768 |
| stress case | placebo | 418 | 0.744 | -1,544 | 827 | -23.719 |

## Step 1: does sign(beta_prior · x) predict the mid?

Per stock-day over decisions from 10:10 to 15:50; beta from the training day. Hit rate: sign(beta_prior · x) against the forward mid move (decisions with x ≠ 0 and a move); the placebo uses x from 10 minutes earlier. Means over stock-days, cluster bootstrap over stocks.

| horizon (s) | in-day slope | hit rate | placebo hit rate | hit − placebo |
|---|---|---|---|---|
| 1 | +0.159 [+0.068, +0.274] | 0.5268 [0.5146, 0.5406] | 0.4993 [0.4936, 0.5053] | +0.0275 [+0.0148, +0.0416] |
| 5 | +0.172 [+0.098, +0.251] | 0.5213 [0.5105, 0.5332] | 0.5006 [0.4973, 0.5039] | +0.0207 [+0.0093, +0.0335] |
| 10 | +0.164 [+0.090, +0.236] | 0.5179 [0.5080, 0.5294] | 0.5041 [0.5013, 0.5070] | +0.0138 [+0.0035, +0.0258] |
| 30 | +0.132 [-0.091, +0.292] | 0.5113 [0.5042, 0.5198] | 0.5056 [0.5025, 0.5095] | +0.0057 [-0.0014, +0.0134] |
| 60 | +0.054 [-0.259, +0.268] | 0.5077 [0.5017, 0.5148] | 0.5037 [0.5003, 0.5074] | +0.0040 [-0.0032, +0.0116] |

**Reading (h = 5 s, beta's horizon):** the signal PREDICTS out of sample (hit-rate interval excluding 50% and above the placebo's).


## Mechanics checks

PnL reconciles in 252 of 252 runs; |q| within the cap in 252 of 252; Stage 8 and the placebo hold no quote and take no fill up to 10:10 in 168 of 168 runs. Stock-days without a beta: none.

Training days used for beta: 2020-01-30: 42 stock-days; 2025-12-08: 42 stock-days. Widened (h × 2): AAPL, AMD, AMZN, AOS, BABA, BYND, CGNX, CNX, COF, EA, FB, FIS, FISV, GILD, GLW, JPM, MSFT, MU, NFLX, NVDA, NXPI, PG, PYPL, QCOM, SSNC, TMUS, TSLA, TXN, V.

Stage 8 stock-days with fewer than 30 fills (left out of the mean, in the ratio of sums): 2025-12-08 BABA (4 fills); 2025-12-08 BYND (0 fills); 2025-12-08 CGNX (18 fills); 2025-12-08 COF (22 fills); 2025-12-08 EA (2 fills); 2025-12-08 FB (28 fills); 2025-12-08 FIS (28 fills); 2025-12-08 NXPI (25 fills); 2025-12-08 PG (16 fills); 2025-12-08 SSNC (27 fills); 2025-12-09 AOS (27 fills); 2025-12-09 BABA (2 fills); 2025-12-09 CGNX (15 fills); 2025-12-09 CNX (7 fills); 2025-12-09 COF (8 fills); 2025-12-09 FB (19 fills); 2025-12-09 MSFT (25 fills); 2025-12-09 NXPI (27 fills); 2025-12-09 SSNC (22 fills).

