# Imbalance-timed cancels and joining newly formed levels (December 2025, preliminary (1 day))

Pre-registered in docs/02 ("Imbalance-timed cancels and joining newly formed levels"); `scripts/robustness/book_rules.py`. Both start from the headline maker (OFF) with its calibration and queue fills. Per stock-day differences, cluster bootstrap over stocks, all but the stress case. Days: 2025-12-08.

Our exploratory data did not support either test, as the spec states before any run.

## Pass rules (fixed before any run)

| test | (a) X − placebo, adverse / effective [95% CI] | one-sided p | (b) X − OFF, net PnL (bps) [95% CI] | one-sided p | outcome (raw) |
|---|---|---|---|---|---|
| cancel | +0.012 [-0.030, +0.052] (does not) | 0.7126 | -0.051 [-0.107, -0.003] (does not) | 0.9835 | **no evidence** |
| join | +0.002 [-0.011, +0.013] (does not) | 0.6117 | -0.007 [-0.023, +0.005] (does not) | 0.8561 | **no evidence** |

The Benjamini–Hochberg correction over the December family (these four conditions included) is applied once, at the freeze.

## By tick group (beside the pass rule)

| group | stock-days (stocks) | run | fills | realized (bps) | adverse / effective | net PnL (bps of notional) | front of the queue | placed alone |
|---|---|---|---|---|---|---|---|---|
| large-tick stocks | 16 (16) | off | 275,309 | -1.58 [-2.87, -0.63] | 1.708 [1.640, 1.786] | -1.71 [-3.03, -0.65] | 0.879 | 0.042 |
| large-tick stocks | 16 (16) | cancel | 196,058 | -1.51 [-2.84, -0.60] | 1.684 [1.584, 1.791] | -1.75 [-3.15, -0.64] | 0.813 | 0.041 |
| large-tick stocks | 16 (16) | cancel_placebo | 244,523 | -1.62 [-3.00, -0.63] | 1.708 [1.630, 1.799] | -1.95 [-3.66, -0.63] | 0.859 | 0.044 |
| large-tick stocks | 16 (16) | join | 274,342 | -1.57 [-2.86, -0.62] | 1.710 [1.639, 1.789] | -1.71 [-3.03, -0.65] | 0.879 | 0.042 |
| large-tick stocks | 16 (16) | join_placebo | 275,082 | -1.56 [-2.86, -0.61] | 1.695 [1.625, 1.774] | -1.70 [-3.02, -0.64] | 0.879 | 0.042 |
| small-tick stocks | 25 (25) | off | 84,397 | -1.91 [-2.74, -1.28] | 2.089 [1.927, 2.266] | -1.60 [-2.05, -1.21] | 0.891 | 0.669 |
| small-tick stocks | 25 (25) | cancel | 71,181 | -1.99 [-2.84, -1.35] | 2.142 [1.974, 2.329] | -1.66 [-2.14, -1.24] | 0.879 | 0.690 |
| small-tick stocks | 25 (25) | cancel_placebo | 74,085 | -1.89 [-2.69, -1.29] | 2.106 [1.929, 2.306] | -1.67 [-2.41, -1.15] | 0.889 | 0.682 |
| small-tick stocks | 25 (25) | join | 83,722 | -1.92 [-2.74, -1.28] | 2.097 [1.932, 2.275] | -1.62 [-2.06, -1.22] | 0.885 | 0.671 |
| small-tick stocks | 25 (25) | join_placebo | 83,976 | -1.92 [-2.75, -1.30] | 2.103 [1.943, 2.280] | -1.62 [-2.05, -1.23] | 0.889 | 0.670 |
| stress case | 1 (1) | off | 536 | -9.33 [n/a, n/a] | 1.230 [n/a, n/a] | -12.65 [n/a, n/a] | 0.898 | 0.000 |
| stress case | 1 (1) | cancel | 277 | -15.04 [n/a, n/a] | 1.372 [n/a, n/a] | -13.33 [n/a, n/a] | 0.685 | 0.000 |
| stress case | 1 (1) | cancel_placebo | 384 | -4.93 [n/a, n/a] | 1.122 [n/a, n/a] | -8.44 [n/a, n/a] | 0.802 | 0.000 |
| stress case | 1 (1) | join | 536 | -9.33 [n/a, n/a] | 1.230 [n/a, n/a] | -12.65 [n/a, n/a] | 0.898 | 0.000 |
| stress case | 1 (1) | join_placebo | 536 | -9.33 [n/a, n/a] | 1.230 [n/a, n/a] | -12.65 [n/a, n/a] | 0.898 | 0.000 |

**cancel − placebo** (paired per stock-day)

| group | realized (bps) | adverse / effective | net PnL (bps) | fills |
|---|---|---|---|---|
| large-tick stocks | +0.117 [-0.133, +0.476] | -0.025 [-0.095, +0.036] | +0.199 [-0.023, +0.598] | -3,029 [-5,236, -1,130] |
| small-tick stocks | -0.102 [-0.211, -0.003] | +0.036 [-0.014, +0.088] | +0.015 [-0.483, +0.585] | -116 [-264, -6] |
| stress case | -10.117 [n/a, n/a] | +0.250 [n/a, n/a] | -4.885 [n/a, n/a] | -107 [n/a, n/a] |

**cancel − off** (paired per stock-day)

| group | realized (bps) | adverse / effective | net PnL (bps) | fills |
|---|---|---|---|---|
| large-tick stocks | +0.068 [-0.203, +0.401] | -0.025 [-0.096, +0.033] | -0.045 [-0.153, +0.046] | -4,953 [-8,190, -2,032] |
| small-tick stocks | -0.080 [-0.130, -0.031] | +0.053 [+0.024, +0.085] | -0.055 [-0.115, -0.002] | -529 [-788, -316] |
| stress case | -5.714 [n/a, n/a] | +0.141 [n/a, n/a] | -0.680 [n/a, n/a] | -259 [n/a, n/a] |

**join − placebo** (paired per stock-day)

| group | realized (bps) | adverse / effective | net PnL (bps) | fills |
|---|---|---|---|---|
| large-tick stocks | -0.011 [-0.025, +0.001] | +0.015 [+0.004, +0.027] | -0.010 [-0.023, +0.001] | -46 [-119, +9] |
| small-tick stocks | +0.004 [-0.020, +0.029] | -0.007 [-0.024, +0.010] | +0.002 [-0.024, +0.023] | -10 [-27, +5] |
| stress case | +0.000 [n/a, n/a] | +0.000 [n/a, n/a] | +0.000 [n/a, n/a] | +0 [n/a, n/a] |

**join − off** (paired per stock-day)

| group | realized (bps) | adverse / effective | net PnL (bps) | fills |
|---|---|---|---|---|
| large-tick stocks | +0.002 [-0.004, +0.008] | +0.002 [-0.005, +0.008] | -0.002 [-0.008, +0.004] | -60 [-145, +2] |
| small-tick stocks | -0.008 [-0.025, +0.008] | +0.007 [-0.004, +0.018] | -0.011 [-0.034, +0.010] | -27 [-52, -7] |
| stress case | +0.000 [n/a, n/a] | +0.000 [n/a, n/a] | +0.000 [n/a, n/a] | +0 [n/a, n/a] |

## Beside the pass rules

Share of decisions with a side pulled (mean over stock-days): cancel 0.191, placebo 0.192. Joins made (flag set and OFF's quote within a tick) / flagged decision sides (moved from OFF's price): join 1,452,443 / 1,820,904 (674,546); join_placebo 1,482,869 / 1,820,904 (645,281).

**Mechanics checks:** PnL reconciles in 210 of 210 runs; |q| within the cap in 210 of 210; decision sides pulled but holding an order: 0; joins more than one tick from OFF's quote: 0; other quotes not OFF's: 0; placebo join flags on a new level: 0; placebo flag counts equal to the join's in 42 of 42 stock-days.

