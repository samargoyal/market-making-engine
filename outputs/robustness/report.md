# Robustness report: an Avellaneda–Stoikov market maker on real Nasdaq order-book data

> **Draft for review (2026-12-16).** The prose is written by hand. Every
> result number sits in a generated block (`<!-- AUTO:... -->`), which
> `scripts/make_report.py` rebuilds from the saved results. Runs freeze at
> the end of 2026-12-18; until then the blocks show whatever has finished.
> Text still to be written after a result is marked **PLACEHOLDER**.

## In plain language

A market maker posts a price to buy just below the market and a price to
sell just above it, hoping to earn the difference, the spread. It loses
when the price moves against it right after it trades: when someone sells
to it just before the price falls. This project builds such a maker,
following the Avellaneda–Stoikov model, a standard design that also
controls how much stock the maker holds. It tests the maker on real
Nasdaq order-book data, message by message.

The key modelling choice is how the maker's orders get filled. Here our
order waits in line behind the orders already posted at its price, and
it trades only when the recorded orders ahead of it have traded or been
cancelled. Many simple backtests assume instead that the maker is first
in line.

**The result:** with a realistic place in the queue, the maker does not
earn the spread. The trades it gets are mostly the ones the market then
moves against, and within a minute the move takes back more than the
spread it earned. This holds on almost every stock and day tested. Under
the "first in line" assumption, the same maker looks profitable on every
stock-day. What separates a winning backtest from a losing one is the
fill model, not the strategy.

Several extensions were each fixed in advance, then measured. Widening
the quotes when order flow looks toxic, and leaning them towards a
short-term price signal, both cut the number of trades, but neither
improved the trades the maker kept; the signal made them worse. Fitting
the parameters on an earlier day, or charging a realistic cost to unwind
the final position, changes the numbers only a little.

A last set of strategies was designed on 2019–20 data only and is tested
on December 2025 data that none of them has seen: PLACEHOLDER (the
December results, in one or two sentences, after the freeze).

## Results at a glance

| question | answer | where |
|---|---|---|
| Does the Avellaneda–Stoikov maker earn the spread with true queue position? | No. Its realized half-spread is ≤ 0 and its adverse selection > 0 on nearly every stock-day. | [Headline](#headline-the-top-50-universe) |
| Is that the fill model's doing? | Yes. A flow-blind fill model makes the same maker profitable on every stock-day. | [Headline](#headline-the-top-50-universe) |
| Does it survive other parameters, latency, the time of day and baselines? | Yes. The realism options mostly hurt the maker further. | [Robustness](#robustness-of-the-conclusion-13-stock-basket-2019-07-30) |
| Stage 4: widen the quotes when flow is toxic? | Fewer fills, the same split per fill; random timing does as well. | [Stage 4](#stage-4-toxicity-aware-quoting-an-option-off-in-the-headline) |
| Stage 5: skew the quotes to the microprice? | The signal predicts the mid, but the skew raises adverse selection. | [Stage 5](#stage-5-the-microprice-skew-an-option-off-in-the-headline) |
| Stage 6: parameters fixed on an earlier day? | Slightly more adverse selection; the conclusion holds. | [Stage 6](#stage-6-walk-forward-parameters-fixed-in-advance-from-an-earlier-day) |
| Stage 7: a nonlinear unwind cost? | Net PnL lower, by little; no sign flips. | [Stage 7](#stage-7-the-unwind-cost-an-accounting-option-the-headline-stays-linear) |
| The Avellaneda–Stoikov paper's own tests? | Reproduced in the paper's world; on real data its fill assumption is what fails. | [A–S checks](#the-avellanedastoikov-paper-checks-as-1-to-as-3) |
| Which market orders are informed? | Larger orders, sweeps and the open; not high VPIN. | [Informedness](#the-informedness-map-descriptive-no-strategy) |
| December 2025: queue priority, Stage 8, 8a, 8b, the taker, cancels and joins, the learned maker | PLACEHOLDER (after the freeze) | [Part III](#recent-era-december-2025-preliminary) |
| The signal acted on 1 to 100 ms late | It still predicts, but every delay costs predictive power, most of it in the first millisecond. | [Stage 5](#the-signal-acted-on-late-signal-delay-descriptive-added-after-the-stage-5-results) |

![Each option's pre-declared comparison with its 95% interval](figures/stage_effects.png)

*Each option of Part II against its pre-declared comparison, on the
2019–20 universe (all but the stress case): the mean per stock-day and its
95% cluster-bootstrap interval. Stage 7 changes only the accounting, so it
has no adverse-selection effect. Drawn by `scripts/make_figures.py`.*


## Contents

- [In plain language](#in-plain-language)
- [Results at a glance](#results-at-a-glance)
- **Part I. The question and the headline**
  - [The question](#the-question)
  - [Setup](#setup)
  - [Headline: the top-50 universe](#headline-the-top-50-universe)
  - [Robustness of the conclusion (13-stock basket, 2019-07-30)](#robustness-of-the-conclusion-13-stock-basket-2019-07-30)
  - [Selection check: a day run with its own top 50](#selection-check-a-day-run-with-its-own-top-50)
- **Part II. Options measured on 2019–20 (each OFF in the headline)**
  - [Stage 4: toxicity-aware quoting (an option, OFF in the headline)](#stage-4-toxicity-aware-quoting-an-option-off-in-the-headline)
  - [Stage 5: the microprice skew (an option, OFF in the headline)](#stage-5-the-microprice-skew-an-option-off-in-the-headline)
  - [Stage 6: walk-forward (parameters fixed in advance from an earlier day)](#stage-6-walk-forward-parameters-fixed-in-advance-from-an-earlier-day)
  - [Stage 7: the unwind cost (an accounting option; the headline stays linear)](#stage-7-the-unwind-cost-an-accounting-option-the-headline-stays-linear)
  - [The Avellaneda–Stoikov paper checks (AS-1 to AS-3)](#the-avellanedastoikov-paper-checks-as-1-to-as-3)
  - [The informedness map (descriptive; no strategy)](#the-informedness-map-descriptive-no-strategy)
- **Part III. The December 2025 block: held-out tests (preliminary)**
  - [Recent era (December 2025): preliminary](#recent-era-december-2025-preliminary)
  - [The December strategy tests and one multiple-testing correction](#the-december-strategy-tests-and-one-multiple-testing-correction)
  - [Queue-priority-aware quoting (designed on 2019, evaluated on December only)](#queue-priority-aware-quoting-designed-on-2019-evaluated-on-december-only)
  - [Stage 8: one attempt at a profitable pure maker (designed on 2019–20, evaluated on December only)](#stage-8-one-attempt-at-a-profitable-pure-maker-designed-on-201920-evaluated-on-december-only)
  - [Stage 8a: order-flow imbalance as the fair value (designed on 2019–20, evaluated on December only)](#stage-8a-order-flow-imbalance-as-the-fair-value-designed-on-201920-evaluated-on-december-only)
  - [Stage 8b: staying out when order flow self-excites or the book is shocked (designed on 2019–20, evaluated on December only)](#stage-8b-staying-out-when-order-flow-self-excites-or-the-book-is-shocked-designed-on-201920-evaluated-on-december-only)
  - [A taker on extreme imbalance (a separate strategy, not market making; evaluated on December only)](#a-taker-on-extreme-imbalance-a-separate-strategy-not-market-making-evaluated-on-december-only)
  - [Imbalance-timed cancels and joining newly formed levels (designed on 2019–20, evaluated on December only)](#imbalance-timed-cancels-and-joining-newly-formed-levels-designed-on-201920-evaluated-on-december-only)
  - [A learned maker: cross-entropy policy search over a linear quoting policy (trained on 2019–20, evaluated on December only)](#a-learned-maker-cross-entropy-policy-search-over-a-linear-quoting-policy-trained-on-201920-evaluated-on-december-only)
- **Part IV. Context and limits**
  - [Related work](#related-work)
  - [Limitations](#limitations)
  - [Future work](#future-work)
  - [Reproducing every number](#reproducing-every-number)
- **Appendices**
  - [Appendix A: data correction (2026-12-15): VXXB mapped to VXX on 2019-03-27](#appendix-a-data-correction-2026-12-15-vxxb-mapped-to-vxx-on-2019-03-27)
  - [Appendix B: pre-registration timeline](#appendix-b-pre-registration-timeline)

---

**Part I. The question and the headline**

## The question

Can a market maker that quotes around the mid with Avellaneda–Stoikov
inventory control earn the bid-ask spread on liquid Nasdaq stocks? This report
tests that when fills come from **true queue position**: our order waits
behind the orders that were there first, and it fills only when the recorded
order flow reaches it.

**The key conclusion tested, on every stock-day:**
- **Our realized half-spread is ≤ 0.** This is what we keep of the spread
  60 s after each fill.
- **Our adverse selection is significantly > 0.** The lower end of its 95%
  block-bootstrap interval, from that stock-day's own run, is above 0.

Together, these mean the fills we get are the ones the market moves against.
Over a minute, that costs us at least the spread we quoted.

## Setup

- **Data:** Nasdaq TotalView-ITCH 5.0, main venue, 9:30–16:00. The days are
  Nasdaq's free sample days, converted to LOBSTER format.
  - Each stock-day passes the export checks and an exact depth audit before
    it is used.
  - Stock-days that fail the checks are excluded, with the reason.
- **Stocks:** a fixed list, the 50 names with the most regular-session trades
  on 2019-07-30.
  - BYND was a two-month-old IPO and the most traded name that day, so it is
    reported apart as a stress case.
  - The list is not re-ranked on later days (see the limitations).
- **Quoting:** the Avellaneda–Stoikov quoter, calibrated per stock-day.
  - Under calibration the quotes reduce to the mid ± the day's median touch
    half-spread, with a linear inventory skew. Its size is set so that half
    the inventory cap moves the quotes one spread.
  - Quotes are $20,000 a side, with a $200,000 inventory cap, at the opening
    mid.
  - No quote rests in the first 40 s after the open.
- **Fills:** the queue model, on order ids.
  - Our order joins the back of the queue at its price.
  - It fills only after the volume ahead of it has traded or cancelled.
- **Measurement:** the Harris decomposition at a 60 s markout. Effective
  half-spread = realized half-spread + adverse selection.
  - Intervals come from a block bootstrap on 300 s clock blocks (2000
    replicates).
  - PnL is reconciled to the cent against the attribution identity.

## Headline: the top-50 universe

<!-- AUTO:headline -->
Nasdaq main venue, the fixed top-50 list, 8 of 8 sample days (2019-01-30, 2019-03-27, 2019-07-30, 2019-08-30, 2019-10-18, 2019-10-30, 2019-12-30, 2020-01-30): **381 stock-days** of 49 stocks, plus the BYND stress case reported apart.

| | all stocks but BYND |
|---|---|
| key conclusion holds (per stock-day) | 374 of 381 |
| inconclusive (an interval includes 0) | 7 |
| contradicted (significantly against) | 0 |
| adverse selection > 0 (point estimate) | 381 of 381 |
| realized half-spread, bps of price | -1.72 [-2.15, -1.34] |
| adverse selection / effective half-spread | +1.81 [+1.74, +1.87] |
| net PnL, bps of traded notional | -1.69 [-2.13, -1.32] |
| stock-days with realized or net PnL significantly > 0 | 0 / 0 |

BYND (stress case): the conclusion holds on 6 of 6 days.

Means across stock-days, with 95% intervals from a cluster bootstrap over stocks (2000 replicates, seed 0). Per stock-day, 'holds' means realized ≤ 0 and the lower end of the adverse-selection interval (that day's own block bootstrap) above 0.
<!-- /AUTO:headline -->

![Per stock-day net PnL under the queue model against IntensityFill](figures/fill_model_flip.png)

*The same stock-days under two fill models (2019–20, all but the stress
case). Each dot is a stock-day. IntensityFill fills whenever a market order
reaches our price, as if we were first in line; the queue model fills only
after the orders ahead of ours have traded or cancelled. Drawn by
`scripts/make_figures.py` from the saved results.*

### By tick size

Large-tick stocks have a median spread of one tick; small-tick stocks, two or
more.

<!-- AUTO:groups -->
| group | stock-days (stocks) | holds | inconclusive | contradicted | realized (bps of price) | adverse / half-spread | net PnL (bps of notional) | join-the-touch holds | placebo holds | time-of-day windows hold |
|---|---|---|---|---|---|---|---|---|---|---|
| large-tick | 184 (31) | 184 / 184 | 0 | 0 | -1.46 [-2.17, -0.93] | +1.70 [+1.65, +1.75] | -1.54 [-2.36, -0.94] | 184 / 184 | 492 / 552 | 732 / 736 |
| small-tick | 197 (33) | 190 / 197 | 7 | 0 | -1.96 [-2.53, -1.46] | +1.91 [+1.81, +2.01] | -1.83 [-2.28, -1.43] | 186 / 197 | 442 / 591 | 678 / 787 |
| all but the stress case | 381 (49) | 374 / 381 | 7 | 0 | -1.72 [-2.15, -1.34] | +1.81 [+1.74, +1.87] | -1.69 [-2.13, -1.32] | 370 / 381 | 934 / 1143 | 1410 / 1523 |
| stress case (BYND) | 6 (1) | 6 / 6 | 0 | 0 | -3.48 [n/a, n/a] | +1.75 [n/a, n/a] | -3.60 [n/a, n/a] | 6 / 6 | 15 / 18 | 22 / 24 |
<!-- /AUTO:groups -->

### By day

<!-- AUTO:per_day -->
| date | stock-days | holds | large-tick / small-tick | mean adverse / half-spread | mean net PnL (bps) | stocks with visible midpoint (½-tick) executions | hidden sub-penny prints |
|---|---|---|---|---|---|---|---|
| 2019-01-30 | 47 | 46 / 47 | 22 / 25 | 1.77 | -1.63 | 3 | 36,045 |
| 2019-03-27 | 48 | 46 / 48 | 23 / 25 | 1.69 | -1.48 | 4 | 26,409 |
| 2019-07-30 | 50 | 50 / 50 | 26 / 24 | 2.00 | -2.37 | 6 | 63,583 |
| 2019-08-30 | 49 | 49 / 49 | 25 / 24 | 1.71 | -1.56 | 4 | 28,561 |
| 2019-10-18 | 48 | 47 / 48 | 24 / 24 | 1.74 | -1.85 | 8 | 36,033 |
| 2019-10-30 | 49 | 46 / 49 | 23 / 26 | 1.85 | -1.79 | 9 | 39,012 |
| 2019-12-30 | 48 | 48 / 48 | 22 / 26 | 1.89 | -1.33 | 5 | 29,643 |
| 2020-01-30 | 48 | 48 / 48 | 19 / 29 | 1.79 | -1.71 | 8 | 45,487 |
<!-- /AUTO:per_day -->

### Stock-days where the conclusion is not confirmed

<!-- AUTO:not_confirmed -->
A stock-day is **contradicted** only if its own intervals significantly disagree with the conclusion (realized half-spread interval above 0, or adverse-selection interval below 0). Otherwise it is **inconclusive**: an interval includes 0. 'Low fill count' means fewer fills than the block's median stock-day (1,916).

| date | stock | tick | fills | realized ¢ [95% CI] | adverse ¢ [95% CI] | verdict |
|---|---|---|---|---|---|---|
| 2019-01-30 | UVXY | small-tick | 864 | +0.714 [-3.385, +4.550] | +0.697 [-3.087, +4.752] | inconclusive (low fill count, CI includes 0) |
| 2019-03-27 | FISV | small-tick | 603 | +0.036 [-0.363, +0.395] | +1.172 [+0.837, +1.538] | inconclusive (low fill count, CI includes 0) |
| 2019-03-27 | OXY | small-tick | 206 | +0.046 [-0.953, +1.495] | +1.143 [-0.282, +2.114] | inconclusive (low fill count, CI includes 0) |
| 2019-10-18 | COF | small-tick | 188 | +0.234 [-0.805, +1.613] | +1.913 [+0.581, +2.868] | inconclusive (low fill count, CI includes 0) |
| 2019-10-30 | SSNC | small-tick | 551 | +0.337 [-0.141, +0.844] | +0.950 [+0.467, +1.402] | inconclusive (low fill count, CI includes 0) |
| 2019-10-30 | COF | small-tick | 406 | +0.069 [-2.750, +3.135] | +1.682 [-1.405, +4.495] | inconclusive (low fill count, CI includes 0) |
| 2019-10-30 | CGNX | small-tick | 442 | -1.133 [-5.441, +3.205] | +3.506 [-0.471, +7.503] | inconclusive (low fill count, CI includes 0) |
<!-- /AUTO:not_confirmed -->

### Excluded stock-days

A stock-day is excluded, not replaced, when:
- the name no longer trades (acquired or delisted);
- it fails the export checks, for example a stock trading below $1, which
  quotes on a $0.0001 grid.

A renamed stock runs under its ticker that day: the ticker map is only for
renames of the same security (docs/02).

<!-- AUTO:excluded -->
| date | stock | reason |
|---|---|---|
| 2019-01-30 | VXX | excluded: VXXB (the same note) not checked: the raw file was deleted before the mapping decision and no stock-directory scan of this day exists; not re-downloaded (the run: skipped: conversion wrote no files (is the symbol in this ITCH file?)) |
| 2019-01-30 | LK | skipped: conversion wrote no files (is the symbol in this ITCH file?) |
| 2019-01-30 | BYND | skipped: conversion wrote no files (is the symbol in this ITCH file?) |
| 2019-03-27 | LK | skipped: conversion wrote no files (is the symbol in this ITCH file?) |
| 2019-03-27 | BYND | skipped: conversion wrote no files (is the symbol in this ITCH file?) |
| 2019-08-30 | WP | skipped: conversion wrote no files (is the symbol in this ITCH file?) |
| 2019-10-18 | WP | skipped: conversion wrote no files (is the symbol in this ITCH file?) |
| 2019-10-18 | BERY | worker error: ValueError: only 4 intervals of 5264.08 in the data; need 10 |
| 2019-10-30 | WP | skipped: conversion wrote no files (is the symbol in this ITCH file?) |
| 2019-12-30 | MDR | skipped: export checks failed; visible executions printing away from the touch (not one tick through, not a cross, not the midpoint): 10; 27,977 displayed messages below $1 (sub-penny tick); 8 halt messages |
| 2019-12-30 | WP | skipped: conversion wrote no files (is the symbol in this ITCH file?) |
| 2020-01-30 | MDR | skipped: conversion wrote no files (is the symbol in this ITCH file?) |
| 2020-01-30 | WP | skipped: conversion wrote no files (is the symbol in this ITCH file?) |
<!-- /AUTO:excluded -->

### Data correction

A rule-based data correction on 2026-12-15 (VXXB mapped to VXX on
2019-03-27, a rename of the same security) moved some 2019–20 numbers
slightly. No reading changed. Old against new:
[Appendix A](#appendix-a-data-correction-2026-12-15-vxxb-mapped-to-vxx-on-2019-03-27).

## Robustness of the conclusion (13-stock basket, 2019-07-30)

Seven tests run on a 13-stock basket: 12 liquid names and BYND. Each test
changes one thing and re-tests the key conclusion.

<!-- AUTO:robustness13 -->
| test | result (13 stocks, 2019-07-30) | details |
|---|---|---|
| Block-bootstrap intervals | the key conclusion holds in 13 of 13 runs. | `outputs/robustness/bootstrap/summary.md` |
| Parameter sensitivity (×0.5, +50%, ×2) | over the queue-model runs (the headline and every variation but A), the key conclusion holds in 240 of 247 runs (7 fail). IntensityFill (the A rows): holds in 0 of 39 runs (39 fail), as expected of a flow-blind model. | `outputs/robustness/sensitivity/summary.md` |
| Baselines (join-the-touch, random placebo) | on true queue position (A-S, join-the-touch and every placebo seed) the key conclusion holds in 60 of 65 runs (5 fail). IntensityFill: holds in 0 of 13 runs (13 fail). | `outputs/robustness/baselines/summary.md` |
| Latency, requotes, post-only, hidden fills, fees | without fees, the key conclusion holds in 117 of 117 runs. 65 of 104 realism runs are against the maker (realized half-spread and net PnL no better than the headline's). | `outputs/robustness/realism/summary.md` |
| Time of day (and first/last 15 min trimmed) | over every window and every trimmed run, the key conclusion holds in 52 of 52 runs. | `outputs/robustness/time_of_day/summary.md` |
| Queue position: order ids vs proportional | true queue position: the key conclusion holds in 13 of 13 runs. Proportional: holds in 13 of 13 runs. IntensityFill: holds in 0 of 13 runs (13 fail). | `outputs/robustness/queue_mode/summary.md` |
| Out of sample (2019-07-30 parameters on 2019-08-30) | out of sample (day 2, day 1's parameters), the key conclusion holds in 13 of 13 runs. In-sample on day 2: holds in 13 of 13 runs. | `outputs/robustness/out_of_sample/summary.md` |
<!-- /AUTO:robustness13 -->

### Realism: the defaults are the best case for the maker on latency and post-only

The defaults are the best case for the maker on latency and post-only: zero
latency, instant requotes, and crossing limit orders treated as post-only.
Hidden fills are off, which is the conservative side. Each row below switches
one option on.

<!-- AUTO:realism_direction -->
**Which way each option moves the result** (count of stocks, against the headline):

| option | realized half-spread lower | net PnL lower | adverse selection higher | conclusion holds |
|---|---|---|---|---|
| latency 1 ms | 11 of 13 | 11 of 13 | 9 of 13 | 13 of 13 |
| latency 10 ms | 13 of 13 | 11 of 13 | 8 of 13 | 13 of 13 |
| requote every 100 ms | 13 of 13 | 11 of 13 | 9 of 13 | 13 of 13 |
| requote every 1000 ms | 13 of 13 | 12 of 13 | 7 of 13 | 13 of 13 |
| post-only share 0.5 | 5 of 13 | 8 of 13 | 5 of 13 | 13 of 13 |
| post-only share 0 | 8 of 13 | 12 of 13 | 7 of 13 | 13 of 13 |
| hidden fills on | 1 of 13 | 5 of 13 | 2 of 13 | 13 of 13 |
| all on (mildest) | 10 of 13 | 12 of 13 | 0 of 13 | 13 of 13 |

**Fees (assumed):** a maker rebate helps the maker by construction. Net of the rebate, the realized half-spread turns positive for: PFE at $0.0030, MU at $0.0030, SPY at $0.0020, SPY at $0.0030, QQQ at $0.0030. Net PnL turns positive for: MU at $0.0030, SPY at $0.0030, QQQ at $0.0030.
<!-- /AUTO:realism_direction -->

### Wider quotes do not earn the spread

Halving kappa doubles the quoted half-spread. If adverse selection only came
from quoting too tightly, wider quotes would turn the realized half-spread
positive. They do not do so significantly on any stock. Quoting behind the
touch mostly means not trading.

<!-- AUTO:wider_quotes -->
Halving kappa doubles the half-spread the quoter targets, so the quotes mostly rest a tick or more behind the touch and fill far less often.

| stock | fills (headline → ×0.5) | realized ¢ headline | realized ¢ ×0.5 [95% CI] | net PnL headline (bps) | net PnL ×0.5 [95% CI] (bps) |
|---|---|---|---|---|---|
| AMD | 5,543 → 17 | -0.310 | +0.118 [-1.954, +2.033] | -2,637 (-0.93) | -169 [-1,023, 742] (-12.78 bps) |
| PFE | 8,748 → 1,318 | -0.257 | -0.239 [-2.398, +1.445] | -3,925 (-0.82) | 102 [-1,437, 1,394] (+0.16 bps) |
| MU | 5,463 → 70 | -0.265 | -0.608 [-4.283, +0.748] | -1,879 (-0.64) | 281 [-655, 1,240] (+6.17 bps) |
| INTC | 3,592 → 37 | -0.312 | +0.295 [-1.383, +2.750] | -1,363 (-0.66) | -32 [-224, 161] (-1.91 bps) |
| AAPL | 7,455 → 1,222 | -0.433 | -0.589 [-1.153, +0.030] | -1,917 (-0.21) | -274 [-786, 68] (-0.17 bps) |
| MSFT | 4,688 → 199 | -0.447 | -1.376 [-2.706, +1.296] | -1,360 (-0.32) | -150 [-592, 190] (-0.79 bps) |
| FB | 3,511 → 795 | -1.013 | +0.506 [-1.537, +1.904] | -2,140 (-0.59) | 98 [-500, 568] (+0.11 bps) |
| TSLA | 2,209 → 367 | -3.853 | -1.794 [-5.769, +3.157] | -4,458 (-1.68) | -602 [-1,616, 285] (-1.27 bps) |
| NFLX | 1,976 → 396 | -4.416 | -5.670 [-8.596, -3.165] | -3,893 (-1.61) | -1,169 [-2,596, -82] (-2.20 bps) |
| AMZN | 2,119 → 240 | -10.594 | -13.884 [-29.314, -0.643] | -1,531 (-0.53) | -13 [-338, 262] (-0.04 bps) |
| SPY | 8,035 → 92 | -0.176 | +1.272 [-0.078, +2.581] | -526 (-0.07) | 94 [-72, 257] (+0.57 bps) |
| QQQ | 2,713 → 24 | -0.217 | -0.968 [-5.261, +2.369] | -478 (-0.12) | -74 [-209, 50] (-1.92 bps) |
| BYND | 4,796 → 1,306 | -11.185 | -8.426 [-16.994, -0.112] | -27,779 (-5.81) | -5,570 [-10,784, -1,139] (-4.31 bps) |

With wider quotes our realized half-spread turns positive on 4 of 13 stocks, significantly (interval above 0) on 0.
<!-- /AUTO:wider_quotes -->

<!-- AUTO:sensitivity_misses -->
Queue-model runs only (the A rows are expected to miss). The rule: realized ≤ 0 and the lower end of the adverse-selection interval > 0.

| stock | run | fills (headline → run) | realized ¢ [95% CI] | adverse ¢ [95% CI] | net PnL $ [95% CI] (bps of notional) | fails because |
|---|---|---|---|---|---|---|
| AMD | kappa × 0.5 | 5,543 → 17 | +0.118 [-1.954, +2.033] | +0.819 [-1.043, +2.905] | -169 [-1,023, 742] (-12.78 bps) | realized > 0 (its interval includes 0); adverse-selection interval reaches 0 |
| PFE | kappa × 0.5 | 8,748 → 1,318 | -0.239 [-2.398, +1.445] | +1.551 [-0.233, +3.306] | 102 [-1,437, 1,394] (+0.16 bps) | adverse-selection interval reaches 0 |
| INTC | kappa × 0.5 | 3,592 → 37 | +0.295 [-1.383, +2.750] | +0.586 [-1.750, +2.334] | -32 [-224, 161] (-1.91 bps) | realized > 0 (its interval includes 0); adverse-selection interval reaches 0 |
| MSFT | kappa × 0.5 | 4,688 → 199 | -1.376 [-2.706, +1.296] | +2.494 [-0.248, +3.826] | -150 [-592, 190] (-0.79 bps) | adverse-selection interval reaches 0 |
| FB | kappa × 0.5 | 3,511 → 795 | +0.506 [-1.537, +1.904] | +1.460 [-0.117, +3.366] | 98 [-500, 568] (+0.11 bps) | realized > 0 (its interval includes 0); adverse-selection interval reaches 0 |
| SPY | kappa × 0.5 | 8,035 → 92 | +1.272 [-0.078, +2.581] | -0.291 [-1.609, +1.049] | 94 [-72, 257] (+0.57 bps) | realized > 0 (its interval includes 0); adverse-selection interval reaches 0 |
| QQQ | kappa × 0.5 | 2,713 → 24 | -0.968 [-5.261, +2.369] | +1.967 [-1.355, +6.207] | -74 [-209, 50] (-1.92 bps) | adverse-selection interval reaches 0 |
<!-- /AUTO:sensitivity_misses -->

### The random placebo

<!-- AUTO:placebo -->
A placebo run passes when the key conclusion holds for it, exactly as for A-S: realized ≤ 0 and the lower end of its adverse-selection interval > 0. The placebo rests one side at the touch, chosen at random for each tau-long block, so its direction carries no information. If adverse selection comes from resting at the touch on real order flow, and not from the A-S skew, the placebo must show it too.

Adverse selection is above 0 at the point estimate in 39 of 39 placebo runs. It fills fewer orders than A-S in 36 of 39 runs, and within a block all its fills are on one side, so their markouts move together: its block-bootstrap intervals are wide.

| stock | seed | fills (A-S → placebo) | realized ¢ [95% CI] | adverse ¢ [95% CI] | z | fails because |
|---|---|---|---|---|---|---|
| PFE | 0 | 8,748 → 5,105 | +0.080 [-0.302, +0.504] | +0.472 [+0.100, +0.837] | 2.5 | realized > 0 (its interval includes 0) |
| MSFT | 0 | 4,688 → 3,284 | -0.109 [-0.740, +0.557] | +0.631 [-0.026, +1.259] | 1.9 | adverse-selection interval reaches 0 |
| FB | 1 | 3,511 → 3,991 | -0.208 [-1.217, +0.855] | +0.986 [-0.052, +1.999] | 1.9 | adverse-selection interval reaches 0 |
| FB | 2 | 3,511 → 4,142 | +0.266 [-0.547, +1.132] | +0.520 [-0.299, +1.320] | 1.3 | realized > 0 (its interval includes 0); adverse-selection interval reaches 0 |
| AMZN | 2 | 2,119 → 621 | -11.392 [-45.235, +13.589] | +24.490 [-0.989, +60.393] | 1.5 | adverse-selection interval reaches 0 |
<!-- /AUTO:placebo -->

## Selection check: a day run with its own top 50

The fixed list was chosen on 2019-07-30. Days before that date therefore carry
a mild selection look-ahead: their names were chosen partly for later
activity. One earlier day, 2019-03-27, is run again with that day's own top 50
by trades.

<!-- AUTO:selection -->
| list | day | stock-days | holds | inconclusive | contradicted | realized (bps) | adverse / half-spread | net PnL (bps) |
|---|---|---|---|---|---|---|---|---|
| fixed top 50 (chosen on 2019-07-30) | 2019-03-27 | 48 | 46 / 48 | 2 | 0 | -1.32 [-1.72, -0.99] | +1.69 [+1.60, +1.78] | -1.48 [-1.94, -1.11] |
| that day's own top 50 | 2019-03-27 | 49 | 49 / 49 | 0 | 0 | -1.00 [-1.25, -0.79] | +1.66 [+1.61, +1.72] | -1.13 [-1.41, -0.88] |

Names in that day's own top 50 but not in the fixed list: 29.
<!-- /AUTO:selection -->

---

**Part II. Options measured on 2019–20 (each OFF in the headline)**

## Stage 4: toxicity-aware quoting (an option, OFF in the headline)

The question: does widening the quotes when recent order flow is one-sided
(VPIN-style toxicity in the top decile of the day so far) reduce the adverse
selection the maker suffers, and at what cost in fills and PnL? Each
stock-day is run OFF (the headline above) and under the primary spec, with the
same calibration and fills: both sides widened by 1 + the current toxicity
while it is in the day's top 10% so far (VPIN-style imbalance over the last
50 trades, no trigger before 1,000 values that day). The spec, a one-sided
variant (only the side the flow hits widens) and a threshold × size grid were
written into docs/02 and committed before any ablation ran on real data; the
primary spec is not switched on results. Measured, not gated.

**How to read it.** The widening removes some fills, and per stock-day the
dollar PnL and drawdown are usually no worse and often better. Look at the
per-fill columns before crediting toxicity for that: if the realized
half-spread and adverse selection per fill do not change, the fills that
remain are no better than before, and the dollar gain comes from taking fewer
losing fills, not from avoiding the toxic ones. PnL per traded notional
separates the two.

**Random-timing control (added after these results; not pre-registered).**
Does the detector's timing matter, or would the same widening at any moment
do as well? The control was added at review after the results above had
been seen, so it is labelled post-hoc. Its design and its reading were
committed to docs/02 before it ran. On each stock-day the primary run's
widened episodes and the gaps between them are shuffled in time (seeded):
the same widened steps, episode lengths and sizes, placed at moments
unrelated to the flow. The rows "random timing − OFF" and "timed (primary) −
random timing" in the tables below are that control. Steps are matched, not
clock time: toxic episodes come in busy stretches with more events per
second, so the shuffled schedule widens a little more of the clock.
The reading fixed in advance: the timing adds something only if timed −
random lowers adverse selection / effective half-spread with a universe
interval that excludes 0. It does not. Timed − random is indistinguishable
from 0 on every per-fill measure and on PnL. Random widening cuts about as
many fills, changes the per-fill split as little, and improves dollar PnL
and drawdown about as often. So the Stage 4 effect is the effect of widening
some of the time, not of widening at toxic moments: there is no evidence
that this detector finds the fills worth avoiding. On large-tick stocks,
random symmetric widening lowers adverse selection / effective half-spread
by about as much as the one-sided variant does. The one-sided variant has no
random control of its own, so its per-fill gain cannot be credited to the
detector either.

**Related evidence on VPIN.** Other studies question VPIN on different
grounds.
- Andersen and Bondarenko (2014) find VPIN a poor predictor of short-run
  volatility. Its predictive content comes mainly from a mechanical
  relation with trading intensity.
- Andersen and Bondarenko (2015) find that the bulk volume classification
  VPIN relies on is worse than a standard tick rule. In their data VPIN
  predicts volatility only because rising volatility causes systematic
  classification errors.
- VisualHFT's research note R-003 (2026b) studies one of the sample days
  used here (2020-01-30), on 14 symbols.
  - VPIN is correlated with future realized volatility on its own.
  - Once trailing realized volatility and the time of day are controlled
    for, the partial correlations turn slightly negative.
  - VPIN does not beat a HAR-RV volatility forecast.
  - The note also points out a tick-rule artifact in trade classification,
    but it does not say this artifact explains the vanishing link.

Our measure differs from VPIN in two ways:
- **Trade sides:** visible executions are signed exactly, by the side of
  the resting order they hit in the ITCH file. Only hidden executions are
  signed by the quote rule, against the mid before the trade, and midpoint
  ones are left unsigned. Hidden executions are a small part of
  market-order volume: a median of 2.6% on large-tick and 10.2% on
  small-tick stock-days (the informedness map). So the classification
  errors these papers describe hardly arise here.
- **Window:** it uses a rolling window of 50 trades, not equal-volume
  buckets.

Stage 4 also asks a different question: not whether the measure predicts
volatility, but whether widening when it is high gives the maker better
fills. Even with exact sides, it does no better than widening at random
times. In the informedness map, market orders in the top VPIN decile are
no more informed than the rest, and on large-tick stocks slightly less.

### Across the top-50 universe

<!-- AUTO:stage4_universe -->
Each stock-day run OFF (the headline) and under the pre-registered primary spec and the pre-declared one-sided variant (docs/02), same calibration and fills (`scripts/robustness/toxicity.py`). Means of the change with 95% cluster-bootstrap intervals over stocks; per stock-day, 'lower / higher' counts its paired block-bootstrap interval excluding 0 that way. Measured, not gated. The random-timing control was added AFTER these results (docs/02 fixes its design and reading): the primary's widening shuffled in time; 'timed − random' is primary minus control, and its 'OFF → ON' column reads random → primary.

| group | run | stock-days (stocks) | warm-up reached (median min) | widened (median share of quoted time) | Δ realized half-spread (bps of price) | Δ adverse selection / effective half-spread | Δ net PnL (bps of traded notional) | adverse sel. lower / higher | realized lower / higher | net PnL lower / higher | max drawdown lower | conclusion holds OFF → ON |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| large-tick | primary spec (both sides) | 184 (31) | 184 / 184 (16.9) | 7.3% | +0.023 [-0.014, +0.088] | -0.000 [-0.009, +0.008] | +0.018 [-0.027, +0.076] | 4 / 7 | 6 / 4 | 0 / 60 | 164 / 184 | 184 / 184 → 184 / 184 |
| large-tick | one-sided (side being hit) | 184 (31) | 184 / 184 (16.9) | 7.3% | +0.018 [-0.003, +0.047] | -0.005 [-0.011, +0.001] | +0.003 [-0.012, +0.018] | 2 / 8 | 8 / 2 | 2 / 32 | 133 / 184 | 184 / 184 → 184 / 184 |
| large-tick | random timing − OFF (control, added after the results) | 184 (31) | 184 / 184 (16.9) | 8.4% | +0.022 [-0.003, +0.064] | -0.006 [-0.011, -0.001] | -0.012 [-0.057, +0.021] | 4 / 5 | 5 / 5 | 0 / 72 | 162 / 184 | 184 / 184 → 184 / 184 |
| large-tick | timed (primary) − random timing (control) | 184 (31) | 184 / 184 (16.9) | 7.3% | +0.001 [-0.020, +0.028] | +0.005 [-0.003, +0.014] | +0.031 [-0.030, +0.125] | 6 / 7 | 6 / 5 | 5 / 2 | 90 / 184 | 184 / 184 → 184 / 184 |
| small-tick | primary spec (both sides) | 197 (33) | 197 / 197 (18.5) | 5.1% | -0.014 [-0.047, +0.015] | -0.003 [-0.015, +0.009] | -0.006 [-0.041, +0.027] | 0 / 8 | 6 / 2 | 3 / 16 | 121 / 197 | 190 / 197 → 188 / 197 |
| small-tick | one-sided (side being hit) | 197 (33) | 197 / 197 (18.5) | 5.1% | +0.006 [-0.012, +0.027] | -0.005 [-0.013, +0.003] | -0.010 [-0.047, +0.019] | 1 / 7 | 7 / 3 | 4 / 14 | 112 / 197 | 190 / 197 → 191 / 197 |
| small-tick | random timing − OFF (control, added after the results) | 197 (33) | 197 / 197 (18.5) | 6.1% | -0.030 [-0.057, -0.006] | +0.006 [-0.003, +0.016] | +0.009 [-0.034, +0.064] | 2 / 9 | 7 / 3 | 5 / 17 | 123 / 197 | 190 / 197 → 191 / 197 |
| small-tick | timed (primary) − random timing (control) | 197 (33) | 197 / 197 (18.5) | 5.1% | +0.017 [-0.016, +0.054] | -0.009 [-0.023, +0.003] | -0.015 [-0.089, +0.036] | 5 / 6 | 6 / 6 | 6 / 4 | 95 / 197 | 191 / 197 → 188 / 197 |
| all but the stress case | primary spec (both sides) | 381 (49) | 381 / 381 (18.2) | 6.0% | +0.004 [-0.020, +0.038] | -0.002 [-0.009, +0.005] | +0.006 [-0.022, +0.039] | 4 / 15 | 12 / 6 | 3 / 76 | 285 / 381 | 374 / 381 → 372 / 381 |
| all but the stress case | one-sided (side being hit) | 381 (49) | 381 / 381 (18.2) | 6.0% | +0.012 [-0.003, +0.029] | -0.005 [-0.010, +0.000] | -0.004 [-0.026, +0.014] | 3 / 15 | 15 / 5 | 6 / 46 | 245 / 381 | 374 / 381 → 375 / 381 |
| all but the stress case | random timing − OFF (control, added after the results) | 381 (49) | 381 / 381 (18.2) | 7.2% | -0.005 [-0.025, +0.019] | +0.000 [-0.004, +0.006] | -0.001 [-0.031, +0.031] | 6 / 14 | 12 / 8 | 5 / 89 | 285 / 381 | 374 / 381 → 375 / 381 |
| all but the stress case | timed (primary) − random timing (control) | 381 (49) | 381 / 381 (18.2) | 6.0% | +0.009 [-0.010, +0.031] | -0.002 [-0.010, +0.005] | +0.007 [-0.041, +0.058] | 11 / 13 | 12 / 11 | 11 / 6 | 185 / 381 | 375 / 381 → 372 / 381 |
| stress case (BYND) | primary spec (both sides) | 6 (1) | 6 / 6 (8.6) | 3.2% | +0.025 [n/a, n/a] | -0.008 [n/a, n/a] | +0.100 [n/a, n/a] | 0 / 1 | 1 / 1 | 0 / 1 | 5 / 6 | 6 / 6 → 6 / 6 |
| stress case (BYND) | one-sided (side being hit) | 6 (1) | 6 / 6 (8.6) | 3.2% | -0.077 [n/a, n/a] | +0.017 [n/a, n/a] | +0.046 [n/a, n/a] | 0 / 0 | 0 / 0 | 0 / 1 | 5 / 6 | 6 / 6 → 6 / 6 |
| stress case (BYND) | random timing − OFF (control, added after the results) | 6 (1) | 6 / 6 (8.6) | 4.9% | +0.001 [n/a, n/a] | -0.004 [n/a, n/a] | +0.075 [n/a, n/a] | 0 / 0 | 0 / 0 | 0 / 2 | 4 / 6 | 6 / 6 → 6 / 6 |
| stress case (BYND) | timed (primary) − random timing (control) | 6 (1) | 6 / 6 (8.6) | 3.2% | +0.023 [n/a, n/a] | -0.004 [n/a, n/a] | +0.024 [n/a, n/a] | 1 / 1 | 0 / 1 | 0 / 0 | 3 / 6 | 6 / 6 → 6 / 6 |
<!-- /AUTO:stage4_universe -->

### The 13-stock basket (2019-07-30)

<!-- AUTO:stage4_13 -->
**Primary spec (pre-registered in docs/02 before any result):** window 50 trades; trigger: the day's top 10% so far; warm-up 1,000 values; half-spread × (1 + 1 × toxicity), both sides. Pre-declared variant: one-sided (only the side the flow hits).

**Warm-up:** reached on 12 of 12 stocks, a median 1.9 min after the open (longest 6.7 min).

**Result (12 stocks, stress case apart):** the key conclusion holds in 12 of 12 runs with toxicity OFF. ON − OFF, counted per stock ('lower / higher' = the paired 95% interval excludes 0 that way):

| run | adverse sel. lower / higher | realized lower / higher | net PnL lower / higher | max drawdown lower | conclusion under ON | widened (median share of quoted time) |
|---|---|---|---|---|---|---|
| primary spec (both sides) | 0 / 2 | 1 / 0 | 0 / 5 | 11 of 12 | holds in 12 of 12 runs | 5.5% |
| one-sided (the side being hit) | 0 / 1 | 1 / 0 | 0 / 3 | 10 of 12 | holds in 12 of 12 runs | 5.5% |

**Random-timing control (added after the Stage 4 results; not pre-registered).** Its design and reading were fixed in docs/02 before it ran: the primary run's widening episodes and the gaps between them are shuffled in time (seeded, one draw per stock-day), so the same amount of widening lands at moments unrelated to the flow. 'timed − random' asks whether the detector's timing matters beyond widening as often.

| run | adverse sel. lower / higher | realized lower / higher | net PnL lower / higher | max drawdown lower than the base | conclusion under ON | widened (median share of quoted time) |
|---|---|---|---|---|---|---|
| random timing − OFF (control) | 0 / 0 | 0 / 0 | 0 / 8 | 12 of 12 | holds in 12 of 12 runs | 6.6% |
| timed (primary) − random timing | 0 / 1 | 1 / 0 | 1 / 0 | 2 of 12 | holds in 12 of 12 runs | 5.5% |

Per stock: `outputs/robustness/toxicity/summary.md`.
<!-- /AUTO:stage4_13 -->

## Stage 5: the microprice skew (an option, OFF in the headline)

The question: does centring the reservation price on the microprice (the
touch weighted by the opposite side's size) let the maker avoid the fills
that the next mid move goes against? The spec was written into docs/02 and
committed before any Stage 5 code ran on data: the primary setting
(coefficient 1), the 10-minute lagged placebo, the thresholded variant
(skew only while |imbalance| ≥ 0.5), the coefficient grid, the comparisons,
and the reading. Step 1 measures the signal's predictive power for the mid
without trading; step 2 trades it. Measured, not gated.

### Step 1: does the signal predict the mid on our data?

**How to read it.** A slope of 1 means the microprice is an unbiased
forecast of the mid H seconds later; 0 means no information. The placebo
(the same signal 10 minutes stale) is the no-information benchmark. A
signal can predict the mid and still not help a maker: the trading ablation
(step 2) asks whether skewing on it changes which fills we get. Step 1 ran
and was committed before any step-2 run.

<!-- AUTO:stage5_power_universe -->
Per stock-day (`scripts/robustness/signal_power.py`, pre-registered in docs/02 and run before any Stage 5 trading run): on a 1 s grid, the OLS slope of the mid change over H on the signal (1 = an unbiased forecast), the correlation, and the sign hit rate; the placebo is the signal lagged by 10 min. Means over stock-days with 95% cluster-bootstrap intervals over stocks.

| group | stock-days (stocks) | horizon | slope | correlation | hit rate | placebo slope | placebo correlation | placebo hit rate |
|---|---|---|---|---|---|---|---|---|
| large-tick | 184 (31) | 1 s | 0.272 [0.205, 0.344] | 0.149 [0.131, 0.168] | 0.703 [0.684, 0.721] | -0.000 [-0.002, 0.001] | 0.000 [-0.001, 0.002] | 0.501 [0.499, 0.502] |
| large-tick | 184 (31) | 5 s | 0.474 [0.385, 0.570] | 0.139 [0.123, 0.155] | 0.637 [0.618, 0.653] | -0.001 [-0.006, 0.005] | 0.000 [-0.002, 0.002] | 0.501 [0.500, 0.503] |
| large-tick | 184 (31) | 10 s | 0.541 [0.447, 0.639] | 0.120 [0.103, 0.135] | 0.605 [0.589, 0.619] | -0.007 [-0.016, 0.002] | -0.001 [-0.003, 0.001] | 0.501 [0.499, 0.502] |
| large-tick | 184 (31) | 30 s | 0.596 [0.489, 0.701] | 0.080 [0.066, 0.093] | 0.563 [0.551, 0.574] | -0.024 [-0.048, -0.000] | -0.004 [-0.008, 0.000] | 0.501 [0.499, 0.503] |
| large-tick | 184 (31) | 60 s | 0.625 [0.499, 0.745] | 0.060 [0.047, 0.072] | 0.543 [0.534, 0.552] | -0.019 [-0.057, 0.017] | -0.002 [-0.007, 0.003] | 0.502 [0.499, 0.504] |
| large-tick | 184 (31) | next mid change (event time) | | | 0.633 [0.628, 0.638] | | | 0.502 [0.500, 0.504] |
| small-tick | 197 (33) | 1 s | 0.068 [0.055, 0.083] | 0.065 [0.057, 0.074] | 0.583 [0.575, 0.592] | -0.000 [-0.001, 0.001] | -0.001 [-0.002, 0.001] | 0.501 [0.499, 0.502] |
| small-tick | 197 (33) | 5 s | 0.127 [0.109, 0.147] | 0.063 [0.055, 0.072] | 0.554 [0.548, 0.561] | 0.002 [-0.003, 0.008] | 0.000 [-0.002, 0.003] | 0.500 [0.499, 0.501] |
| small-tick | 197 (33) | 10 s | 0.152 [0.128, 0.177] | 0.056 [0.046, 0.066] | 0.540 [0.534, 0.546] | 0.005 [-0.004, 0.015] | 0.001 [-0.002, 0.004] | 0.500 [0.499, 0.502] |
| small-tick | 197 (33) | 30 s | 0.193 [0.150, 0.239] | 0.043 [0.032, 0.054] | 0.521 [0.518, 0.526] | -0.003 [-0.022, 0.018] | -0.001 [-0.006, 0.004] | 0.500 [0.498, 0.502] |
| small-tick | 197 (33) | 60 s | 0.203 [0.137, 0.268] | 0.034 [0.022, 0.047] | 0.513 [0.510, 0.515] | 0.009 [-0.022, 0.044] | 0.000 [-0.005, 0.006] | 0.500 [0.498, 0.502] |
| small-tick | 197 (33) | next mid change (event time) | | | 0.580 [0.573, 0.587] | | | 0.500 [0.499, 0.501] |
| all but the stress case | 381 (49) | 1 s | 0.166 [0.124, 0.214] | 0.106 [0.091, 0.122] | 0.641 [0.623, 0.660] | -0.000 [-0.001, 0.001] | -0.000 [-0.001, 0.001] | 0.501 [0.500, 0.501] |
| all but the stress case | 381 (49) | 5 s | 0.295 [0.234, 0.366] | 0.100 [0.087, 0.114] | 0.594 [0.580, 0.608] | 0.001 [-0.003, 0.004] | 0.000 [-0.001, 0.002] | 0.501 [0.500, 0.502] |
| all but the stress case | 381 (49) | 10 s | 0.340 [0.271, 0.419] | 0.087 [0.075, 0.100] | 0.571 [0.560, 0.584] | -0.001 [-0.008, 0.005] | -0.000 [-0.002, 0.002] | 0.501 [0.500, 0.502] |
| all but the stress case | 381 (49) | 30 s | 0.388 [0.307, 0.475] | 0.061 [0.051, 0.071] | 0.541 [0.533, 0.550] | -0.013 [-0.029, 0.002] | -0.002 [-0.005, 0.001] | 0.501 [0.499, 0.502] |
| all but the stress case | 381 (49) | 60 s | 0.407 [0.315, 0.505] | 0.047 [0.037, 0.056] | 0.527 [0.521, 0.534] | -0.004 [-0.031, 0.021] | -0.001 [-0.005, 0.003] | 0.501 [0.499, 0.502] |
| all but the stress case | 381 (49) | next mid change (event time) | | | 0.606 [0.597, 0.614] | | | 0.501 [0.500, 0.502] |
| stress case (BYND) | 6 (1) | 1 s | 0.019 [n/a, n/a] | 0.032 [n/a, n/a] | 0.556 [n/a, n/a] | -0.002 [n/a, n/a] | -0.003 [n/a, n/a] | 0.498 [n/a, n/a] |
| stress case (BYND) | 6 (1) | 5 s | 0.058 [n/a, n/a] | 0.047 [n/a, n/a] | 0.548 [n/a, n/a] | -0.007 [n/a, n/a] | -0.004 [n/a, n/a] | 0.500 [n/a, n/a] |
| stress case (BYND) | 6 (1) | 10 s | 0.086 [n/a, n/a] | 0.052 [n/a, n/a] | 0.541 [n/a, n/a] | -0.004 [n/a, n/a] | -0.002 [n/a, n/a] | 0.502 [n/a, n/a] |
| stress case (BYND) | 6 (1) | 30 s | 0.088 [n/a, n/a] | 0.035 [n/a, n/a] | 0.527 [n/a, n/a] | -0.015 [n/a, n/a] | -0.006 [n/a, n/a] | 0.503 [n/a, n/a] |
| stress case (BYND) | 6 (1) | 60 s | 0.101 [n/a, n/a] | 0.029 [n/a, n/a] | 0.519 [n/a, n/a] | -0.027 [n/a, n/a] | -0.007 [n/a, n/a] | 0.497 [n/a, n/a] |
| stress case (BYND) | 6 (1) | next mid change (event time) | | | 0.553 [n/a, n/a] | | | 0.497 [n/a, n/a] |
<!-- /AUTO:stage5_power_universe -->

The 13-stock basket (2019-07-30):

<!-- AUTO:stage5_power_13 -->
**Pre-registered in docs/02 (Stage 5, step 1), reported before any trading run.** Signal: microprice − mid of the book in effect at T; grid 1 s; placebo: the same signal lagged by 600 s. Slope 1 = the microprice is an unbiased forecast of the mid at H.

**Summary (12 stocks, stress case apart):** medians over stocks; 'slope > 0' counts stocks whose block-bootstrap interval for the slope is above 0.

| horizon | signal slope (median) | slope > 0 / < 0 | correlation (median) | hit rate (median) | placebo slope (median) | placebo slope > 0 / < 0 | placebo correlation (median) | placebo hit rate (median) |
|---|---|---|---|---|---|---|---|---|
| 1 s | 0.245 | 10 / 0 | 0.127 | 64.6% | -0.006 | 0 / 2 | -0.003 | 49.8% |
| 5 s | 0.480 | 9 / 0 | 0.117 | 59.5% | -0.017 | 0 / 0 | -0.005 | 50.0% |
| 10 s | 0.619 | 8 / 0 | 0.095 | 56.6% | -0.055 | 0 / 0 | -0.008 | 50.0% |
| 30 s | 0.513 | 8 / 0 | 0.049 | 53.5% | -0.110 | 0 / 0 | -0.009 | 49.6% |
| 60 s | 0.470 | 5 / 1 | 0.043 | 52.0% | -0.096 | 0 / 1 | -0.007 | 49.8% |

**Event time:** the next mid change goes the signal's way on a median 62.3% of steps (above 50% significantly on 11 of 12 stocks); the placebo's median is 49.9% (1 of 12). The signal's autocorrelation at the placebo lag: median 0.006. Share of grid points with a non-zero signal: median 98.6%.

Per stock: `outputs/robustness/signal_power/summary.md`.
<!-- /AUTO:stage5_power_13 -->

### Step 2: trading the skew, across the top-50 universe

**How to read it.** Signal − placebo decides (the reading was fixed in docs/02
before any run). Both runs shift the reservation price by a microprice-sized
amount. Both are at the touch about equally often (the presence table), but
only the signal's shift uses the book the quoter sees. For the first 10
minutes of the day the placebo has no lagged book and quotes unskewed. Fill
counts sit next to every per-fill number, so a change that comes only from
trading less is visible. PnL per traded notional separates a change in the
fills from a change in how many there are.

**Result.** By the reading fixed in advance, there is no evidence that the
microprice skew improves the maker's fills. The evidence points the other
way. Across all but the stress case, signal − placebo raises adverse
selection / effective half-spread, with an interval that excludes 0 on the
side of worse fills. It also lowers the realized half-spread and the PnL per
traded notional. Both tick groups agree.

The signal does change which fills the maker gets. On large-tick stocks it
is at the touch only a few points less often than the placebo, yet it takes
about a third of the placebo's fills. Against OFF, its dollar net PnL is
still significantly higher on 131 of 183 large-tick stock-days (lower on
none), and its drawdown is lower on 169. As in Stage 4, the gain comes from
taking fewer losing fills, not from better ones. On small-tick stocks the
signal loses dollars against OFF: significantly lower net PnL on 97 of 197
stock-days, higher on 1.

The Stage 3 conclusion holds on fewer stock-days under the signal. Most of
the misses are stock-days where the cut in fills widens the
adverse-selection interval to include 0. The thresholded variant and the
coefficient grid point the same way. Adding the Stage 4 toxicity rule leaves
the signal's effect as it is.

A hypothesis (tested in the last section of this stage, where it is only
partly supported): on a one-tick book the skew backs off the
thin side, where the next move is headed, and keeps the quote on the thick
side. A quote at the back of the thick side fills mostly when that queue is
eaten through. That happens when the signal was wrong, so the fills the
maker keeps are the ones the next move goes against. Step 1 shows the signal
predicts the mid. Step 2 shows that predicting the mid is not the same as
picking better fills for a maker who has to wait in the queue.

<!-- AUTO:stage5_universe -->
Each stock-day run OFF (the headline), under the pre-registered primary spec (the reservation price centred on the microprice), the 10-min lagged placebo, the pre-declared thresholded variant, the Stage 4 toxicity spec alone and both together, same calibration and fills (`scripts/robustness/microprice.py`, docs/02). Means of the change with 95% cluster-bootstrap intervals over stocks; per stock-day, 'lower / higher' counts its paired block-bootstrap interval excluding 0 that way. Fills are totals, base → run, next to every adverse-selection number. The reading fixed in advance: the skew improves the maker's fills only if signal − placebo lowers adverse selection / effective half-spread with an interval (all but the stress case) that excludes 0. Measured, not gated.

| group | comparison (run − base) | stock-days (stocks) | fills base → run | Δ realized half-spread (bps of price) | Δ adverse selection / effective half-spread | Δ net PnL (bps of traded notional) | adverse sel. lower / higher | realized lower / higher | net PnL lower / higher | max drawdown lower | conclusion holds base → run |
|---|---|---|---|---|---|---|---|---|---|---|---|
| large-tick | signal − OFF | 184 (31) | 739,019 → 175,797 | -0.799 [-1.934, -0.179] | +0.330 [+0.208, +0.454] | -0.688 [-1.351, -0.230] | 9 / 14 | 19 / 6 | 0 / 132 | 170 / 184 | 184 / 184 → 155 / 184 |
| large-tick | placebo − OFF | 184 (31) | 739,019 → 531,089 | +0.078 [-0.020, +0.186] | +0.027 [-0.020, +0.080] | +0.037 [-0.262, +0.354] | 9 / 4 | 8 / 8 | 0 / 70 | 146 / 184 | 184 / 184 → 183 / 184 |
| large-tick | signal − placebo (the key comparison) | 184 (31) | 531,089 → 175,797 | -0.877 [-2.074, -0.218] | +0.304 [+0.192, +0.422] | -0.725 [-1.630, -0.142] | 3 / 13 | 14 / 3 | 0 / 73 | 163 / 184 | 183 / 184 → 155 / 184 |
| large-tick | thresholded (|I| ≥ 0.5) − OFF | 184 (31) | 739,019 → 254,055 | -0.197 [-0.360, -0.026] | +0.172 [+0.099, +0.253] | -0.210 [-0.350, -0.081] | 8 / 10 | 18 / 5 | 0 / 139 | 174 / 184 | 184 / 184 → 175 / 184 |
| large-tick | signal + toxicity − toxicity | 184 (31) | 673,252 → 162,361 | -0.829 [-2.016, -0.197] | +0.335 [+0.202, +0.473] | -0.805 [-1.458, -0.315] | 8 / 16 | 21 / 3 | 0 / 122 | 167 / 184 | 184 / 184 → 143 / 184 |
| large-tick | signal + toxicity − OFF | 184 (31) | 739,019 → 162,361 | -0.807 [-1.928, -0.205] | +0.335 [+0.202, +0.472] | -0.787 [-1.399, -0.314] | 5 / 16 | 21 / 3 | 0 / 132 | 170 / 184 | 184 / 184 → 143 / 184 |
| small-tick | signal − OFF | 197 (33) | 283,205 → 295,162 | -0.662 [-1.084, -0.414] | +1.369 [+1.208, +1.592] | -0.728 [-1.089, -0.431] | 56 / 0 | 63 / 2 | 97 / 1 | 19 / 197 | 190 / 197 → 190 / 197 |
| small-tick | placebo − OFF | 197 (33) | 283,205 → 397,372 | -0.322 [-0.531, -0.165] | +1.079 [+0.910, +1.242] | -0.500 [-0.930, -0.201] | 71 / 0 | 40 / 1 | 91 / 0 | 13 / 197 | 190 / 197 → 190 / 197 |
| small-tick | signal − placebo (the key comparison) | 197 (33) | 397,372 → 295,162 | -0.340 [-0.604, -0.161] | +0.290 [+0.103, +0.517] | -0.229 [-0.428, -0.051] | 6 / 20 | 22 / 6 | 8 / 13 | 124 / 197 | 190 / 197 → 190 / 197 |
| small-tick | thresholded (|I| ≥ 0.5) − OFF | 197 (33) | 283,205 → 297,858 | -0.569 [-0.943, -0.353] | +1.029 [+0.895, +1.218] | -0.569 [-0.822, -0.357] | 54 / 1 | 53 / 0 | 98 / 1 | 19 / 197 | 190 / 197 → 191 / 197 |
| small-tick | signal + toxicity − toxicity | 197 (33) | 271,153 → 283,194 | -0.671 [-1.110, -0.412] | +1.351 [+1.187, +1.567] | -0.749 [-1.126, -0.436] | 49 / 1 | 62 / 1 | 97 / 0 | 24 / 197 | 188 / 197 → 187 / 197 |
| small-tick | signal + toxicity − OFF | 197 (33) | 283,205 → 283,194 | -0.685 [-1.110, -0.429] | +1.348 [+1.185, +1.565] | -0.756 [-1.135, -0.443] | 50 / 0 | 62 / 2 | 93 / 1 | 27 / 197 | 190 / 197 → 187 / 197 |
| all but the stress case | signal − OFF | 381 (49) | 1,022,224 → 470,959 | -0.728 [-1.345, -0.365] | +0.867 [+0.704, +1.043] | -0.709 [-1.067, -0.432] | 65 / 14 | 82 / 8 | 97 / 133 | 189 / 381 | 374 / 381 → 345 / 381 |
| all but the stress case | placebo − OFF | 381 (49) | 1,022,224 → 928,461 | -0.129 [-0.264, -0.014] | +0.571 [+0.409, +0.754] | -0.241 [-0.516, -0.008] | 80 / 4 | 48 / 9 | 91 / 70 | 159 / 381 | 374 / 381 → 373 / 381 |
| all but the stress case | signal − placebo (the key comparison) | 381 (49) | 928,461 → 470,959 | -0.599 [-1.226, -0.249] | +0.296 [+0.184, +0.413] | -0.468 [-0.940, -0.157] | 9 / 33 | 36 / 9 | 8 / 86 | 287 / 381 | 373 / 381 → 345 / 381 |
| all but the stress case | thresholded (|I| ≥ 0.5) − OFF | 381 (49) | 1,022,224 → 551,913 | -0.389 [-0.592, -0.245] | +0.615 [+0.482, +0.761] | -0.396 [-0.551, -0.271] | 62 / 11 | 71 / 5 | 98 / 140 | 193 / 381 | 374 / 381 → 366 / 381 |
| all but the stress case | signal + toxicity − toxicity | 381 (49) | 944,405 → 445,555 | -0.747 [-1.384, -0.377] | +0.860 [+0.695, +1.032] | -0.776 [-1.112, -0.485] | 57 / 17 | 83 / 4 | 97 / 122 | 191 / 381 | 372 / 381 → 330 / 381 |
| all but the stress case | signal + toxicity − OFF | 381 (49) | 1,022,224 → 445,555 | -0.744 [-1.347, -0.387] | +0.859 [+0.694, +1.030] | -0.771 [-1.093, -0.492] | 55 / 16 | 83 / 5 | 93 / 133 | 197 / 381 | 374 / 381 → 330 / 381 |
| stress case (BYND) | signal − OFF | 6 (1) | 12,848 → 15,729 | -2.201 [n/a, n/a] | +2.100 [n/a, n/a] | -2.196 [n/a, n/a] | 1 / 0 | 6 / 0 | 6 / 0 | 0 / 6 | 6 / 6 → 6 / 6 |
| stress case (BYND) | placebo − OFF | 6 (1) | 12,848 → 17,498 | -1.357 [n/a, n/a] | +1.264 [n/a, n/a] | -1.318 [n/a, n/a] | 1 / 0 | 4 / 0 | 6 / 0 | 0 / 6 | 6 / 6 → 6 / 6 |
| stress case (BYND) | signal − placebo (the key comparison) | 6 (1) | 17,498 → 15,729 | -0.844 [n/a, n/a] | +0.836 [n/a, n/a] | -0.878 [n/a, n/a] | 0 / 0 | 1 / 0 | 2 / 0 | 0 / 6 | 6 / 6 → 6 / 6 |
| stress case (BYND) | thresholded (|I| ≥ 0.5) − OFF | 6 (1) | 12,848 → 15,530 | -2.188 [n/a, n/a] | +1.856 [n/a, n/a] | -2.128 [n/a, n/a] | 0 / 0 | 5 / 0 | 6 / 0 | 0 / 6 | 6 / 6 → 6 / 6 |
| stress case (BYND) | signal + toxicity − toxicity | 6 (1) | 12,400 → 15,334 | -2.189 [n/a, n/a] | +2.038 [n/a, n/a] | -2.296 [n/a, n/a] | 0 / 0 | 5 / 0 | 6 / 0 | 0 / 6 | 6 / 6 → 6 / 6 |
| stress case (BYND) | signal + toxicity − OFF | 6 (1) | 12,848 → 15,334 | -2.164 [n/a, n/a] | +2.030 [n/a, n/a] | -2.196 [n/a, n/a] | 0 / 0 | 5 / 0 | 6 / 0 | 0 / 6 | 6 / 6 → 6 / 6 |

**Quoting presence** (reported, not part of the reading): mean share of steps after the open hold on which each side is at the touch / inside it / behind it / not quoted.

| group | run | bid: at / inside / behind / not quoted | ask: at / inside / behind / not quoted |
|---|---|---|---|
| large-tick | OFF | 57.5% / 1.7% / 40.7% / 0.1% | 58.1% / 1.9% / 40.0% / 0.1% |
| large-tick | signal | 52.8% / 3.8% / 43.4% / 0.0% | 53.6% / 4.0% / 42.3% / 0.0% |
| large-tick | placebo | 55.4% / 2.7% / 41.8% / 0.0% | 55.8% / 2.8% / 41.3% / 0.0% |
| large-tick | thresholded | 53.3% / 3.5% / 43.2% / 0.0% | 54.6% / 3.7% / 41.7% / 0.0% |
| small-tick | OFF | 26.0% / 21.1% / 52.9% / 0.0% | 26.5% / 22.1% / 51.3% / 0.0% |
| small-tick | signal | 20.8% / 24.0% / 55.2% / 0.1% | 21.0% / 25.0% / 53.9% / 0.0% |
| small-tick | placebo | 23.0% / 24.8% / 52.1% / 0.1% | 23.5% / 26.0% / 50.5% / 0.0% |
| small-tick | thresholded | 21.9% / 23.5% / 54.5% / 0.1% | 22.1% / 24.6% / 53.3% / 0.0% |
| all but the stress case | OFF | 41.2% / 11.7% / 47.0% / 0.0% | 41.8% / 12.3% / 45.9% / 0.0% |
| all but the stress case | signal | 36.3% / 14.2% / 49.5% / 0.0% | 36.8% / 14.9% / 48.3% / 0.0% |
| all but the stress case | placebo | 38.7% / 14.1% / 47.1% / 0.0% | 39.1% / 14.8% / 46.0% / 0.0% |
| all but the stress case | thresholded | 37.1% / 13.8% / 49.0% / 0.0% | 37.8% / 14.5% / 47.7% / 0.0% |
| stress case (BYND) | OFF | 10.6% / 34.7% / 54.6% / 0.1% | 10.8% / 40.3% / 48.9% / 0.1% |
| stress case (BYND) | signal | 7.4% / 36.1% / 56.3% / 0.2% | 7.5% / 41.0% / 51.3% / 0.2% |
| stress case (BYND) | placebo | 8.5% / 39.7% / 51.7% / 0.1% | 8.6% / 43.6% / 47.7% / 0.1% |
| stress case (BYND) | thresholded | 8.0% / 35.6% / 56.2% / 0.2% | 7.8% / 41.2% / 50.9% / 0.2% |
<!-- /AUTO:stage5_universe -->

### The 13-stock basket (2019-07-30)

<!-- AUTO:stage5_13 -->
**Primary spec (pre-registered in docs/02 before any result):** reservation price = mid − k·q + 1 × (microprice − mid), the book the quoter sees; then the Stage 3 pipeline unchanged. Placebo: the signal lagged 600 s. Pre-declared variant: the signal zeroed while |imbalance| < 0.5. Toxicity = the Stage 4 primary spec.

**Result (12 stocks, stress case apart):** counted per stock ('lower / higher' = the paired 95% interval excludes 0 that way); fills are totals over the stocks.

| comparison (run − base) | adverse sel. lower / higher | fills base → run (total) | realized lower / higher | net PnL lower / higher | max drawdown lower | conclusion (run) |
|---|---|---|---|---|---|---|
| signal − OFF | 3 / 0 | 56,052 → 22,207 | 2 / 0 | 4 / 6 | 8 of 12 | holds in 11 of 12 runs (1 fail) |
| placebo − OFF | 2 / 0 | 56,052 → 47,838 | 2 / 0 | 3 / 3 | 7 of 12 | holds in 12 of 12 runs |
| signal − placebo (the key comparison) | 0 / 0 | 47,838 → 22,207 | 0 / 0 | 0 / 9 | 10 of 12 | holds in 11 of 12 runs (1 fail) |
| thresholded (|I| ≥ 0.5) − OFF | 2 / 0 | 56,052 → 26,511 | 1 / 0 | 4 / 6 | 8 of 12 | holds in 11 of 12 runs (1 fail) |
| signal + toxicity − toxicity | 2 / 1 | 51,671 → 21,089 | 3 / 0 | 4 / 6 | 8 of 12 | holds in 10 of 12 runs (2 fail) |
| signal + toxicity − OFF | 3 / 1 | 56,052 → 21,089 | 3 / 0 | 4 / 6 | 8 of 12 | holds in 10 of 12 runs (2 fail) |

**Quoting presence** (reported, not part of the reading): median share of steps after the open hold on which each side is at the touch / inside it / behind it / not quoted.

| run | bid: at / inside / behind / not quoted | ask: at / inside / behind / not quoted |
|---|---|---|
| OFF | 54.1% / 2.3% / 45.6% / 0.1% | 52.2% / 1.6% / 47.3% / 0.1% |
| signal | 51.8% / 4.3% / 47.4% / 0.0% | 51.0% / 3.6% / 45.2% / 0.1% |
| placebo | 53.2% / 3.6% / 46.4% / 0.1% | 53.1% / 3.2% / 46.0% / 0.1% |
| thresholded | 50.9% / 3.9% / 48.5% / 0.1% | 53.4% / 3.1% / 44.9% / 0.1% |

Per stock: `outputs/robustness/microprice/summary.md`.
<!-- /AUTO:stage5_13 -->

### Testing the explanation: the queue position of our fills

Added after the Stage 5 results; descriptive. The definition and the reading
were committed to docs/02 before it ran. It uses the 7 days from 2019-01-30
to 2019-12-30. 2020-01-30 was held out from it for a possible Stage 5b,
which was dropped after this result; that day is now an ordinary day.

**How to read it.** The explanation has two steps: the skew puts the maker's
fills further back in the queue, and fills at the back are worse. The reading
checks both on large-tick stocks, where the queue matters most: (a) back fills
are more adversely selected than front fills in the signal runs, and (b) the
signal runs have a higher share of back fills than OFF. Both → supported; one
→ partly supported; neither → not supported. The tables at placement and by
the book's imbalance are reported only.

**Result: the explanation stays a hypothesis, partly supported.** On
large-tick stocks the signal does move fills to the back of the queue: 3.6%
of OFF's fills are at the back, against 18.8% of the signal's (+15 points
[+13, +18]). But back fills are not measurably worse than front fills in
either run. Back − front adverse selection is −0.42 bps [−3.11, +1.11] under
the signal and +0.49 bps [−0.75, +1.48] in OFF.

Where the fills sit explains little of the signal's worse adverse selection.
On large-tick stocks it rises from +3.67 bps (OFF) to +4.35 bps (signal).
OFF's own per-bucket adverse selection, weighted by the signal's mix of
front, middle and back fills, gives +3.82 bps. So the shift to the back
accounts for about 0.15 of the 0.69 bps rise. No interval is computed for
this split. In the point estimates, most of the worsening is in
front-of-queue fills: +4.96 bps under the signal against +3.60 bps in OFF,
with wide intervals. This analysis does not explain it.

**EXPLORATORY (not pre-declared).** These patterns were noticed in the
tables after the results. They were not part of the reading, and there is
no correction for looking:
- **New price levels.** An order that started alone on an empty or new
  level fills worse than one that joined an existing queue. Back − front at
  placement is −1.03 bps [−1.73, −0.29] in OFF across all but the stress
  case (signal: −0.87 bps [−2.04, −0.00]). It is −1.57 bps [−2.10, −1.09] on
  small-tick stocks. On large-tick stocks alone it is not significant:
  −0.47 bps [−1.69, +0.90]. The signal places on a new level more often:
  6% → 30% of large-tick fills.
- **Imbalance at the front.** On large-tick stocks a front fill is not more
  adversely selected when the book leaned against our side at the last
  decision. OFF: +3.55 bps against, +3.78 bps not. Signal: +4.47 bps
  against, +4.74 bps not.

<!-- AUTO:stage5_queue -->
Descriptive, added after the Stage 5 results; definition and reading in docs/02, committed before it ran (`scripts/robustness/queue_position.py`). For every fill of the OFF and signal runs: the shares ahead of us as a fraction of the displayed size at our price, **at fill** (the last moment the maker could act before the fill: the start of the matching event that filled us) and **at placement** (1 if our order joined an existing queue, 0 on an empty or new level). Buckets: front < 1/3 ≤ middle < 2/3 ≤ back. Effective, realized and adverse selection in bps of the fill's mid, volume-weighted per stock-day; means over the stock-days with fills in the bucket, 95% cluster-bootstrap intervals over stocks. Fills are totals (fills with a full markout). It uses the 7 days declared in docs/02, 2019-01-30 to 2019-12-30, and not 2020-01-30.

Each run reproduces the saved Stage 5 run of its stock-day (fill count and net PnL) on 678 of 678 runs checked; fills whose level size was unknown: 0.

**Reading, fixed before it ran (large-tick stocks):** (a) in the signal runs, back − front adverse selection at fill above 0 with an interval excluding 0: **no**; (b) a higher share of back fills (at fill) in the signal runs than in OFF, interval excluding 0: **yes**. The explanation is **partly supported**.

**At fill**

| group | run | bucket | fills | share of fills | effective (bps) | realized (bps) | adverse selection (bps) |
|---|---|---|---|---|---|---|---|
| large-tick | OFF | front | 563,410 | 0.880 [0.864, 0.894] | +2.151 [+1.319, +3.270] | -1.451 [-2.170, -0.902] | +3.602 [+2.248, +5.426] |
| large-tick | OFF | middle | 57,639 | 0.084 [0.074, 0.094] | +2.279 [+1.349, +3.615] | -1.890 [-3.169, -0.974] | +4.170 [+2.325, +6.727] |
| large-tick | OFF | back | 30,064 | 0.036 [0.031, 0.044] | +2.158 [+1.329, +3.272] | -1.931 [-2.980, -1.002] | +4.090 [+2.767, +5.627] |
| large-tick | signal | front | 94,219 | 0.586 [0.557, 0.615] | +1.818 [+1.091, +2.796] | -3.144 [-6.807, -1.102] | +4.961 [+2.268, +9.502] |
| large-tick | signal | middle | 31,088 | 0.226 [0.212, 0.239] | +2.217 [+1.356, +3.389] | -1.842 [-3.376, -0.857] | +4.059 [+2.235, +6.800] |
| large-tick | signal | back | 28,772 | 0.188 [0.163, 0.213] | +2.042 [+1.274, +3.066] | -2.498 [-3.786, -1.524] | +4.540 [+2.785, +6.814] |
| small-tick | OFF | front | 196,676 | 0.878 [0.855, 0.897] | +2.072 [+1.627, +2.625] | -2.014 [-2.642, -1.468] | +4.085 [+3.105, +5.260] |
| small-tick | OFF | middle | 13,213 | 0.062 [0.051, 0.073] | +2.179 [+1.729, +2.743] | -0.606 [-1.043, -0.192] | +2.785 [+2.064, +3.594] |
| small-tick | OFF | back | 15,784 | 0.061 [0.050, 0.073] | +1.842 [+1.476, +2.302] | -1.579 [-2.235, -1.039] | +3.422 [+2.600, +4.356] |
| small-tick | signal | front | 210,183 | 0.903 [0.882, 0.921] | +1.053 [+0.831, +1.302] | -2.738 [-3.741, -1.948] | +3.792 [+2.798, +5.018] |
| small-tick | signal | middle | 7,562 | 0.042 [0.033, 0.051] | +1.798 [+1.327, +2.459] | -0.945 [-1.554, -0.335] | +2.744 [+1.939, +3.624] |
| small-tick | signal | back | 11,994 | 0.055 [0.045, 0.068] | +1.642 [+1.338, +2.009] | -1.742 [-2.670, -1.037] | +3.384 [+2.442, +4.627] |
| all but the stress case | OFF | front | 760,086 | 0.879 [0.866, 0.892] | +2.111 [+1.626, +2.713] | -1.736 [-2.204, -1.320] | +3.847 [+2.976, +4.887] |
| all but the stress case | OFF | middle | 70,852 | 0.072 [0.064, 0.081] | +2.228 [+1.691, +2.947] | -1.240 [-1.961, -0.701] | +3.469 [+2.445, +4.872] |
| all but the stress case | OFF | back | 45,848 | 0.049 [0.042, 0.056] | +1.998 [+1.535, +2.595] | -1.753 [-2.366, -1.181] | +3.752 [+2.929, +4.634] |
| all but the stress case | signal | front | 304,402 | 0.746 [0.700, 0.792] | +1.431 [+1.050, +1.954] | -2.939 [-4.917, -1.773] | +4.369 [+2.856, +6.878] |
| all but the stress case | signal | middle | 38,650 | 0.133 [0.108, 0.159] | +2.010 [+1.480, +2.707] | -1.398 [-2.277, -0.762] | +3.407 [+2.337, +4.989] |
| all but the stress case | signal | back | 40,766 | 0.121 [0.098, 0.144] | +1.840 [+1.425, +2.379] | -2.116 [-2.876, -1.452] | +3.955 [+2.885, +5.213] |
| stress case (BYND) | OFF | front | 10,770 | 0.936 [n/a, n/a] | +4.582 [n/a, n/a] | -3.566 [n/a, n/a] | +8.148 [n/a, n/a] |
| stress case (BYND) | OFF | middle | 116 | 0.017 [n/a, n/a] | +5.118 [n/a, n/a] | -0.493 [n/a, n/a] | +5.611 [n/a, n/a] |
| stress case (BYND) | OFF | back | 427 | 0.047 [n/a, n/a] | +4.985 [n/a, n/a] | -2.773 [n/a, n/a] | +7.758 [n/a, n/a] |
| stress case (BYND) | signal | front | 13,279 | 0.973 [n/a, n/a] | +2.039 [n/a, n/a] | -5.707 [n/a, n/a] | +7.746 [n/a, n/a] |
| stress case (BYND) | signal | middle | 40 | 0.005 [n/a, n/a] | +2.666 [n/a, n/a] | -2.566 [n/a, n/a] | +5.232 [n/a, n/a] |
| stress case (BYND) | signal | back | 194 | 0.021 [n/a, n/a] | +4.571 [n/a, n/a] | -2.328 [n/a, n/a] | +6.899 [n/a, n/a] |

**Back − front, and where the fills sit** (per stock-day 'higher / lower' counts its own paired block-bootstrap interval excluding 0 that way)

| group | stock-days (stocks) | OFF: back − front adverse (bps), at fill | stock-days higher / lower | signal: back − front adverse (bps), at fill | stock-days higher / lower | share of back fills, signal − OFF | adverse, all fills: OFF → signal (bps) | OFF's per-bucket adverse on the signal's mix (bps) |
|---|---|---|---|---|---|---|---|---|
| large-tick | 165 (31) | +0.487 [-0.750, +1.480] | 16 / 4 | -0.421 [-3.107, +1.114] | 7 / 4 | +0.151 [+0.128, +0.176] | +3.666 [+2.271, +5.560] → +4.354 [+2.392, +7.395] | +3.819 [+2.400, +5.679] |
| small-tick | 169 (32) | -0.664 [-1.220, -0.080] | 2 / 16 | -0.407 [-0.896, +0.092] | 1 / 10 | -0.006 [-0.011, -0.000] | +4.011 [+3.046, +5.158] → +3.749 [+2.766, +4.963] | +4.049 [+3.075, +5.218] |
| all but the stress case | 334 (49) | -0.095 [-0.847, +0.534] | 18 / 20 | -0.414 [-1.795, +0.463] | 8 / 14 | +0.072 [+0.048, +0.097] | +3.841 [+2.958, +4.905] → +4.048 [+2.882, +5.687] | +3.935 [+3.060, +4.968] |
| stress case (BYND) | 5 (1) | -0.390 [n/a, n/a] | 0 / 0 | -0.847 [n/a, n/a] | 0 / 0 | -0.025 [n/a, n/a] | +8.083 [n/a, n/a] → +7.718 [n/a, n/a] | +8.123 [n/a, n/a] |

**At placement** (no middle: an order joins at the back, or alone)

| group | run | bucket | fills | share of fills | adverse selection (bps) | back − front (bps) |
|---|---|---|---|---|---|---|
| large-tick | OFF | front | 35,109 | 0.055 [0.040, 0.073] | +3.802 [+2.407, +5.399] |  |
| large-tick | OFF | back | 616,004 | 0.945 [0.927, 0.960] | +3.549 [+2.138, +5.453] | -0.502 [-1.713, +0.816] |
| large-tick | signal | front | 54,129 | 0.304 [0.271, 0.338] | +4.594 [+2.048, +8.844] |  |
| large-tick | signal | back | 99,950 | 0.696 [0.662, 0.729] | +3.953 [+2.301, +6.240] | -0.641 [-2.874, +0.904] |
| small-tick | OFF | front | 151,834 | 0.662 [0.608, 0.714] | +4.512 [+3.438, +5.791] |  |
| small-tick | OFF | back | 73,839 | 0.338 [0.286, 0.392] | +2.938 [+2.214, +3.828] | -1.574 [-2.099, -1.087] |
| small-tick | signal | front | 197,194 | 0.834 [0.802, 0.864] | +3.916 [+2.880, +5.181] |  |
| small-tick | signal | back | 32,545 | 0.166 [0.136, 0.198] | +2.844 [+2.046, +3.850] | -1.071 [-1.626, -0.561] |
| all but the stress case | OFF | front | 186,943 | 0.362 [0.280, 0.450] | +4.164 [+3.270, +5.155] |  |
| all but the stress case | OFF | back | 689,843 | 0.638 [0.550, 0.720] | +3.240 [+2.412, +4.274] | -1.049 [-1.737, -0.322] |
| all but the stress case | signal | front | 251,323 | 0.572 [0.500, 0.645] | +4.251 [+2.808, +6.599] |  |
| all but the stress case | signal | back | 132,495 | 0.428 [0.355, 0.500] | +3.392 [+2.398, +4.648] | -0.859 [-2.029, +0.010] |
| stress case (BYND) | OFF | front | 10,383 | 0.881 [n/a, n/a] | +8.128 [n/a, n/a] |  |
| stress case (BYND) | OFF | back | 930 | 0.119 [n/a, n/a] | +7.191 [n/a, n/a] | -0.937 [n/a, n/a] |
| stress case (BYND) | signal | front | 13,073 | 0.954 [n/a, n/a] | +7.829 [n/a, n/a] |  |
| stress case (BYND) | signal | back | 440 | 0.046 [n/a, n/a] | +4.776 [n/a, n/a] | -3.053 [n/a, n/a] |

**By the book's imbalance at the last decision** (reported only; 'against' = the touch imbalance leaned against our side)

| group | run | bucket (at fill) | against: fills | against: adverse (bps) | not against: fills | not against: adverse (bps) |
|---|---|---|---|---|---|---|
| large-tick | OFF | front | 450,618 | +3.548 [+2.265, +5.264] | 112,792 | +3.761 [+2.060, +6.243] |
| large-tick | OFF | middle | 43,319 | +4.315 [+2.335, +7.263] | 14,320 | +4.081 [+2.089, +6.554] |
| large-tick | OFF | back | 21,712 | +2.737 [+0.255, +4.653] | 8,352 | +4.020 [+2.407, +6.008] |
| large-tick | signal | front | 24,529 | +4.459 [+2.907, +6.378] | 69,690 | +4.685 [+2.040, +9.177] |
| large-tick | signal | middle | 8,420 | +7.437 [+2.682, +16.188] | 22,668 | +3.312 [+2.106, +4.837] |
| large-tick | signal | back | 8,945 | +4.428 [+2.998, +6.025] | 19,827 | +4.383 [+2.589, +6.871] |
| small-tick | OFF | front | 107,351 | +4.281 [+3.258, +5.522] | 89,325 | +3.934 [+2.960, +5.071] |
| small-tick | OFF | middle | 5,741 | +2.622 [+1.848, +3.541] | 7,472 | +2.938 [+2.153, +3.824] |
| small-tick | OFF | back | 9,397 | +3.334 [+2.396, +4.388] | 6,387 | +3.149 [+2.113, +4.373] |
| small-tick | signal | front | 34,968 | +5.124 [+3.830, +6.729] | 175,215 | +3.566 [+2.596, +4.781] |
| small-tick | signal | middle | 1,536 | +3.461 [+2.281, +4.912] | 6,026 | +2.583 [+1.804, +3.438] |
| small-tick | signal | back | 4,032 | +4.165 [+2.912, +5.733] | 7,962 | +2.948 [+2.003, +4.154] |
| all but the stress case | OFF | front | 557,969 | +3.919 [+3.050, +4.922] | 202,117 | +3.848 [+2.817, +5.184] |
| all but the stress case | OFF | middle | 49,060 | +3.469 [+2.345, +5.084] | 21,792 | +3.503 [+2.419, +4.814] |
| all but the stress case | OFF | back | 31,109 | +3.039 [+1.567, +4.161] | 14,739 | +3.578 [+2.625, +4.693] |
| all but the stress case | signal | front | 59,497 | +4.796 [+3.766, +5.992] | 244,905 | +4.119 [+2.638, +6.573] |
| all but the stress case | signal | middle | 9,956 | +5.560 [+2.837, +10.472] | 28,694 | +2.952 [+2.203, +3.843] |
| all but the stress case | signal | back | 12,977 | +4.297 [+3.284, +5.430] | 27,789 | +3.657 [+2.561, +5.053] |
| stress case (BYND) | OFF | front | 5,261 | +7.530 [n/a, n/a] | 5,509 | +8.636 [n/a, n/a] |
| stress case (BYND) | OFF | middle | 41 | +5.818 [n/a, n/a] | 75 | +5.807 [n/a, n/a] |
| stress case (BYND) | OFF | back | 316 | +8.179 [n/a, n/a] | 111 | +7.822 [n/a, n/a] |
| stress case (BYND) | signal | front | 2,606 | +5.101 [n/a, n/a] | 10,673 | +8.241 [n/a, n/a] |
| stress case (BYND) | signal | middle | 11 | -5.640 [n/a, n/a] | 29 | +7.438 [n/a, n/a] |
| stress case (BYND) | signal | back | 82 | +3.864 [n/a, n/a] | 112 | +8.822 [n/a, n/a] |
<!-- /AUTO:stage5_queue -->


### The signal acted on late (signal delay; descriptive, added after the Stage 5 results)

Specified in docs/02 on 2026-12-15, after the Stage 5 results, at the
user's request, and committed before it ran. It changes no strategy. It
asks how much of the microprice signal's predictive power survives when
the maker acts on it 0, 1, 10 or 100 ms after the book changes, on the
2019–20 universe: the hit rate and slope against the next mid change and
the mid change 1 s and 5 s ahead.

<!-- AUTO:signal_delay -->
Pre-registered in docs/02 on 2026-12-15, before any run, and added after the Stage 5 results. The 2019–20 top-50 universe on 8 days (2019-01-30, 2019-03-27, 2019-07-30, 2019-08-30, 2019-10-18, 2019-10-30, 2019-12-30, 2020-01-30): 387 stock-days. A decision point is a timestamp at which the signal (microprice − mid) changes, taken after the whole same-timestamp batch. The participant acts d later on the signal it saw. Each target is measured from the mid in effect at the action time, using only later events: the next mid change, and the mid change over 1 s and 5 s. Hit rate = share of points where the target has the signal's sign (both non-zero); slope = OLS slope of the target on the signal. Placebo = the signal 10 min earlier; edge = signal − placebo on the placebo's points. Each stock-day counts equally; 95% cluster-bootstrap intervals over stocks (2000 reps, seed 0).

**No strategy, quoting rule or parameter changes on this result.** The engine's default latency stays zero.

#### Reading (fixed in docs/02)

At delay d the signal **still predicts** a target if the interval of the hit-rate edge lies above 0. The delay **costs predictive power** if the interval of hit(d) − hit(0) lies below 0. 'Edge left' = mean edge(d) / mean edge(0), a point value. Many intervals are read at the 95% level, so a few may cross by chance; the pattern across delays is what is read.

| group | target | delay | hit-rate edge [95% CI] | still predicts | edge left | hit(d) − hit(0) [95% CI] | delay costs |
|---|---|---|---|---|---|---|---|
| large-tick | next mid change | 0 ms | +0.147 [+0.141, +0.152] | yes | 100% |  |  |
| large-tick | next mid change | 1 ms | +0.084 [+0.078, +0.090] | yes | 57% | -0.063 [-0.067, -0.059] | yes |
| large-tick | next mid change | 10 ms | +0.064 [+0.058, +0.070] | yes | 44% | -0.082 [-0.087, -0.076] | yes |
| large-tick | next mid change | 100 ms | +0.052 [+0.046, +0.058] | yes | 35% | -0.094 [-0.100, -0.087] | yes |
| large-tick | 1 s | 0 ms | +0.221 [+0.196, +0.243] | yes | 100% |  |  |
| large-tick | 1 s | 1 ms | +0.134 [+0.116, +0.153] | yes | 61% | -0.087 [-0.096, -0.076] | yes |
| large-tick | 1 s | 10 ms | +0.106 [+0.088, +0.124] | yes | 48% | -0.114 [-0.125, -0.102] | yes |
| large-tick | 1 s | 100 ms | +0.090 [+0.072, +0.109] | yes | 41% | -0.129 [-0.139, -0.118] | yes |
| large-tick | 5 s | 0 ms | +0.148 [+0.124, +0.169] | yes | 100% |  |  |
| large-tick | 5 s | 1 ms | +0.092 [+0.077, +0.108] | yes | 62% | -0.055 [-0.063, -0.046] | yes |
| large-tick | 5 s | 10 ms | +0.077 [+0.062, +0.091] | yes | 52% | -0.070 [-0.079, -0.059] | yes |
| large-tick | 5 s | 100 ms | +0.067 [+0.053, +0.082] | yes | 45% | -0.079 [-0.088, -0.068] | yes |
| small-tick | next mid change | 0 ms | +0.096 [+0.088, +0.104] | yes | 100% |  |  |
| small-tick | next mid change | 1 ms | +0.049 [+0.044, +0.052] | yes | 51% | -0.047 [-0.052, -0.041] | yes |
| small-tick | next mid change | 10 ms | +0.035 [+0.032, +0.038] | yes | 36% | -0.059 [-0.066, -0.052] | yes |
| small-tick | next mid change | 100 ms | +0.026 [+0.023, +0.029] | yes | 27% | -0.068 [-0.075, -0.061] | yes |
| small-tick | 1 s | 0 ms | +0.098 [+0.086, +0.109] | yes | 100% |  |  |
| small-tick | 1 s | 1 ms | +0.050 [+0.044, +0.055] | yes | 51% | -0.047 [-0.053, -0.041] | yes |
| small-tick | 1 s | 10 ms | +0.037 [+0.033, +0.041] | yes | 37% | -0.058 [-0.067, -0.050] | yes |
| small-tick | 1 s | 100 ms | +0.028 [+0.024, +0.032] | yes | 29% | -0.066 [-0.074, -0.058] | yes |
| small-tick | 5 s | 0 ms | +0.061 [+0.053, +0.069] | yes | 100% |  |  |
| small-tick | 5 s | 1 ms | +0.034 [+0.029, +0.038] | yes | 55% | -0.027 [-0.031, -0.022] | yes |
| small-tick | 5 s | 10 ms | +0.026 [+0.023, +0.030] | yes | 43% | -0.033 [-0.038, -0.028] | yes |
| small-tick | 5 s | 100 ms | +0.021 [+0.018, +0.025] | yes | 35% | -0.038 [-0.043, -0.032] | yes |
| all but the stress case | next mid change | 0 ms | +0.121 [+0.112, +0.130] | yes | 100% |  |  |
| all but the stress case | next mid change | 1 ms | +0.066 [+0.060, +0.072] | yes | 54% | -0.055 [-0.059, -0.050] | yes |
| all but the stress case | next mid change | 10 ms | +0.049 [+0.044, +0.054] | yes | 41% | -0.070 [-0.076, -0.064] | yes |
| all but the stress case | next mid change | 100 ms | +0.038 [+0.034, +0.043] | yes | 32% | -0.080 [-0.087, -0.074] | yes |
| all but the stress case | 1 s | 0 ms | +0.157 [+0.137, +0.179] | yes | 100% |  |  |
| all but the stress case | 1 s | 1 ms | +0.090 [+0.076, +0.105] | yes | 57% | -0.066 [-0.074, -0.058] | yes |
| all but the stress case | 1 s | 10 ms | +0.070 [+0.058, +0.083] | yes | 44% | -0.085 [-0.096, -0.075] | yes |
| all but the stress case | 1 s | 100 ms | +0.058 [+0.047, +0.071] | yes | 37% | -0.096 [-0.108, -0.086] | yes |
| all but the stress case | 5 s | 0 ms | +0.103 [+0.088, +0.120] | yes | 100% |  |  |
| all but the stress case | 5 s | 1 ms | +0.062 [+0.052, +0.073] | yes | 60% | -0.040 [-0.047, -0.034] | yes |
| all but the stress case | 5 s | 10 ms | +0.051 [+0.042, +0.061] | yes | 49% | -0.051 [-0.059, -0.043] | yes |
| all but the stress case | 5 s | 100 ms | +0.043 [+0.035, +0.053] | yes | 42% | -0.057 [-0.066, -0.050] | yes |

#### The mid had already changed during the delay (reported only; not part of any reading)

Share of decision points whose first mid change after u came in (u, u + d]: the move happened before the participant could act (counted even if the mid moved back by u + d; 0 at 0 ms by construction). Means over stock-days with 95% cluster-bootstrap intervals over stocks. Added at spec approval (docs/02).

| group | stock-days | 0 ms | 1 ms | 10 ms | 100 ms |
|---|---|---|---|---|---|
| large-tick | 184 | 0.0% [0.0%, 0.0%] | 20.7% [19.2%, 22.0%] | 27.3% [25.0%, 29.5%] | 34.7% [31.2%, 38.5%] |
| small-tick | 197 | 0.0% [0.0%, 0.0%] | 33.0% [30.9%, 35.4%] | 44.5% [42.0%, 47.1%] | 55.1% [51.9%, 58.5%] |
| all but the stress case | 381 | 0.0% [0.0%, 0.0%] | 27.1% [24.9%, 29.1%] | 36.2% [33.4%, 39.0%] | 45.3% [41.6%, 48.7%] |
| stress case (BYND) | 6 | 0.0% | 32.2% | 50.7% | 60.7% |

#### large-tick

184 stock-days of 31 stocks, 86,441,089 decision points. Median time from a decision point to the next mid change: 3.383 [1.586, 5.839] s (mean of the stock-days' medians).

**next mid change**

| delay | hit rate [95% CI] | slope [95% CI] | placebo hit rate | placebo slope | hit-rate edge [95% CI] | slope edge [95% CI] | hit(d) − hit(0) [95% CI] | slope(d) − slope(0) [95% CI] |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 0.648 [0.643, 0.652] | 0.497 [0.457, 0.534] | 0.502 [0.500, 0.504] | 0.002 [-0.003, 0.006] | +0.147 [+0.141, +0.152] | +0.554 [+0.521, +0.586] |  |  |
| 1 ms | 0.585 [0.579, 0.590] | 0.263 [0.230, 0.296] | 0.502 [0.500, 0.504] | 0.001 [-0.003, 0.007] | +0.084 [+0.078, +0.090] | +0.294 [+0.264, +0.324] | -0.063 [-0.067, -0.059] | -0.234 [-0.245, -0.220] |
| 10 ms | 0.566 [0.560, 0.571] | 0.199 [0.170, 0.228] | 0.503 [0.501, 0.505] | 0.003 [-0.002, 0.008] | +0.064 [+0.058, +0.070] | +0.222 [+0.194, +0.248] | -0.082 [-0.087, -0.076] | -0.297 [-0.313, -0.278] |
| 100 ms | 0.554 [0.548, 0.560] | 0.161 [0.135, 0.186] | 0.503 [0.501, 0.505] | 0.003 [-0.002, 0.008] | +0.052 [+0.046, +0.058] | +0.181 [+0.155, +0.207] | -0.094 [-0.100, -0.087] | -0.336 [-0.359, -0.310] |

**1 s**

| delay | hit rate [95% CI] | slope [95% CI] | placebo hit rate | placebo slope | hit-rate edge [95% CI] | slope edge [95% CI] | hit(d) − hit(0) [95% CI] | slope(d) − slope(0) [95% CI] |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 0.712 [0.688, 0.733] | 0.592 [0.533, 0.650] | 0.497 [0.495, 0.500] | -0.001 [-0.009, 0.006] | +0.221 [+0.196, +0.243] | +0.655 [+0.606, +0.707] |  |  |
| 1 ms | 0.625 [0.608, 0.644] | 0.269 [0.225, 0.315] | 0.497 [0.493, 0.500] | -0.002 [-0.010, 0.006] | +0.134 [+0.116, +0.153] | +0.295 [+0.254, +0.339] | -0.087 [-0.096, -0.076] | -0.323 [-0.344, -0.301] |
| 10 ms | 0.599 [0.583, 0.615] | 0.182 [0.150, 0.217] | 0.498 [0.493, 0.502] | -0.001 [-0.008, 0.006] | +0.106 [+0.088, +0.124] | +0.196 [+0.164, +0.230] | -0.114 [-0.125, -0.102] | -0.410 [-0.438, -0.378] |
| 100 ms | 0.583 [0.568, 0.599] | 0.127 [0.106, 0.150] | 0.498 [0.494, 0.502] | 0.000 [-0.007, 0.007] | +0.090 [+0.072, +0.109] | +0.137 [+0.115, +0.160] | -0.129 [-0.139, -0.118] | -0.465 [-0.502, -0.425] |

**5 s**

| delay | hit rate [95% CI] | slope [95% CI] | placebo hit rate | placebo slope | hit-rate edge [95% CI] | slope edge [95% CI] | hit(d) − hit(0) [95% CI] | slope(d) − slope(0) [95% CI] |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 0.642 [0.620, 0.661] | 0.694 [0.623, 0.765] | 0.498 [0.496, 0.500] | 0.009 [-0.007, 0.023] | +0.148 [+0.124, +0.169] | +0.755 [+0.692, +0.821] |  |  |
| 1 ms | 0.587 [0.572, 0.600] | 0.371 [0.315, 0.430] | 0.498 [0.495, 0.501] | 0.009 [-0.007, 0.023] | +0.092 [+0.077, +0.108] | +0.394 [+0.339, +0.453] | -0.055 [-0.063, -0.046] | -0.323 [-0.344, -0.301] |
| 10 ms | 0.572 [0.559, 0.584] | 0.284 [0.240, 0.333] | 0.499 [0.495, 0.502] | 0.010 [-0.005, 0.024] | +0.077 [+0.062, +0.091] | +0.295 [+0.250, +0.342] | -0.070 [-0.079, -0.059] | -0.410 [-0.439, -0.378] |
| 100 ms | 0.563 [0.550, 0.575] | 0.225 [0.192, 0.263] | 0.499 [0.496, 0.502] | 0.011 [-0.004, 0.024] | +0.067 [+0.053, +0.082] | +0.232 [+0.197, +0.270] | -0.079 [-0.088, -0.068] | -0.468 [-0.507, -0.427] |

#### small-tick

197 stock-days of 33 stocks, 25,465,572 decision points. Median time from a decision point to the next mid change: 0.142 [0.087, 0.210] s (mean of the stock-days' medians).

**next mid change**

| delay | hit rate [95% CI] | slope [95% CI] | placebo hit rate | placebo slope | hit-rate edge [95% CI] | slope edge [95% CI] | hit(d) − hit(0) [95% CI] | slope(d) − slope(0) [95% CI] |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 0.595 [0.587, 0.602] | 0.104 [0.088, 0.121] | 0.500 [0.498, 0.501] | -0.001 [-0.002, 0.001] | +0.096 [+0.088, +0.104] | +0.121 [+0.104, +0.140] |  |  |
| 1 ms | 0.548 [0.545, 0.551] | 0.060 [0.049, 0.072] | 0.500 [0.499, 0.502] | -0.000 [-0.002, 0.001] | +0.049 [+0.044, +0.052] | +0.068 [+0.058, +0.080] | -0.047 [-0.052, -0.041] | -0.044 [-0.053, -0.036] |
| 10 ms | 0.536 [0.533, 0.538] | 0.048 [0.039, 0.059] | 0.501 [0.500, 0.502] | -0.000 [-0.004, 0.003] | +0.035 [+0.032, +0.038] | +0.055 [+0.046, +0.067] | -0.059 [-0.066, -0.052] | -0.056 [-0.067, -0.046] |
| 100 ms | 0.527 [0.524, 0.530] | 0.033 [0.024, 0.045] | 0.501 [0.500, 0.503] | 0.000 [-0.004, 0.004] | +0.026 [+0.023, +0.029] | +0.041 [+0.031, +0.054] | -0.068 [-0.075, -0.061] | -0.070 [-0.084, -0.058] |

**1 s**

| delay | hit rate [95% CI] | slope [95% CI] | placebo hit rate | placebo slope | hit-rate edge [95% CI] | slope edge [95% CI] | hit(d) − hit(0) [95% CI] | slope(d) − slope(0) [95% CI] |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 0.594 [0.584, 0.605] | 0.144 [0.126, 0.164] | 0.498 [0.496, 0.500] | -0.001 [-0.005, 0.002] | +0.098 [+0.086, +0.109] | +0.164 [+0.145, +0.185] |  |  |
| 1 ms | 0.547 [0.542, 0.552] | 0.074 [0.062, 0.086] | 0.499 [0.497, 0.500] | 0.000 [-0.003, 0.004] | +0.050 [+0.044, +0.055] | +0.079 [+0.069, +0.089] | -0.047 [-0.053, -0.041] | -0.070 [-0.081, -0.060] |
| 10 ms | 0.536 [0.532, 0.540] | 0.054 [0.045, 0.065] | 0.500 [0.499, 0.501] | -0.000 [-0.003, 0.003] | +0.037 [+0.033, +0.041] | +0.058 [+0.050, +0.065] | -0.058 [-0.067, -0.050] | -0.090 [-0.105, -0.077] |
| 100 ms | 0.528 [0.524, 0.532] | 0.034 [0.027, 0.040] | 0.501 [0.499, 0.502] | -0.001 [-0.004, 0.003] | +0.028 [+0.024, +0.032] | +0.039 [+0.032, +0.045] | -0.066 [-0.074, -0.058] | -0.110 [-0.128, -0.095] |

**5 s**

| delay | hit rate [95% CI] | slope [95% CI] | placebo hit rate | placebo slope | hit-rate edge [95% CI] | slope edge [95% CI] | hit(d) − hit(0) [95% CI] | slope(d) − slope(0) [95% CI] |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 0.559 [0.551, 0.567] | 0.182 [0.158, 0.209] | 0.499 [0.496, 0.501] | 0.004 [-0.008, 0.016] | +0.061 [+0.053, +0.069] | +0.194 [+0.176, +0.214] |  |  |
| 1 ms | 0.532 [0.528, 0.537] | 0.112 [0.093, 0.131] | 0.499 [0.497, 0.501] | 0.006 [-0.006, 0.018] | +0.034 [+0.029, +0.038] | +0.109 [+0.098, +0.121] | -0.027 [-0.031, -0.022] | -0.070 [-0.081, -0.060] |
| 10 ms | 0.526 [0.523, 0.529] | 0.090 [0.075, 0.106] | 0.500 [0.497, 0.502] | 0.005 [-0.006, 0.018] | +0.026 [+0.023, +0.030] | +0.087 [+0.077, +0.098] | -0.033 [-0.038, -0.028] | -0.091 [-0.107, -0.078] |
| 100 ms | 0.521 [0.518, 0.525] | 0.069 [0.055, 0.083] | 0.500 [0.498, 0.503] | 0.005 [-0.007, 0.017] | +0.021 [+0.018, +0.025] | +0.067 [+0.055, +0.079] | -0.038 [-0.043, -0.032] | -0.113 [-0.131, -0.097] |

#### all but the stress case

381 stock-days of 49 stocks, 111,906,661 decision points. Median time from a decision point to the next mid change: 1.707 [0.762, 3.091] s (mean of the stock-days' medians).

**next mid change**

| delay | hit rate [95% CI] | slope [95% CI] | placebo hit rate | placebo slope | hit-rate edge [95% CI] | slope edge [95% CI] | hit(d) − hit(0) [95% CI] | slope(d) − slope(0) [95% CI] |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 0.620 [0.612, 0.629] | 0.293 [0.238, 0.349] | 0.501 [0.500, 0.502] | 0.001 [-0.002, 0.003] | +0.121 [+0.112, +0.130] | +0.330 [+0.270, +0.390] |  |  |
| 1 ms | 0.566 [0.560, 0.571] | 0.158 [0.127, 0.190] | 0.501 [0.500, 0.502] | 0.001 [-0.002, 0.003] | +0.066 [+0.060, +0.072] | +0.177 [+0.145, +0.211] | -0.055 [-0.059, -0.050] | -0.135 [-0.162, -0.110] |
| 10 ms | 0.550 [0.546, 0.555] | 0.121 [0.097, 0.146] | 0.502 [0.501, 0.503] | 0.001 [-0.002, 0.004] | +0.049 [+0.044, +0.054] | +0.136 [+0.110, +0.162] | -0.070 [-0.076, -0.064] | -0.172 [-0.206, -0.140] |
| 100 ms | 0.540 [0.535, 0.545] | 0.095 [0.074, 0.117] | 0.502 [0.501, 0.503] | 0.001 [-0.002, 0.004] | +0.038 [+0.034, +0.043] | +0.109 [+0.086, +0.132] | -0.080 [-0.087, -0.074] | -0.199 [-0.237, -0.162] |

**1 s**

| delay | hit rate [95% CI] | slope [95% CI] | placebo hit rate | placebo slope | hit-rate edge [95% CI] | slope edge [95% CI] | hit(d) − hit(0) [95% CI] | slope(d) − slope(0) [95% CI] |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 0.651 [0.632, 0.672] | 0.360 [0.296, 0.427] | 0.498 [0.496, 0.499] | -0.001 [-0.006, 0.003] | +0.157 [+0.137, +0.179] | +0.401 [+0.333, +0.470] |  |  |
| 1 ms | 0.585 [0.572, 0.599] | 0.168 [0.137, 0.204] | 0.498 [0.496, 0.500] | -0.001 [-0.005, 0.003] | +0.090 [+0.076, +0.105] | +0.183 [+0.152, +0.219] | -0.066 [-0.074, -0.058] | -0.192 [-0.227, -0.157] |
| 10 ms | 0.566 [0.555, 0.578] | 0.116 [0.094, 0.141] | 0.499 [0.496, 0.501] | -0.001 [-0.005, 0.003] | +0.070 [+0.058, +0.083] | +0.125 [+0.103, +0.150] | -0.085 [-0.096, -0.075] | -0.244 [-0.290, -0.198] |
| 100 ms | 0.555 [0.545, 0.566] | 0.079 [0.063, 0.095] | 0.499 [0.497, 0.502] | -0.000 [-0.004, 0.004] | +0.058 [+0.047, +0.071] | +0.086 [+0.071, +0.103] | -0.096 [-0.108, -0.086] | -0.282 [-0.333, -0.231] |

**5 s**

| delay | hit rate [95% CI] | slope [95% CI] | placebo hit rate | placebo slope | hit-rate edge [95% CI] | slope edge [95% CI] | hit(d) − hit(0) [95% CI] | slope(d) − slope(0) [95% CI] |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 0.599 [0.584, 0.615] | 0.429 [0.356, 0.506] | 0.498 [0.497, 0.500] | 0.006 [-0.004, 0.016] | +0.103 [+0.088, +0.120] | +0.465 [+0.388, +0.546] |  |  |
| 1 ms | 0.559 [0.549, 0.569] | 0.237 [0.195, 0.284] | 0.499 [0.497, 0.501] | 0.007 [-0.003, 0.017] | +0.062 [+0.052, +0.073] | +0.247 [+0.205, +0.294] | -0.040 [-0.047, -0.034] | -0.192 [-0.228, -0.157] |
| 10 ms | 0.548 [0.540, 0.557] | 0.184 [0.151, 0.220] | 0.499 [0.497, 0.501] | 0.008 [-0.003, 0.017] | +0.051 [+0.042, +0.061] | +0.188 [+0.156, +0.223] | -0.051 [-0.059, -0.043] | -0.245 [-0.291, -0.200] |
| 100 ms | 0.541 [0.534, 0.550] | 0.144 [0.118, 0.173] | 0.500 [0.497, 0.502] | 0.008 [-0.002, 0.017] | +0.043 [+0.035, +0.053] | +0.147 [+0.121, +0.176] | -0.057 [-0.066, -0.050] | -0.285 [-0.336, -0.234] |

#### stress case (BYND)

6 stock-days of 1 stocks, 318,564 decision points. Median time from a decision point to the next mid change: 0.018 s (mean of the stock-days' medians).

**next mid change**

| delay | hit rate [95% CI] | slope [95% CI] | placebo hit rate | placebo slope | hit-rate edge [95% CI] | slope edge [95% CI] | hit(d) − hit(0) [95% CI] | slope(d) − slope(0) [95% CI] |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 0.560 | 0.039 | 0.499 | -0.000 | +0.062 | +0.033 |  |  |
| 1 ms | 0.538 | 0.025 | 0.499 | -0.002 | +0.039 | +0.024 | -0.022 | -0.013 |
| 10 ms | 0.533 | 0.028 | 0.501 | -0.005 | +0.032 | +0.031 | -0.027 | -0.011 |
| 100 ms | 0.520 | 0.016 | 0.501 | -0.000 | +0.019 | +0.013 | -0.040 | -0.022 |

**1 s**

| delay | hit rate [95% CI] | slope [95% CI] | placebo hit rate | placebo slope | hit-rate edge [95% CI] | slope edge [95% CI] | hit(d) − hit(0) [95% CI] | slope(d) − slope(0) [95% CI] |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 0.565 | 0.098 | 0.506 | -0.009 | +0.063 | +0.070 |  |  |
| 1 ms | 0.541 | 0.072 | 0.510 | -0.008 | +0.036 | +0.044 | -0.023 | -0.026 |
| 10 ms | 0.536 | 0.062 | 0.513 | -0.009 | +0.027 | +0.041 | -0.029 | -0.035 |
| 100 ms | 0.521 | 0.040 | 0.512 | -0.008 | +0.014 | +0.023 | -0.044 | -0.058 |

**5 s**

| delay | hit rate [95% CI] | slope [95% CI] | placebo hit rate | placebo slope | hit-rate edge [95% CI] | slope edge [95% CI] | hit(d) − hit(0) [95% CI] | slope(d) − slope(0) [95% CI] |
|---|---|---|---|---|---|---|---|---|
| 0 ms | 0.540 | 0.124 | 0.493 | -0.043 | +0.050 | +0.119 |  |  |
| 1 ms | 0.528 | 0.099 | 0.493 | -0.044 | +0.037 | +0.095 | -0.012 | -0.025 |
| 10 ms | 0.524 | 0.090 | 0.495 | -0.044 | +0.031 | +0.091 | -0.017 | -0.034 |
| 100 ms | 0.517 | 0.068 | 0.493 | -0.043 | +0.027 | +0.077 | -0.023 | -0.056 |

Full tables: `outputs/signal_delay/summary.md`.
<!-- /AUTO:signal_delay -->

**Reading (the rule fixed in docs/02; descriptive):**
- **Still predicts:** in every group, for every target and every delay up
  to 100 ms, the hit-rate edge's interval lies above 0.
- **The delay costs predictive power:** at every delay, the interval of
  hit(d) − hit(0) lies below 0. This holds in every group and for every
  target, so the pattern is not a few cells crossing by chance.
- **Most of the loss comes in the first millisecond:** for every group
  and target, most of the loss seen at 100 ms has already happened at 1 ms.
  The edge keeps shrinking from 1 to 100 ms, but slowly.
- **Small-tick stocks lose more:** they keep a smaller share of their edge
  than large-tick stocks. Their mid changes far more often: the median
  wait for the next change is a fraction of a second there, against
  seconds on large-tick stocks.
- **Why, in part (reported only, not part of the reading):** in a
  sizeable share of decision points the mid had already moved within the
  delay. That share is larger on small-tick stocks and grows with the
  delay.
- **The stress case (BYND)** shows the same pattern, without intervals.

So the signal's edge is real, but much of it lives in the first
millisecond after the book changes. The Stage 5 skew used the signal with
zero latency and still did not improve the fills. Any real latency leaves
it a weaker signal to act on. No strategy, quoting rule or parameter
changes on this result, and the engine's default latency stays zero.

## Stage 6: walk-forward (parameters fixed in advance from an earlier day)

The question: does the Stage 3 result depend on calibrating on the day
itself? Each test stock-day is run with the parameters calibrated on the
previous sample day, unchanged, next to its in-sample headline. The spec was
written into docs/02 and committed before any Stage 6 run: the runs, the
fallback for a missing previous day, the comparisons and the reading.
Nothing is chosen by PnL. Our train and test days are 12 to 125 days apart,
so this tests whether parameters fitted in one month's market carry over to
a different month's, not day-to-day persistence.

<!-- AUTO:stage6_universe -->
Pre-registered in docs/02 before any Stage 6 run (`scripts/robustness/walk_forward.py`). Each test stock-day runs with the calibrated parameters of the previous sample day (sigma, gamma, kappa, A, tau; read from that day's universe record), unchanged; without one, the median of its earlier days (listed). Sizing comes from the test day's opening mid. Nothing is chosen by PnL. **The train and test days are 12 to 125 days apart**, so this tests whether parameters fitted in one month's market carry over to another's. Means over stock-days with 95% cluster-bootstrap intervals over stocks; per stock-day, 'lower / higher' counts its paired block-bootstrap interval excluding 0 that way.

**Reading, fixed before it ran (all but the stress case):** out-of-sample calibration **changes** the Stage 3 result: out-of-sample − in-sample is higher for adverse selection / effective half-spread. Measured, not gated.

**Per test day**

| test day | train day | gap (days) | stock-days run (median fallback) | skipped | conclusion holds: in-sample → out-of-sample | realized (bps): in → out | adverse / effective: in → out | net PnL (bps): in → out | fills in → out |
|---|---|---|---|---|---|---|---|---|---|
| 2019-03-27 | 2019-01-30 | 56 | 47 (0) | 1 | 45 / 47 → 46 / 47 | -1.32 → -1.41 | 1.69 → 1.72 | -1.49 → -1.57 | 128,126 → 132,112 |
| 2019-07-30 | 2019-03-27 | 125 | 48 (0) | 2 | 48 / 48 → 45 / 48 | -1.94 → -1.90 | 1.97 → 1.93 | -2.05 → -2.22 | 155,239 → 129,461 |
| 2019-08-30 | 2019-07-30 | 31 | 48 (0) | 0 | 48 / 48 → 46 / 48 | -1.63 → -1.92 | 1.72 → 1.85 | -1.54 → -1.93 | 111,603 → 131,613 |
| 2019-10-18 | 2019-08-30 | 49 | 47 (0) | 0 | 46 / 47 → 46 / 47 | -1.84 → -1.71 | 1.74 → 1.74 | -1.80 → -1.68 | 109,566 → 110,178 |
| 2019-10-30 | 2019-10-18 | 12 | 48 (1) | 0 | 45 / 48 → 45 / 48 | -1.95 → -1.79 | 1.85 → 1.89 | -1.77 → -1.88 | 116,742 → 127,170 |
| 2019-12-30 | 2019-10-30 | 61 | 47 (0) | 0 | 47 / 47 → 45 / 47 | -1.66 → -1.75 | 1.89 → 1.87 | -1.29 → -1.10 | 82,420 → 86,854 |
| 2020-01-30 | 2019-12-30 | 31 | 47 (0) | 0 | 47 / 47 → 47 / 47 | -1.74 → -1.58 | 1.79 → 1.90 | -1.68 → -1.46 | 131,613 → 189,274 |

(Per-day means are plain means over the day's stock-days, stress case apart.)

**Out-of-sample − in-sample on the same test day** (the primary comparison)

| group | run | stock-days (stocks) | fills in → out | Δ realized half-spread (bps of price) | Δ adverse selection / effective half-spread | Δ net PnL (bps of traded notional) | adverse sel. lower / higher | realized lower / higher | net PnL lower / higher | conclusion holds in → out |
|---|---|---|---|---|---|---|---|---|---|---|
| large-tick | out-of-sample (previous day) | 161 (31) | 603,054 → 567,901 | -0.067 [-0.190, +0.027] | -0.001 [-0.032, +0.033] | -0.130 [-0.324, +0.035] | 0 / 7 | 2 / 0 | 1 / 12 | 161 / 161 → 155 / 161 |
| large-tick | out-of-sample (median of earlier days) | 161 (31) | 603,054 → 471,487 | -0.074 [-0.212, +0.060] | +0.009 [-0.020, +0.041] | -0.770 [-2.636, +0.095] | 2 / 13 | 6 / 2 | 2 / 62 | 161 / 161 → 157 / 161 |
| small-tick | out-of-sample (previous day) | 171 (33) | 232,255 → 338,761 | +0.067 [-0.052, +0.197] | +0.074 [+0.041, +0.107] | +0.063 [-0.100, +0.211] | 49 / 13 | 5 / 4 | 60 / 27 | 165 / 171 → 165 / 171 |
| small-tick | out-of-sample (median of earlier days) | 171 (33) | 232,255 → 359,572 | +0.073 [-0.014, +0.170] | +0.096 [+0.052, +0.143] | +0.031 [-0.129, +0.190] | 43 / 9 | 5 / 6 | 65 / 27 | 165 / 171 → 165 / 171 |
| all but the stress case | out-of-sample (previous day) | 332 (49) | 835,309 → 906,662 | +0.002 [-0.063, +0.067] | +0.038 [+0.013, +0.064] | -0.031 [-0.137, +0.068] | 49 / 20 | 7 / 4 | 61 / 39 | 326 / 332 → 320 / 332 |
| all but the stress case | out-of-sample (median of earlier days) | 332 (49) | 835,309 → 831,059 | +0.002 [-0.064, +0.072] | +0.054 [+0.025, +0.083] | -0.358 [-1.161, +0.079] | 45 / 22 | 11 / 8 | 67 / 89 | 326 / 332 → 322 / 332 |
| stress case (BYND) | out-of-sample (previous day) | 5 (1) | 8,052 → 6,851 | -0.407 [n/a, n/a] | +0.130 [n/a, n/a] | -0.912 [n/a, n/a] | 0 / 2 | 0 / 0 | 1 / 4 | 5 / 5 → 5 / 5 |
| stress case (BYND) | out-of-sample (median of earlier days) | 5 (1) | 8,052 → 2,438 | +1.074 [n/a, n/a] | -0.378 [n/a, n/a] | +1.628 [n/a, n/a] | 0 / 2 | 0 / 1 | 0 / 5 | 5 / 5 → 5 / 5 |

**Train − test gap** (reported only: the train day's in-sample headline minus the test day's out-of-sample run; it mixes the parameters' staleness with the change in market between the two days; previous-day stock-days only)

| group | realized half-spread (bps of price) | adverse selection / effective half-spread | net PnL (bps of traded notional) |
|---|---|---|---|
| large-tick | +0.006 [-0.134, +0.138] | +0.010 [-0.044, +0.056] | +0.058 [-0.147, +0.299] |
| small-tick | +0.043 [-0.221, +0.278] | -0.073 [-0.141, -0.009] | +0.042 [-0.226, +0.284] |
| all but the stress case | +0.025 [-0.112, +0.144] | -0.033 [-0.071, +0.005] | +0.050 [-0.129, +0.236] |
| stress case (BYND) | -0.171 [n/a, n/a] | -0.082 [n/a, n/a] | +0.325 [n/a, n/a] |

**Parameter stability** (the test day's own calibration / the previous day's, per stock; 'outside' = a move of more than 2× either way. gamma moves with the price level through the cap in shares.)

| group | parameter | pairs | median ratio | outside [0.5, 2] |
|---|---|---|---|---|
| large-tick | target half-spread h | 161 | 1.000 | 3 |
| large-tick | sigma | 161 | 0.933 | 24 |
| large-tick | tau | 161 | 1.034 | 47 |
| large-tick | gamma | 161 | 1.005 | 29 |
| large-tick | kappa | 161 | 1.000 | 7 |
| small-tick | target half-spread h | 170 | 1.000 | 7 |
| small-tick | sigma | 170 | 1.110 | 33 |
| small-tick | tau | 170 | 1.080 | 63 |
| small-tick | gamma | 170 | 0.941 | 34 |
| small-tick | kappa | 170 | 1.000 | 11 |
| all but the stress case | target half-spread h | 331 | 1.000 | 10 |
| all but the stress case | sigma | 331 | 0.991 | 57 |
| all but the stress case | tau | 331 | 1.052 | 110 |
| all but the stress case | gamma | 331 | 0.972 | 63 |
| all but the stress case | kappa | 331 | 1.000 | 18 |
| stress case (BYND) | target half-spread h | 5 | 0.640 | 1 |
| stress case (BYND) | sigma | 5 | 0.851 | 3 |
| stress case (BYND) | tau | 5 | 1.171 | 4 |
| stress case (BYND) | gamma | 5 | 1.176 | 0 |
| stress case (BYND) | kappa | 5 | 1.562 | 0 |

**Listed stock-days** (no saved calibration on the previous sample day)

| test day | stock | what | reason |
|---|---|---|---|
| 2019-03-27 | VXX | skipped | no saved calibration on any earlier day (previous day 2019-01-30: excluded: VXXB (the same note) not checked: the raw file was deleted before the mapping decision and no stock-directory scan of this day exists; not re-downloaded (the run: skipped: conversion wrote no files (is the symbol in this ITCH file?))) |
| 2019-07-30 | LK | skipped | no saved calibration on any earlier day (previous day 2019-03-27: skipped: conversion wrote no files (is the symbol in this ITCH file?)) |
| 2019-07-30 | BYND | skipped | no saved calibration on any earlier day (previous day 2019-03-27: skipped: conversion wrote no files (is the symbol in this ITCH file?)) |
| 2019-10-30 | BERY | median of 2019-01-30, 2019-03-27, 2019-07-30, 2019-08-30 | previous day 2019-10-18: worker error: ValueError: only 4 intervals of 5264.08 in the data; need 10 |
<!-- /AUTO:stage6_universe -->

**What it says.** By the reading fixed before the run, out-of-sample
calibration **changes** the Stage 3 result in one of its two measures,
against the maker. On the 332 non-stress stock-days (7 test days, 49
stocks), out-of-sample − in-sample is:

- adverse selection / effective half-spread: +0.038 [+0.013, +0.064],
  higher out of sample, about 2% of its level of 1.81;
- the realized half-spread: +0.002 bps [−0.063, +0.067], no change.

Net PnL per traded notional does not move: −0.031 bps [−0.137, +0.068]. The
Stage 3 conclusion holds on 320 of 332 stock-days out of sample, against
326 of 332 in sample. Calibrating on an earlier day does not rescue the
maker. Its fills are slightly more adversely selected, not less.

**How the reading changed with the last test day.**
- On the first six test days (2019-03-27 to 2019-12-30), the
  adverse-selection interval just included 0: +0.025 [−0.001, +0.052]
  (computed then, before the VXXB mapping).
  This report first read that as "does not depend on calibrating on the
  day itself".
- 2020-01-30 is the seventh test day, declared in docs/02 before any of its
  results. On it, the previous day's parameters take 44% more fills
  (131,613 → 189,274) and raise adverse / effective from 1.79 to 1.90.
- With it included, the interval excludes 0. The rule and the days are as
  fixed in advance, so the reading is the seven-day one.

Three things qualify it, and none was chosen after the fact:

- **The effect is small.** +0.038 of the effective half-spread, with the
  realized half-spread and net PnL unchanged.
- **The two tick groups differ.**
  - On large-tick stocks nothing moves: adverse / effective −0.001
    [−0.032, +0.033], with slightly fewer fills (603k → 568k).
  - On small-tick stocks, the previous day's parameters raise adverse /
    effective by +0.074 [+0.041, +0.107], about 4% of its level, with more
    fills (232k → 339k). Their net PnL per notional is unchanged: +0.063
    [−0.100, +0.211].
  - A plausible reading, not tested here: a large-tick stock's median spread
    is one tick on both days, so the quotes sit at the touch either way. A
    small-tick stock's quote width follows the train day's median spread.
- **The expanding variant** (the median of all earlier days, reported only)
  raises adverse / effective by +0.054 [+0.025, +0.083].
  - On large-tick stocks it takes far fewer fills (603k → 471k).
  - So their dollar net PnL is significantly higher on 62 of 161 stock-days
    (lower on 2): fewer losing fills.
  - Their PnL per traded notional is lower: −0.77 bps [−2.64, +0.10].

**Parameter stability.** The quoted half-spread `h` is the stable
parameter: its median ratio between the two days is 1.000, and 10 of 331
pairs move by more than 2×. The holding time `tau` moves the most (110 of
331 pairs by more than 2×), then gamma (63) and sigma (57). Under
calibration, sigma and tau cancel out of the posted quotes, which is why
their drift matters little here.

**What was not run.** Three stock-days had no saved calibration on any
earlier day:
- BYND and LK on 2019-07-30: both listed in May 2019;
- VXX on 2019-03-27 (run as VXXB): it is not checked on 2019-01-30, whose
  raw file was deleted before the mapping decision.

BERY on 2019-10-30 took the median of its earlier days, because its
2019-10-18 run failed calibration (too few intervals at its holding time).

## Stage 7: the unwind cost (an accounting option; the headline stays linear)

The headline charges a flat 1 bp to unwind the inventory left at the close.
Stage 7 charges that inventory under two standard impact models instead: a
square-root law and a propagator fitted on the day's own trades. Both also
pay the half-spread for crossing. It changes no quote and no fill, so the
Stage 3 conclusion cannot change; only net PnL can. The spec and the reading
were written into docs/02 and committed before any Stage 7 run.

<!-- AUTO:stage7_universe -->
Pre-registered in docs/02 (`scripts/robustness/unwind.py`). Accounting only: the final inventory |q_T| of each headline run is charged a square-root-law cost (Y = 0.5, 1, 2) or a propagator cost (fitted on the day's trades, unwind at 10% participation) instead of the flat 1 bp; both models also pay the half-spread for crossing. Fills, the Harris split and the Stage 3 conclusion are the headline's by construction. Δ net PnL per traded notional = model − linear, in bps (negative: the model costs more); means over stock-days with 95% cluster-bootstrap intervals over stocks. 'Sign flips' counts stock-days whose net PnL changes sign.

The record's linear charge equals |q_T| × mid_T × 1 bp on 387 of 387 stock-days; the propagator is fitted on 387 of 387 (too few trades otherwise).

| group | stock-days (stocks) | median final inventory ($) | median share of the day's volume | Δ net, square-root law, Y = 1 (primary) (bps) | Δ net, square-root law, Y = 0.5 (bps) | Δ net, square-root law, Y = 2 (bps) | Δ net, propagator (bps) | sign flips (Y = 1 / propagator) |
|---|---|---|---|---|---|---|---|---|
| large-tick | 184 (31) | 7,532 | 7.71e-05 | -0.026 [-0.063, -0.004] | -0.017 [-0.043, -0.003] | -0.042 [-0.103, -0.007] | -0.041 [-0.107, -0.005] | 0 / 0 |
| small-tick | 197 (33) | 11,172 | 9.61e-05 | -0.032 [-0.069, -0.009] | -0.021 [-0.043, -0.006] | -0.055 [-0.120, -0.015] | -0.027 [-0.058, -0.006] | 0 / 0 |
| all but the stress case | 381 (49) | 8,808 | 8.83e-05 | -0.029 [-0.055, -0.011] | -0.019 [-0.036, -0.007] | -0.049 [-0.092, -0.018] | -0.034 [-0.070, -0.010] | 0 / 0 |
| stress case (BYND) | 6 (1) | 12,012 | 5.22e-05 | -0.008 [n/a, n/a] | -0.006 [n/a, n/a] | -0.011 [n/a, n/a] | -0.005 [n/a, n/a] | 0 / 0 |

**Reading, fixed before it ran (all but the stress case):** an unwind model matters for net PnL only if its Δ net PnL per traded notional has an interval excluding 0. square-root law, Y = 1 (primary): matters (lowers net PnL); square-root law, Y = 0.5: matters (lowers net PnL); square-root law, Y = 2: matters (lowers net PnL); propagator: matters (lowers net PnL). The Stage 3 conclusion is unaffected by construction.
<!-- /AUTO:stage7_universe -->

**What it says.** By the rule fixed before the run, every unwind model
**matters**: each lowers net PnL per traded notional, with an interval
excluding 0. The effect is small:

- The primary square-root law (Y = 1) changes net PnL by −0.029 bps
  [−0.055, −0.011] on the 381 non-stress stock-days. That is about 2% of the
  headline's net PnL of −1.69 bps.
- The propagator gives −0.034 bps [−0.070, −0.010]; Y = 2 gives −0.049.

It is small because the maker ends the day nearly flat. The median final
inventory is $8,808, about 0.009% of the stock's volume that day, so the
impact of unwinding it is a few dollars against a day's PnL in the
thousands. The largest charge was $174, for MYL on 2019-07-30 (3,405
shares, 0.1% of its volume); the flat 1 bp charged it $7.

No stock-day's net PnL changes sign under the primary model or the
propagator. Under Y = 2, two small winning days turn negative: GRUB on
2019-10-18 and BERY on 2019-10-30.

The fitted kernels look as long-memory order flow predicts. On 2019-07-30,
AAPL's and MSFT's G start near half a cent per trade at lag 1 and decay
slowly over hundreds of trades. They are plotted by `unwind.plot_kernels`
(`outputs/robustness/unwind/propagator_2019-07-30.png`, generated, not
committed).

**Why the headline stays linear.** The spec fixed this before the run: Stage
7 is an option, and the flat 1 bp stays the headline charge. The square-root
law makes the headline's net PnL slightly worse, not better. Every number
above is beside the headline, not in it.

## The Avellaneda–Stoikov paper checks (AS-1 to AS-3)

Three checks taken from the paper itself. Each was written into docs/02 and
committed before it ran; none changes the headline.
- **AS-1** runs our engine in the paper's own simulated world.
- **AS-2** compares our closed-form quotes with the exact solution
  when inventory is capped.
- **AS-3** compares our infinite-horizon mode with a finite horizon of one
  session.

### AS-1: our engine in the paper's own world

<!-- AUTO:as1_paper -->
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

The final-inventory distributions: `outputs/robustness/as_paper/summary.md`.
<!-- /AUTO:as1_paper -->

**What it says.** In the paper's world, our engine reproduces the paper:
every row of its Tables 1–3 matches by the rule fixed before the run. The
paper's point holds too. At γ = 0.1 the inventory strategy gives up a
little mean profit against the symmetric one (64.6 against 68.2) for half
the standard deviation (6.5 against 13.2).

The one visible gap is the γ = 1 spread, 3.04 against the paper's 3.02.
Our quotes read the clock of the last step seen, so T − t averages about
one step longer than the paper's. That adds about γσ²·dt = 0.02 to the
spread. The gap is inside the match rule.

**Which of the paper's assumptions fail on real data.** In the paper's
world a maker earns the spread: about 65 on about 97 one-share fills at a
1.49 spread. On real data it does not. Each row of the table below is an
assumption of the paper's world, beside what the headline runs measure.

<!-- AUTO:as1_real -->
Pre-registered in docs/02 (AS-1, 'Then'). Each row is an assumption of the Avellaneda–Stoikov paper's simulated world, beside what the headline runs find (queue model, order mode). Rows marked 'mean' are means over stock-days with 95% cluster-bootstrap intervals over stocks; the others are medians over stock-days [10th, 90th percentile]. Nothing here is a test; it describes the gap.

| paper's assumption | measured on real data | large-tick | small-tick | all but the stress case | stress case (BYND) |
|---|---|---|---|---|---|
| fills independent of the next price move (adverse selection 0) | adverse selection / effective half-spread, queue model (mean) | +1.70 [+1.65, +1.75] | +1.91 [+1.81, +2.01] | +1.81 [+1.74, +1.87] | +1.75 [n/a, n/a] |
| fills independent of the next price move (adverse selection 0) | realized half-spread, bps of price, queue model (mean) | -1.46 [-2.17, -0.93] | -1.96 [-2.53, -1.46] | -1.72 [-2.15, -1.34] | -3.48 [n/a, n/a] |
| fills independent of the next price move (adverse selection 0) | adverse selection / effective half-spread, IntensityFill (flow-blind, as the paper) | +0.00 [-0.02, +0.02] | +0.00 [-0.02, +0.02] | +0.00 [-0.02, +0.02] | +0.00 [-0.01, +0.01] |
| fill probability depends only on the distance from the mid | our fills per market order reaching the touch, queue model | 0.230 [0.161, 0.290] | 0.078 [0.052, 0.117] | 0.127 [0.059, 0.270] | 0.095 [0.074, 0.114] |
| fill probability depends only on the distance from the mid | the same, IntensityFill | 0.645 [0.600, 0.674] | 0.859 [0.719, 1.006] | 0.712 [0.614, 0.972] | 0.990 [0.949, 1.009] |
| fill probability depends only on the distance from the mid | queue model ÷ IntensityFill | 0.36 [0.25, 0.45] | 0.09 [0.06, 0.15] | 0.18 [0.07, 0.42] | 0.10 [0.08, 0.11] |
| continuous prices | share of time the spread is one tick | 0.83 [0.64, 0.92] | 0.16 [0.01, 0.42] | 0.47 [0.04, 0.91] | 0.02 [0.01, 0.06] |
| continuous prices | large-tick stock-days (median spread one tick: the quote sits at the touch) | 184 of 184 | 0 of 197 | 184 of 381 | 0 of 6 |
| one share per fill | quote size, shares ($20,000 at the open) | 497 [124, 1,930] | 184 [69, 433] | 299 [91, 1,002] | 174 [113, 250] |
| one share per fill | mean fill as a share of the quote size (partial fills) | 0.22 [0.08, 0.58] | 0.34 [0.16, 0.58] | 0.27 [0.11, 0.58] | 0.34 [0.29, 0.41] |
| constant sigma (a Brownian mid) | sigma per √s at 1 s ÷ at 30 min (volatility signature) | 1.08 [0.77, 1.56] | 1.04 [0.74, 1.60] | 1.06 [0.77, 1.58] | 0.88 [0.69, 1.24] |
| constant sigma (a Brownian mid) | 30 min intervals in a day (the 30 min sigma's relative sampling error is about 1/√(2n)) | 12 [12, 12] | 12 [12, 12] | 12 [12, 12] | 12 [12, 12] |
| constant sigma (a Brownian mid) | sigma, this day ÷ the previous sample day (Stage 6 pairs) | 0.93 [0.50, 1.79] | 1.11 [0.63, 2.18] | 0.99 [0.56, 1.95] | 0.85 [0.34, 2.09] |
<!-- /AUTO:as1_real -->

- **Fills independent of the next price move.** This is the assumption
  that decides the result.
  - In the paper, a fill tells you nothing about where the price goes
    next, so adverse selection is 0 by construction.
  - On real prices, the paper's own fill rule gives the same answer.
    IntensityFill fills on distance alone, as the paper does, and its
    adverse selection is about 0.
  - With true queue position it is 1.81 times the effective
    half-spread, so the realized half-spread is −1.72 bps. A queue fill
    comes only after the flow has cleared the queue ahead of us, and
    those are the fills the price then moves against.
- **Fill probability depends only on the distance.** The queue model takes
  0.13 of the market orders that reach our touch; IntensityFill takes
  0.71. The median ratio is 0.18: 0.36 on large-tick stocks and 0.09 on
  small-tick ones.
- **Continuous prices.** On large-tick stocks the spread is one tick 82%
  of the time (median). There, a quote can only sit at the touch, half a
  tick from the mid, whatever the formula says. The formula's spread is
  not something the maker can set.
- **One share per fill.** Our quotes are $20,000 a side, a median of 298
  shares. The mean fill is 0.27 of the quote, so most fills are partial.
- **A constant sigma.** Within the day the volatility signature is flat at
  the median: sigma per √s at 1 s is 1.06 times its value at 30 min. It
  varies across stock-days (10th to 90th percentile 0.77 to 1.59), but the
  30-min sigma rests on 12 intervals a day, so much of that spread is
  sampling error. Across days sigma does move: against the previous sample
  day, the 10th to 90th percentile of its ratio is 0.56 to 1.95. Under
  calibration sigma cancels out of the posted quotes, so this assumption
  matters less here than the first two.

### AS-2: the exact quotes with an inventory limit

The paper's quotes are an approximation. With an inventory limit, the
problem has an exact solution (Guéant, Lehalle and Fernandez-Tapia, 2013):
a matrix exponential, solved here without approximation and checked
against a brute-force integration of the HJB equation.

#### In the paper's world, with a limit of 5 shares

<!-- AUTO:as2_world -->
SYNTHETIC: the AS-1 world with |q| <= 5 shares, one share per fill, gamma = 0.1, finite horizon T = 1; 1000 seeded paths, the same for both. Exact = Guéant–Lehalle–Fernandez-Tapia (2013), solved as a matrix exponential; closed form = our ASQuoter in finite mode. Both are behind the same cap: a side is pulled at the limit.

##### Quotes: distance from the mid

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

##### Inventory

| quoter | std final q | share of steps at the limit | median / 90% / 99% of |q| over all steps | final q distribution |
|---|---|---|---|---|
| closed form | 2.56 | 0.005 | 1 / 2 / 4 | -5: 33, -4: 62, -3: 104, -2: 122, -1: 130, 0: 126, 1: 130, 2: 120, 3: 77, 4: 60, 5: 36 |
| exact | 2.21 | 0.006 | 1 / 3 / 4 | -5: 10, -4: 40, -3: 103, -2: 130, -1: 159, 0: 145, 1: 162, 2: 118, 3: 76, 4: 39, 5: 18 |

##### PnL

| quoter | mean PnL | std PnL | mean spread | fills per path |
|---|---|---|---|---|
| closed form | 64.40 | 6.49 | 1.494 | 96.7 |
| exact | 66.95 | 6.80 | 1.366 | 102.4 |
<!-- /AUTO:as2_world -->

**What it says.** The two quoters behave differently near the limit.
- **The closed form skews much harder.** At t = 0 it moves both quotes
  0.4 per share of inventory. The exact solution moves them about 0.07
  per share near q = 0, rising to 0.2 next to the limit.
- **The closed form quotes through the mid.** At t = 0, from three shares
  out, one of its distances is negative: a maker long three shares offers
  below the mid. The paper's world has no tick grid and no post-only rule,
  and its fill probability is min(1, λ·dt). So that quote fills at the
  next step with certainty. The exact quotes always stay on their own
  side.
- **The exact solution does better on both counts, on the same 1000
  paths.** It earns 66.95 against 64.40, with a smaller inventory std
  (2.21 against 2.56), more fills (102.4 against 96.7) and a tighter mean
  spread (1.366 against 1.494). Its PnL std is slightly higher (6.80
  against 6.49).

The exact quotes are the same at t = 0 and t = 0.5. Its matrix's spectral
gap is 11.6, so the quotes stay stationary until about 0.2 before T. For
most of a session, then, the exact finite-horizon solution is its ergodic
(T → ∞) limit. The basket half below uses that limit.

#### On the 13-stock basket (2019-07-30)

<!-- AUTO:as2_basket -->
**Reading (fixed in docs/02):** Net PnL per traded notional (bps): exact − closed form -0.253 [-0.710, +0.134] over 12 non-stress stocks: the exact solution does not change the result. Inventory std (share of the cap): exact − closed form +0.010 [-0.017, +0.037] over 12 non-stress stocks: the exact solution does not change the result. Otherwise our closed-form approximation is adequate for the purpose.

| stock | tick | posted quotes differ | fills (closed form / exact) | adverse / effective | net PnL, bps of notional | inventory std, share of cap |
|---|---|---|---|---|---|---|
| AMD | large-tick | 43.7% | 5,543 / 55 | 1.62 / 2.26 | -0.93 / -2.94 | 0.050 / 0.023 |
| PFE | large-tick | 43.4% | 8,748 / 2,124 | 1.44 / 0.67 | -0.82 / +0.23 | 0.061 / 0.065 |
| MU | large-tick | 53.5% | 5,463 / 216 | 1.52 / 1.55 | -0.64 / -0.77 | 0.048 / 0.013 |
| INTC | large-tick | 45.5% | 3,592 / 117 | 1.61 / 2.30 | -0.66 / -1.93 | 0.049 / 0.007 |
| AAPL | large-tick | 25.5% | 7,455 / 3,895 | 1.67 / 1.43 | -0.21 / -0.15 | 0.092 / 0.109 |
| MSFT | large-tick | 45.0% | 4,688 / 563 | 1.83 / 1.53 | -0.32 / -0.42 | 0.053 / 0.038 |
| FB | small-tick | 26.7% | 3,511 / 2,703 | 1.93 / 2.12 | -0.59 / -0.45 | 0.078 / 0.126 |
| TSLA | small-tick | 72.7% | 2,209 / 2,171 | 2.07 / 1.68 | -1.68 / -1.61 | 0.093 / 0.185 |
| NFLX | small-tick | 71.9% | 1,976 / 1,864 | 2.21 / 2.40 | -1.61 / -2.08 | 0.089 / 0.160 |
| AMZN | small-tick | 97.8% | 2,119 / 2,174 | 1.73 / 1.76 | -0.53 / -0.76 | 0.086 / 0.165 |
| SPY | large-tick | 35.4% | 8,035 / 376 | 1.34 / 0.92 | -0.07 / -0.00 | 0.057 / 0.024 |
| QQQ | large-tick | 40.8% | 2,713 / 88 | 1.43 / 1.52 | -0.12 / -0.33 | 0.055 / 0.013 |
| BYND | stress | 96.3% | 4,796 / 5,455 | 2.01 / 2.15 | -5.81 / -8.90 | 0.163 / 0.402 |

Per stock, with inventory half-lives and the exact inputs: `outputs/robustness/as_exact/summary.md`.
<!-- /AUTO:as2_basket -->

**What it says.** By the rule fixed before the run, the exact solution
**does not change the result**, so our closed form is adequate for the
purpose.
- Exact − closed form, over the 12 non-stress stocks:
  - net PnL per traded notional: −0.253 bps [−0.710, +0.134];
  - inventory std: +0.010 of the cap [−0.017, +0.037].
- The PnL interval is wide. One day and 12 stocks cannot rule out the
  exact quotes doing up to 0.7 bps worse, or 0.13 better.

Three things the pooled numbers hide:

1. **On large-tick stocks the comparison is mostly about the tick grid.**
   - The calibration backs κ out so that the closed form's half-spread
     at q = 0 is exactly h: half a tick on a one-tick market.
   - With the same γ, κ, σ and A, the exact quotes at q = 0 sit 0.525¢
     to 0.547¢ from the mid: 5–9% beyond half a tick.
   - When the spread is one tick, passive rounding puts such a quote a
     full tick behind the touch. So the exact quoter's fills fall by 48%
     (AAPL) to 99% (AMD) on all eight large-tick stocks.
2. **The pooled inventory std hides two opposite effects.**
   - Near q = 0, the exact quotes skew 0.30 to 0.52 times as hard per
     lot as the closed form, as in the simulated world (0.30 to 0.32 on
     the small-tick stocks).
   - On the four small-tick stocks, where the exact quoter fills 77% to
     103% as often as the closed form, its inventory std is 1.6 to 2.0
     times the closed form's.
   - On six of the eight large-tick stocks it is lower, because the
     exact quoter barely trades there.
3. **A κ refitted for the exact model** (so that its own q = 0 distance
   is h) would remove the first effect. That comparison was not
   pre-registered and was not run.

PFE's exact run ends slightly positive (+0.23 bps). That is one stock on
one day with no interval, and we draw nothing from it.

### AS-3: a finite horizon of one session

The paper's own quotes have a horizon: the inventory skew and part of the
spread scale with the time left, T − t. Our headline uses the
infinite-horizon form with a fixed holding time. AS-3 runs the finite form
over one session. It is calibrated so that at mid-session it
quotes exactly as the headline does (about 12:45).

<!-- AUTO:as3_basket -->
**Reading (fixed in docs/02):** Net PnL per traded notional (bps): finite − infinite +0.015 [-0.022, +0.048] over 12 non-stress stocks: finite mode does not change the result. |q_T| notional ($): finite − infinite +83,673 [+53,590, +111,189] over 12 non-stress stocks: finite mode CHANGES the result.

| stock | tick | fills (infinite / finite) | adverse / effective | net PnL, bps of notional | inventory std, share of cap | |q_T| notional ($) |
|---|---|---|---|---|---|---|
| AMD | large-tick | 5,543 / 3,532 | 1.62 / 1.55 | -0.93 / -0.86 | 0.050 / 0.044 | 20,251 / 440 |
| PFE | large-tick | 8,748 / 7,384 | 1.44 / 1.52 | -0.82 / -0.93 | 0.061 / 0.052 | 26,242 / 52,756 |
| MU | large-tick | 5,463 / 3,286 | 1.52 / 1.51 | -0.64 / -0.56 | 0.048 / 0.039 | 14,667 / 44,665 |
| INTC | large-tick | 3,592 / 2,761 | 1.61 / 1.62 | -0.66 / -0.61 | 0.049 / 0.041 | 5,583 / 83,384 |
| AAPL | large-tick | 7,455 / 7,468 | 1.67 / 1.67 | -0.21 / -0.22 | 0.092 / 0.087 | 87,725 / 184,850 |
| MSFT | large-tick | 4,688 / 4,208 | 1.83 / 1.80 | -0.32 / -0.31 | 0.053 / 0.050 | 13,615 / 116,078 |
| FB | small-tick | 3,511 / 3,498 | 1.93 / 2.01 | -0.59 / -0.53 | 0.078 / 0.078 | 5,517 / 115,865 |
| TSLA | small-tick | 2,209 / 2,089 | 2.07 / 2.21 | -1.68 / -1.62 | 0.093 / 0.112 | 1,211 / 98,838 |
| NFLX | small-tick | 1,976 / 1,828 | 2.21 / 2.24 | -1.61 / -1.53 | 0.089 / 0.125 | 23,469 / 145,054 |
| AMZN | small-tick | 2,119 / 2,018 | 1.73 / 1.92 | -0.53 / -0.57 | 0.086 / 0.152 | 34,192 / 77,882 |
| SPY | large-tick | 8,035 / 6,014 | 1.34 / 1.41 | -0.07 / -0.06 | 0.057 / 0.056 | 301 / 146,494 |
| QQQ | large-tick | 2,713 / 1,327 | 1.43 / 1.48 | -0.12 / -0.21 | 0.055 / 0.047 | 18,411 / 188,960 |
| BYND | stress | 4,796 / 4,454 | 2.01 / 2.01 | -5.81 / -5.21 | 0.163 / 0.198 | 29,202 / 190,008 |

By hour, pooled over the non-stress stocks (fills summed; the other two columns are medians over stocks):

| hour (ET) | fills, infinite | fills, finite | inventory std, finite ÷ infinite | Δ net PnL, finite − infinite (bps of notional) |
|---|---|---|---|---|
| 9:30-10:30 | 21,042 | 16,986 | 0.74 | -0.02 |
| 10:30-11:30 | 8,773 | 5,536 | 0.75 | +0.00 |
| 11:30-12:30 | 6,087 | 2,546 | 0.73 | -0.02 |
| 12:30-13:30 | 4,654 | 4,199 | 1.01 | +0.04 |
| 13:30-14:30 | 5,762 | 5,746 | 1.04 | -0.00 |
| 14:30-15:30 | 4,706 | 4,698 | 1.00 | +0.00 |
| 15:30-16:00 | 5,028 | 5,702 | 1.70 | +0.05 |

Per stock, with inventory half-lives and the exact inputs: `outputs/robustness/as_finite/summary.md`.
<!-- /AUTO:as3_basket -->

**What it says.** By the rule fixed before the run:
- **Net PnL: no change.** Finite − infinite is +0.015 bps [−0.022,
  +0.048], so our infinite mode loses nothing on PnL.
- **Closing inventory: the finite mode CHANGES the result, for the
  worse.** It ends the day with more inventory: +$83,673 [+53,590,
  +111,189] of |q_T|, against a cap of $200,000. That happens on 11 of
  the 12 stocks; AMD is the exception.

Why the finite mode ends the day less flat:
- The paper's objective has no terminal penalty. Inventory is marked at
  the mid at T.
- So the finite skew fades to 0 toward the close, and nothing pulls the
  inventory back.
- In the last half hour its inventory std is 1.70 times the infinite
  mode's (median over stocks). Before mid-session, when the skew is up
  to twice as strong, it is about 0.74 times.
- The flat 1 bp exit charge is already in net PnL, which is why the extra
  inventory barely moves it. A square-root unwind cost (Stage 7) of these
  larger positions was not computed.

Fills fall mainly before mid-session: 21,042 against 16,986 in the first
hour, and 6,087 against 2,546 from 11:30 to 12:30.
- Before mid-session the finite half-spread is above h. That is the same
  tick-grid edge as in AS-2: on a one-tick market the quote goes a tick
  behind the touch.
- After it, the half-spread is below h, and post-only rounding keeps the
  quote at the touch. From 13:30 to 15:30 fills are within 1% of the
  infinite mode's; in the last half hour they are 13% higher.

**Reading for the headline.** Neither check changes the headline's
conclusion, and the headline keeps its closed-form, infinite-horizon
quotes. The paper's simulated world and our real-data results differ
because of how fills arrive, not because of the quoting formula.

## The informedness map (descriptive; no strategy)

Which market orders carry information? This section measures that across
the 2019–20 universe without trading on it. Its spec was written into
docs/02 and committed before it ran.

**No quoting rule may use any of this until that rule is pre-registered and
tested on held-out December 2025 data.**

<!-- AUTO:informedness_reading -->
Pre-registered in docs/02 before any run (2026-12-15). Every market order of the 2019–20 top-50 universe on 8 days (2019-01-30, 2019-03-27, 2019-07-30, 2019-08-30, 2019-10-18, 2019-10-30, 2019-12-30, 2020-01-30): 387 stock-days. A market order is the Stage 7 trade (same-timestamp, same-sign executions merged); visible executions are signed by the side they hit, hidden ones by the quote rule. Markout = sign × (mid after every event up to t + h − pre-trade mid) / pre-trade mid, in bps. Each stock-day counts equally (buckets with fewer than 10 orders left out); 95% cluster-bootstrap intervals over stocks (2000 reps, seed 0).

**No quoting rule may use any of this until that rule is pre-registered and tested on held-out December 2025 data.**

Each bucket against its cut's reference, 60 s markout, per tick group: 20 comparisons at the 95% level, so about one false positive is expected; the pattern is read, not single cells. Benjamini–Hochberg at an FDR of 5% over all 20: 14 survive.

| group | comparison (bucket − reference) | Δ 60 s markout (bps) [95% CI] | p | raw reading | survives BH | stock-days |
|---|---|---|---|---|---|---|
| large-tick | size:$2k–10k − < $2k | +0.57 [+0.14, +1.21] | 0.0020 | more informed | yes | 184 |
| large-tick | size:$10k–50k − < $2k | +0.82 [+0.37, +1.45] | 0.0010 | more informed | yes | 184 |
| large-tick | size:≥ $50k − < $2k | +0.93 [+0.56, +1.41] | 0.0010 | more informed | yes | 143 |
| large-tick | sweep:the whole touch or more − less than the touch | +1.42 [+0.82, +2.29] | 0.0010 | more informed | yes | 184 |
| large-tick | time:open 9:30–10:00 − midday 10:00–15:30 | +1.03 [+0.32, +2.17] | 0.0010 | more informed | yes | 184 |
| large-tick | time:close 15:30–16:00 − midday 10:00–15:30 | -0.09 [-0.34, +0.23] | 0.5537 | no difference | no | 184 |
| large-tick | vpin:50–90% − < 50% | +0.01 [-0.12, +0.16] | 0.8826 | no difference | no | 184 |
| large-tick | vpin:≥ 90% − < 50% | -0.23 [-0.39, -0.07] | 0.0090 | less informed | yes | 183 |
| large-tick | index:with the order − no move | +0.21 [-0.10, +0.49] | 0.1809 | no difference | no | 184 |
| large-tick | index:against it − no move | +0.13 [-0.15, +0.41] | 0.3678 | no difference | no | 184 |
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
<!-- /AUTO:informedness_reading -->

**What it says.**
- **Market orders are informed on average.** The mid moves their way by
  +3.07 bps after 60 s on large-tick stocks and +2.02 bps on small-tick
  ones. Most of it comes within the first second (+2.67 and +1.65). This
  is the market-wide side of our maker's adverse selection.
- **14 of the 20 pre-declared comparisons have an interval excluding 0,
  and all 14 survive Benjamini–Hochberg at an FDR of 5%.** About one false
  positive was expected at the raw 95% level. The pattern is clear enough
  that the correction removes none.

Which orders are more informed, within the same stock-day:
- **Larger orders**, step by step in both tick groups. Orders of $50k or
  more carry +0.93 bps more than those under $2k on large-tick stocks,
  and +0.98 on small-tick ones.
- **Sweeps**: orders that take the whole touch or more, +1.42 bps on
  large-tick and +0.66 on small-tick stocks.
- **The open**: 9:30–10:00 against midday, +1.03 bps on large-tick and
  +2.15 on small-tick stocks.
  - At the close, small-tick orders are less informed (−0.65); large-tick
    ones do not differ.
- **Not high VPIN.**
  - On large-tick stocks, orders in the day's top 10% of VPIN-style
    toxicity are slightly *less* informed (−0.23 [−0.39, −0.07]).
  - On small-tick stocks they do not differ.
  - This agrees with Stage 4, where widening on this measure did no
    better than widening at random times.
- **After an index move, on small-tick stocks only.** Orders after a
  SPY/QQQ move in the previous 5 s are more informed than after none,
  whichever way the index moved (with the order +0.48, against it +0.26).
  Those intervals overlap, so the data do not show that the direction
  matters. On large-tick stocks neither differs.

**How to read the rankings below.** The ranked lines pool each bucket over
whichever stock-days have it, so they mix stocks. The paired comparisons
above are the reading.
- On large-tick stocks, orders of $50k or more rank below orders under $2k
  in the pooled list. Within the same stock-day they are +0.93 bps more
  informed.
- "VPIN warm-up" ranks near the top because the warm-up is the start of
  the day (it ends after a median 17 to 19 minutes): it is the open under
  another name.

### By tick group

<!-- AUTO:informedness_groups -->
**large-tick.** 184 stock-days of 31 stocks, 2,053,255 market orders; median hidden share of market-order volume 2.6%.

- All market orders: 1 s +2.67 [+1.81, +3.71]; 5 s +2.81 [+1.87, +3.99]; 60 s +3.07 [+1.94, +4.57] bps.
- Trade types ranked by their 60 s markout (most informed first): vpin warm-up +3.98; sweep the whole touch or more +3.92; time open 9:30–10:00 +3.85; size $10k–50k +3.63; size $2k–10k +3.38; odd_lot 100 sh or more +3.18; index with the order +3.04; index against it +2.96; odd_lot odd lot (< 100 sh) +2.86; vpin 50–90% +2.84; vpin < 50% +2.83; index no move +2.83; time midday 10:00–15:30 +2.82; size < $2k +2.81; time close 15:30–16:00 +2.73; size ≥ $50k +2.67; vpin ≥ 90% +2.53; sweep less than the touch +2.49.

**small-tick.** 197 stock-days of 33 stocks, 2,603,354 market orders; median hidden share of market-order volume 10.2%.

- All market orders: 1 s +1.65 [+1.30, +2.06]; 5 s +1.84 [+1.45, +2.32]; 60 s +2.02 [+1.56, +2.67] bps.
- Trade types ranked by their 60 s markout (most informed first): vpin warm-up +4.36; time open 9:30–10:00 +4.01; size ≥ $50k +2.64; size $10k–50k +2.40; sweep the whole touch or more +2.36; odd_lot 100 sh or more +2.14; index with the order +2.08; size $2k–10k +2.01; odd_lot odd lot (< 100 sh) +1.90; vpin ≥ 90% +1.88; index against it +1.86; time midday 10:00–15:30 +1.86; size < $2k +1.86; vpin 50–90% +1.83; vpin < 50% +1.76; sweep less than the touch +1.70; index no move +1.61; time close 15:30–16:00 +1.22.

**stress.** 6 stock-days of 1 stocks, 96,599 market orders; median hidden share of market-order volume 24.7%.

- All market orders: 1 s +2.86; 5 s +3.82; 60 s +4.50 bps.
- Trade types ranked by their 60 s markout (most informed first): vpin ≥ 90% +8.24; size ≥ $50k +7.49; sweep the whole touch or more +6.05; index with the order +5.17; vpin 50–90% +5.15; odd_lot 100 sh or more +4.87; size $10k–50k +4.87; time midday 10:00–15:30 +4.82; index against it +4.54; time open 9:30–10:00 +4.24; vpin < 50% +4.22; odd_lot odd lot (< 100 sh) +4.10; size $2k–10k +4.09; index no move +3.75; size < $2k +3.60; sweep less than the touch +3.53; time close 15:30–16:00 +2.72; vpin warm-up -15.32.

Every bucket at 1, 5 and 60 s, with volume-weighted means: `outputs/informedness/summary.md`.
<!-- /AUTO:informedness_groups -->

### Per stock-day: Kyle's lambda, PIN, and our adverse selection

<!-- AUTO:informedness_per_stock_day -->
Kyle's lambda: OLS slope of the 5-s log mid change (bps) on signed market-order dollar volume ($100,000), with an intercept. PIN: EKOP maximum likelihood on the day's 26 15-minute periods (Lin–Ke likelihood, Yan–Zhang starts). **Caveat:** intraday PIN with large counts is weakly identified; descriptive only.

| group | stock-days | lambda quartiles (bps per $100k) | PIN quartiles | PIN at a boundary | PIN fits flagged not converged (BFGS) |
|---|---|---|---|---|---|
| large-tick | 184 | 1.198 / 3.478 / 13.351 | 0.130 / 0.168 / 0.207 | 0 | 155 |
| small-tick | 197 | 0.903 / 2.514 / 7.092 | 0.112 / 0.145 / 0.176 | 0 | 165 |
| all but the stress case | 381 | 1.081 / 3.000 / 9.945 | 0.120 / 0.151 / 0.191 | 0 | 320 |

'Not converged' is BFGS's flag: it stops with 'precision loss' when the likelihood's scale (thousands of trades a period) leaves its gradient test unmet. **Post-hoc check** (added after the first run): Nelder–Mead restarted from each of the 387 fits raises the log likelihood by at most 5.9e-05 and moves PIN by at most 9.7e-05 (median 7.2e-07), so the fits sit at (local) optima all the same.

Spearman rank correlation with our maker's adverse selection (the universe headline, 60 s), across stock-days, 95% cluster-bootstrap intervals over stocks:

| group | measure | rho [95% CI] | stock-days |
|---|---|---|---|
| large-tick | lambda vs adverse_bps | +0.90 [+0.77, +0.96] | 184 |
| large-tick | lambda vs adverse_over_effective | +0.28 [+0.06, +0.46] | 184 |
| large-tick | PIN vs adverse_bps | +0.31 [+0.10, +0.49] | 184 |
| large-tick | PIN vs adverse_over_effective | -0.11 [-0.25, +0.03] | 184 |
| small-tick | lambda vs adverse_bps | +0.73 [+0.52, +0.84] | 197 |
| small-tick | lambda vs adverse_over_effective | +0.24 [+0.06, +0.39] | 197 |
| small-tick | PIN vs adverse_bps | +0.18 [+0.06, +0.32] | 197 |
| small-tick | PIN vs adverse_over_effective | +0.03 [-0.07, +0.13] | 197 |
| all but the stress case | lambda vs adverse_bps | +0.78 [+0.65, +0.86] | 381 |
| all but the stress case | lambda vs adverse_over_effective | +0.21 [+0.06, +0.36] | 381 |
| all but the stress case | PIN vs adverse_bps | +0.20 [+0.05, +0.33] | 381 |
| all but the stress case | PIN vs adverse_over_effective | -0.09 [-0.17, -0.01] | 381 |
<!-- /AUTO:informedness_per_stock_day -->

**What it says.**
- **Kyle's lambda ranks stock-days much as our maker's adverse selection
  does.** In bps of price, ρ = +0.78 [+0.65, +0.86]. Both are in bps, so a
  stock whose price moves more per trade scores high on both. Taken as a
  share of the effective half-spread, which removes that scale, ρ falls
  to +0.21 [+0.06, +0.36].
- **PIN tracks it weakly.** ρ = +0.20 in bps, and −0.09 [−0.18, −0.01] as
  a share of the effective half-spread.
- **PIN is a weak measure here.** Intraday PIN on 26 periods of thousands
  of trades is weakly identified, as declared before the run. BFGS flagged
  most fits as not converged. The post-hoc check above shows they sit at
  optima all the same, so the flag is not the weakness.

---

**Part III. The December 2025 block: held-out tests (preliminary)**

## Recent era (December 2025): preliminary

The December 2025 days are a separate block, never pooled with 2019–20.
They use the same fixed top-50 list (FB is META there), the same checks
and the same headline run, plus a half-cent flag: displayed orders at $1
or above off the one-cent grid exclude a stock-day. Every result here uses
December days only and says how many ("preliminary (N days)"). In
Stage 6, each December day after the first is trained on the previous
December day, one to four trading days earlier, and no 2019–20 day
trains a December day. Stage 8 is the one exception, fixed in its spec:
its beta comes from the previous sample day, so on the first December
day it comes from 2020-01-30, about six years earlier.

### The headline on December days

<!-- AUTO:recent -->
**Preliminary (3 days).** Never pooled with 2019–20.

| group | stock-days (stocks) | holds | inconclusive | contradicted | realized (bps of price) | adverse / half-spread | net PnL (bps of notional) | join-the-touch holds | placebo holds | time-of-day windows hold |
|---|---|---|---|---|---|---|---|---|---|---|
| large-tick | 48 (17) | 46 / 48 | 2 | 0 | -1.63 [-2.91, -0.61] | +1.69 [+1.62, +1.77] | -1.76 [-3.08, -0.65] | 47 / 48 | 126 / 144 | 186 / 192 |
| small-tick | 74 (26) | 74 / 74 | 0 | 0 | -1.56 [-1.99, -1.16] | +1.92 [+1.83, +2.02] | -1.67 [-2.16, -1.23] | 68 / 74 | 156 / 222 | 286 / 296 |
| all but the stress case | 122 (41) | 120 / 122 | 2 | 0 | -1.59 [-2.17, -1.10] | +1.83 [+1.76, +1.91] | -1.70 [-2.34, -1.20] | 115 / 122 | 282 / 366 | 472 / 488 |
| stress case (BYND) | 3 (1) | 3 / 3 | 0 | 0 | -18.36 [n/a, n/a] | +1.44 [n/a, n/a] | -19.41 [n/a, n/a] | 3 / 3 | 9 / 9 | 12 / 12 |
<!-- /AUTO:recent -->

### Stage 5 on December days: the pre-declared ratio, and a ratio of sums

The primary stays the pre-declared measure: the mean over stock-days of
each stock-day's adverse selection divided by its effective half-spread,
compared per stock-day between runs. On 2025-12-08 one stock-day
dominates that mean: CGNX, a small-tick stock.
- **Near-zero denominator:** under the skew, CGNX's fills executed on
  average almost exactly at the mid, so its effective half-spread is
  close to 0 and its ratio is extreme. Its adverse selection itself is
  ordinary.
- **Why the fills sat at the mid:** the skew re-centres both quotes on the
  microprice. Nothing stops a quote from sitting at or past the mid inside
  a wide spread, because post-only binds only at the opposite touch.
- **What it means for the primary:** a mean of per-stock-day ratios is
  sensitive to any one stock-day with a near-zero effective half-spread.

Beside the primary, labelled **secondary, added after the results** at
the user's request, is a ratio of sums: total adverse selection over
total effective half-spread across the stock-days (both in bps of price),
compared between runs with the same cluster bootstrap. One near-zero
denominator cannot dominate it. It was chosen after the primary's result
was seen, so it is a description, not a test. The pre-declared reading
is the primary's. The full Stage 5 table for December days is in
`outputs/robustness/universe/summary.md`.

<!-- AUTO:stage5_december -->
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

Full tables: `outputs/robustness/stage5_december_secondary/summary.md`.
<!-- /AUTO:stage5_december -->

### Stage 6 within the block: day-to-day

<!-- AUTO:stage6_december -->
Pre-registered in docs/02 before any Stage 6 run (`scripts/robustness/walk_forward.py`). Each test stock-day runs with the calibrated parameters of the previous sample day (sigma, gamma, kappa, A, tau; read from that day's universe record), unchanged; without one, the median of its earlier days (listed). Sizing comes from the test day's opening mid. Nothing is chosen by PnL. **The train and test days are 1 to 1 days apart**, so this tests whether parameters fitted in one month's market carry over to another's. Means over stock-days with 95% cluster-bootstrap intervals over stocks; per stock-day, 'lower / higher' counts its paired block-bootstrap interval excluding 0 that way.

**Reading, fixed before it ran (all but the stress case):** out-of-sample calibration **changes** the Stage 3 result: out-of-sample − in-sample is higher for adverse selection / effective half-spread. Measured, not gated.

**Per test day**

| test day | train day | gap (days) | stock-days run (median fallback) | skipped | conclusion holds: in-sample → out-of-sample | realized (bps): in → out | adverse / effective: in → out | net PnL (bps): in → out | fills in → out |
|---|---|---|---|---|---|---|---|---|---|
| 2025-12-09 | 2025-12-08 | 1 | 41 (0) | 0 | 40 / 41 → 40 / 41 | -1.49 → -1.47 | 1.85 → 1.81 | -1.60 → -1.65 | 276,265 → 260,415 |
| 2025-12-10 | 2025-12-09 | 1 | 40 (0) | 0 | 39 / 40 → 39 / 40 | -1.48 → -1.52 | 1.71 → 1.81 | -1.87 → -1.86 | 338,506 → 376,830 |

(Per-day means are plain means over the day's stock-days, stress case apart.)

**Out-of-sample − in-sample on the same test day** (the primary comparison)

| group | run | stock-days (stocks) | fills in → out | Δ realized half-spread (bps of price) | Δ adverse selection / effective half-spread | Δ net PnL (bps of traded notional) | adverse sel. lower / higher | realized lower / higher | net PnL lower / higher | conclusion holds in → out |
|---|---|---|---|---|---|---|---|---|---|---|
| large-tick | out-of-sample (previous day) | 32 (17) | 420,008 → 418,867 | -0.005 [-0.013, +0.000] | -0.003 [-0.013, +0.005] | +0.001 [-0.002, +0.004] | 0 / 0 | 0 / 0 | 1 / 2 | 30 / 32 → 30 / 32 |
| large-tick | out-of-sample (median of earlier days) | 32 (17) | 420,008 → 351,105 | +0.045 [-0.009, +0.120] | -0.036 [-0.075, -0.005] | +0.011 [-0.015, +0.039] | 0 / 2 | 0 / 0 | 0 / 14 | 30 / 32 → 29 / 31 |
| small-tick | out-of-sample (previous day) | 49 (25) | 194,763 → 218,378 | -0.007 [-0.077, +0.056] | +0.052 [+0.010, +0.096] | -0.030 [-0.124, +0.057] | 12 / 3 | 2 / 1 | 16 / 7 | 49 / 49 → 49 / 49 |
| small-tick | out-of-sample (median of earlier days) | 49 (25) | 194,763 → 206,951 | -0.032 [-0.102, +0.027] | +0.046 [-0.005, +0.100] | -0.058 [-0.207, +0.052] | 14 / 3 | 3 / 1 | 18 / 7 | 49 / 49 → 49 / 49 |
| all but the stress case | out-of-sample (previous day) | 81 (41) | 614,771 → 637,245 | -0.006 [-0.049, +0.033] | +0.030 [+0.003, +0.059] | -0.018 [-0.082, +0.034] | 12 / 3 | 2 / 1 | 17 / 9 | 79 / 81 → 79 / 81 |
| all but the stress case | out-of-sample (median of earlier days) | 81 (41) | 614,771 → 558,056 | -0.002 [-0.052, +0.048] | +0.015 [-0.023, +0.052] | -0.031 [-0.134, +0.036] | 14 / 5 | 3 / 1 | 18 / 21 | 79 / 81 → 78 / 80 |
| stress case (BYND) | out-of-sample (previous day) | 2 (1) | 1,621 → 1,621 | +0.000 [n/a, n/a] | +0.000 [n/a, n/a] | +0.000 [n/a, n/a] | 0 / 0 | 0 / 0 | 0 / 0 | 2 / 2 → 2 / 2 |
| stress case (BYND) | out-of-sample (median of earlier days) | 2 (1) | 1,621 → 1,380 | +3.904 [n/a, n/a] | -0.098 [n/a, n/a] | +0.552 [n/a, n/a] | 0 / 0 | 0 / 0 | 0 / 0 | 2 / 2 → 2 / 2 |

**Train − test gap** (reported only: the train day's in-sample headline minus the test day's out-of-sample run; it mixes the parameters' staleness with the change in market between the two days; previous-day stock-days only)

| group | realized half-spread (bps of price) | adverse selection / effective half-spread | net PnL (bps of traded notional) |
|---|---|---|---|
| large-tick | +0.070 [-0.253, +0.519] | +0.041 [-0.047, +0.146] | +0.203 [-0.077, +0.716] |
| small-tick | -0.311 [-0.632, -0.083] | +0.122 [+0.033, +0.215] | +0.050 [-0.094, +0.210] |
| all but the stress case | -0.161 [-0.400, +0.070] | +0.090 [+0.024, +0.167] | +0.110 [-0.060, +0.345] |
| stress case (BYND) | +8.713 [n/a, n/a] | -0.217 [n/a, n/a] | +5.955 [n/a, n/a] |

**Parameter stability** (the test day's own calibration / the previous day's, per stock; 'outside' = a move of more than 2× either way. gamma moves with the price level through the cap in shares.)

| group | parameter | pairs | median ratio | outside [0.5, 2] |
|---|---|---|---|---|
| large-tick | target half-spread h | 32 | 1.000 | 0 |
| large-tick | sigma | 32 | 0.973 | 1 |
| large-tick | tau | 32 | 0.879 | 4 |
| large-tick | gamma | 32 | 1.024 | 2 |
| large-tick | kappa | 32 | 1.000 | 1 |
| small-tick | target half-spread h | 49 | 1.000 | 0 |
| small-tick | sigma | 49 | 1.067 | 2 |
| small-tick | tau | 49 | 0.989 | 6 |
| small-tick | gamma | 49 | 1.035 | 6 |
| small-tick | kappa | 49 | 1.000 | 1 |
| all but the stress case | target half-spread h | 81 | 1.000 | 0 |
| all but the stress case | sigma | 81 | 1.003 | 3 |
| all but the stress case | tau | 81 | 0.986 | 10 |
| all but the stress case | gamma | 81 | 1.035 | 8 |
| all but the stress case | kappa | 81 | 1.000 | 2 |
| stress case (BYND) | target half-spread h | 2 | 1.000 | 0 |
| stress case (BYND) | sigma | 2 | 1.165 | 0 |
| stress case (BYND) | tau | 2 | 0.922 | 0 |
| stress case (BYND) | gamma | 2 | 0.889 | 0 |
| stress case (BYND) | kappa | 2 | 1.000 | 0 |

**Listed stock-days** (no saved calibration on the previous sample day)

| test day | stock | what | reason |
|---|---|---|---|
| none | | | |
<!-- /AUTO:stage6_december -->

### Stage 7 on December days

<!-- AUTO:stage7_december -->
Pre-registered in docs/02 (`scripts/robustness/unwind.py`). Accounting only: the final inventory |q_T| of each headline run is charged a square-root-law cost (Y = 0.5, 1, 2) or a propagator cost (fitted on the day's trades, unwind at 10% participation) instead of the flat 1 bp; both models also pay the half-spread for crossing. Fills, the Harris split and the Stage 3 conclusion are the headline's by construction. Δ net PnL per traded notional = model − linear, in bps (negative: the model costs more); means over stock-days with 95% cluster-bootstrap intervals over stocks. 'Sign flips' counts stock-days whose net PnL changes sign.

The record's linear charge equals |q_T| × mid_T × 1 bp on 125 of 125 stock-days; the propagator is fitted on 125 of 125 (too few trades otherwise).

| group | stock-days (stocks) | median final inventory ($) | median share of the day's volume | Δ net, square-root law, Y = 1 (primary) (bps) | Δ net, square-root law, Y = 0.5 (bps) | Δ net, square-root law, Y = 2 (bps) | Δ net, propagator (bps) | sign flips (Y = 1 / propagator) |
|---|---|---|---|---|---|---|---|---|
| large-tick | 48 (17) | 10,539 | 6.82e-05 | -0.029 [-0.076, -0.001] | -0.020 [-0.055, -0.001] | -0.046 [-0.119, -0.002] | -0.042 [-0.116, -0.001] | 0 / 0 |
| small-tick | 74 (26) | 11,896 | 5.28e-05 | -0.016 [-0.031, -0.004] | -0.010 [-0.020, -0.003] | -0.027 [-0.054, -0.007] | -0.018 [-0.040, -0.003] | 0 / 0 |
| all but the stress case | 122 (41) | 11,044 | 5.48e-05 | -0.021 [-0.043, -0.006] | -0.014 [-0.030, -0.004] | -0.034 [-0.068, -0.010] | -0.028 [-0.061, -0.006] | 0 / 0 |
| stress case (BYND) | 3 (1) | 274 | 3.06e-05 | -0.519 [n/a, n/a] | -0.422 [n/a, n/a] | -0.711 [n/a, n/a] | -1.040 [n/a, n/a] | 0 / 0 |

**Reading, fixed before it ran (all but the stress case):** an unwind model matters for net PnL only if its Δ net PnL per traded notional has an interval excluding 0. square-root law, Y = 1 (primary): matters (lowers net PnL); square-root law, Y = 0.5: matters (lowers net PnL); square-root law, Y = 2: matters (lowers net PnL); propagator: matters (lowers net PnL). The Stage 3 conclusion is unaffected by construction.
<!-- /AUTO:stage7_december -->

## The December strategy tests and one multiple-testing correction

Several strategies are judged on the December block alone, which is one
to three days by the freeze. Each was designed on 2019–20 data only, and
each pass rule was fixed in docs/02 before any December result. Each rule
asks for a 95% interval that excludes 0. With many such rules, some would
pass by chance. So one correction was also fixed in advance (docs/02,
2026-12-15, before any December result): Benjamini–Hochberg at q = 0.05
over every December pass comparison of every strategy run by the freeze,
computed once at the freeze.
- The p-values are one-sided, in the direction of each pass rule, from
  the same bootstrap replicates as its interval.
- A strategy passes after correction only if every condition of its rule
  survives.
- The raw intervals and raw verdicts are reported beside the corrected
  ones and do not change.

<!-- AUTO:bh_family -->
_Pending._
<!-- /AUTO:bh_family -->

**Reading:** PLACEHOLDER (the family at the freeze: which raw passes
survive the correction).

## Queue-priority-aware quoting (designed on 2019, evaluated on December only)

On a one-tick book a quote's value is mostly its place in the queue.
Re-posting whenever the target moves by a tick throws that place away.
The option `sim.queue_priority` keeps a resting order when OFF's new quote
is at most one tick more aggressive than it, and the order is still
passive. A kept quote is never more aggressive than OFF's, so inventory
control is never weakened. The placebo posts the same prices but sends
each kept order to the back of its level, so only the priority differs.
The pass rule was fixed in docs/02 before any run. Sticky passes only if
(a) sticky − placebo lowers adverse selection / effective half-spread and
(b) sticky − OFF raises net PnL per traded notional, each with an
interval excluding 0.

### Design data (2019-07-30 basket; checks the mechanics, not evidence)

<!-- AUTO:qprio_design -->
| group | run | fills | adverse / effective | realized (bps) | net PnL (bps) | kept where OFF moved | time at the touch |
|---|---|---|---|---|---|---|---|
| large-tick (8 stocks, mean) | off | 5,780 | 1.56 | -0.43 | -0.47 |  | 0.564 |
| large-tick (8 stocks, mean) | sticky | 3,331 | 1.57 | -0.44 | -0.51 | 0.355 | 0.311 |
| large-tick (8 stocks, mean) | placebo | 2,770 | 1.63 | -0.50 | -0.55 | 0.355 | 0.315 |
| small-tick (4 stocks, mean) | off | 2,454 | 1.99 | -1.02 | -1.10 |  | 0.500 |
| small-tick (4 stocks, mean) | sticky | 2,256 | 1.89 | -0.99 | -1.09 | 0.250 | 0.431 |
| small-tick (4 stocks, mean) | placebo | 2,058 | 1.91 | -0.97 | -1.08 | 0.250 | 0.430 |

**Mechanics checks:** PnL reconciles in 39 of 39 runs; |q| within the cap in 39 of 39; placebo re-entries at the back of their level (ahead = the displayed size, placed before the step's first message): 7,874,667 of 7,874,667. Priority anomalies (executions behind us with volume ahead) over all stocks: off 0, sticky 0, placebo 0.

Per stock: `outputs/robustness/queue_priority/summary.md`.
<!-- /AUTO:qprio_design -->

### Evaluation on the December block

<!-- AUTO:qprio_december -->
**Queue-priority-aware quoting (preliminary (3 days))**

Pre-registered in docs/02 (`scripts/robustness/queue_priority.py`); designed on 2019 only, evaluated only here. Sticky keeps a resting order at most one tick less aggressive than OFF's new quote; the placebo posts the same prices but re-enters each such order at the back of its level. Per stock-day differences, cluster bootstrap over stocks, all but the stress case.

**Pass rule, fixed before any run:** (a) sticky − placebo of adverse selection / effective half-spread -0.092 [-0.119, -0.067] (122 stock-days, 41 stocks): excludes 0 below. (b) sticky − OFF of net PnL per traded notional (bps, no fees) +0.058 [-0.092, +0.262]: does not exclude 0 above. **Outcome: priority helps, but the strategy does not.**

| group | stock-days (stocks) | run | fills | realized (bps) | adverse / effective | net PnL (bps of notional) | kept where OFF moved | time at the touch | half-life (s) | steps at cap |
|---|---|---|---|---|---|---|---|---|---|---|
| large-tick | 48 (17) | off | 695,317 | -1.63 [-2.91, -0.61] | 1.693 [1.617, 1.767] | -1.76 [-3.08, -0.65] |  | 0.551 | 76.3 | 0.000 |
| large-tick | 48 (17) | sticky | 394,444 | -1.58 [-2.84, -0.59] | 1.652 [1.574, 1.724] | -1.62 [-2.67, -0.69] | 0.350 | 0.320 | 105.8 | 0.000 |
| large-tick | 48 (17) | placebo | 328,394 | -1.64 [-2.96, -0.61] | 1.704 [1.615, 1.788] | -1.68 [-2.80, -0.71] | 0.350 | 0.322 | 169.4 | 0.000 |
| small-tick | 74 (26) | off | 279,160 | -1.56 [-1.99, -1.16] | 1.924 [1.831, 2.020] | -1.67 [-2.16, -1.23] |  | 0.587 | 195.0 | 0.000 |
| small-tick | 74 (26) | sticky | 248,403 | -1.52 [-1.93, -1.14] | 1.848 [1.754, 1.938] | -1.67 [-2.16, -1.22] | 0.277 | 0.489 | 213.6 | 0.000 |
| small-tick | 74 (26) | placebo | 221,440 | -1.67 [-2.09, -1.27] | 1.966 [1.871, 2.064] | -1.80 [-2.34, -1.31] | 0.277 | 0.491 | 234.2 | 0.000 |
| all but the stress case | 122 (41) | off | 974,477 | -1.59 [-2.17, -1.10] | 1.833 [1.762, 1.908] | -1.70 [-2.34, -1.20] |  | 0.573 | 148.3 | 0.000 |
| all but the stress case | 122 (41) | sticky | 642,847 | -1.54 [-2.13, -1.07] | 1.771 [1.703, 1.844] | -1.65 [-2.19, -1.19] | 0.306 | 0.423 | 171.2 | 0.000 |
| all but the stress case | 122 (41) | placebo | 549,834 | -1.66 [-2.26, -1.16] | 1.863 [1.786, 1.943] | -1.75 [-2.34, -1.28] | 0.306 | 0.424 | 208.7 | 0.000 |
| stress case (BYND) | 3 (1) | off | 2,157 | -18.36 [n/a, n/a] | 1.438 [n/a, n/a] | -19.41 [n/a, n/a] |  | 0.500 | 240.3 | 0.000 |
| stress case (BYND) | 3 (1) | sticky | 1,037 | -22.56 [n/a, n/a] | 1.530 [n/a, n/a] | -10.63 [n/a, n/a] | 0.353 | 0.262 | 391.6 | 0.000 |
| stress case (BYND) | 3 (1) | placebo | 811 | -18.70 [n/a, n/a] | 1.427 [n/a, n/a] | -17.10 [n/a, n/a] | 0.362 | 0.249 | 610.6 | 0.000 |

| group | sticky − placebo, adverse / effective | sticky − OFF, net PnL (bps) |
|---|---|---|
| large-tick | -0.052 [-0.091, -0.017] | +0.140 [-0.204, +0.644] |
| small-tick | -0.118 [-0.149, -0.090] | +0.005 [-0.101, +0.095] |
| all but the stress case | -0.092 [-0.119, -0.067] | +0.058 [-0.092, +0.262] |
| stress case (BYND) | +0.103 [n/a, n/a] | +8.773 [n/a, n/a] |
<!-- /AUTO:qprio_december -->

## Stage 8: one attempt at a profitable pure maker (designed on 2019–20, evaluated on December only)

Three components, fixed in docs/02 before any run, all on together:
- a cross-asset fair value: the reservation price moves by
  `beta · x · mid`, with `x` the last 5 s of SPY/QQQ and `beta` from the
  previous sample day;
- selective quoting: quote only while the spread is at or above its
  5-minute median and the 60-s volatility at or below its 30-minute
  median, never before 10:10;
- quotes twice as wide, only on stocks at least 3 ticks wide on the
  training day.

The placebo takes `x` and both conditions from 10 minutes earlier. No
rebates, no fees. Stage 8 passes in a group (ETFs, large-tick,
small-tick) only if its mean net PnL per traded notional is above 0 with
an interval excluding 0.

### Design data (2019–20; checks the mechanics, not evidence)

The pass-rule table here is the 2019-07-30 basket only (12 stocks). On
the widened small-tick stocks Stage 8 fills only a handful of times, so
its small-tick row rests on one stock-day with 30 fills or more.

<!-- AUTO:stage8_design -->
**Step 1: does sign(beta_prior · x) predict the mid?**

Per stock-day over decisions from 10:10 to 15:50; beta from the training day. Hit rate: sign(beta_prior · x) against the forward mid move (decisions with x ≠ 0 and a move); the placebo uses x from 10 minutes earlier. Means over stock-days, cluster bootstrap over stocks.

| horizon (s) | in-day slope | hit rate | placebo hit rate | hit − placebo |
|---|---|---|---|---|
| 1 | +0.074 [+0.042, +0.101] | 0.5577 [0.5499, 0.5658] | 0.5014 [0.4999, 0.5028] | +0.0562 [+0.0483, +0.0646] |
| 5 | +0.126 [+0.081, +0.167] | 0.5409 [0.5350, 0.5471] | 0.4990 [0.4976, 0.5003] | +0.0419 [+0.0357, +0.0482] |
| 10 | +0.140 [+0.089, +0.190] | 0.5303 [0.5250, 0.5358] | 0.4996 [0.4984, 0.5007] | +0.0307 [+0.0250, +0.0365] |
| 30 | +0.107 [+0.045, +0.170] | 0.5145 [0.5109, 0.5181] | 0.5017 [0.5006, 0.5028] | +0.0128 [+0.0090, +0.0167] |
| 60 | +0.150 [+0.048, +0.242] | 0.5122 [0.5097, 0.5146] | 0.5006 [0.4993, 0.5018] | +0.0115 [+0.0088, +0.0145] |

**Reading (h = 5 s, beta's horizon):** the signal PREDICTS out of sample (hit-rate interval excluding 50% and above the placebo's).

**Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)**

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

**Stage 8 − OFF and Stage 8 − placebo (paired per stock-day; cluster bootstrap over stocks)**

| group | comparison | net PnL (bps of notional) | realized (bps) | adverse / effective | fills |
|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | Stage 8 − off | -0.049 [-0.075, -0.023] | -0.040 [-0.078, -0.002] | +0.160 [+0.017, +0.303] | -3,706 [-5,609, -1,803] |
| ETFs (SPY, QQQ, IWM) | Stage 8 − placebo | -0.020 [-0.026, -0.014] | +0.010 [-0.014, +0.034] | -0.074 [-0.200, +0.052] | -310 [-512, -107] |
| large-tick stocks | Stage 8 − off | +0.040 [-0.040, +0.123] | -0.006 [-0.085, +0.050] | -0.002 [-0.087, +0.095] | -4,457 [-5,622, -3,379] |
| large-tick stocks | Stage 8 − placebo | -0.072 [-0.220, +0.046] | -0.103 [-0.175, -0.040] | +0.118 [+0.060, +0.167] | -306 [-409, -199] |
| small-tick stocks | Stage 8 − off | +2.647 [-8.542, +10.183] | +2.084 [+0.782, +3.378] | -2.018 [-3.257, -0.778] | -2,432 [-3,126, -2,022] |
| small-tick stocks | Stage 8 − placebo | +1.619 [-9.337, +8.236] | +0.881 [-0.125, +2.274] | -0.636 [-1.576, +0.072] | +6 [-2, +12] |

**Mechanics checks**

PnL reconciles in 36 of 36 runs; |q| within the cap in 36 of 36; Stage 8 and the placebo hold no quote and take no fill up to 10:10 in 24 of 24 runs. Stock-days without a beta: 2019-07-30 BYND (none: no earlier day).

Training days used for beta: 2019-03-27: 12 stock-days. Widened (h × 2): AMZN, FB, NFLX, TSLA.

Stage 8 stock-days with fewer than 30 fills (left out of the mean, in the ratio of sums): 2019-07-30 AMZN (6 fills); 2019-07-30 NFLX (7 fills); 2019-07-30 TSLA (29 fills).

Full tables: `outputs/robustness/stage8_design/summary.md`.
<!-- /AUTO:stage8_design -->

### Evaluation on the December block

<!-- AUTO:stage8_december -->
**Step 1: does sign(beta_prior · x) predict the mid?**

Per stock-day over decisions from 10:10 to 15:50; beta from the training day. Hit rate: sign(beta_prior · x) against the forward mid move (decisions with x ≠ 0 and a move); the placebo uses x from 10 minutes earlier. Means over stock-days, cluster bootstrap over stocks.

| horizon (s) | in-day slope | hit rate | placebo hit rate | hit − placebo |
|---|---|---|---|---|
| 1 | +0.159 [+0.068, +0.274] | 0.5268 [0.5146, 0.5406] | 0.4993 [0.4936, 0.5053] | +0.0275 [+0.0148, +0.0416] |
| 5 | +0.172 [+0.098, +0.251] | 0.5213 [0.5105, 0.5332] | 0.5006 [0.4973, 0.5039] | +0.0207 [+0.0093, +0.0335] |
| 10 | +0.164 [+0.090, +0.236] | 0.5179 [0.5080, 0.5294] | 0.5041 [0.5013, 0.5070] | +0.0138 [+0.0035, +0.0258] |
| 30 | +0.132 [-0.091, +0.292] | 0.5113 [0.5042, 0.5198] | 0.5056 [0.5025, 0.5095] | +0.0057 [-0.0014, +0.0134] |
| 60 | +0.054 [-0.259, +0.268] | 0.5077 [0.5017, 0.5148] | 0.5037 [0.5003, 0.5074] | +0.0040 [-0.0032, +0.0116] |

**Reading (h = 5 s, beta's horizon):** the signal PREDICTS out of sample (hit-rate interval excluding 50% and above the placebo's).

**Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)**

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | ratio of sums (bps) | passes |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 6 (3) | off | -0.076 [-0.087, -0.067] | 300-s blocks within each stock-day | -0.064 | no |
| ETFs (SPY, QQQ, IWM) | 6 (3) | stage8 | -0.076 [-0.091, -0.062] | 300-s blocks within each stock-day | -0.063 | no |
| ETFs (SPY, QQQ, IWM) | 6 (3) | placebo | -0.069 [-0.080, -0.058] | 300-s blocks within each stock-day | -0.057 | no |
| large-tick stocks | 27 (14) | off | -1.859 [-3.132, -0.817] | cluster bootstrap over stocks | -0.404 | no |
| large-tick stocks | 27 (14) | stage8 | -1.967 [-3.558, -0.796] | cluster bootstrap over stocks | -0.304 | no |
| large-tick stocks | 27 (14) | placebo | -1.971 [-4.059, -0.392] | cluster bootstrap over stocks | -0.419 | no |
| small-tick stocks | 49 (25) | off | -1.684 [-2.202, -1.254] | cluster bootstrap over stocks | -0.833 | no |
| small-tick stocks | 49 (25) | stage8 | -2.226 [-3.536, -0.989] | cluster bootstrap over stocks | -1.016 | no |
| small-tick stocks | 49 (25) | placebo | -0.794 [-2.938, +1.270] | cluster bootstrap over stocks | -0.659 | no |
| stress case | 2 (1) | off | -16.831 [-27.075, -7.269] | 300-s blocks within each stock-day | -17.760 | no |
| stress case | 2 (1) | stage8 | +7.169 [-17.152, +31.990] | 300-s blocks within each stock-day | +7.169 | no |
| stress case | 2 (1) | placebo | -23.714 [-52.594, -0.794] | 300-s blocks within each stock-day | -23.714 | no |

**Verdicts:** ETFs (SPY, QQQ, IWM): does not pass; large-tick stocks: does not pass; small-tick stocks: does not pass; stress case: does not pass.

**Stage 8 − OFF and Stage 8 − placebo (paired per stock-day; cluster bootstrap over stocks)**

| group | comparison | net PnL (bps of notional) | realized (bps) | adverse / effective | fills |
|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | Stage 8 − off | +0.000 [-0.005, +0.005] | +0.004 [-0.001, +0.006] | -0.011 [-0.032, +0.025] | -15,047 [-18,774, -9,181] |
| ETFs (SPY, QQQ, IWM) | Stage 8 − placebo | -0.007 [-0.013, -0.002] | -0.007 [-0.015, +0.003] | +0.057 [-0.021, +0.116] | -1,252 [-1,760, -559] |
| large-tick stocks | Stage 8 − off | -0.108 [-1.077, +0.893] | +0.389 [-0.103, +1.008] | -0.151 [-0.364, +0.043] | -9,782 [-20,335, -2,143] |
| large-tick stocks | Stage 8 − placebo | +0.004 [-0.814, +0.923] | +0.154 [-0.301, +0.668] | -0.067 [-0.285, +0.157] | -292 [-492, -126] |
| small-tick stocks | Stage 8 − off | -0.260 [-5.180, +4.848] | +0.368 [-0.239, +0.997] | -0.560 [-0.784, -0.338] | -3,325 [-5,353, -1,939] |
| small-tick stocks | Stage 8 − placebo | +1.452 [-2.454, +6.532] | +0.077 [-0.596, +0.713] | -0.148 [-0.435, +0.115] | -10 [-27, +5] |
| stress case | Stage 8 − off | +28.182 [n/a, n/a] | +3.686 [n/a, n/a] | -0.081 [n/a, n/a] | -464 [n/a, n/a] |
| stress case | Stage 8 − placebo | +30.883 [n/a, n/a] | -2.599 [n/a, n/a] | +0.058 [n/a, n/a] | -20 [n/a, n/a] |

**Mechanics checks**

PnL reconciles in 252 of 252 runs; |q| within the cap in 252 of 252; Stage 8 and the placebo hold no quote and take no fill up to 10:10 in 168 of 168 runs. Stock-days without a beta: none.

Training days used for beta: 2020-01-30: 42 stock-days; 2025-12-08: 42 stock-days. Widened (h × 2): AAPL, AMD, AMZN, AOS, BABA, BYND, CGNX, CNX, COF, EA, FB, FIS, FISV, GILD, GLW, JPM, MSFT, MU, NFLX, NVDA, NXPI, PG, PYPL, QCOM, SSNC, TMUS, TSLA, TXN, V.

Stage 8 stock-days with fewer than 30 fills (left out of the mean, in the ratio of sums): 2025-12-08 BABA (4 fills); 2025-12-08 BYND (0 fills); 2025-12-08 CGNX (18 fills); 2025-12-08 COF (22 fills); 2025-12-08 EA (2 fills); 2025-12-08 FB (28 fills); 2025-12-08 FIS (28 fills); 2025-12-08 NXPI (25 fills); 2025-12-08 PG (16 fills); 2025-12-08 SSNC (27 fills); 2025-12-09 AOS (27 fills); 2025-12-09 BABA (2 fills); 2025-12-09 CGNX (15 fills); 2025-12-09 CNX (7 fills); 2025-12-09 COF (8 fills); 2025-12-09 FB (19 fills); 2025-12-09 MSFT (25 fills); 2025-12-09 NXPI (27 fills); 2025-12-09 SSNC (22 fills).

Full tables: `outputs/robustness/stage8_december/summary.md`.
<!-- /AUTO:stage8_december -->

## Stage 8a: order-flow imbalance as the fair value (designed on 2019–20, evaluated on December only)

Stage 8 unchanged except its fair-value input: the stock's own order-flow
imbalance at the touch (Cont, Kukanov and Stoikov 2014) replaces the
SPY/QQQ move.
- The input is the level-1 OFI over the last 5 s, divided by the median
  touch depth over the previous 300 s.
- The reservation price moves by `beta · x · mid`, with `beta` fitted on
  the previous sample day, as in Stage 8. On 2025-12-08 that day is
  2020-01-30, about six years earlier (see Limitations); later December
  days use the previous December day.
- The placebo takes `x` and Stage 8's two selection conditions from 10
  minutes earlier. A variant uses both inputs (reported only).

The pass rule is Stage 8's, per group (ETFs, large-tick, small-tick):
mean net PnL per traded notional above 0 with an interval excluding 0,
over stock-days with at least 30 fills. The three group comparisons join
the December family. As in Stage 8, step 1 first asks whether the input
predicts the mid out of sample.

### Design data (2019–20; checks the mechanics, not evidence)

<!-- AUTO:stage8a_design -->
Pre-registered in docs/02 ("Stage 8a"); `scripts/robustness/stage8a.py`. Stage 8a = Stage 8 with the touch order-flow imbalance over the last 5 s, divided by the 5-min median touch depth (Cont–Kukanov–Stoikov, level 1), in place of the SPY/QQQ move; selective quoting, the widening, the placebo and the pass rule are Stage 8's. No rebates or fees. Runs: 2019-07-30. Step 1: 2019-01-30, 2019-03-27, 2019-07-30, 2019-08-30, 2019-10-18, 2019-10-30, 2019-12-30, 2020-01-30.

#### Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | ratio of sums (bps) | passes | one-sided p |
|---|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 2 (2) | stage8a | -0.111 [-0.148, -0.072] | 300-s blocks within each stock-day | -0.100 | no | 1.0000 |
| ETFs (SPY, QQQ, IWM) | 2 (2) | placebo | -0.115 [-0.174, -0.062] | 300-s blocks within each stock-day | -0.099 | no | 1.0000 |
| ETFs (SPY, QQQ, IWM) | 2 (2) | etf_ofi | -0.129 [-0.173, -0.088] | 300-s blocks within each stock-day | -0.117 | no | 1.0000 |
| large-tick stocks | 6 (6) | stage8a | -0.559 [-0.696, -0.413] | 300-s blocks within each stock-day | -0.529 | no | 1.0000 |
| large-tick stocks | 6 (6) | placebo | -0.497 [-0.613, -0.388] | 300-s blocks within each stock-day | -0.490 | no | 1.0000 |
| large-tick stocks | 6 (6) | etf_ofi | -0.578 [-0.757, -0.417] | 300-s blocks within each stock-day | -0.554 | no | 1.0000 |
| small-tick stocks | 4 (4) | stage8a | +8.485 [+1.358, +16.491] | 300-s blocks within each stock-day | +5.437 | PASSES | 0.0095 |
| small-tick stocks | 4 (4) | placebo | +0.219 [-8.713, +7.897] | 300-s blocks within each stock-day | +0.980 | no | 0.4753 |
| small-tick stocks | 4 (4) | etf_ofi | +1.484 [-3.499, +5.855] | 300-s blocks within each stock-day | +3.346 | no | 0.2754 |

**Verdicts (raw; the Benjamini–Hochberg correction over the December family is applied once, at the freeze):** ETFs (SPY, QQQ, IWM): does not pass; large-tick stocks: does not pass; small-tick stocks: PASSES. `etf_ofi` reported only.

#### Stage 8a − placebo, − Stage 8, − OFF (paired per stock-day; cluster bootstrap over stocks)

| group | comparison | net PnL (bps of notional) | realized (bps) | adverse / effective | fills |
|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | Stage 8a − placebo | +0.005 [-0.006, +0.016] | +0.005 [-0.016, +0.025] | -0.044 [-0.147, +0.060] | -244 [-367, -122] |
| ETFs (SPY, QQQ, IWM) | Stage 8a − stage8 | +0.034 [+0.021, +0.048] | +0.008 [+0.007, +0.010] | -0.042 [-0.058, -0.026] | +97 [+12, +182] |
| ETFs (SPY, QQQ, IWM) | Stage 8a − off | -0.015 [-0.028, -0.002] | -0.032 [-0.072, +0.008] | +0.118 [-0.040, +0.277] | -3,609 [-5,427, -1,791] |
| large-tick stocks | Stage 8a − placebo | -0.061 [-0.255, +0.090] | -0.165 [-0.328, -0.017] | +0.189 [+0.040, +0.327] | -269 [-372, -146] |
| large-tick stocks | Stage 8a − stage8 | -0.002 [-0.081, +0.076] | -0.047 [-0.178, +0.059] | +0.035 [-0.044, +0.125] | +177 [+85, +266] |
| large-tick stocks | Stage 8a − off | +0.038 [-0.072, +0.133] | -0.053 [-0.164, +0.029] | +0.033 [-0.055, +0.121] | -4,281 [-5,483, -3,170] |
| small-tick stocks | Stage 8a − placebo | +1.671 [-4.322, +7.663] | -1.184 [-3.484, +1.115] | +1.095 [-0.261, +2.596] | +6 [-0, +14] |
| small-tick stocks | Stage 8a − stage8 | +1.170 [-5.038, +8.057] | -1.933 [-5.887, +1.040] | +1.447 [-0.496, +4.118] | +2 [-0, +5] |
| small-tick stocks | Stage 8a − off | +3.817 [-1.984, +9.619] | +0.151 [-2.978, +3.279] | -0.571 [-2.792, +1.633] | -2,430 [-3,126, -2,016] |

#### Beside the pass rule

| group | run | fills | share of time quoting | dollar PnL (sum) | max drawdown (median) | net PnL with the sqrt unwind (bps, mean) |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | off | 10,748 | 0.998 | -1,004 | 506 | -0.096 |
| ETFs (SPY, QQQ, IWM) | stage8 | 3,336 | 0.478 | -458 | 233 | -0.145 |
| ETFs (SPY, QQQ, IWM) | stage8a | 3,530 | 0.478 | -357 | 184 | -0.110 |
| ETFs (SPY, QQQ, IWM) | placebo | 4,019 | 0.492 | -422 | 218 | -0.115 |
| ETFs (SPY, QQQ, IWM) | etf_ofi | 3,376 | 0.478 | -409 | 209 | -0.128 |
| large-tick stocks | off | 35,489 | 0.998 | -13,081 | 1,909 | -0.597 |
| large-tick stocks | stage8 | 8,745 | 0.446 | -3,208 | 507 | -0.557 |
| large-tick stocks | stage8a | 9,805 | 0.446 | -3,458 | 593 | -0.559 |
| large-tick stocks | placebo | 11,421 | 0.457 | -3,872 | 608 | -0.498 |
| large-tick stocks | etf_ofi | 7,103 | 0.446 | -2,749 | 415 | -0.581 |
| small-tick stocks | off | 9,815 | 0.998 | -12,023 | 3,048 | -1.101 |
| small-tick stocks | stage8 | 89 | 0.247 | +472 | 131 | +1.521 |
| small-tick stocks | stage8a | 96 | 0.247 | +511 | 117 | +2.691 |
| small-tick stocks | placebo | 70 | 0.255 | +91 | 238 | +0.992 |
| small-tick stocks | etf_ofi | 102 | 0.247 | +381 | 192 | +2.167 |

#### Step 1: does sign(beta_prior · x) predict the mid, with the OFI x?

Per stock-day over decisions from 10:10 to 15:50; beta from the training day. Hit rate: sign(beta_prior · x) against the forward mid move (decisions with x ≠ 0 and a move); the placebo uses x from 10 minutes earlier. Means over stock-days, cluster bootstrap over stocks.

| horizon (s) | in-day slope | hit rate | placebo hit rate | hit − placebo |
|---|---|---|---|---|
| 1 | +0.000 [+0.000, +0.000] | 0.5608 [0.5475, 0.5762] | 0.5003 [0.4989, 0.5018] | +0.0605 [+0.0473, +0.0759] |
| 5 | +0.000 [+0.000, +0.000] | 0.5451 [0.5348, 0.5568] | 0.4999 [0.4981, 0.5016] | +0.0453 [+0.0346, +0.0574] |
| 10 | +0.000 [+0.000, +0.000] | 0.5356 [0.5271, 0.5452] | 0.5001 [0.4986, 0.5016] | +0.0355 [+0.0270, +0.0454] |
| 30 | +0.000 [+0.000, +0.000] | 0.5189 [0.5135, 0.5250] | 0.4998 [0.4982, 0.5013] | +0.0191 [+0.0133, +0.0255] |
| 60 | +0.000 [+0.000, +0.000] | 0.5139 [0.5100, 0.5183] | 0.4998 [0.4982, 0.5014] | +0.0141 [+0.0098, +0.0192] |

**Reading (h = 5 s, beta's horizon):** the signal PREDICTS out of sample (hit-rate interval excluding 50% and above the placebo's).


#### Mechanics checks

PnL reconciles in 36 of 36 runs; |q| within the cap in 36 of 36; no quote and no fill up to 10:10 in 36 of 36. Stock-days without a beta: 2019-07-30 BYND (none: no earlier day).

Training days used for beta: 2019-03-27: 12 stock-days. Widened (h × 2): AMZN, FB, NFLX, TSLA.

Full tables: `outputs/robustness/stage8a_design/summary.md`.
<!-- /AUTO:stage8a_design -->

### Evaluation on the December block

<!-- AUTO:stage8a_december -->
Pre-registered in docs/02 ("Stage 8a"); `scripts/robustness/stage8a.py`. Stage 8a = Stage 8 with the touch order-flow imbalance over the last 5 s, divided by the 5-min median touch depth (Cont–Kukanov–Stoikov, level 1), in place of the SPY/QQQ move; selective quoting, the widening, the placebo and the pass rule are Stage 8's. No rebates or fees. Days: 2025-12-08.

#### Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | ratio of sums (bps) | passes | one-sided p |
|---|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 3 (3) | stage8a | -0.076 [-0.102, -0.048] | 300-s blocks within each stock-day | -0.063 | no | 1.0000 |
| ETFs (SPY, QQQ, IWM) | 3 (3) | placebo | -0.063 [-0.081, -0.044] | 300-s blocks within each stock-day | -0.048 | no | 1.0000 |
| ETFs (SPY, QQQ, IWM) | 3 (3) | etf_ofi | -0.085 [-0.110, -0.059] | 300-s blocks within each stock-day | -0.065 | no | 1.0000 |
| large-tick stocks | 13 (13) | stage8a | -2.726 [-4.779, -0.901] | cluster bootstrap over stocks | -0.036 | no | 1.0000 |
| large-tick stocks | 13 (13) | placebo | -2.767 [-5.063, -0.853] | cluster bootstrap over stocks | -0.558 | no | 1.0000 |
| large-tick stocks | 13 (13) | etf_ofi | -3.057 [-5.757, -0.694] | cluster bootstrap over stocks | -0.037 | no | 0.9995 |
| small-tick stocks | 25 (25) | stage8a | -2.773 [-4.717, -1.203] | cluster bootstrap over stocks | -1.197 | no | 1.0000 |
| small-tick stocks | 25 (25) | placebo | -1.718 [-5.375, +1.107] | cluster bootstrap over stocks | -0.867 | no | 0.8421 |
| small-tick stocks | 25 (25) | etf_ofi | -2.589 [-4.753, -0.684] | cluster bootstrap over stocks | -1.117 | no | 0.9970 |
| stress case | 1 (1) | stage8a | n/a | 300-s blocks within each stock-day | n/a | no | n/a |
| stress case | 1 (1) | placebo | n/a | 300-s blocks within each stock-day | n/a | no | n/a |
| stress case | 1 (1) | etf_ofi | n/a | 300-s blocks within each stock-day | n/a | no | n/a |

**Verdicts (raw; the Benjamini–Hochberg correction over the December family is applied once, at the freeze):** ETFs (SPY, QQQ, IWM): does not pass; large-tick stocks: does not pass; small-tick stocks: does not pass; stress case: does not pass. `etf_ofi` reported only.

#### Stage 8a − placebo, − Stage 8, − OFF (paired per stock-day; cluster bootstrap over stocks)

| group | comparison | net PnL (bps of notional) | realized (bps) | adverse / effective | fills |
|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | Stage 8a − placebo | -0.014 [-0.024, -0.003] | -0.007 [-0.013, +0.002] | +0.064 [-0.008, +0.136] | -967 [-1,201, -701] |
| ETFs (SPY, QQQ, IWM) | Stage 8a − stage8 | +0.003 [-0.002, +0.011] | +0.001 [-0.015, +0.018] | -0.043 [-0.200, +0.075] | +822 [+494, +1,159] |
| ETFs (SPY, QQQ, IWM) | Stage 8a − off | +0.004 [+0.000, +0.008] | +0.011 [-0.003, +0.024] | -0.078 [-0.243, +0.064] | -15,786 [-19,488, -9,126] |
| large-tick stocks | Stage 8a − placebo | +0.041 [-1.321, +1.105] | +0.293 [-0.587, +1.459] | -0.023 [-0.329, +0.255] | +8 [-240, +307] |
| large-tick stocks | Stage 8a − stage8 | +0.371 [-0.721, +1.418] | -0.181 [-0.542, +0.130] | +0.071 [-0.126, +0.274] | +787 [+62, +2,093] |
| large-tick stocks | Stage 8a − off | -0.646 [-1.694, +0.264] | +0.682 [-0.186, +1.951] | -0.187 [-0.451, +0.037] | -12,619 [-26,817, -2,231] |
| small-tick stocks | Stage 8a − placebo | +3.521 [-3.353, +12.569] | +0.775 [-0.225, +1.928] | -0.226 [-0.605, +0.163] | -18 [-46, +7] |
| small-tick stocks | Stage 8a − stage8 | -0.309 [-1.022, +0.334] | +0.050 [-0.302, +0.380] | +0.192 [-0.090, +0.536] | +7 [-16, +26] |
| small-tick stocks | Stage 8a − off | +5.471 [-1.279, +14.652] | -0.045 [-1.093, +0.998] | -0.188 [-0.601, +0.220] | -3,160 [-4,969, -1,830] |
| stress case | Stage 8a − placebo | n/a | n/a | n/a | +0 [n/a, n/a] |
| stress case | Stage 8a − stage8 | n/a | n/a | n/a | +0 [n/a, n/a] |
| stress case | Stage 8a − off | n/a | n/a | n/a | -536 [n/a, n/a] |

#### Beside the pass rule

| group | run | fills | share of time quoting | dollar PnL (sum) | max drawdown (median) | net PnL with the sqrt unwind (bps, mean) |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | off | 82,206 | 0.998 | -9,156 | 3,304 | -0.081 |
| ETFs (SPY, QQQ, IWM) | stage8 | 32,381 | 0.517 | -3,423 | 1,178 | -0.079 |
| ETFs (SPY, QQQ, IWM) | stage8a | 34,847 | 0.517 | -3,390 | 1,311 | -0.076 |
| ETFs (SPY, QQQ, IWM) | placebo | 37,748 | 0.531 | -2,883 | 1,139 | -0.063 |
| ETFs (SPY, QQQ, IWM) | etf_ofi | 32,061 | 0.517 | -3,307 | 1,161 | -0.085 |
| large-tick stocks | off | 193,103 | 0.998 | -31,682 | 901 | -2.102 |
| large-tick stocks | stage8 | 18,828 | 0.472 | -1,863 | 334 | -3.195 |
| large-tick stocks | stage8a | 29,060 | 0.472 | -467 | 324 | -2.839 |
| large-tick stocks | placebo | 28,958 | 0.486 | -6,965 | 345 | -2.904 |
| large-tick stocks | etf_ofi | 19,088 | 0.472 | -264 | 298 | -3.157 |
| small-tick stocks | off | 84,397 | 0.998 | -46,624 | 1,654 | -1.619 |
| small-tick stocks | stage8 | 5,233 | 0.267 | -4,007 | 233 | +3.938 |
| small-tick stocks | stage8a | 5,401 | 0.267 | -4,165 | 240 | +3.614 |
| small-tick stocks | placebo | 5,853 | 0.281 | -3,273 | 182 | +0.107 |
| small-tick stocks | etf_ofi | 5,269 | 0.267 | -3,728 | 218 | +4.223 |
| stress case | off | 536 | 0.998 | -975 | 1,297 | -14.193 |
| stress case | stage8 | 0 | 0.771 | +0 | 0 | n/a |
| stress case | stage8a | 0 | 0.771 | +0 | 0 | n/a |
| stress case | placebo | 0 | 0.768 | +0 | 0 | n/a |
| stress case | etf_ofi | 0 | 0.771 | +0 | 0 | n/a |

#### Step 1: does sign(beta_prior · x) predict the mid, with the OFI x?

Per stock-day over decisions from 10:10 to 15:50; beta from the training day. Hit rate: sign(beta_prior · x) against the forward mid move (decisions with x ≠ 0 and a move); the placebo uses x from 10 minutes earlier. Means over stock-days, cluster bootstrap over stocks.

| horizon (s) | in-day slope | hit rate | placebo hit rate | hit − placebo |
|---|---|---|---|---|
| 1 | +0.000 [+0.000, +0.000] | 0.5453 [0.5188, 0.5764] | 0.5041 [0.4985, 0.5099] | +0.0412 [+0.0140, +0.0719] |
| 5 | +0.000 [+0.000, +0.000] | 0.5452 [0.5220, 0.5724] | 0.5001 [0.4943, 0.5059] | +0.0451 [+0.0197, +0.0760] |
| 10 | +0.000 [+0.000, +0.000] | 0.5390 [0.5186, 0.5635] | 0.4997 [0.4932, 0.5059] | +0.0394 [+0.0185, +0.0657] |
| 30 | +0.000 [+0.000, +0.000] | 0.5243 [0.5086, 0.5435] | 0.4997 [0.4938, 0.5050] | +0.0246 [+0.0066, +0.0477] |
| 60 | +0.000 [+0.000, +0.000] | 0.5203 [0.5079, 0.5353] | 0.5023 [0.4973, 0.5072] | +0.0180 [+0.0034, +0.0360] |

**Reading (h = 5 s, beta's horizon):** the signal PREDICTS out of sample (hit-rate interval excluding 50% and above the placebo's).


#### Mechanics checks

PnL reconciles in 126 of 126 runs; |q| within the cap in 126 of 126; no quote and no fill up to 10:10 in 126 of 126. Stock-days without a beta: none.

Training days used for beta: 2020-01-30: 42 stock-days. Widened (h × 2): AAPL, AMZN, BABA, BYND, CGNX, COF, EA, FB, FIS, FISV, JPM, NFLX, NVDA, NXPI, PG, PYPL, SSNC, TSLA, TXN, V.

Full tables: `outputs/robustness/stage8a_december/summary.md`.
<!-- /AUTO:stage8a_december -->

**Reading:** PLACEHOLDER (Stage 8a on December: write after the results).

## Stage 8b: staying out when order flow self-excites or the book is shocked (designed on 2019–20, evaluated on December only)

Stage 8 plus two stay-out conditions, both fixed in advance:
- **self-exciting order flow:** the branching ratio of a Hawkes process
  (exponential kernel) fitted to market-order arrivals over the last
  300 s at every whole minute. The maker stays out while it is in the
  day's top 10% so far.
- **a book shock:** the spread at least twice, or the touch depth at most
  half, its median over the previous 5 minutes. The maker stays out until
  30 s after the last shocked second.

The placebo takes every input 10 minutes earlier. Each condition alone is
a variant, reported only. The pass rule is Stage 8's, per group; the
three group comparisons join the December family.

### Design data (2019–20; checks the mechanics, not evidence)

<!-- AUTO:stage8b_design -->
Pre-registered in docs/02 ("Stage 8b"); `scripts/robustness/stage8b.py`. Stage 8b = Stage 8 + out while the Hawkes branching ratio of market-order arrivals is in the day's top 10% so far, or within 30 s of a book shock (spread ≥ 2× or depth ≤ 0.5× its trailing 5-min median); the placebo takes every input 10 minutes earlier. No rebates or fees. Days: 2019-07-30.

#### Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | ratio of sums (bps) | passes | one-sided p |
|---|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 2 (2) | stage8b | -0.168 [-0.393, +0.077] | 300-s blocks within each stock-day | -0.163 | no | 0.9150 |
| ETFs (SPY, QQQ, IWM) | 2 (2) | placebo | -0.120 [-0.360, +0.095] | 300-s blocks within each stock-day | -0.110 | no | 0.8436 |
| ETFs (SPY, QQQ, IWM) | 2 (2) | hawkes | -0.181 [-0.232, -0.137] | 300-s blocks within each stock-day | -0.148 | no | 1.0000 |
| ETFs (SPY, QQQ, IWM) | 2 (2) | shock | -0.161 [-0.504, +0.184] | 300-s blocks within each stock-day | -0.145 | no | 0.8296 |
| large-tick stocks | 6 (6) | stage8b | -0.212 [-1.017, +0.651] | 300-s blocks within each stock-day | -0.525 | no | 0.6682 |
| large-tick stocks | 6 (6) | placebo | -0.384 [-0.631, -0.127] | 300-s blocks within each stock-day | -0.557 | no | 0.9985 |
| large-tick stocks | 6 (6) | hawkes | -0.534 [-0.688, -0.388] | 300-s blocks within each stock-day | -0.490 | no | 1.0000 |
| large-tick stocks | 6 (6) | shock | -0.198 [-0.969, +0.623] | 300-s blocks within each stock-day | -0.575 | no | 0.6592 |
| small-tick stocks | 4 (4) | stage8b | n/a | 300-s blocks within each stock-day | -1.594 | no | n/a |
| small-tick stocks | 4 (4) | placebo | n/a | 300-s blocks within each stock-day | +31.456 | no | n/a |
| small-tick stocks | 4 (4) | hawkes | +6.071 [+1.653, +10.614] | 300-s blocks within each stock-day | +4.924 | PASSES | 0.0025 |
| small-tick stocks | 4 (4) | shock | n/a | 300-s blocks within each stock-day | -1.594 | no | n/a |

**Verdicts (raw; the Benjamini–Hochberg correction over the December family is applied once, at the freeze):** ETFs (SPY, QQQ, IWM): does not pass; large-tick stocks: does not pass; small-tick stocks: does not pass. `hawkes`, `shock` reported only.

#### Stage 8b − placebo, − Stage 8, − OFF (paired per stock-day; cluster bootstrap over stocks)

| group | comparison | net PnL (bps of notional) | realized (bps) | adverse / effective | fills |
|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | Stage 8b − placebo | -0.047 [-0.053, -0.042] | -0.152 [-0.288, -0.016] | +0.600 [+0.086, +1.114] | -54 [-74, -35] |
| ETFs (SPY, QQQ, IWM) | Stage 8b − stage8 | -0.023 [-0.023, -0.022] | -0.115 [-0.146, -0.084] | +0.538 [+0.508, +0.568] | -1,460 [-2,162, -757] |
| ETFs (SPY, QQQ, IWM) | Stage 8b − off | -0.072 [-0.098, -0.045] | -0.155 [-0.224, -0.086] | +0.698 [+0.525, +0.872] | -5,166 [-7,771, -2,560] |
| large-tick stocks | Stage 8b − placebo | +0.172 [-0.230, +0.608] | -0.129 [-0.531, +0.217] | +0.474 [-0.288, +1.638] | -120 [-264, -9] |
| large-tick stocks | Stage 8b − stage8 | +0.345 [+0.013, +0.756] | -0.059 [-0.372, +0.207] | +0.311 [-0.264, +1.175] | -792 [-1,237, -446] |
| large-tick stocks | Stage 8b − off | +0.385 [+0.037, +0.838] | -0.065 [-0.358, +0.172] | +0.308 [-0.285, +1.171] | -5,250 [-6,716, -3,911] |
| small-tick stocks | Stage 8b − placebo | -8.656 [n/a, n/a] | -1.544 [n/a, n/a] | +0.787 [n/a, n/a] | -2 [-6, +2] |
| small-tick stocks | Stage 8b − stage8 | +5.008 [+4.648, +5.368] | +1.473 [-1.940, +4.885] | -1.270 [-3.525, +0.985] | -20 [-36, -4] |
| small-tick stocks | Stage 8b − off | +1.533 [-8.961, +12.027] | +2.979 [-1.883, +7.841] | -3.309 [-7.065, +0.447] | -2,452 [-3,159, -2,031] |

#### Beside the pass rule

| group | run | fills | share of time quoting | dollar PnL (sum) | max drawdown (median) | net PnL with the sqrt unwind (bps, mean) |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | off | 10,748 | 0.998 | -1,004 | 506 | -0.096 |
| ETFs (SPY, QQQ, IWM) | stage8 | 3,336 | 0.478 | -458 | 233 | -0.145 |
| ETFs (SPY, QQQ, IWM) | stage8b | 417 | 0.075 | -75 | 48 | -0.167 |
| ETFs (SPY, QQQ, IWM) | placebo | 526 | 0.075 | -68 | 51 | -0.117 |
| ETFs (SPY, QQQ, IWM) | hawkes | 2,948 | 0.422 | -438 | 221 | -0.181 |
| ETFs (SPY, QQQ, IWM) | shock | 489 | 0.086 | -80 | 52 | -0.157 |
| large-tick stocks | off | 35,489 | 0.998 | -13,081 | 1,909 | -0.597 |
| large-tick stocks | stage8 | 8,745 | 0.446 | -3,208 | 507 | -0.557 |
| large-tick stocks | stage8b | 3,991 | 0.246 | -1,229 | 254 | -0.212 |
| large-tick stocks | placebo | 4,714 | 0.247 | -1,604 | 367 | -0.386 |
| large-tick stocks | hawkes | 7,472 | 0.390 | -2,525 | 451 | -0.535 |
| large-tick stocks | shock | 4,749 | 0.287 | -1,590 | 415 | -0.196 |
| small-tick stocks | off | 9,815 | 0.998 | -12,023 | 3,048 | -1.101 |
| small-tick stocks | stage8 | 89 | 0.247 | +472 | 131 | +1.521 |
| small-tick stocks | stage8b | 9 | 0.050 | -13 | 32 | +0.402 |
| small-tick stocks | placebo | 15 | 0.053 | +579 | 53 | +34.771 |
| small-tick stocks | hawkes | 89 | 0.239 | +472 | 131 | +1.521 |
| small-tick stocks | shock | 9 | 0.052 | -13 | 32 | +0.402 |

#### The two conditions

Per stock-day: the fitted branching ratio's 10th percentile, median and 90th percentile over the day's fits (every whole minute from 9:35, last 300 s), the share of fits that are NaN (fewer than 50 events or no convergence), the share of seconds shocked, and, of the decisions where Stage 8 quotes, the share each condition keeps out. Means over stock-days.

| group | stock-days | alpha p10 | alpha median | alpha p90 | NaN fits | shocked seconds | out: Hawkes | out: shock | out: both |
|---|---|---|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 2 | 0.251 | 0.352 | 0.490 | 0.032 | 0.143 | 0.127 | 0.844 | 0.866 |
| large-tick stocks | 6 | 0.338 | 0.434 | 0.535 | 0.051 | 0.075 | 0.127 | 0.430 | 0.516 |
| small-tick stocks | 4 | 0.399 | 0.485 | 0.563 | 0.000 | 0.155 | 0.033 | 0.800 | 0.807 |

#### Mechanics checks

PnL reconciles in 48 of 48 runs; |q| within the cap in 48 of 48; no quote and no fill up to 10:10 in 48 of 48. Stock-days without a beta: 2019-07-30 BYND (none: no earlier day).

Training days used for beta: 2019-03-27: 12 stock-days. Widened (h × 2): AMZN, FB, NFLX, TSLA.

Full tables: `outputs/robustness/stage8b_design/summary.md`.
<!-- /AUTO:stage8b_design -->

### Evaluation on the December block

<!-- AUTO:stage8b_december -->
Pre-registered in docs/02 ("Stage 8b"); `scripts/robustness/stage8b.py`. Stage 8b = Stage 8 + out while the Hawkes branching ratio of market-order arrivals is in the day's top 10% so far, or within 30 s of a book shock (spread ≥ 2× or depth ≤ 0.5× its trailing 5-min median); the placebo takes every input 10 minutes earlier. No rebates or fees. Days: 2025-12-08.

#### Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | ratio of sums (bps) | passes | one-sided p |
|---|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 3 (3) | stage8b | +0.187 [-0.922, +1.239] | 300-s blocks within each stock-day | -0.107 | no | 0.3698 |
| ETFs (SPY, QQQ, IWM) | 3 (3) | placebo | +0.399 [-0.734, +1.487] | 300-s blocks within each stock-day | -0.081 | no | 0.2479 |
| ETFs (SPY, QQQ, IWM) | 3 (3) | hawkes | -0.083 [-0.107, -0.058] | 300-s blocks within each stock-day | -0.069 | no | 1.0000 |
| ETFs (SPY, QQQ, IWM) | 3 (3) | shock | -0.080 [-0.868, +0.660] | 300-s blocks within each stock-day | -0.096 | no | 0.5802 |
| large-tick stocks | 13 (13) | stage8b | -2.380 [-5.508, +0.353] | cluster bootstrap over stocks | -0.970 | no | 0.9525 |
| large-tick stocks | 13 (13) | placebo | -2.064 [-4.685, +0.163] | cluster bootstrap over stocks | -0.710 | no | 0.9530 |
| large-tick stocks | 13 (13) | hawkes | -3.187 [-5.871, -0.880] | cluster bootstrap over stocks | -0.347 | no | 0.9990 |
| large-tick stocks | 13 (13) | shock | -2.081 [-5.232, +0.652] | cluster bootstrap over stocks | -0.566 | no | 0.9210 |
| small-tick stocks | 25 (25) | stage8b | -2.746 [-9.750, +5.407] | 300-s blocks within each stock-day | -1.185 | no | 0.7536 |
| small-tick stocks | 25 (25) | placebo | +0.848 [-3.851, +5.439] | 300-s blocks within each stock-day | -0.102 | no | 0.3653 |
| small-tick stocks | 25 (25) | hawkes | -3.975 [-8.397, -0.658] | cluster bootstrap over stocks | -1.427 | no | 0.9950 |
| small-tick stocks | 25 (25) | shock | -2.695 [-9.669, +5.411] | 300-s blocks within each stock-day | -0.963 | no | 0.7521 |
| stress case | 1 (1) | stage8b | n/a | 300-s blocks within each stock-day | n/a | no | n/a |
| stress case | 1 (1) | placebo | n/a | 300-s blocks within each stock-day | n/a | no | n/a |
| stress case | 1 (1) | hawkes | n/a | 300-s blocks within each stock-day | n/a | no | n/a |
| stress case | 1 (1) | shock | n/a | 300-s blocks within each stock-day | n/a | no | n/a |

**Verdicts (raw; the Benjamini–Hochberg correction over the December family is applied once, at the freeze):** ETFs (SPY, QQQ, IWM): does not pass; large-tick stocks: does not pass; small-tick stocks: does not pass; stress case: does not pass. `hawkes`, `shock` reported only.

#### Stage 8b − placebo, − Stage 8, − OFF (paired per stock-day; cluster bootstrap over stocks)

| group | comparison | net PnL (bps of notional) | realized (bps) | adverse / effective | fills |
|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | Stage 8b − placebo | -0.212 [-0.583, -0.015] | -0.196 [-0.472, +0.017] | +2.537 [-0.085, +5.886] | -62 [-137, +36] |
| ETFs (SPY, QQQ, IWM) | Stage 8b − stage8 | +0.267 [-0.036, +0.856] | -0.192 [-0.522, +0.011] | +2.461 [-0.057, +6.556] | -9,641 [-14,351, -3,230] |
| ETFs (SPY, QQQ, IWM) | Stage 8b − off | +0.268 [-0.038, +0.860] | -0.182 [-0.515, +0.037] | +2.426 [-0.186, +6.513] | -26,250 [-33,909, -12,850] |
| large-tick stocks | Stage 8b − placebo | -1.596 [-3.569, +0.490] | -0.356 [-2.119, +1.322] | +0.612 [-0.437, +2.237] | -103 [-248, -2] |
| large-tick stocks | Stage 8b − stage8 | -1.720 [-6.016, +1.052] | -0.786 [-2.227, +0.116] | +0.480 [-0.073, +1.377] | -1,143 [-2,155, -345] |
| large-tick stocks | Stage 8b − off | -2.736 [-8.524, +1.176] | +0.077 [-1.978, +1.930] | +0.222 [-0.484, +1.267] | -14,548 [-30,746, -2,798] |
| small-tick stocks | Stage 8b − placebo | -1.292 [-14.668, +14.769] | -0.168 [-2.707, +2.604] | +0.442 [-0.499, +1.475] | +2 [-1, +6] |
| small-tick stocks | Stage 8b − stage8 | +1.462 [-7.479, +13.922] | +1.066 [-0.146, +2.289] | -0.692 [-2.089, +0.255] | -177 [-282, -89] |
| small-tick stocks | Stage 8b − off | +3.996 [-7.598, +17.751] | +1.052 [-0.302, +2.511] | -1.030 [-2.338, -0.152] | -3,344 [-5,213, -1,983] |
| stress case | Stage 8b − placebo | n/a | n/a | n/a | +0 [n/a, n/a] |
| stress case | Stage 8b − stage8 | n/a | n/a | n/a | +0 [n/a, n/a] |
| stress case | Stage 8b − off | n/a | n/a | n/a | -536 [n/a, n/a] |

#### Beside the pass rule

| group | run | fills | share of time quoting | dollar PnL (sum) | max drawdown (median) | net PnL with the sqrt unwind (bps, mean) |
|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | off | 82,206 | 0.998 | -9,156 | 3,304 | -0.081 |
| ETFs (SPY, QQQ, IWM) | stage8 | 32,381 | 0.517 | -3,423 | 1,178 | -0.079 |
| ETFs (SPY, QQQ, IWM) | stage8b | 3,457 | 0.090 | -581 | 288 | +0.195 |
| ETFs (SPY, QQQ, IWM) | placebo | 3,644 | 0.092 | -469 | 211 | +0.405 |
| ETFs (SPY, QQQ, IWM) | hawkes | 29,072 | 0.466 | -3,253 | 1,141 | -0.083 |
| ETFs (SPY, QQQ, IWM) | shock | 4,174 | 0.103 | -634 | 288 | -0.072 |
| large-tick stocks | off | 193,103 | 0.998 | -31,682 | 901 | -2.102 |
| large-tick stocks | stage8 | 18,828 | 0.472 | -1,863 | 334 | -3.195 |
| large-tick stocks | stage8b | 3,975 | 0.268 | -1,425 | 191 | -4.920 |
| large-tick stocks | placebo | 5,312 | 0.273 | -1,480 | 180 | -3.254 |
| large-tick stocks | hawkes | 17,204 | 0.451 | -2,367 | 294 | -3.282 |
| large-tick stocks | shock | 4,277 | 0.276 | -883 | 191 | -4.643 |
| small-tick stocks | off | 84,397 | 0.998 | -46,624 | 1,654 | -1.619 |
| small-tick stocks | stage8 | 5,233 | 0.267 | -4,007 | 233 | +3.938 |
| small-tick stocks | stage8b | 796 | 0.075 | -500 | 107 | +1.945 |
| small-tick stocks | placebo | 740 | 0.081 | -40 | 68 | +1.936 |
| small-tick stocks | hawkes | 4,972 | 0.257 | -4,469 | 254 | +3.312 |
| small-tick stocks | shock | 838 | 0.078 | -424 | 111 | -0.626 |
| stress case | off | 536 | 0.998 | -975 | 1,297 | -14.193 |
| stress case | stage8 | 0 | 0.771 | +0 | 0 | n/a |
| stress case | stage8b | 0 | 0.725 | +0 | 0 | n/a |
| stress case | placebo | 0 | 0.723 | +0 | 0 | n/a |
| stress case | hawkes | 0 | 0.771 | +0 | 0 | n/a |
| stress case | shock | 0 | 0.725 | +0 | 0 | n/a |

#### The two conditions

Per stock-day: the fitted branching ratio's 10th percentile, median and 90th percentile over the day's fits (every whole minute from 9:35, last 300 s), the share of fits that are NaN (fewer than 50 events or no convergence), the share of seconds shocked, and, of the decisions where Stage 8 quotes, the share each condition keeps out. Means over stock-days.

| group | stock-days | alpha p10 | alpha median | alpha p90 | NaN fits | shocked seconds | out: Hawkes | out: shock | out: both |
|---|---|---|---|---|---|---|---|---|---|
| ETFs (SPY, QQQ, IWM) | 3 | 0.335 | 0.383 | 0.456 | 0.000 | 0.144 | 0.079 | 0.810 | 0.830 |
| large-tick stocks | 13 | 0.408 | 0.499 | 0.603 | 0.455 | 0.099 | 0.053 | 0.464 | 0.481 |
| small-tick stocks | 25 | 0.453 | 0.557 | 0.660 | 0.237 | 0.242 | 0.043 | 0.725 | 0.737 |
| stress case | 1 | 0.617 | 0.620 | 0.624 | 0.995 | 0.068 | 0.000 | 0.063 | 0.063 |

#### Mechanics checks

PnL reconciles in 168 of 168 runs; |q| within the cap in 168 of 168; no quote and no fill up to 10:10 in 168 of 168. Stock-days without a beta: none.

Training days used for beta: 2020-01-30: 42 stock-days. Widened (h × 2): AAPL, AMZN, BABA, BYND, CGNX, COF, EA, FB, FIS, FISV, JPM, NFLX, NVDA, NXPI, PG, PYPL, SSNC, TSLA, TXN, V.

Full tables: `outputs/robustness/stage8b_december/summary.md`.
<!-- /AUTO:stage8b_december -->

**Reading:** PLACEHOLDER (Stage 8b on December: write after the results).

## A taker on extreme imbalance (a separate strategy, not market making; evaluated on December only)

The touch imbalance predicts the next mid change (Stage 5, step 1), but a
maker in the queue could not profit from it. This strategy takes instead.
- When flat and `|I| ≥ 0.8` at a decision from 10:10 to 15:50, it crosses
  the spread at the touch: $20,000, capped at the displayed size.
- It holds 5 s and crosses back, paying the full spread both ways, with
  zero latency and no fees or rebates.
- The placebo enters on the imbalance 10 minutes earlier. A variant exits
  at the first mid change (reported only).

It passes in a tick group if the mean net PnL per traded notional is
above 0 with an interval excluding 0, over stock-days with at least 30
round trips. The two group comparisons join the December family.

**Every assumption favours the taker.** It trades at the displayed touch
with zero latency, never walks the book, pays no taker fee, and its exit
is not capped by the displayed size. A real taker would do worse. So a
loss here is a strong result. A profit would have to survive those
assumptions before it meant anything.

### Design data (2019–20; checks the mechanics, not evidence)

<!-- AUTO:taker_design -->
Pre-registered in docs/02 ("Taker on extreme imbalance"); `scripts/robustness/taker.py`. A separate strategy, not market making: when flat and |I| ≥ 0.8 at a decision from 10:10 to 15:50, cross at the touch ($20,000, capped at the displayed size), hold 5 s, cross back; the full spread both ways, zero latency, no rebates or fees. The placebo takes the entry and its direction from I 10 minutes earlier. Days: 2019-07-30.

#### Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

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

#### Taker − placebo (paired per stock-day; cluster bootstrap over stocks)

| group | net PnL (bps of notional) | mid move (bps) | spread paid (bps) | round trips |
|---|---|---|---|---|
| large-tick stocks | +0.646 [+0.376, +0.925] | +0.625 [+0.351, +0.911] | -0.021 [-0.032, -0.013] | +778 [+635, +913] |
| small-tick stocks | +0.267 [+0.155, +0.378] | +0.130 [+0.092, +0.171] | -0.137 [-0.244, -0.030] | +636 [+536, +734] |
| stress case | +1.360 [n/a, n/a] | +1.380 [n/a, n/a] | +0.020 [n/a, n/a] | +443 [n/a, n/a] |

#### Beside the pass rule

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

#### Mechanics checks

PnL equals the mid move minus the spread paid in 39 of 39 runs. Stock-days with fewer than 30 round trips (left out of the mean): none.

Full tables: `outputs/robustness/taker_design/summary.md`.
<!-- /AUTO:taker_design -->

### Evaluation on the December block

<!-- AUTO:taker_december -->
Pre-registered in docs/02 ("Taker on extreme imbalance"); `scripts/robustness/taker.py`. A separate strategy, not market making: when flat and |I| ≥ 0.8 at a decision from 10:10 to 15:50, cross at the touch ($20,000, capped at the displayed size), hold 5 s, cross back; the full spread both ways, zero latency, no rebates or fees. The placebo takes the entry and its direction from I 10 minutes earlier. Days: 2025-12-08.

#### Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)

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

#### Taker − placebo (paired per stock-day; cluster bootstrap over stocks)

| group | net PnL (bps of notional) | mid move (bps) | spread paid (bps) | round trips |
|---|---|---|---|---|
| large-tick stocks | +1.685 [+0.703, +3.110] | +1.805 [+0.750, +3.370] | +0.120 [+0.004, +0.273] | +703 [+493, +923] |
| small-tick stocks | +0.149 [+0.054, +0.240] | +0.162 [+0.094, +0.223] | +0.013 [-0.055, +0.094] | +636 [+546, +733] |
| stress case | +1.109 [n/a, n/a] | +1.679 [n/a, n/a] | +0.569 [n/a, n/a] | +67 [n/a, n/a] |

#### Beside the pass rule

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

#### Mechanics checks

PnL equals the mid move minus the spread paid in 126 of 126 runs. Stock-days with fewer than 30 round trips (left out of the mean): none.

Full tables: `outputs/robustness/taker_december/summary.md`.
<!-- /AUTO:taker_december -->

**Reading:** PLACEHOLDER (the taker on December: write after the results).

## Imbalance-timed cancels and joining newly formed levels (designed on 2019–20, evaluated on December only)

Two passive uses of the book, each starting from the headline maker
(OFF). Our own exploratory data did not support either one, and the spec
says so before any run.
- **Cancels:** pull the quote on the side the touch imbalance leans
  against (`|I| ≥ 0.8`) and re-post when it eases. The placebo reads the
  imbalance 10 minutes earlier.
- **Joins:** when a new best price forms on a side, join it at once, near
  the front of its queue, if OFF's quote is within one tick of it. The
  placebo joins the existing touch, as often, at random decisions where
  the level is not new.

Each passes only if both hold, as for queue priority: (a) it lowers
adverse selection / effective half-spread against its placebo, and (b)
it raises net PnL per traded notional against OFF, each with an interval
excluding 0. The four conditions join the December family.

### Design data (2019–20; checks the mechanics, not evidence)

<!-- AUTO:book_rules_design -->
Pre-registered in docs/02 ("Imbalance-timed cancels and joining newly formed levels"); `scripts/robustness/book_rules.py`. Both start from the headline maker (OFF) with its calibration and queue fills. Per stock-day differences, cluster bootstrap over stocks, all but the stress case. Days: 2019-07-30.

Our exploratory data did not support either test, as the spec states before any run.

#### Pass rules (fixed before any run)

| test | (a) X − placebo, adverse / effective [95% CI] | one-sided p | (b) X − OFF, net PnL (bps) [95% CI] | one-sided p | outcome (raw) |
|---|---|---|---|---|---|
| cancel | -0.022 [-0.079, +0.028] (does not) | 0.2254 | -0.012 [-0.030, +0.003] (does not) | 0.9240 | **no evidence** |
| join | +0.005 [-0.011, +0.021] (does not) | 0.7161 | +0.006 [-0.002, +0.015] (does not) | 0.0785 | **no evidence** |

The Benjamini–Hochberg correction over the December family (these four conditions included) is applied once, at the freeze.

#### By tick group (beside the pass rule)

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

#### Beside the pass rules

Share of decisions with a side pulled (mean over stock-days): cancel 0.190, placebo 0.171. Joins made (flag set and OFF's quote within a tick) / flagged decision sides (moved from OFF's price): join 209,569 / 308,872 (96,532); join_placebo 216,645 / 308,872 (96,318).

**Mechanics checks:** PnL reconciles in 65 of 65 runs; |q| within the cap in 65 of 65; decision sides pulled but holding an order: 0; joins more than one tick from OFF's quote: 0; other quotes not OFF's: 0; placebo join flags on a new level: 0; placebo flag counts equal to the join's in 13 of 13 stock-days.

Full tables: `outputs/robustness/book_rules_design/summary.md`.
<!-- /AUTO:book_rules_design -->

### Evaluation on the December block

<!-- AUTO:book_rules_december -->
Pre-registered in docs/02 ("Imbalance-timed cancels and joining newly formed levels"); `scripts/robustness/book_rules.py`. Both start from the headline maker (OFF) with its calibration and queue fills. Per stock-day differences, cluster bootstrap over stocks, all but the stress case. Days: 2025-12-08.

Our exploratory data did not support either test, as the spec states before any run.

#### Pass rules (fixed before any run)

| test | (a) X − placebo, adverse / effective [95% CI] | one-sided p | (b) X − OFF, net PnL (bps) [95% CI] | one-sided p | outcome (raw) |
|---|---|---|---|---|---|
| cancel | +0.012 [-0.030, +0.052] (does not) | 0.7126 | -0.051 [-0.107, -0.003] (does not) | 0.9835 | **no evidence** |
| join | +0.002 [-0.011, +0.013] (does not) | 0.6117 | -0.007 [-0.023, +0.005] (does not) | 0.8561 | **no evidence** |

The Benjamini–Hochberg correction over the December family (these four conditions included) is applied once, at the freeze.

#### By tick group (beside the pass rule)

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

#### Beside the pass rules

Share of decisions with a side pulled (mean over stock-days): cancel 0.191, placebo 0.192. Joins made (flag set and OFF's quote within a tick) / flagged decision sides (moved from OFF's price): join 1,452,443 / 1,820,904 (674,546); join_placebo 1,482,869 / 1,820,904 (645,281).

**Mechanics checks:** PnL reconciles in 210 of 210 runs; |q| within the cap in 210 of 210; decision sides pulled but holding an order: 0; joins more than one tick from OFF's quote: 0; other quotes not OFF's: 0; placebo join flags on a new level: 0; placebo flag counts equal to the join's in 42 of 42 stock-days.

Full tables: `outputs/robustness/book_rules_december/summary.md`.
<!-- /AUTO:book_rules_december -->

**Reading:** PLACEHOLDER (cancels and joins on December: write after the
results).

## A learned maker: cross-entropy policy search over a linear quoting policy (trained on 2019–20, evaluated on December only)

This is a cross-entropy policy search over a six-parameter linear
quoting policy. It is not deep RL: there is no neural network and no
value function.
- **State:** the inventory as a share of the cap, and the touch
  imbalance.
- **Policy:** the quotes' centre and half-width, in units of the
  calibrated half-spread, each linear in the state. Plain A–S is one
  point of the family, and the search starts there.
- **Reward:** net dollar PnL per stock-day, with the headline accounting.
- **Training:** AAPL, MSFT, FB and TSLA on three 2019 days; 10 iterations
  of 16 candidates; the learned policy is the final mean. It is committed
  before any December run.
- **Placebo:** the learned policy with the imbalance read 10 minutes
  earlier.

It passes only if it raises net dollar PnL per stock-day against both
plain A–S (OFF) and the placebo, each with an interval excluding 0. The
two conditions join the December family. Beside the dollar primary, the
same two differences are given in bps of traded notional, as a secondary
metric outside the pass rule (added at the user's request before any
December run).
- **Units:** the six parameters are in units of the half-spread `h`,
  and so is the search's standard-deviation floor. The floor keeps the
  search's draws from collapsing onto one point. It does not bound the
  quoted spread.
- **Quoting at the touch:** on a one-cent stock with a one-tick spread,
  the policy can still quote at the touch. At plain A–S with no inventory
  it posts exactly the best bid and offer.

### Training (2019–20; design data, not evidence)

<!-- AUTO:cem_training -->
Pre-registered in docs/02. A cross-entropy search over a six-parameter linear quoting policy (not deep RL), trained on AAPL, MSFT, FB, TSLA on 2019-07-30, 2019-10-30, 2019-12-30: 10 iterations of 16 candidates, elite 4, seed 0. Reward: mean net dollar PnL per stock-day (headline accounting). Run time 5.94 h.

**Learned theta** (units of h; centre: intercept, q/cap, I; half-width: intercept, |q|/cap, |I|): +0.710, -3.680, -0.015, +1.317, +0.980, +0.917. Plain A–S: +0.000, -4.000, +0.000, +0.000, +0.000, +0.000.

#### Training curve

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

#### In sample: OFF, plain A–S as the policy, CEM (net PnL, $)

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

#### Held out: 2020-01-30 (design data, not evidence)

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

Full tables: `outputs/robustness/cem_maker_training/summary.md`.
<!-- /AUTO:cem_training -->

### Evaluation on the December block

<!-- AUTO:cem_december -->
Pre-registered in docs/02; `scripts/robustness/cem_maker.py`. A cross-entropy search over a six-parameter linear quoting policy, not deep RL, trained on 2019–20 only (AAPL, MSFT, FB, TSLA on three days). Learned theta: +0.710, -3.680, -0.015, +1.317, +0.980, +0.917. Days: 2025-12-08.

#### Pass rule (fixed before any run; all but the stress case)

| condition | primary: net PnL difference, $ per stock-day [95% CI] | one-sided p | holds | secondary: net PnL difference, bps of traded notional [95% CI] |
|---|---|---|---|---|
| (a) CEM − OFF | +1,888 [+1,312, +2,603] | 0.0005 | yes | -2.215 [-6.446, +1.793] |
| (b) CEM − placebo | +34 [-11, +83] | 0.0770 | no | -1.059 [-3.933, +1.391] |

**Outcome (raw): the learned policy beats A–S, but not through the imbalance.** The Benjamini–Hochberg correction over the December family is applied once, at the freeze. The bps column is secondary (added at the user's request on 2026-12-16, before any December run): paired per stock-day like the primary, not part of the pass rule and not in the family.

#### By tick group (beside the pass rule)

| group | stock-days (stocks) | run | fills | net PnL ($) | net PnL (bps of notional) | realized (bps) | adverse / effective | inventory std | steps at cap |
|---|---|---|---|---|---|---|---|---|---|
| large-tick stocks | 16 (16) | off | 275,309 | -2,552 [-4,220, -1,274] | -1.71 [-3.03, -0.65] | -1.58 [-2.87, -0.63] | 1.708 [1.640, 1.786] | 315 | 0.000 |
| large-tick stocks | 16 (16) | cem | 6,270 | -273 [-462, -103] | -5.04 [-14.00, +2.62] | -0.70 [-4.18, +3.16] | 1.976 [1.136, 2.981] | 100 | 0.000 |
| large-tick stocks | 16 (16) | placebo | 7,599 | -305 [-527, -104] | -2.50 [-14.86, +10.89] | -2.24 [-5.39, +0.30] | 2.168 [1.160, 3.418] | 113 | 0.000 |
| small-tick stocks | 25 (25) | off | 84,397 | -1,865 [-2,472, -1,346] | -1.60 [-2.05, -1.21] | -1.91 [-2.74, -1.28] | 2.089 [1.927, 2.266] | 116 | 0.000 |
| small-tick stocks | 25 (25) | cem | 3,454 | -227 [-463, -26] | -2.76 [-7.66, +1.54] | -2.57 [-4.60, -0.55] | 1.718 [1.235, 2.195] | 82 | 0.000 |
| small-tick stocks | 25 (25) | placebo | 4,341 | -263 [-504, -50] | -2.47 [-6.70, +2.05] | -2.91 [-5.06, -0.98] | 1.787 [1.332, 2.312] | 84 | 0.000 |
| stress case | 1 (1) | off | 536 | -975 [n/a, n/a] | -12.65 [n/a, n/a] | -9.33 [n/a, n/a] | 1.230 [n/a, n/a] | 6,849 | 0.000 |
| stress case | 1 (1) | cem | 0 | +0 [n/a, n/a] | n/a | n/a | n/a | 0 | 0.000 |
| stress case | 1 (1) | placebo | 0 | +0 [n/a, n/a] | n/a | n/a | n/a | 0 | 0.000 |
| training stocks (non-stress) | 3 (3) | off | 35,126 | -3,416 [-5,425, -2,084] | -0.37 [-0.43, -0.33] | -0.39 [-0.48, -0.33] | 1.806 [1.598, 1.961] | 36 | 0.000 |
| training stocks (non-stress) | 3 (3) | cem | 973 | -234 [-903, +527] | +0.51 [-2.02, +4.69] | -0.67 [-1.16, -0.19] | 1.612 [1.139, 2.174] | 44 | 0.000 |
| training stocks (non-stress) | 3 (3) | placebo | 1,438 | -296 [-1,014, +425] | +0.25 [-1.61, +3.08] | -0.42 [-0.81, +0.15] | 1.380 [0.883, 1.632] | 41 | 0.000 |

| group | CEM − OFF: net PnL (bps) | CEM − OFF: fills | CEM − placebo: net PnL (bps) |
|---|---|---|---|
| large-tick stocks | -4.262 [-13.065, +3.308] | -16,815 [-29,467, -6,653] | -2.538 [-10.172, +2.501] |
| small-tick stocks | -1.151 [-6.032, +3.190] | -3,238 [-5,030, -1,891] | -0.289 [-2.241, +1.816] |
| stress case | n/a | -536 [n/a, n/a] | n/a |
| training stocks (non-stress) | +0.880 [-1.694, +5.119] | -11,384 [-20,148, -5,391] | +0.259 [-0.423, +1.612] |

**Mechanics checks:** PnL reconciles in 126 of 126 runs; |q| within the cap in 126 of 126.

Full tables: `outputs/robustness/cem_maker_december/summary.md`.
<!-- /AUTO:cem_december -->

**Reading:** PLACEHOLDER (the learned maker on December: write after the
results, or move it to future work if it did not run by the freeze).

---

**Part IV. Context and limits**

## Related work

**Book imbalance and the next mid change.** VisualHFT's working paper
R-002 (2026a) uses Nasdaq's public TotalView-ITCH sample days, seven of
the eight days used here.
- It tests on four days not replayed during development: 2019-01-30,
  2019-08-30, 2019-10-30 and 2019-12-30.
- The sign of the book imbalance matched the next mid-price change 55.1%
  of the time, against a base rate of 50.0%, over 7.7 million events.
- The relation is stronger at a one-tick spread, for lower-priced stocks
  and for mid changes that arrive soonest.
- For a taker it does not pay: crossing the spread to act on each reading
  costs more on entry than the average move the reading predicts.
- The paper does not test passive use. It says the reading may still
  matter for where and when to rest passive orders and when to withdraw
  them.
- It discloses that VisualHFT builds and sells the software whose measure
  it studies.

**Where Stage 5 fits.** Stage 5 tests that passive question for a maker
whose fills come from true queue position.
- **Our signal:** microprice − mid, which equals the touch imbalance times
  the half-spread. So its sign is the sign of the touch imbalance. We do
  not claim it is the paper's exact measure.
- **Step 1 agrees on direction:** the next mid change goes the signal's
  way on 60.6% of steps (63.3% large-tick, 58.0% small-tick).
  - Our events and stocks are defined differently, so the two percentages
    are not directly comparable.
  - As in the paper, the signal predicts better on one-tick (large-tick)
    stocks.
- **Step 2 is the passive use:** the quotes are skewed toward the
  microprice, so the maker backs off the side the next move is headed to.
  Against a placebo with the same skew lagged 10 minutes, it makes the
  fills worse:
  - adverse selection / effective half-spread rises by +0.30
    [+0.18, +0.41];
  - the realized half-spread falls by 0.60 bps;
  - the signal takes about half the placebo's fills (471k against 928k).

Predicting the next mid change does not, on its own, pick better fills for
a maker who has to wait in the queue.

**What we have not tested:**
- Other passive uses the paper names, such as withdrawing orders on
  imbalance. Imbalance-timed cancels (Stage 5b) were dropped before being
  built.
- How much of the signal survives a delay of 1 to 100 ms. A descriptive
  test of that is pre-registered (docs/02, "Stage 5 signal delay") and has
  not yet run.

**VPIN.** See Stage 4 for Andersen and Bondarenko (2014, 2015) and
VisualHFT's research note R-003 (2026b).

### References

- Andersen, T. G., and O. Bondarenko (2014). VPIN and the flash crash.
  *Journal of Financial Markets* 17, 1–46. doi:10.1016/j.finmar.2013.05.005.
- Andersen, T. G., and O. Bondarenko (2015). Assessing measures of order
  flow toxicity and early warning signals for market turbulence. *Review of
  Finance* 19(1), 1–54. doi:10.1093/rof/rfu041.
- VisualHFT Research (2026a). Order book imbalance and the direction of
  the next mid-price change: evidence from Nasdaq TotalView-ITCH. Working
  paper R-002, version 2, 9 November 2026.
  https://visualhft.com/research/lob-imbalance/
- VisualHFT Research (2026b). Empirical evaluation of LOB imbalance, VPIN,
  and market resilience on NASDAQ TotalView-ITCH. Research note R-003,
  19 October 2026, updated 9 November 2026.
  https://visualhft.com/research/acting-on-toxicity-and-book-imbalance-methodology/

## Limitations

Every number in this report should be read with these limitations in mind.

1. **The headline's calibration is in-sample.** Each stock-day is
   calibrated on that same day: the quotes sit at the day's median touch
   half-spread, with a linear inventory skew. Stage 6 reruns 337
   stock-days with the previous sample day's parameters. The conclusion
   still holds on 320 of the 332 non-stress ones, with slightly more
   adverse selection (see Stage 6). Those days are 12 to 125 days apart,
   so this is not a day-to-day walk-forward.
2. **The mid is the venue's own.** Markouts and the mid use Nasdaq's book
   only, not the consolidated best bid and offer across all exchanges.
3. **No fees or rebates by default.** The headline results carry no exchange
   rebate or fee. The rebate and fee levels in the realism test are assumed,
   not taken from a fee schedule.
4. **The dates are the free sample days.** The days are those Nasdaq
   publishes as free ITCH samples. We did not choose them, and they are not a
   contiguous or random sample of trading days.
5. **The stock list was fixed on 2019-07-30.** The fixed top-50 list was
   selected on 2019-07-30 activity. Names that stop trading on later days are
   excluded with reasons, not replaced. Days before 2019-07-30 carry a mild
   selection look-ahead (names chosen partly for later activity).
6. **Latency and post-only are the maker's best case; hidden fills are off.**
   - The defaults are the best case for the maker on latency and post-only:
     zero latency, instant requotes, and crossing limit orders treated as
     post-only.
   - Hidden fills are off, the conservative choice: turning them on helps the
     maker.
   - The realism test switches each option on and reports the direction it
     moves the result.
7. **No quotes in the first 40 s after the open.** Orders released at the
   open trade with priority from their pre-open order numbers, not their
   position in the file. So the engine does not quote there (docs/03).
8. **Our orders do not move the market.** The backtest replays the recorded
   order flow. Our order joins the queue as one extra order, but every recorded
   order ahead of and behind us behaves as it did without us. No trader reacts
   to our quotes.
9. **One session window.** Every day is 9:30–16:00. Pre-market and
   after-hours trading are not modelled.
10. **The placebo baseline has low power.** It quotes one random side at a
    time and fills less than A–S, so its intervals are wide.
    `outputs/robustness/baselines/summary.md` lists each run that misses and
    why.

11. **The December block is short.** It is one to three days by the
    freeze, so every December result is preliminary and says how many
    days it uses. Many strategies are judged on it; one Benjamini–Hochberg
    correction, fixed in advance, is reported beside the raw intervals.
12. **The December strategies were designed after the 2019–20 results.**
    Each was designed on 2019–20 data only and committed before any
    December result. But the ideas came from findings on the same 2019–20
    days, so only the December block is data none of them has seen.
13. **The learned maker is small.** It searches six parameters of a
    linear policy on 12 training stock-days. Its result says nothing
    about deep RL in general.
14. **The taker's trades are optimistic.** It trades at the displayed
    touch with zero latency, never walks the book, pays no taker fee, and
    its exit is not capped by the displayed size. So a loss is a strong
    result, and a profit would not be.
15. **Stage 8a's weight on the first December day is six years old.** On
    2025-12-08, Stage 8a's `beta` (like Stage 8's) comes from 2020-01-30,
    the previous sample day, as both specs fix. Later December days use
    the previous December day. A result on 2025-12-08 may reflect a stale
    weight as well as the input itself.

## Future work

- **Strategies not run by the freeze.** PLACEHOLDER (list any December
  strategy that did not run and test by the end of 2026-12-18).
- **Learning beyond a linear policy.** A deep-RL maker (for example PPO)
  in this simulator, under the same discipline: trained on earlier days
  only, evaluated on held-out days against plain A–S and a placebo.
- **The consolidated market.** Markouts against the consolidated best bid
  and offer, and queues on more than one exchange.
- **Traders who react to us.** An agent-based or reactive simulator in
  which other orders respond to our quotes (limitation 8).
- **Measured latency.** Per-stock latency distributions in place of zero
  latency or a fixed delay.
- **Fees and rebates.** The exchanges' fee and rebate schedules; rebates
  were kept out of every strategy test by decision.
- **More and contiguous data.** A contiguous sample of trading days, and
  more December days, in place of the free sample days.
- **The informedness map as an input.** Larger orders, sweeps and the
  open are more informed; a strategy could use that, once pre-registered
  and tested on held-out data.

## Reproducing every number

_(One command, written at the freeze: it reruns each universe day and test
from the committed configs, then `scripts/robustness/universe_report.py` and
`scripts/make_report.py`. The raw ITCH days must be downloaded first; see
`data/README.md`. 2019-01-30 reruns from its archive with
`run_universe.py --skip-convert`, because its raw file was deleted (docs/05).
The old-against-new table is `scripts/robustness/mapping_change.py --old
29ff692`.)_

---

**Appendices**

## Appendix A: data correction (2026-12-15): VXXB mapped to VXX on 2019-03-27

The 2019–20 numbers in this report changed on 2026-12-15 because of a
rule-based mapping, not because of any result.
- **What happened to VXX.** The list's VXX, picked by 2019-07-30 trades,
  is the iPath Series B note. It traded as VXXB until it took the VXX
  ticker on 2019-05-02. The original VXX note matured on 2019-01-30.
- **Before the fix.** VXX was excluded on 2019-03-27 because its ticker
  was not in that day's file.
- **The rule.** The ticker map covers renames of the same security only,
  so VXXB is VXX on that day.
- **What was redone.**
  - VXXB was run through the same checks: export checks clean and 0
    depth-audit violations on 4.37 million steps.
  - It was converted from the 2019-03-27 raw file. A fresh conversion
    equals, content for content, the archive of the same file that the
    selection check wrote on 2026-12-13.
  - It was then added to every per-day test, to Stage 6, Stage 8 step 1
    and the informedness map.
  - VXX on 2019-07-30 now trains on 2019-03-27 in Stage 6 and Stage 8.
- **What stayed the same.**
  - Every other stock's per-day results are byte-for-byte the same.
  - So are VXX's previous-day Stage 6 runs on the later days; only its
    expanding window gained a day.
- **2019-01-30.** VXX stays excluded there: VXXB was not checked, because
  that day's raw file had been deleted before the mapping decision. It
  was not re-downloaded.

Old against new, for the numbers this report quotes:

<!-- AUTO:mapping_change -->
| number | old | new |
|---|---|---|
| stock-days run; excluded | 386; excluded: 14 | 387; excluded: 13 **(changed)** |
| stock-days (stocks), all but the stress case | 380 (49) | 381 (49) **(changed)** |
| key conclusion holds | 373 / 380 | 374 / 381 **(changed)** |
| realized half-spread (bps) | -1.72 [-2.16, -1.34] | -1.72 [-2.15, -1.34] **(changed)** |
| adverse selection / effective half-spread | +1.81 [+1.74, +1.87] | +1.81 [+1.74, +1.87] |
| net PnL (bps of traded notional) | -1.69 [-2.13, -1.32] | -1.69 [-2.13, -1.32] |
| Stage 4: Δ realized (bps), primary | +0.004 [-0.020, +0.038] | +0.004 [-0.020, +0.038] |
| Stage 4: Δ net PnL (bps), primary | +0.006 [-0.022, +0.039] | +0.006 [-0.022, +0.039] |
| Stage 4: timed − random, Δ adverse / effective | -0.002 [-0.010, +0.005] | -0.002 [-0.010, +0.005] |
| Stage 5: signal − placebo, fills | 923,320 → 470,165 | 928,461 → 470,959 **(changed)** |
| Stage 5: signal − placebo, Δ adverse / effective | +0.300 [+0.191, +0.415] | +0.296 [+0.184, +0.413] **(changed)** |
| Stage 5: signal − placebo, Δ realized (bps) | -0.605 [-1.235, -0.258] | -0.599 [-1.226, -0.249] **(changed)** |
| Stage 6: out-of-sample stock-days (stocks) | 331 (49) | 332 (49) **(changed)** |
| Stage 6: OOS − IS, Δ realized (bps) | +0.002 [-0.063, +0.067] | +0.002 [-0.063, +0.067] |
| Stage 6: OOS − IS, Δ adverse / effective | +0.038 [+0.013, +0.064] | +0.038 [+0.013, +0.064] |
| Stage 6: OOS − IS, Δ net PnL (bps) | -0.031 [-0.137, +0.068] | -0.031 [-0.137, +0.068] |
| Stage 6: conclusion holds, in → out of sample | 325 / 331 → 319 / 331 | 326 / 332 → 320 / 332 **(changed)** |
| Stage 6: small-tick OOS − IS, Δ adverse / effective | +0.074 [+0.041, +0.107] | +0.074 [+0.041, +0.107] |
| Stage 7: stock-days (stocks) | 380 (49) | 381 (49) **(changed)** |
| Stage 7: linear charge matches its record | 386 of 386 | 387 of 387 **(changed)** |
| Stage 7: median final inventory ($) | 8,853 | 8,808 **(changed)** |
| Stage 7: Δ net PnL, square-root law Y = 1 (bps) | -0.029 [-0.055, -0.011] | -0.029 [-0.055, -0.011] |
| Stage 7: Δ net PnL, propagator (bps) | -0.034 [-0.070, -0.011] | -0.034 [-0.070, -0.010] **(changed)** |
| informedness: stock-days | 386 | 387 **(changed)** |
| informedness: comparisons surviving BH (of 20) | 14 | 14 |
| informedness: large-tick market orders, 60 s (bps) | +3.07 [+1.94, +4.58] | +3.07 [+1.94, +4.57] **(changed)** |
| informedness: small-tick market orders, 60 s (bps) | +2.02 [+1.56, +2.67] | +2.02 [+1.56, +2.67] |
| informedness: large-tick, VPIN ≥ 90% − < 50% (bps) | -0.22 [-0.38, -0.07] | -0.23 [-0.39, -0.07] **(changed)** |
| informedness: Kyle's lambda vs our adverse (bps), rho | +0.78 [+0.65, +0.86] | +0.78 [+0.65, +0.86] |
| informedness: Kyle's lambda vs our adverse / effective, rho | +0.21 [+0.06, +0.36] | +0.21 [+0.06, +0.36] |
| Stage 8 step 1: 5 s hit rate | 0.5409 [0.5350, 0.5470] | 0.5409 [0.5350, 0.5471] **(changed)** |
| Stage 8 step 1: 5 s placebo hit rate | 0.4990 [0.4975, 0.5003] | 0.4990 [0.4976, 0.5003] **(changed)** |
| Stage 8 step 1: 5 s hit − placebo | +0.0419 [+0.0357, +0.0482] | +0.0419 [+0.0357, +0.0482] |
<!-- /AUTO:mapping_change -->

Every changed line of the summaries, old and new, is in
`outputs/robustness/mapping_change/summary.md`
(`scripts/robustness/mapping_change.py`). No reading changes.

## Appendix B: pre-registration timeline

Each spec below was written into docs/02 and committed before its results.
The table is built from git by `scripts/prereg_timeline.py`, which also
checks the order of the commits. A "post-hoc" or "after the results" label
means the spec was written after earlier results had been seen. It was
still committed before its own run.

<!-- AUTO:prereg_timeline -->
For each pre-registered stage or test: the commits that fixed its spec in docs/02, and the commits that first recorded its results. Dates are commit times in 2026, UTC+05:30. Checked: every spec commit changes docs/02, and every spec commit comes before every results commit of its row (all pass). Git shows when a spec and a result were committed, not when a run happened. Stages 0–3 and the first robustness tests are in the first commit of the published history (`a775b61`, 2026-12-13 01:46), whose earlier history was squashed, so they have no row here.

| stage or test | spec commits | results commits | note |
|---|---|---|---|
| Stage 4: toxicity-aware quoting (primary, one-sided variant, grid) | `3b6e819` 2026-12-13 02:53 | `b5f8ddd` 2026-12-13 05:50 | first results: the basket and 239 stock-days; later days added as they were converted |
| Stage 4: random-timing control (added after the Stage 4 results, labelled post-hoc) | `ed29e35` 2026-12-13 20:25 | `508782a` 2026-12-13 23:12 |  |
| Stage 5: microprice skew (step 1 predictive power, step 2 trading ablation) | `ed29e35` 2026-12-13 20:25; `9c9242b` 2026-12-13 20:36 | `ee88657` 2026-12-14 13:16; `58ecabb` 2026-12-14 16:47 | 9c9242b: presence shares and fill counts added at approval; results: step 1, then step 2 |
| Stage 5 diagnostic: queue position of our fills (after the Stage 5 results; descriptive) | `a43299f` 2026-12-14 18:43 | `25c2e07` 2026-12-14 21:06 |  |
| Stage 6: walk-forward | `be84180` 2026-12-14 18:56; `3e905ed` 2026-12-14 19:28; `5427276` 2026-12-14 23:08 | `29f2654` 2026-12-15 00:47; `eeba520` 2026-12-15 10:28 | 3e905ed: stocks with no previous calibration; 5427276: 2020-01-30 released as a test day; results: 6 test days, then the 7th |
| Stage 7: square-root-law and propagator unwind cost | `0727eee` 2026-12-14 23:24; `795d39b` 2026-12-14 23:33; `706ba14` 2026-12-14 23:43 | `f3274a1` 2026-12-15 00:50; `eeba520` 2026-12-15 10:28 | 795d39b: approval; 706ba14: clarifications; results: 7 days, then 8 |
| A–S paper checks AS-1 to AS-3 | `706ba14` 2026-12-14 23:43; `9129fb8` 2026-12-15 00:22 | `cb27e5f` 2026-12-15 01:10 | 9129fb8: the paper's parameter list quoted |
| Informedness map (descriptive) | `83cae5d` 2026-12-15 00:06; `9129fb8` 2026-12-15 00:22 | `eeba520` 2026-12-15 10:28 | 9129fb8: Benjamini–Hochberg added; e7b3a84 added a post-hoc PIN check after a first run had stopped part-way |
| Queue-priority-aware quoting (evaluated on December 2025 only) | `0727eee` 2026-12-14 23:24; `795d39b` 2026-12-14 23:33 | `7b0ce03` 2026-12-16 07:24 | design data on 2019 (bc709e7) checks the mechanics only; first December results: 2025-12-08 |
| Stage 8: profitability attempt (evaluated on December 2025 only) | `c4b0b62` 2026-12-14 23:28; `795d39b` 2026-12-14 23:33 | `7b0ce03` 2026-12-16 07:24 | design data on 2019–20 (aafaef0) checks the mechanics only; first December results: 2025-12-08 |
| December 2025 block (preliminary) | `0727eee` 2026-12-14 23:24; `795d39b` 2026-12-14 23:33 | `7b0ce03` 2026-12-16 07:24 | first results: 2025-12-08; later days added as they are converted |
| Data rule: VXXB mapped to VXX on 2019-03-27 | `29ff692` 2026-12-15 13:23; `9891e34` 2026-12-15 13:32 | `f8b3fd4` 2026-12-15 13:56 | 29ff692: the rule (VXXB first not mapped); 9891e34: the mapping decision, before any rerun |
| Stage 5 signal delay (after the Stage 5 results; descriptive) | `8ef631e` 2026-12-15 17:17; `2d3935e` 2026-12-15 17:58 | `4b73949` 2026-12-16 07:31 | 2d3935e: approval; the share moved during the delay shown as its own table (reported only) |
| December strategy tests: one Benjamini–Hochberg correction over every December pass comparison | `64978d6` 2026-12-15 23:53 | pending | before any December result; covers queue priority, Stage 8 and each new December strategy; computed once at the freeze (end of 2026-12-18) |
| Stage 8a: order-flow imbalance (OFI) as the fair value (evaluated on December 2025 only) | `143578e` 2026-12-15 23:56 | pending | code 399d6f9; design data on 2019–20 checks the mechanics only |
| Stage 8b: Hawkes and book-shock stay-out (evaluated on December 2025 only) | `db8a2c1` 2026-12-16 00:06 | pending | code 622b2ea; design data on 2019–20 checks the mechanics only |
| Taker on extreme imbalance, a separate strategy (evaluated on December 2025 only) | `3d3752a` 2026-12-16 00:19 | pending | code 7dc5433; not market making |
| Imbalance-timed cancels and joining newly formed levels (evaluated on December 2025 only) | `3d3752a` 2026-12-16 00:19 | pending | our exploratory data against both, stated in the spec before any run |
| Cross-entropy policy-search maker, not deep RL (trained on 2019–20; evaluated on December 2025 only) | `d1546e6` 2026-12-16 00:38 | pending | code 87216bf; the learned policy is committed before any December run |
<!-- /AUTO:prereg_timeline -->
