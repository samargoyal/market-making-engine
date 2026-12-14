# Avellaneda–Stoikov paper checks

## AS-1: our engine in the paper's own world

SYNTHETIC: the paper's model world (Avellaneda & Stoikov 2008, section 3.3), not market data. sigma = 2, S0 = 100, T = 1, dt = 0.005, A = 140, k = 1.5; one share per fill with probability lambda(delta)·dt; PnL = cash + q_T·S_T; 1000 seeded paths, the same for both strategies. Our quotes read the clock of the last step seen, so T − t lags the paper's by at most one step (dt). Paper: Quantitative Finance 8(3), Tables 1–3, read from the journal PDF.

Match rule (fixed before the run): means within 3·√2·std/√1000 of the paper's; standard deviations within 10%.

| gamma | strategy | spread (ours / paper) | profit (ours / paper) | std profit | final q | std final q | fills | matches |
|---|---|---|---|---|---|---|---|---|
| 0.1 (primary) | inventory | 1.49 / 1.49 | 64.6 / 65.0 | 6.5 / 6.6 | -0.08 / 0.08 | 2.9 / 2.9 | 96.9 | all |
| 0.1 (primary) | symmetric | 1.49 / 1.49 | 68.2 / 68.4 | 13.2 / 12.7 | -0.15 / 0.26 | 8.2 / 8.4 | 91.6 | all |
| 0.01 | inventory | 1.35 / 1.35 | 68.1 / 68.6 | 9.0 / 8.7 | -0.16 / 0.12 | 5.1 / 5.1 | 102.1 | all |
| 0.01 | symmetric | 1.35 / 1.35 | 68.4 / 68.8 | 13.6 / 12.8 | -0.13 / 0.09 | 8.6 / 8.7 | 101.8 | all |
| 1 | inventory | 3.04 / 3.02 | 31.1 / 31.4 | 4.8 / 5.0 | -0.05 / 0.02 | 1.6 / 1.7 | 55.6 | all |
| 1 | symmetric | 3.04 / 3.02 | 43.3 / 44.0 | 11.2 / 11.0 | -0.22 / 0.00 | 5.0 / 5.1 | 28.5 | all |

Final inventory distribution at gamma = 0.1 (paths per q_T):

- inventory: -12: 1, -8: 5, -7: 4, -6: 21, -5: 24, -4: 53, -3: 95, -2: 121, -1: 130, 0: 118, 1: 131, 2: 118, 3: 73, 4: 49, 5: 27, 6: 16, 7: 10, 8: 3, 9: 1
- symmetric: -26: 1, -25: 2, -24: 2, -23: 1, -22: 1, -21: 2, -20: 2, -19: 1, -18: 6, -17: 6, -16: 3, -15: 8, -14: 11, -13: 13, -12: 17, -11: 19, -10: 29, -9: 32, -8: 36, -7: 34, -6: 40, -5: 39, -4: 41, -3: 37, -2: 49, -1: 55, 0: 51, 1: 37, 2: 57, 3: 45, 4: 44, 5: 36, 6: 44, 7: 35, 8: 21, 9: 23, 10: 15, 11: 17, 12: 12, 13: 17, 14: 15, 15: 14, 16: 7, 17: 8, 18: 7, 19: 1, 20: 2, 21: 2, 24: 1, 25: 2

## AS-2 (simulated half): exact quotes with an inventory limit against our closed form

SYNTHETIC: the AS-1 world with |q| <= 5 shares, one share per fill, gamma = 0.1, finite horizon T = 1; 1000 seeded paths, the same for both. Exact = Guéant–Lehalle–Fernandez-Tapia (2013), solved as a matrix exponential; closed form = our ASQuoter in finite mode. Both are behind the same cap: a side is pulled at the limit.

### Quotes: distance from the mid

At t = 0 (T − t = 1):

| q | bid: closed form | bid: exact | ask: closed form | ask: exact |
|---|---|---|---|---|
| -5 | -1.155 | 0.165 | pulled | pulled |
| -4 | -0.755 | 0.368 | 2.445 | 1.126 |
| -3 | -0.355 | 0.471 | 2.045 | 0.923 |
| -2 | 0.045 | 0.546 | 1.645 | 0.820 |
| -1 | 0.445 | 0.613 | 1.245 | 0.744 |
| +0 | 0.845 | 0.678 | 0.845 | 0.678 |
| +1 | 1.245 | 0.744 | 0.445 | 0.613 |
| +2 | 1.645 | 0.820 | 0.045 | 0.546 |
| +3 | 2.045 | 0.923 | -0.355 | 0.471 |
| +4 | 2.445 | 1.126 | -0.755 | 0.368 |
| +5 | pulled | pulled | -1.155 | 0.165 |

At t = 0.5 (T − t = 0.5):

| q | bid: closed form | bid: exact | ask: closed form | ask: exact |
|---|---|---|---|---|
| -5 | -0.255 | 0.165 | pulled | pulled |
| -4 | -0.055 | 0.368 | 1.545 | 1.126 |
| -3 | 0.145 | 0.471 | 1.345 | 0.923 |
| -2 | 0.345 | 0.546 | 1.145 | 0.820 |
| -1 | 0.545 | 0.613 | 0.945 | 0.744 |
| +0 | 0.745 | 0.678 | 0.745 | 0.678 |
| +1 | 0.945 | 0.744 | 0.545 | 0.613 |
| +2 | 1.145 | 0.820 | 0.345 | 0.546 |
| +3 | 1.345 | 0.923 | 0.145 | 0.471 |
| +4 | 1.545 | 1.126 | -0.055 | 0.368 |
| +5 | pulled | pulled | -0.255 | 0.165 |

### Inventory

| quoter | std final q | share of steps at the limit | median / 90% / 99% of |q| over all steps | final q distribution |
|---|---|---|---|---|
| closed form | 2.56 | 0.005 | 1 / 2 / 4 | -5: 33, -4: 62, -3: 104, -2: 122, -1: 130, 0: 126, 1: 130, 2: 120, 3: 77, 4: 60, 5: 36 |
| exact | 2.21 | 0.006 | 1 / 3 / 4 | -5: 10, -4: 40, -3: 103, -2: 130, -1: 159, 0: 145, 1: 162, 2: 118, 3: 76, 4: 39, 5: 18 |

### PnL

| quoter | mean PnL | std PnL | mean spread | fills per path |
|---|---|---|---|---|
| closed form | 64.40 | 6.49 | 1.494 | 96.7 |
| exact | 66.95 | 6.80 | 1.366 | 102.4 |

