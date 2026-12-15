# Stage 8: profitability attempt, pure market making (design data: 2019-07-30 basket runs, step 1 on the 2019-20 days (runs on 1 day, step 1 on 8 days))

Pre-registered in docs/02 ("Stage 8 PRIMARY SPEC"); `scripts/robustness/stage8.py`. Stage 8 = the cross-asset fair value + selective quoting + h × 2 on stocks ≥ 3 ticks wide on the training day; the placebo takes x and both conditions from 10 minutes earlier. No rebates or fees. Runs: 2019-07-30. Step 1: 2019-01-30, 2019-03-27, 2019-07-30, 2019-08-30, 2019-10-18, 2019-10-30, 2019-12-30, 2020-01-30.

## Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | ratio of sums (bps) | passes |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 2 (2) | off | -0.096 [-0.120, -0.076] | 300-s blocks within each stock-day | -0.087 | no |
| ETFs (SPY, QQQ, IWM) | 2 (2) | stage8 | -0.145 [-0.186, -0.107] | 300-s blocks within each stock-day | -0.131 | no |
| ETFs (SPY, QQQ, IWM) | 2 (2) | placebo | -0.125 [-0.193, -0.062] | 300-s blocks within each stock-day | -0.110 | no |
| large-tick stocks | 6 (6) | off | -0.596 [-0.860, -0.429] | 300-s blocks within each stock-day | -0.503 | no |
| large-tick stocks | 6 (6) | stage8 | -0.556 [-0.705, -0.410] | 300-s blocks within each stock-day | -0.535 | no |
| large-tick stocks | 6 (6) | placebo | -0.484 [-0.591, -0.381] | 300-s blocks within each stock-day | -0.473 | no |
| small-tick stocks | 4 (4) | off | -1.101 [-1.850, -0.534] | 300-s blocks within each stock-day | -1.036 | no |
| small-tick stocks | 4 (4) | stage8 | +6.071 [+1.653, +10.614] | 300-s blocks within each stock-day | +4.924 | PASSES |
| small-tick stocks | 4 (4) | placebo | -1.537 [-8.882, +4.828] | 300-s blocks within each stock-day | -0.303 | no |

**Verdicts:** ETFs (SPY, QQQ, IWM): does not pass; large-tick stocks: does not pass; small-tick stocks: PASSES.

## Stage 8 − OFF and Stage 8 − placebo (paired per stock-day; cluster bootstrap over stocks)

| group | comparison | net PnL (bps of notional) | realized (bps) | adverse / effective | fills |
|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | Stage 8 − off | -0.049 [-0.075, -0.023] | -0.040 [-0.078, -0.002] | +0.160 [+0.017, +0.303] | -3,706 [-5,609, -1,803] |
| ETFs (SPY, QQQ, IWM) | Stage 8 − placebo | -0.020 [-0.026, -0.014] | +0.010 [-0.014, +0.034] | -0.074 [-0.200, +0.052] | -310 [-512, -107] |
| large-tick stocks | Stage 8 − off | +0.040 [-0.040, +0.123] | -0.006 [-0.085, +0.050] | -0.002 [-0.087, +0.095] | -4,457 [-5,622, -3,379] |
| large-tick stocks | Stage 8 − placebo | -0.072 [-0.220, +0.046] | -0.103 [-0.175, -0.040] | +0.118 [+0.060, +0.167] | -306 [-409, -199] |
| small-tick stocks | Stage 8 − off | +2.647 [-8.542, +10.183] | +2.084 [+0.782, +3.378] | -2.018 [-3.257, -0.778] | -2,432 [-3,126, -2,022] |
| small-tick stocks | Stage 8 − placebo | +1.619 [-9.337, +8.236] | +0.881 [-0.125, +2.274] | -0.636 [-1.576, +0.072] | +6 [-2, +12] |

## Beside the pass rule

| group | run | fills | share of time quoting | dollar PnL (sum) | max drawdown (median) | net PnL with the sqrt unwind (bps, mean) |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | off | 10,748 | 0.998 | -1,004 | 506 | -0.096 |
| ETFs (SPY, QQQ, IWM) | stage8 | 3,336 | 0.478 | -458 | 233 | -0.145 |
| ETFs (SPY, QQQ, IWM) | placebo | 3,955 | 0.492 | -461 | 236 | -0.125 |
| large-tick stocks | off | 35,489 | 0.998 | -13,081 | 1,909 | -0.597 |
| large-tick stocks | stage8 | 8,745 | 0.446 | -3,208 | 507 | -0.557 |
| large-tick stocks | placebo | 10,580 | 0.457 | -3,513 | 524 | -0.485 |
| small-tick stocks | off | 9,815 | 0.998 | -12,023 | 3,048 | -1.101 |
| small-tick stocks | stage8 | 89 | 0.247 | +472 | 131 | +1.521 |
| small-tick stocks | placebo | 67 | 0.255 | -26 | 205 | -0.112 |

## Step 1: does sign(beta_prior · x) predict the mid?

Per stock-day over decisions from 10:10 to 15:50; beta from the training day. Hit rate: sign(beta_prior · x) against the forward mid move (decisions with x ≠ 0 and a move); the placebo uses x from 10 minutes earlier. Means over stock-days, cluster bootstrap over stocks.

| horizon (s) | in-day slope | hit rate | placebo hit rate | hit − placebo |
|---|---|---|---|---|
| 1 | +0.074 [+0.042, +0.101] | 0.5577 [0.5499, 0.5658] | 0.5014 [0.4999, 0.5028] | +0.0562 [+0.0483, +0.0646] |
| 5 | +0.126 [+0.081, +0.167] | 0.5409 [0.5350, 0.5471] | 0.4990 [0.4976, 0.5003] | +0.0419 [+0.0357, +0.0482] |
| 10 | +0.140 [+0.089, +0.190] | 0.5303 [0.5250, 0.5358] | 0.4996 [0.4984, 0.5007] | +0.0307 [+0.0250, +0.0365] |
| 30 | +0.107 [+0.045, +0.170] | 0.5145 [0.5109, 0.5181] | 0.5017 [0.5006, 0.5028] | +0.0128 [+0.0090, +0.0167] |
| 60 | +0.150 [+0.048, +0.242] | 0.5122 [0.5097, 0.5146] | 0.5006 [0.4993, 0.5018] | +0.0115 [+0.0088, +0.0145] |

**Reading (h = 5 s, beta's horizon):** the signal PREDICTS out of sample (hit-rate interval excluding 50% and above the placebo's).


## Mechanics checks

PnL reconciles in 36 of 36 runs; |q| within the cap in 36 of 36; Stage 8 and the placebo hold no quote and take no fill up to 10:10 in 24 of 24 runs. Stock-days without a beta: 2019-07-30 BYND (none: no earlier day).

Training days used for beta: 2019-03-27: 12 stock-days. Widened (h × 2): AMZN, FB, NFLX, TSLA.

Stage 8 stock-days with fewer than 30 fills (left out of the mean, in the ratio of sums): 2019-07-30 AMZN (6 fills); 2019-07-30 NFLX (7 fills); 2019-07-30 TSLA (29 fills).

