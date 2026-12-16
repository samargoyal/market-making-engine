# Imbalance-timed cancels and joining newly formed levels (design data, 2019-07-30 basket; not evidence (1 day))

Pre-registered in docs/02 ("Imbalance-timed cancels and joining newly formed levels"); `scripts/robustness/book_rules.py`. Both start from the headline maker (OFF) with its calibration and queue fills. Per stock-day differences, cluster bootstrap over stocks, all but the stress case. Days: 2019-07-30.

Our exploratory data did not support either test, as the spec states before any run.

## Pass rules (fixed before any run)

| test | (a) X − placebo, adverse / effective [95% CI] | one-sided p | (b) X − OFF, net PnL (bps) [95% CI] | one-sided p | outcome (raw) |
|---|---|---|---|---|---|
| cancel | -0.022 [-0.079, +0.028] (does not) | 0.2254 | -0.012 [-0.030, +0.003] (does not) | 0.9240 | **no evidence** |
| join | +0.005 [-0.011, +0.021] (does not) | 0.7161 | +0.006 [-0.002, +0.015] (does not) | 0.0785 | **no evidence** |

The Benjamini–Hochberg correction over the December family (these four conditions included) is applied once, at the freeze.

## By tick group (beside the pass rule)

| group | stock-days (stocks) | run | fills | realized (bps) | adverse / effective | net PnL (bps of notional) | front of the queue | placed alone |
|---|---|---|---|---|---|---|---|---|
| large-tick stocks | 8 (8) | off | 46,237 | -0.43 [-0.64, -0.24] | 1.558 [1.463, 1.660] | -0.47 [-0.69, -0.26] | 0.868 | 0.049 |
| large-tick stocks | 8 (8) | cancel | 28,222 | -0.42 [-0.63, -0.23] | 1.536 [1.411, 1.655] | -0.47 [-0.69, -0.26] | 0.762 | 0.053 |
| large-tick stocks | 8 (8) | cancel_placebo | 38,468 | -0.43 [-0.63, -0.24] | 1.557 [1.464, 1.646] | -0.47 [-0.69, -0.26] | 0.835 | 0.054 |
| large-tick stocks | 8 (8) | join | 46,100 | -0.43 [-0.64, -0.24] | 1.565 [1.469, 1.670] | -0.46 [-0.69, -0.26] | 0.868 | 0.049 |
| large-tick stocks | 8 (8) | join_placebo | 46,163 | -0.43 [-0.64, -0.24] | 1.560 [1.471, 1.656] | -0.47 [-0.69, -0.26] | 0.869 | 0.049 |
| small-tick stocks | 4 (4) | off | 9,815 | -1.02 [-1.50, -0.54] | 1.987 [1.817, 2.143] | -1.10 [-1.64, -0.56] | 0.903 | 0.788 |
| small-tick stocks | 4 (4) | cancel | 7,604 | -1.06 [-1.54, -0.59] | 2.031 [1.853, 2.153] | -1.14 [-1.69, -0.60] | 0.908 | 0.811 |
| small-tick stocks | 4 (4) | cancel_placebo | 8,542 | -1.07 [-1.54, -0.60] | 2.054 [1.908, 2.237] | -1.14 [-1.69, -0.58] | 0.901 | 0.796 |
| small-tick stocks | 4 (4) | join | 9,683 | -1.02 [-1.52, -0.52] | 1.981 [1.806, 2.157] | -1.10 [-1.65, -0.54] | 0.898 | 0.791 |
| small-tick stocks | 4 (4) | join_placebo | 9,739 | -1.00 [-1.47, -0.54] | 1.974 [1.821, 2.113] | -1.08 [-1.62, -0.55] | 0.898 | 0.790 |
| stress case | 1 (1) | off | 4,796 | -6.00 [n/a, n/a] | 2.012 [n/a, n/a] | -5.81 [n/a, n/a] | 0.977 | 0.958 |
| stress case | 1 (1) | cancel | 3,798 | -6.54 [n/a, n/a] | 2.100 [n/a, n/a] | -6.16 [n/a, n/a] | 0.982 | 0.968 |
| stress case | 1 (1) | cancel_placebo | 4,190 | -6.48 [n/a, n/a] | 2.092 [n/a, n/a] | -6.24 [n/a, n/a] | 0.979 | 0.964 |
| stress case | 1 (1) | join | 4,802 | -5.95 [n/a, n/a] | 2.004 [n/a, n/a] | -5.79 [n/a, n/a] | 0.976 | 0.958 |
| stress case | 1 (1) | join_placebo | 4,787 | -6.03 [n/a, n/a] | 2.017 [n/a, n/a] | -5.83 [n/a, n/a] | 0.976 | 0.957 |

**cancel − placebo** (paired per stock-day)

| group | realized (bps) | adverse / effective | net PnL (bps) | fills |
|---|---|---|---|---|
| large-tick stocks | +0.009 [-0.008, +0.027] | -0.021 [-0.092, +0.029] | +0.000 [-0.014, +0.017] | -1,281 [-1,867, -802] |
| small-tick stocks | +0.007 [-0.100, +0.115] | -0.024 [-0.126, +0.078] | -0.008 [-0.079, +0.070] | -234 [-313, -155] |
| stress case | -0.055 [n/a, n/a] | +0.008 [n/a, n/a] | +0.086 [n/a, n/a] | -392 [n/a, n/a] |

**cancel − off** (paired per stock-day)

| group | realized (bps) | adverse / effective | net PnL (bps) | fills |
|---|---|---|---|---|
| large-tick stocks | +0.008 [-0.013, +0.029] | -0.023 [-0.081, +0.027] | +0.003 [-0.011, +0.017] | -2,252 [-3,287, -1,536] |
| small-tick stocks | -0.046 [-0.101, +0.010] | +0.044 [-0.015, +0.099] | -0.043 [-0.071, -0.017] | -553 [-759, -366] |
| stress case | -0.534 [n/a, n/a] | +0.087 [n/a, n/a] | -0.351 [n/a, n/a] | -998 [n/a, n/a] |

**join − placebo** (paired per stock-day)

| group | realized (bps) | adverse / effective | net PnL (bps) | fills |
|---|---|---|---|---|
| large-tick stocks | -0.002 [-0.005, +0.002] | +0.004 [-0.006, +0.015] | +0.006 [+0.001, +0.013] | -8 [-21, +5] |
| small-tick stocks | -0.017 [-0.060, +0.020] | +0.007 [-0.040, +0.054] | -0.012 [-0.046, +0.014] | -14 [-36, +3] |
| stress case | +0.076 [n/a, n/a] | -0.013 [n/a, n/a] | +0.045 [n/a, n/a] | +15 [n/a, n/a] |

**join − off** (paired per stock-day)

| group | realized (bps) | adverse / effective | net PnL (bps) | fills |
|---|---|---|---|---|
| large-tick stocks | -0.001 [-0.004, +0.002] | +0.006 [-0.000, +0.014] | +0.006 [+0.001, +0.013] | -17 [-40, +4] |
| small-tick stocks | -0.003 [-0.034, +0.024] | -0.006 [-0.040, +0.023] | +0.006 [-0.014, +0.030] | -33 [-104, +4] |
| stress case | +0.052 [n/a, n/a] | -0.008 [n/a, n/a] | +0.022 [n/a, n/a] | +6 [n/a, n/a] |

## Beside the pass rules

Share of decisions with a side pulled (mean over stock-days): cancel 0.190, placebo 0.171. Joins made (flag set and OFF's quote within a tick) / flagged decision sides (moved from OFF's price): join 209,569 / 308,872 (96,532); join_placebo 216,645 / 308,872 (96,318).

**Mechanics checks:** PnL reconciles in 65 of 65 runs; |q| within the cap in 65 of 65; decision sides pulled but holding an order: 0; joins more than one tick from OFF's quote: 0; other quotes not OFF's: 0; placebo join flags on a new level: 0; placebo flag counts equal to the join's in 13 of 13 stock-days.

