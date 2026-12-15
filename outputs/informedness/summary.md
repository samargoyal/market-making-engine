# The informedness map (descriptive; no strategy)

Pre-registered in docs/02 before any run (2026-12-15). Every market order of the 2019–20 top-50 universe on 8 days (2019-01-30, 2019-03-27, 2019-07-30, 2019-08-30, 2019-10-18, 2019-10-30, 2019-12-30, 2020-01-30): 386 stock-days. A market order is the Stage 7 trade (same-timestamp, same-sign executions merged); visible executions are signed by the side they hit, hidden ones by the quote rule. Markout = sign × (mid after every event up to t + h − pre-trade mid) / pre-trade mid, in bps. Each stock-day counts equally (buckets with fewer than 10 orders left out); 95% cluster-bootstrap intervals over stocks (2000 reps, seed 0).

**No quoting rule may use any of this until that rule is pre-registered and tested on held-out December 2025 data.**

## Reading (fixed in docs/02)

Each bucket against its cut's reference, 60 s markout, per tick group: 20 comparisons at the 95% level, so about one false positive is expected; the pattern is read, not single cells. Benjamini–Hochberg at an FDR of 5% over all 20: 14 survive.

| group | comparison (bucket − reference) | Δ 60 s markout (bps) [95% CI] | p | raw reading | survives BH | stock-days |
|---|---|---|---|---|---|---|
| large-tick | size:$2k–10k − < $2k | +0.58 [+0.14, +1.22] | 0.0020 | more informed | yes | 183 |
| large-tick | size:$10k–50k − < $2k | +0.82 [+0.37, +1.45] | 0.0010 | more informed | yes | 183 |
| large-tick | size:≥ $50k − < $2k | +0.94 [+0.57, +1.42] | 0.0010 | more informed | yes | 142 |
| large-tick | sweep:the whole touch or more − less than the touch | +1.43 [+0.81, +2.29] | 0.0010 | more informed | yes | 183 |
| large-tick | time:open 9:30–10:00 − midday 10:00–15:30 | +1.04 [+0.33, +2.19] | 0.0010 | more informed | yes | 183 |
| large-tick | time:close 15:30–16:00 − midday 10:00–15:30 | -0.07 [-0.32, +0.24] | 0.5907 | no difference | no | 183 |
| large-tick | vpin:50–90% − < 50% | +0.01 [-0.12, +0.16] | 0.9025 | no difference | no | 183 |
| large-tick | vpin:≥ 90% − < 50% | -0.22 [-0.38, -0.07] | 0.0100 | less informed | yes | 182 |
| large-tick | index:with the order − no move | +0.21 [-0.10, +0.49] | 0.1829 | no difference | no | 183 |
| large-tick | index:against it − no move | +0.12 [-0.15, +0.38] | 0.4078 | no difference | no | 183 |
| small-tick | size:$2k–10k − < $2k | +0.15 [+0.03, +0.31] | 0.0110 | more informed | yes | 197 |
| small-tick | size:$10k–50k − < $2k | +0.54 [+0.26, +0.98] | 0.0010 | more informed | yes | 197 |
| small-tick | size:≥ $50k − < $2k | +0.98 [+0.47, +1.70] | 0.0010 | more informed | yes | 165 |
| small-tick | sweep:the whole touch or more − less than the touch | +0.66 [+0.48, +0.86] | 0.0010 | more informed | yes | 197 |
| small-tick | time:open 9:30–10:00 − midday 10:00–15:30 | +2.15 [+1.34, +3.16] | 0.0010 | more informed | yes | 197 |
| small-tick | time:close 15:30–16:00 − midday 10:00–15:30 | -0.65 [-0.90, -0.45] | 0.0010 | less informed | yes | 197 |
| small-tick | vpin:50–90% − < 50% | +0.07 [-0.01, +0.17] | 0.0980 | no difference | no | 197 |
| small-tick | vpin:≥ 90% − < 50% | +0.13 [-0.19, +0.48] | 0.4368 | no difference | no | 196 |
| small-tick | index:with the order − no move | +0.48 [+0.19, +0.75] | 0.0040 | more informed | yes | 197 |
| small-tick | index:against it − no move | +0.26 [+0.04, +0.54] | 0.0130 | more informed | yes | 197 |

## large-tick

183 stock-days of 31 stocks, 2,033,666 market orders; median hidden share of market-order volume 2.6%.

All market orders: 1 s +2.67 [+1.80, +3.72]; 5 s +2.81 [+1.87, +4.00]; 60 s +3.07 [+1.94, +4.58] bps.

Trade types ranked by their 60 s markout (most informed first): vpin warm-up +3.98; sweep the whole touch or more +3.92; time open 9:30–10:00 +3.86; size $10k–50k +3.63; size $2k–10k +3.39; odd_lot 100 sh or more +3.19; index with the order +3.05; index against it +2.96; odd_lot odd lot (< 100 sh) +2.86; vpin 50–90% +2.84; index no move +2.84; vpin < 50% +2.83; time midday 10:00–15:30 +2.82; size < $2k +2.81; time close 15:30–16:00 +2.75; size ≥ $50k +2.68; vpin ≥ 90% +2.54; sweep less than the touch +2.49.

**size**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| < $2k | 378,216 | +2.31 [+1.55, +3.19] | +2.50 [+1.66, +3.55] | +2.81 [+1.77, +4.19] | +3.07 |
| $2k–10k | 661,475 | +3.04 [+1.83, +4.63] | +3.09 [+1.88, +4.68] | +3.39 [+1.94, +5.43] | +3.44 |
| $10k–50k | 741,110 | +3.48 [+2.15, +5.19] | +3.56 [+2.18, +5.34] | +3.63 [+2.17, +5.64] | +3.66 |
| ≥ $50k | 249,707 | +2.49 [+1.83, +3.27] | +2.67 [+1.90, +3.62] | +2.68 [+1.91, +3.59] | +2.96 |

**sweep**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| less than the touch | 1,105,585 | +1.92 [+1.33, +2.57] | +2.13 [+1.44, +2.96] | +2.49 [+1.57, +3.75] | +2.83 |
| the whole touch or more | 924,923 | +3.89 [+2.42, +5.81] | +3.92 [+2.41, +5.92] | +3.92 [+2.39, +6.01] | +4.28 |

**time**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| open 9:30–10:00 | 333,446 | +3.46 [+2.28, +4.95] | +3.64 [+2.36, +5.28] | +3.86 [+2.35, +6.01] | +4.51 |
| midday 10:00–15:30 | 1,456,736 | +2.55 [+1.75, +3.45] | +2.64 [+1.80, +3.58] | +2.82 [+1.87, +3.98] | +3.42 |
| close 15:30–16:00 | 240,326 | +2.15 [+1.45, +3.02] | +2.41 [+1.55, +3.56] | +2.75 [+1.70, +4.14] | +3.42 |

**vpin**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| < 50% | 955,804 | +2.50 [+1.72, +3.40] | +2.61 [+1.77, +3.58] | +2.83 [+1.87, +4.04] | +3.42 |
| 50–90% | 752,033 | +2.36 [+1.69, +3.10] | +2.47 [+1.74, +3.28] | +2.84 [+1.84, +4.14] | +3.43 |
| ≥ 90% | 197,783 | +2.28 [+1.59, +3.06] | +2.46 [+1.70, +3.34] | +2.54 [+1.66, +3.65] | +3.27 |
| warm-up | 124,888 | +3.43 [+2.42, +4.69] | +3.71 [+2.61, +5.10] | +3.98 [+2.59, +5.74] | +4.67 |

**index**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| with the order | 1,060,210 | +2.73 [+1.84, +3.83] | +2.78 [+1.87, +3.93] | +3.05 [+1.90, +4.57] | +3.55 |
| against it | 815,029 | +2.52 [+1.67, +3.55] | +2.74 [+1.73, +4.04] | +2.96 [+1.84, +4.46] | +3.61 |
| no move | 149,831 | +2.32 [+1.63, +3.09] | +2.43 [+1.68, +3.29] | +2.84 [+1.74, +4.30] | +3.51 |

**odd_lot**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| odd lot (< 100 sh) | 579,926 | +2.35 [+1.60, +3.27] | +2.54 [+1.68, +3.64] | +2.86 [+1.81, +4.28] | +3.16 |
| 100 sh or more | 1,450,582 | +2.84 [+1.89, +4.00] | +2.96 [+1.94, +4.23] | +3.19 [+1.99, +4.79] | +3.68 |

Differences from the reference, every horizon (1 s and 5 s reported, not read):

| comparison | 1 s | 5 s | 60 s |
|---|---|---|---|
| size:$2k–10k − < $2k | +0.72 [+0.24, +1.44] | +0.60 [+0.21, +1.17] | +0.58 [+0.14, +1.22] |
| size:$10k–50k − < $2k | +1.17 [+0.58, +2.00] | +1.06 [+0.53, +1.83] | +0.82 [+0.37, +1.45] |
| size:≥ $50k − < $2k | +0.97 [+0.69, +1.27] | +1.07 [+0.70, +1.50] | +0.94 [+0.57, +1.42] |
| sweep:the whole touch or more − less than the touch | +1.97 [+1.06, +3.24] | +1.78 [+0.96, +2.98] | +1.43 [+0.81, +2.29] |
| time:open 9:30–10:00 − midday 10:00–15:30 | +0.90 [+0.46, +1.55] | +1.00 [+0.47, +1.80] | +1.04 [+0.33, +2.19] |
| time:close 15:30–16:00 − midday 10:00–15:30 | -0.40 [-0.62, -0.20] | -0.23 [-0.49, +0.14] | -0.07 [-0.32, +0.24] |
| vpin:50–90% − < 50% | -0.14 [-0.36, -0.01] | -0.14 [-0.39, +0.02] | +0.01 [-0.12, +0.16] |
| vpin:≥ 90% − < 50% | -0.21 [-0.38, -0.07] | -0.11 [-0.28, +0.05] | -0.22 [-0.38, -0.07] |
| index:with the order − no move | +0.41 [+0.15, +0.75] | +0.35 [+0.07, +0.70] | +0.21 [-0.10, +0.49] |
| index:against it − no move | +0.20 [-0.00, +0.51] | +0.30 [-0.04, +0.85] | +0.12 [-0.15, +0.38] |

## small-tick

197 stock-days of 33 stocks, 2,603,354 market orders; median hidden share of market-order volume 10.2%.

All market orders: 1 s +1.65 [+1.30, +2.06]; 5 s +1.84 [+1.45, +2.32]; 60 s +2.02 [+1.56, +2.67] bps.

Trade types ranked by their 60 s markout (most informed first): vpin warm-up +4.36; time open 9:30–10:00 +4.01; size ≥ $50k +2.64; size $10k–50k +2.40; sweep the whole touch or more +2.36; odd_lot 100 sh or more +2.14; index with the order +2.08; size $2k–10k +2.01; odd_lot odd lot (< 100 sh) +1.90; vpin ≥ 90% +1.88; index against it +1.86; time midday 10:00–15:30 +1.86; size < $2k +1.86; vpin 50–90% +1.83; vpin < 50% +1.76; sweep less than the touch +1.70; index no move +1.61; time close 15:30–16:00 +1.22.

**size**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| < $2k | 474,208 | +1.46 [+1.14, +1.83] | +1.65 [+1.30, +2.08] | +1.86 [+1.43, +2.44] | +1.96 |
| $2k–10k | 819,332 | +1.65 [+1.29, +2.06] | +1.84 [+1.44, +2.33] | +2.01 [+1.51, +2.68] | +2.04 |
| $10k–50k | 1,082,977 | +1.94 [+1.45, +2.55] | +2.12 [+1.60, +2.82] | +2.40 [+1.73, +3.37] | +2.47 |
| ≥ $50k | 222,736 | +2.20 [+1.76, +2.88] | +2.40 [+1.89, +3.19] | +2.64 [+1.90, +3.79] | +2.83 |

**sweep**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| less than the touch | 1,318,729 | +1.32 [+1.04, +1.66] | +1.52 [+1.20, +1.93] | +1.70 [+1.29, +2.30] | +1.84 |
| the whole touch or more | 1,280,524 | +2.00 [+1.56, +2.52] | +2.18 [+1.71, +2.75] | +2.36 [+1.81, +3.09] | +2.78 |

**time**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| open 9:30–10:00 | 406,207 | +3.17 [+2.31, +4.15] | +3.63 [+2.63, +4.74] | +4.01 [+2.86, +5.44] | +4.72 |
| midday 10:00–15:30 | 1,834,764 | +1.59 [+1.24, +1.99] | +1.76 [+1.38, +2.22] | +1.86 [+1.44, +2.40] | +2.07 |
| close 15:30–16:00 | 358,282 | +1.08 [+0.85, +1.35] | +1.16 [+0.92, +1.45] | +1.22 [+0.96, +1.52] | +1.51 |

**vpin**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| < 50% | 1,327,363 | +1.47 [+1.18, +1.84] | +1.63 [+1.30, +2.06] | +1.76 [+1.37, +2.31] | +2.05 |
| 50–90% | 940,437 | +1.48 [+1.18, +1.86] | +1.65 [+1.30, +2.10] | +1.83 [+1.40, +2.45] | +2.07 |
| ≥ 90% | 179,195 | +1.51 [+1.19, +1.91] | +1.67 [+1.37, +2.08] | +1.88 [+1.35, +2.68] | +2.11 |
| warm-up | 152,258 | +2.92 [+2.37, +3.59] | +3.48 [+2.80, +4.34] | +4.36 [+3.04, +6.32] | +5.32 |

**index**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| with the order | 1,490,401 | +1.73 [+1.38, +2.14] | +1.94 [+1.55, +2.40] | +2.08 [+1.60, +2.71] | +2.41 |
| against it | 950,182 | +1.49 [+1.15, +1.91] | +1.62 [+1.24, +2.13] | +1.86 [+1.36, +2.58] | +2.23 |
| no move | 152,090 | +1.35 [+1.05, +1.72] | +1.51 [+1.18, +1.93] | +1.61 [+1.27, +2.05] | +1.91 |

**odd_lot**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| odd lot (< 100 sh) | 1,325,721 | +1.57 [+1.24, +1.96] | +1.76 [+1.39, +2.20] | +1.90 [+1.47, +2.49] | +1.99 |
| 100 sh or more | 1,273,532 | +1.74 [+1.37, +2.17] | +1.93 [+1.52, +2.43] | +2.14 [+1.63, +2.85] | +2.43 |

Differences from the reference, every horizon (1 s and 5 s reported, not read):

| comparison | 1 s | 5 s | 60 s |
|---|---|---|---|
| size:$2k–10k − < $2k | +0.19 [+0.14, +0.24] | +0.19 [+0.12, +0.27] | +0.15 [+0.03, +0.31] |
| size:$10k–50k − < $2k | +0.48 [+0.30, +0.72] | +0.47 [+0.29, +0.73] | +0.54 [+0.26, +0.98] |
| size:≥ $50k − < $2k | +0.96 [+0.71, +1.35] | +0.97 [+0.68, +1.43] | +0.98 [+0.47, +1.70] |
| sweep:the whole touch or more − less than the touch | +0.68 [+0.51, +0.87] | +0.66 [+0.50, +0.84] | +0.66 [+0.48, +0.86] |
| time:open 9:30–10:00 − midday 10:00–15:30 | +1.59 [+1.06, +2.18] | +1.87 [+1.23, +2.58] | +2.15 [+1.34, +3.16] |
| time:close 15:30–16:00 − midday 10:00–15:30 | -0.51 [-0.66, -0.37] | -0.60 [-0.79, -0.45] | -0.65 [-0.90, -0.45] |
| vpin:50–90% − < 50% | +0.01 [-0.02, +0.04] | +0.02 [-0.02, +0.05] | +0.07 [-0.01, +0.17] |
| vpin:≥ 90% − < 50% | +0.04 [-0.03, +0.12] | +0.04 [-0.05, +0.13] | +0.13 [-0.19, +0.48] |
| index:with the order − no move | +0.39 [+0.30, +0.49] | +0.43 [+0.32, +0.55] | +0.48 [+0.19, +0.75] |
| index:against it − no move | +0.15 [+0.06, +0.27] | +0.11 [+0.01, +0.25] | +0.26 [+0.04, +0.54] |

## stress

6 stock-days of 1 stocks, 96,599 market orders; median hidden share of market-order volume 24.7%.

All market orders: 1 s +2.86; 5 s +3.82; 60 s +4.50 bps.

Trade types ranked by their 60 s markout (most informed first): vpin ≥ 90% +8.24; size ≥ $50k +7.49; sweep the whole touch or more +6.05; index with the order +5.17; vpin 50–90% +5.15; odd_lot 100 sh or more +4.87; size $10k–50k +4.87; time midday 10:00–15:30 +4.82; index against it +4.54; time open 9:30–10:00 +4.24; vpin < 50% +4.22; odd_lot odd lot (< 100 sh) +4.10; size $2k–10k +4.09; index no move +3.75; size < $2k +3.60; sweep less than the touch +3.53; time close 15:30–16:00 +2.72; vpin warm-up -15.32.

**size**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| < $2k | 18,367 | +2.67 | +3.67 | +3.60 | +3.53 |
| $2k–10k | 32,598 | +2.82 | +3.76 | +4.09 | +4.15 |
| $10k–50k | 40,082 | +2.96 | +3.94 | +4.87 | +4.96 |
| ≥ $50k | 5,526 | +4.13 | +5.47 | +7.49 | +8.86 |

**sweep**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| less than the touch | 60,749 | +2.16 | +3.14 | +3.53 | +4.19 |
| the whole touch or more | 35,824 | +3.90 | +4.80 | +6.05 | +8.58 |

**time**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| open 9:30–10:00 | 20,117 | +3.74 | +5.52 | +4.24 | +7.50 |
| midday 10:00–15:30 | 68,481 | +2.78 | +3.55 | +4.82 | +5.80 |
| close 15:30–16:00 | 7,975 | +1.52 | +2.06 | +2.72 | +3.45 |

**vpin**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| < 50% | 54,033 | +2.73 | +3.44 | +4.22 | +5.19 |
| 50–90% | 33,194 | +2.68 | +3.69 | +5.15 | +6.22 |
| ≥ 90% | 5,546 | +3.08 | +4.06 | +8.24 | +9.39 |
| warm-up | 3,800 | +5.18 | +11.57 | -15.32 | -9.66 |

**index**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| with the order | 46,941 | +2.96 | +3.90 | +5.17 | +7.53 |
| against it | 39,740 | +2.75 | +3.58 | +4.54 | +5.40 |
| no move | 9,154 | +2.41 | +3.26 | +3.75 | +4.52 |

**odd_lot**

| bucket | orders | 1 s (bps) [95% CI] | 5 s (bps) [95% CI] | 60 s (bps) [95% CI] | 60 s volume-weighted |
|---|---|---|---|---|---|
| odd lot (< 100 sh) | 47,711 | +2.79 | +3.73 | +4.10 | +4.42 |
| 100 sh or more | 48,862 | +2.92 | +3.91 | +4.87 | +6.40 |

Differences from the reference, every horizon (1 s and 5 s reported, not read):

| comparison | 1 s | 5 s | 60 s |
|---|---|---|---|
| size:$2k–10k − < $2k | +0.15 | +0.09 | +0.49 |
| size:$10k–50k − < $2k | +0.30 | +0.27 | +1.27 |
| size:≥ $50k − < $2k | +1.46 | +1.80 | +3.89 |
| sweep:the whole touch or more − less than the touch | +1.74 | +1.66 | +2.52 |
| time:open 9:30–10:00 − midday 10:00–15:30 | +0.95 | +1.96 | -0.58 |
| time:close 15:30–16:00 − midday 10:00–15:30 | -1.26 | -1.49 | -2.10 |
| vpin:50–90% − < 50% | -0.05 | +0.26 | +0.93 |
| vpin:≥ 90% − < 50% | +0.35 | +0.62 | +4.02 |
| index:with the order − no move | +0.55 | +0.64 | +1.42 |
| index:against it − no move | +0.34 | +0.32 | +0.79 |

## Per stock-day: Kyle's lambda and PIN

Kyle's lambda: OLS slope of the 5-s log mid change (bps) on signed market-order dollar volume ($100,000), with an intercept. PIN: EKOP maximum likelihood on the day's 26 15-minute periods (Lin–Ke likelihood, Yan–Zhang starts). **Caveat:** intraday PIN with large counts is weakly identified; descriptive only.

| group | stock-days | lambda quartiles (bps per $100k) | PIN quartiles | PIN at a boundary | PIN fits flagged not converged (BFGS) |
|---|---|---|---|---|---|
| large-tick | 183 | 1.194 / 3.443 / 13.399 | 0.130 / 0.168 / 0.208 | 0 | 154 |
| small-tick | 197 | 0.903 / 2.514 / 7.092 | 0.112 / 0.145 / 0.176 | 0 | 165 |
| all but the stress case | 380 | 1.080 / 2.990 / 9.988 | 0.120 / 0.151 / 0.191 | 0 | 319 |

'Not converged' is BFGS's flag: it stops with 'precision loss' when the likelihood's scale (thousands of trades a period) leaves its gradient test unmet. **Post-hoc check** (added after the first run): Nelder–Mead restarted from each of the 386 fits raises the log likelihood by at most 5.9e-05 and moves PIN by at most 9.7e-05 (median 7.3e-07), so the fits sit at (local) optima all the same.

Spearman rank correlation with our maker's adverse selection (the universe headline, 60 s), across stock-days, 95% cluster-bootstrap intervals over stocks:

| group | measure | rho [95% CI] | stock-days |
|---|---|---|---|
| large-tick | lambda vs adverse_bps | +0.90 [+0.77, +0.96] | 183 |
| large-tick | lambda vs adverse_over_effective | +0.28 [+0.06, +0.46] | 183 |
| large-tick | PIN vs adverse_bps | +0.31 [+0.10, +0.49] | 183 |
| large-tick | PIN vs adverse_over_effective | -0.11 [-0.26, +0.03] | 183 |
| small-tick | lambda vs adverse_bps | +0.73 [+0.52, +0.84] | 197 |
| small-tick | lambda vs adverse_over_effective | +0.24 [+0.06, +0.39] | 197 |
| small-tick | PIN vs adverse_bps | +0.18 [+0.06, +0.32] | 197 |
| small-tick | PIN vs adverse_over_effective | +0.03 [-0.07, +0.13] | 197 |
| all but the stress case | lambda vs adverse_bps | +0.78 [+0.65, +0.86] | 380 |
| all but the stress case | lambda vs adverse_over_effective | +0.21 [+0.06, +0.36] | 380 |
| all but the stress case | PIN vs adverse_bps | +0.20 [+0.05, +0.33] | 380 |
| all but the stress case | PIN vs adverse_over_effective | -0.09 [-0.18, -0.01] | 380 |

