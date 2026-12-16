# Stage 8a: the order-flow imbalance as the fair value (design data: 2019-07-30 basket runs, step 1 on the 2019-20 days (runs on 1 day, step 1 on 8 days))

Pre-registered in docs/02 ("Stage 8a"); `scripts/robustness/stage8a.py`. Stage 8a = Stage 8 with the touch order-flow imbalance over the last 5 s, divided by the 5-min median touch depth (Cont–Kukanov–Stoikov, level 1), in place of the SPY/QQQ move; selective quoting, the widening, the placebo and the pass rule are Stage 8's. No rebates or fees. Runs: 2019-07-30. Step 1: 2019-01-30, 2019-03-27, 2019-07-30, 2019-08-30, 2019-10-18, 2019-10-30, 2019-12-30, 2020-01-30.

## Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | ratio of sums (bps) | passes | one-sided p |
|---|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 2 (2) | stage8a | -0.111 [-0.148, -0.072] | 300-s blocks within each stock-day | -0.100 | no | 1.0000 |
| ETFs (SPY, QQQ, IWM) | 2 (2) | placebo | -0.115 [-0.174, -0.062] | 300-s blocks within each stock-day | -0.099 | no | 1.0000 |
| ETFs (SPY, QQQ, IWM) | 2 (2) | etf_ofi | -0.129 [-0.173, -0.088] | 300-s blocks within each stock-day | -0.117 | no | 1.0000 |
| large-tick stocks | 6 (6) | stage8a | -0.559 [-0.696, -0.413] | 300-s blocks within each stock-day | -0.529 | no | 1.0000 |
| large-tick stocks | 6 (6) | placebo | -0.497 [-0.613, -0.388] | 300-s blocks within each stock-day | -0.490 | no | 1.0000 |
| large-tick stocks | 6 (6) | etf_ofi | -0.578 [-0.757, -0.417] | 300-s blocks within each stock-day | -0.554 | no | 1.0000 |
| small-tick stocks | 4 (4) | stage8a | +8.485 [+1.358, +16.491] | 300-s blocks within each stock-day | +5.437 | PASSES | 0.0095 |
| small-tick stocks | 4 (4) | placebo | +0.219 [-8.713, +7.897] | 300-s blocks within each stock-day | +0.980 | no | 0.4753 |
| small-tick stocks | 4 (4) | etf_ofi | +1.484 [-3.499, +5.855] | 300-s blocks within each stock-day | +3.346 | no | 0.2754 |

**Verdicts (raw; the Benjamini–Hochberg correction over the December family is applied once, at the freeze):** ETFs (SPY, QQQ, IWM): does not pass; large-tick stocks: does not pass; small-tick stocks: PASSES. `etf_ofi` reported only.

## Stage 8a − placebo, − Stage 8, − OFF (paired per stock-day; cluster bootstrap over stocks)

| group | comparison | net PnL (bps of notional) | realized (bps) | adverse / effective | fills |
|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | Stage 8a − placebo | +0.005 [-0.006, +0.016] | +0.005 [-0.016, +0.025] | -0.044 [-0.147, +0.060] | -244 [-367, -122] |
| ETFs (SPY, QQQ, IWM) | Stage 8a − stage8 | +0.034 [+0.021, +0.048] | +0.008 [+0.007, +0.010] | -0.042 [-0.058, -0.026] | +97 [+12, +182] |
| ETFs (SPY, QQQ, IWM) | Stage 8a − off | -0.015 [-0.028, -0.002] | -0.032 [-0.072, +0.008] | +0.118 [-0.040, +0.277] | -3,609 [-5,427, -1,791] |
| large-tick stocks | Stage 8a − placebo | -0.061 [-0.255, +0.090] | -0.165 [-0.328, -0.017] | +0.189 [+0.040, +0.327] | -269 [-372, -146] |
| large-tick stocks | Stage 8a − stage8 | -0.002 [-0.081, +0.076] | -0.047 [-0.178, +0.059] | +0.035 [-0.044, +0.125] | +177 [+85, +266] |
| large-tick stocks | Stage 8a − off | +0.038 [-0.072, +0.133] | -0.053 [-0.164, +0.029] | +0.033 [-0.055, +0.121] | -4,281 [-5,483, -3,170] |
| small-tick stocks | Stage 8a − placebo | +1.671 [-4.322, +7.663] | -1.184 [-3.484, +1.115] | +1.095 [-0.261, +2.596] | +6 [-0, +14] |
| small-tick stocks | Stage 8a − stage8 | +1.170 [-5.038, +8.057] | -1.933 [-5.887, +1.040] | +1.447 [-0.496, +4.118] | +2 [-0, +5] |
| small-tick stocks | Stage 8a − off | +3.817 [-1.984, +9.619] | +0.151 [-2.978, +3.279] | -0.571 [-2.792, +1.633] | -2,430 [-3,126, -2,016] |

## Beside the pass rule

| group | run | fills | share of time quoting | dollar PnL (sum) | max drawdown (median) | net PnL with the sqrt unwind (bps, mean) |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | off | 10,748 | 0.998 | -1,004 | 506 | -0.096 |
| ETFs (SPY, QQQ, IWM) | stage8 | 3,336 | 0.478 | -458 | 233 | -0.145 |
| ETFs (SPY, QQQ, IWM) | stage8a | 3,530 | 0.478 | -357 | 184 | -0.110 |
| ETFs (SPY, QQQ, IWM) | placebo | 4,019 | 0.492 | -422 | 218 | -0.115 |
| ETFs (SPY, QQQ, IWM) | etf_ofi | 3,376 | 0.478 | -409 | 209 | -0.128 |
| large-tick stocks | off | 35,489 | 0.998 | -13,081 | 1,909 | -0.597 |
| large-tick stocks | stage8 | 8,745 | 0.446 | -3,208 | 507 | -0.557 |
| large-tick stocks | stage8a | 9,805 | 0.446 | -3,458 | 593 | -0.559 |
| large-tick stocks | placebo | 11,421 | 0.457 | -3,872 | 608 | -0.498 |
| large-tick stocks | etf_ofi | 7,103 | 0.446 | -2,749 | 415 | -0.581 |
| small-tick stocks | off | 9,815 | 0.998 | -12,023 | 3,048 | -1.101 |
| small-tick stocks | stage8 | 89 | 0.247 | +472 | 131 | +1.521 |
| small-tick stocks | stage8a | 96 | 0.247 | +511 | 117 | +2.691 |
| small-tick stocks | placebo | 70 | 0.255 | +91 | 238 | +0.992 |
| small-tick stocks | etf_ofi | 102 | 0.247 | +381 | 192 | +2.167 |

## Step 1: does sign(beta_prior · x) predict the mid, with the OFI x?

Per stock-day over decisions from 10:10 to 15:50; beta from the training day. Hit rate: sign(beta_prior · x) against the forward mid move (decisions with x ≠ 0 and a move); the placebo uses x from 10 minutes earlier. Means over stock-days, cluster bootstrap over stocks.

| horizon (s) | in-day slope | hit rate | placebo hit rate | hit − placebo |
|---|---|---|---|---|
| 1 | +0.000 [+0.000, +0.000] | 0.5608 [0.5475, 0.5762] | 0.5003 [0.4989, 0.5018] | +0.0605 [+0.0473, +0.0759] |
| 5 | +0.000 [+0.000, +0.000] | 0.5451 [0.5348, 0.5568] | 0.4999 [0.4981, 0.5016] | +0.0453 [+0.0346, +0.0574] |
| 10 | +0.000 [+0.000, +0.000] | 0.5356 [0.5271, 0.5452] | 0.5001 [0.4986, 0.5016] | +0.0355 [+0.0270, +0.0454] |
| 30 | +0.000 [+0.000, +0.000] | 0.5189 [0.5135, 0.5250] | 0.4998 [0.4982, 0.5013] | +0.0191 [+0.0133, +0.0255] |
| 60 | +0.000 [+0.000, +0.000] | 0.5139 [0.5100, 0.5183] | 0.4998 [0.4982, 0.5014] | +0.0141 [+0.0098, +0.0192] |

**Reading (h = 5 s, beta's horizon):** the signal PREDICTS out of sample (hit-rate interval excluding 50% and above the placebo's).


## Mechanics checks

PnL reconciles in 36 of 36 runs; |q| within the cap in 36 of 36; no quote and no fill up to 10:10 in 36 of 36. Stock-days without a beta: 2019-07-30 BYND (none: no earlier day).

Training days used for beta: 2019-03-27: 12 stock-days. Widened (h × 2): AMZN, FB, NFLX, TSLA.

