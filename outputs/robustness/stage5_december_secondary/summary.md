# Stage 5 on the December block: the pre-declared ratio and a ratio of sums (preliminary (2 days))

**Primary (pre-declared in docs/02):** the mean over stock-days of each stock-day's adverse selection / effective half-spread, differenced per stock-day (as in the universe report's Stage 5 table). **Secondary, added after the results** (user request of 2026-12-16, after the 2025-12-08 results): the ratio of sums, Σ adverse selection / Σ effective half-spread over the group's stock-days (both in bps of price, each stock-day counting once), differenced between the two runs. Both use the same cluster bootstrap over stocks (2000 replicates, seed 0). Not a pass rule and not in any family. Days: 2025-12-08, 2025-12-09.

| group | comparison | stock-days (stocks) | primary: mean of per-stock-day ratios [95% CI] | secondary (added after the results): ratio of sums [95% CI] | ratio of sums, run / base |
|---|---|---|---|---|---|
| large-tick | signal − placebo (the key comparison) | 33 (17) | +0.297 [+0.033, +0.585] | -0.016 [-0.251, +0.496] | 1.749 / 1.764 |
| large-tick | signal − OFF | 33 (17) | +0.336 [+0.053, +0.644] | +0.001 [-0.233, +0.544] | 1.749 / 1.747 |
| large-tick | placebo − OFF | 33 (17) | +0.040 [-0.030, +0.110] | +0.017 [-0.026, +0.087] | 1.764 / 1.747 |
| small-tick | signal − placebo (the key comparison) | 49 (25) | -4.733 [-16.895, +1.641] | +1.589 [+0.899, +2.455] | 5.743 / 4.154 |
| small-tick | signal − OFF | 49 (25) | -2.461 [-14.587, +3.921] | +3.691 [+2.984, +4.544] | 5.743 / 2.052 |
| small-tick | placebo − OFF | 49 (25) | +2.272 [+1.655, +3.042] | +2.102 [+1.714, +2.566] | 4.154 / 2.052 |
| all but the stress case | signal − placebo (the key comparison) | 82 (41) | -2.709 [-9.946, +1.102] | +0.368 [-0.001, +1.154] | 2.861 / 2.493 |
| all but the stress case | signal − OFF | 82 (41) | -1.335 [-8.624, +2.615] | +0.951 [+0.321, +2.325] | 2.861 / 1.910 |
| all but the stress case | placebo − OFF | 82 (41) | +1.374 [+0.867, +1.984] | +0.582 [+0.279, +1.254] | 2.493 / 1.910 |

**The stock-day that moves the primary most** (signal − placebo, all but the stress case; descriptive): CGNX on 2025-12-08 (small-tick). Its per-stock-day ratio difference is -286.68. Its effective half-spread is +4.835 bps of price in OFF, -0.040 under the skew and +1.402 under the placebo; its adverse selection is +14.60, +11.16 and +7.60 bps. The mean over all 82 stock-days is -2.709; over the other 81, +0.797. A near-zero effective half-spread makes a per-stock-day ratio extreme whatever its adverse selection; the ratio of sums is not sensitive to one such stock-day.

