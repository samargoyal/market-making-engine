# Taker on extreme imbalance (December 2025, preliminary (1 day))

Pre-registered in docs/02 ("Taker on extreme imbalance"); `scripts/robustness/taker.py`. A separate strategy, not market making: when flat and |I| ≥ 0.8 at a decision from 10:10 to 15:50, cross at the touch ($20,000, capped at the displayed size), hold 5 s, cross back; the full spread both ways, zero latency, no rebates or fees. The placebo takes the entry and its direction from I 10 minutes earlier. Days: 2025-12-08.

## Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 round trips [95% CI] | passes | one-sided p |
|---|---|---|---|---|---|
| large-tick stocks | 16 (16) | taker | -2.794 [-4.771, -1.244] | no | 1.0000 |
| large-tick stocks | 16 (16) | placebo | -3.185 [-5.383, -1.640] | no | 1.0000 |
| large-tick stocks | 16 (16) | first_change | -4.435 [-7.687, -2.008] | no | 1.0000 |
| small-tick stocks | 25 (25) | taker | -3.749 [-4.796, -2.774] | no | 1.0000 |
| small-tick stocks | 25 (25) | placebo | -3.898 [-4.920, -2.930] | no | 1.0000 |
| small-tick stocks | 25 (25) | first_change | -3.572 [-4.525, -2.679] | no | 1.0000 |
| stress case | 1 (1) | taker | -84.121 [n/a, n/a] | no | n/a |
| stress case | 1 (1) | placebo | -85.230 [n/a, n/a] | no | n/a |
| stress case | 1 (1) | first_change | -86.172 [n/a, n/a] | no | n/a |

**Verdicts (raw; the Benjamini–Hochberg correction over the December family is applied once, at the freeze):** large-tick stocks: does not pass; small-tick stocks: does not pass; stress case: does not pass. The first-change exit is reported only.

## Taker − placebo (paired per stock-day; cluster bootstrap over stocks)

| group | net PnL (bps of notional) | mid move (bps) | spread paid (bps) | round trips |
|---|---|---|---|---|
| large-tick stocks | +1.685 [+0.703, +3.110] | +1.805 [+0.750, +3.370] | +0.120 [+0.004, +0.273] | +703 [+493, +923] |
| small-tick stocks | +0.149 [+0.054, +0.240] | +0.162 [+0.094, +0.223] | +0.013 [-0.055, +0.094] | +636 [+546, +733] |
| stress case | +1.109 [n/a, n/a] | +1.679 [n/a, n/a] | +0.569 [n/a, n/a] | +67 [n/a, n/a] |

## Beside the pass rule

| group | run | round trips | hit rate (mean) | mid move (bps, mean) | spread paid (bps, mean) | dollar PnL (sum) |
|---|---|---|---|---|---|---|
| large-tick stocks | taker | 33,626 | 0.451 | +1.623 | 4.418 | -14,076 |
| large-tick stocks | placebo | 22,377 | 0.265 | -0.181 | 4.298 | -42,868 |
| large-tick stocks | first_change | 600,023 | 0.676 | +1.060 | 5.494 | -270,686 |
| small-tick stocks | taker | 53,662 | 0.413 | +0.140 | 3.889 | -29,179 |
| small-tick stocks | placebo | 37,754 | 0.308 | -0.022 | 3.876 | -127,373 |
| small-tick stocks | first_change | 293,426 | 0.548 | +0.114 | 3.686 | -155,840 |
| stress case | taker | 646 | 0.062 | +1.623 | 85.743 | -43,187 |
| stress case | placebo | 579 | 0.007 | -0.056 | 85.174 | -89,357 |
| stress case | first_change | 781 | 0.175 | +2.039 | 88.211 | -45,977 |

## Mechanics checks

PnL equals the mid move minus the spread paid in 126 of 126 runs. Stock-days with fewer than 30 round trips (left out of the mean): none.

