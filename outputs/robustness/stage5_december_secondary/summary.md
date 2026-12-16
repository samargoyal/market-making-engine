# Stage 5 on the December block: the pre-declared ratio and a ratio of sums (preliminary (1 day))

**Primary (pre-declared in docs/02):** the mean over stock-days of each stock-day's adverse selection / effective half-spread, differenced per stock-day (as in the universe report's Stage 5 table). **Secondary, added after the results** (user request of 2026-12-16, after the 2025-12-08 results): the ratio of sums, Σ adverse selection / Σ effective half-spread over the group's stock-days (both in bps of price, each stock-day counting once), differenced between the two runs. Both use the same cluster bootstrap over stocks (2000 replicates, seed 0). Not a pass rule and not in any family. Days: 2025-12-08.

| group | comparison | stock-days (stocks) | primary: mean of per-stock-day ratios [95% CI] | secondary (added after the results): ratio of sums [95% CI] | ratio of sums, run / base |
|---|---|---|---|---|---|
| large-tick | signal − placebo (the key comparison) | 16 (16) | +0.257 [-0.016, +0.581] | +0.098 [-0.209, +0.604] | 1.801 / 1.703 |
| large-tick | signal − OFF | 16 (16) | +0.226 [-0.083, +0.554] | +0.054 [-0.279, +0.564] | 1.801 / 1.746 |
| large-tick | placebo − OFF | 16 (16) | -0.030 [-0.125, +0.070] | -0.044 [-0.129, +0.036] | 1.703 / 1.746 |
| small-tick | signal − placebo (the key comparison) | 25 (25) | -10.873 [-34.305, +1.299] | +1.694 [+0.458, +3.898] | 6.019 / 4.325 |
| small-tick | signal − OFF | 25 (25) | -8.463 [-31.697, +3.425] | +3.870 [+2.768, +6.013] | 6.019 / 2.150 |
| small-tick | placebo − OFF | 25 (25) | +2.410 [+1.669, +3.407] | +2.175 [+1.730, +2.736] | 4.325 / 2.150 |
| all but the stress case | signal − placebo (the key comparison) | 41 (41) | -6.530 [-20.851, +0.867] | +0.472 [+0.044, +1.421] | 3.000 / 2.528 |
| all but the stress case | signal − OFF | 41 (41) | -5.072 [-19.333, +2.290] | +1.032 [+0.367, +2.483] | 3.000 / 1.969 |
| all but the stress case | placebo − OFF | 41 (41) | +1.458 [+0.873, +2.239] | +0.560 [+0.222, +1.257] | 2.528 / 1.969 |

**The stock-day that moves the primary most** (signal − placebo, all but the stress case; descriptive): CGNX on 2025-12-08 (small-tick). Its per-stock-day ratio difference is -286.68. Its effective half-spread is +4.835 bps of price in OFF, -0.040 under the skew and +1.402 under the placebo; its adverse selection is +14.60, +11.16 and +7.60 bps. The mean over all 41 stock-days is -6.530; over the other 40, +0.474. A near-zero effective half-spread makes a per-stock-day ratio extreme whatever its adverse selection; the ratio of sums is not sensitive to one such stock-day.

