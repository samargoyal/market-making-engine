# Taker on extreme imbalance (design data, 2019-07-30 basket; not evidence (1 day))

Pre-registered in docs/02 ("Taker on extreme imbalance"); `scripts/robustness/taker.py`. A separate strategy, not market making: when flat and |I| ≥ 0.8 at a decision from 10:10 to 15:50, cross at the touch ($20,000, capped at the displayed size), hold 5 s, cross back; the full spread both ways, zero latency, no rebates or fees. The placebo takes the entry and its direction from I 10 minutes earlier. Days: 2019-07-30.

## Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 round trips [95% CI] | passes | one-sided p |
|---|---|---|---|---|---|
| large-tick stocks | 8 (8) | taker | -0.923 [-1.370, -0.515] | no | 1.0000 |
| large-tick stocks | 8 (8) | placebo | -1.569 [-2.293, -0.897] | no | 1.0000 |
| large-tick stocks | 8 (8) | first_change | -1.640 [-2.436, -0.901] | no | 1.0000 |
| small-tick stocks | 4 (4) | taker | -1.965 [-2.672, -1.168] | no | 1.0000 |
| small-tick stocks | 4 (4) | placebo | -2.232 [-3.050, -1.357] | no | 1.0000 |
| small-tick stocks | 4 (4) | first_change | -1.871 [-2.545, -1.183] | no | 1.0000 |
| stress case | 1 (1) | taker | -11.078 [n/a, n/a] | no | n/a |
| stress case | 1 (1) | placebo | -12.438 [n/a, n/a] | no | n/a |
| stress case | 1 (1) | first_change | -13.817 [n/a, n/a] | no | n/a |

**Verdicts (raw; the Benjamini–Hochberg correction over the December family is applied once, at the freeze):** large-tick stocks: does not pass; small-tick stocks: does not pass; stress case: does not pass. The first-change exit is reported only.

## Taker − placebo (paired per stock-day; cluster bootstrap over stocks)

| group | net PnL (bps of notional) | mid move (bps) | spread paid (bps) | round trips |
|---|---|---|---|---|
| large-tick stocks | +0.646 [+0.376, +0.925] | +0.625 [+0.351, +0.911] | -0.021 [-0.032, -0.013] | +778 [+635, +913] |
| small-tick stocks | +0.267 [+0.155, +0.378] | +0.130 [+0.092, +0.171] | -0.137 [-0.244, -0.030] | +636 [+536, +734] |
| stress case | +1.360 [n/a, n/a] | +1.380 [n/a, n/a] | +0.020 [n/a, n/a] | +443 [n/a, n/a] |

## Beside the pass rule

| group | run | round trips | hit rate (mean) | mid move (bps, mean) | spread paid (bps, mean) | dollar PnL (sum) |
|---|---|---|---|---|---|---|
| large-tick stocks | taker | 18,508 | 0.469 | +0.591 | 1.514 | -17,657 |
| large-tick stocks | placebo | 12,287 | 0.261 | -0.035 | 1.535 | -28,565 |
| large-tick stocks | first_change | 80,806 | 0.685 | +0.354 | 1.993 | -99,422 |
| small-tick stocks | taker | 10,315 | 0.513 | +0.131 | 2.096 | -8,902 |
| small-tick stocks | placebo | 7,769 | 0.419 | +0.001 | 2.233 | -25,701 |
| small-tick stocks | first_change | 49,328 | 0.623 | +0.098 | 1.969 | -38,955 |
| stress case | taker | 2,594 | 0.535 | +1.359 | 12.437 | -10,417 |
| stress case | placebo | 2,151 | 0.441 | -0.021 | 12.417 | -40,129 |
| stress case | first_change | 13,061 | 0.562 | +0.357 | 14.173 | -69,794 |

## Mechanics checks

PnL equals the mid move minus the spread paid in 39 of 39 runs. Stock-days with fewer than 30 round trips (left out of the mean): none.

