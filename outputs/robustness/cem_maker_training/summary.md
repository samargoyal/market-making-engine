# Cross-entropy policy-search maker: training (design data, not evidence)

Pre-registered in docs/02. A cross-entropy search over a six-parameter linear quoting policy (not deep RL), trained on AAPL, MSFT, FB, TSLA on 2019-07-30, 2019-10-30, 2019-12-30: 10 iterations of 16 candidates, elite 4, seed 0. Reward: mean net dollar PnL per stock-day (headline accounting). Run time 5.94 h.

**Learned theta** (units of h; centre: intercept, q/cap, I; half-width: intercept, |q|/cap, |I|): +0.710, -3.680, -0.015, +1.317, +0.980, +0.917. Plain A–S: +0.000, -4.000, +0.000, +0.000, +0.000, +0.000.

## Training curve

| iteration | mean reward ($) | elite reward ($) | mean theta |
|---|---|---|---|
| 1 | -4,208 | -682 | -0.022, -3.709, +0.188, +0.480, -0.153, +0.689 |
| 2 | -1,013 | -365 | +0.394, -3.637, +0.231, +0.743, +0.007, +0.877 |
| 3 | -398 | -215 | +0.436, -3.681, +0.143, +0.943, +0.544, +0.771 |
| 4 | -285 | -131 | +0.610, -3.649, -0.003, +1.058, +0.749, +0.788 |
| 5 | -107 | -37 | +0.705, -3.645, +0.004, +1.178, +0.716, +0.904 |
| 6 | -53 | -19 | +0.745, -3.608, -0.018, +1.176, +0.874, +0.889 |
| 7 | -42 | 7 | +0.731, -3.604, +0.006, +1.202, +0.917, +0.945 |
| 8 | -4 | 31 | +0.748, -3.623, -0.001, +1.258, +0.941, +0.963 |
| 9 | 23 | 51 | +0.725, -3.672, -0.007, +1.294, +0.950, +0.948 |
| 10 | 22 | 63 | +0.710, -3.680, -0.015, +1.317, +0.980, +0.917 |

## In sample: OFF, plain A–S as the policy, CEM (net PnL, $)

| stock-day | h | OFF | theta_AS | CEM | theta_AS steps ≠ OFF | theta_AS fills = OFF |
|---|---|---|---|---|---|---|
| 2019-07-30 AAPL | 0.0050 | -1,917 | -1,917 | 105 | 0 | True |
| 2019-07-30 MSFT | 0.0050 | -1,360 | -1,360 | 92 | 0 | True |
| 2019-07-30 FB | 0.0100 | -2,140 | -2,140 | 548 | 0 | True |
| 2019-07-30 TSLA | 0.0400 | -4,458 | -4,458 | 1,639 | 0 | True |
| 2019-10-30 AAPL | 0.0150 | -1,575 | -1,575 | 197 | 0 | True |
| 2019-10-30 MSFT | 0.0050 | -2,199 | -2,199 | 431 | 0 | True |
| 2019-10-30 FB | 0.0150 | -3,316 | -3,316 | -476 | 0 | True |
| 2019-10-30 TSLA | 0.0800 | -3,240 | -3,240 | 413 | 0 | True |
| 2019-12-30 AAPL | 0.0150 | -1,256 | -1,256 | 475 | 0 | True |
| 2019-12-30 MSFT | 0.0050 | -835 | -835 | -18 | 0 | True |
| 2019-12-30 FB | 0.0150 | -1,084 | -1,084 | -521 | 0 | True |
| 2019-12-30 TSLA | 0.0750 | -6,170 | -6,170 | -2,190 | 0 | True |

## Held out: 2020-01-30 (design data, not evidence)

| stock | run | net PnL ($) | net PnL (bps of notional) | fills | realized (bps) | adverse / effective |
|---|---|---|---|---|---|---|
| AAPL | off | -1,512 | -0.39 | 2,931 | -0.43 | 1.71 |
| AAPL | cem | 310 | +2.83 | 70 | -0.60 | 1.44 |
| AAPL | placebo | 52 | +0.38 | 92 | +0.45 | 0.68 |
| MSFT | off | -1,852 | -0.38 | 4,813 | -0.33 | 1.52 |
| MSFT | cem | -77 | -0.17 | 430 | +0.01 | 0.99 |
| MSFT | placebo | -192 | -0.35 | 538 | -0.36 | 1.26 |
| FB | off | -7,636 | -0.75 | 8,509 | -0.81 | 2.06 |
| FB | cem | -175 | -0.19 | 779 | -0.56 | 1.30 |
| FB | placebo | -809 | -0.64 | 1,078 | -0.97 | 1.55 |
| TSLA | off | -13,812 | -1.53 | 7,425 | -1.49 | 1.64 |
| TSLA | cem | 881 | +2.32 | 299 | +0.06 | 0.99 |
| TSLA | placebo | 896 | +1.88 | 433 | -1.19 | 1.18 |
