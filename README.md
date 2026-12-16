# Equity Market-Making Engine

**Avellaneda–Stoikov Market Making on Nasdaq Order-Book Data: Queue-Position
Fills, Adverse Selection, and the Limits of Toxicity and Microprice Signals.**

An equity market-making engine that quotes a two-sided market on real Nasdaq
limit-order-book data with Avellaneda–Stoikov inventory control, fills its
quotes against true queue position, measures the adverse selection of those
fills, and attributes its PnL honestly. Stages 0–3 are the core result below.
Stages 4–7 (toxicity-aware quoting, a microprice skew, walk-forward
validation, a nonlinear inventory unwind) and checks against the
Avellaneda–Stoikov paper are built as options, each OFF by default and each
measured against the headline. A further set of strategies was designed on
2019–20 data only and is tested on held-out December 2025 data, with one
multiple-testing correction fixed in advance. PLACEHOLDER (one line on the
December results, after the freeze on 2026-12-18).

Every spec was written into `docs/02-architecture.md` and committed before
its results; the order is checked from git
(`outputs/robustness/prereg_timeline/summary.md`).

## The result

**Quoting at the touch on real Nasdaq order flow, our Avellaneda–Stoikov maker
does not earn the spread: the fills it gets are the ones the market moves
against.** With true queue position, our realized half-spread (what we keep 60 s
after a fill) is ≤ 0 and our adverse selection is significantly above 0, on
nearly every stock-day tested:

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

Queue position is what makes the difference. On the same stock-days, the
flow-blind baseline fill model (`IntensityFill`: a fill whenever a market order
reaches our price, as if we were first in line) tells the opposite story:

<!-- AUTO:intensity -->
| same stock-days (all but BYND) | queue model (true queue position) | IntensityFill (flow-blind) |
|---|---|---|
| stock-days | 381 | 381 |
| key conclusion holds | 374 | 0 |
| net PnL > 0 | 13 | 381 |
| median fills per stock-day | 1,942 | 10,131 |
| median adverse selection / half-spread | 1.73 | 0.00 |
| median net PnL, bps of traded notional | -1.06 | +1.52 |
<!-- /AUTO:intensity -->

![Per stock-day net PnL under the queue model against IntensityFill](outputs/robustness/figures/fill_model_flip.png)

The full robustness report, with every limitation, is
[`outputs/robustness/report.md`](outputs/robustness/report.md).

## What was tested

Each option is OFF in the headline and was specified before it ran. The
numbers are in the report.

| test | data | answer |
|---|---|---|
| Queue model vs a flow-blind fill model (Stage 3) | 2019–20, top 50 | The queue changes the sign of the result. |
| Robustness: parameters, latency, post-only, hidden fills, time of day, baselines | 13-stock basket | The conclusion holds. |
| Toxicity-aware widening (Stage 4) | 2019–20, top 50 | Fewer fills, the same split per fill; random timing does as well. |
| Microprice skew (Stage 5) | 2019–20, top 50 | The signal predicts the mid; the skew raises adverse selection. |
| Walk-forward calibration (Stage 6) | 2019–20, top 50 | Slightly more adverse selection; the conclusion holds. |
| Square-root-law and propagator unwind (Stage 7) | 2019–20, top 50 | Net PnL lower, by little. |
| The Avellaneda–Stoikov paper's own tests (AS-1 to AS-3) | the paper's world, then real data | Reproduced; on real data its fill assumption fails. |
| Informedness of market orders (descriptive) | 2019–20, top 50 | Larger orders, sweeps and the open are more informed. |
| The microprice signal acted on 1 to 100 ms late (descriptive) | 2019–20, top 50 | It still predicts, but every delay costs predictive power, most of it in the first millisecond. |
| Queue priority, Stage 8 (cross-asset fair value, selective quoting), Stage 8a (OFI), Stage 8b (Hawkes and shock stay-out), a taker on extreme imbalance, imbalance-timed cancels and new-level joins, a cross-entropy policy-search maker (not deep RL) | December 2025 only (held out) | PLACEHOLDER (after the freeze) |

**Modelling choices that shape every result** (details in `docs/03`):
- **No quotes in the first 40 s after the open** (`sim.open_hold: 40`). Orders
  released at the open trade with priority from their pre-open order numbers,
  not their position in the file, so queue position is not trustworthy there.
- **The defaults are the best case for the maker on latency and post-only**
  (zero latency, instant requotes, crossing limit orders post-only), **and
  conservative on hidden fills** (off; turning them on helps the maker). The
  robustness tables show each option switched on, hidden fills ON included.

**AI assistance:** PLACEHOLDER (note to be written by the author).

## Quick start
```
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt   # Windows; .venv/bin/python elsewhere
.venv/Scripts/python -m pytest -q                         # the gate
.venv/Scripts/python scripts/run_backtest.py              # one backtest + PnL attribution
.venv/Scripts/python scripts/stylized_facts.py            # is the data a real-looking book?
.venv/Scripts/python scripts/tour.py                      # figures + one fill end to end (real data only)
.venv/Scripts/python scripts/run_universe.py --config configs/nasdaq_2019-07-30.yaml --itch-python PATH  # the headline basket
.venv/Scripts/python scripts/robustness/run_all.py         # the robustness tests (outputs/robustness/)
```
`configs/` holds one config per headline run, so every reported number can be
reproduced from a committed file.
With no data present the backtest runs on the **synthetic** generator and says
so. Real data: see `data/README.md` and `docs/05-spec-data.md`.

## Map
```
CLAUDE.md                    project context and rules
README.md                    this file
LICENSE                      MIT (the code; no market data is in the repo)
config.yaml.example          config template (copy to config.yaml)
configs/                     one config per headline run (real-data universe days, synthetic)
requirements.txt             Python dependencies
pytest.ini                   test config (repo root on the import path)
docs/
  01-overview.md             what the project is, and why (the intuition)
  02-architecture.md         modules, interfaces, canonical data schema, config
  03-spec-fill-model.md      queue-carry fill model spec + acceptance tests
  04-spec-walkforward.md     walk-forward validation spec (Stage 6)
  05-spec-data.md            real data sources + loaders
  06-testing.md              the testing plan
  07-roadmap.md              build order, milestones, definition of done
data/
  README.md                  where to put data and how to get it
  (raw/ , processed/  — git-ignored)
mm_engine/                   the engine package
scripts/                     run scripts (run_backtest.py, run_universe.py, ...)
  robustness/                Phase 2 robustness tests, one script each, and run_all.py
tests/                       pytest suite; `pytest -q` is the gate
outputs/robustness/          report.md and each test's summary.md and results.json
```

## Reference books
Cartea–Jaimungal–Penalva (*Algorithmic and High-Frequency Trading*);
Harris (*Trading and Exchanges*); Bouchaud–Bonart–Donier (*Trades, Quotes and Prices*).

## License

The code is under the MIT license (`LICENSE`). No market data is in the
repository: the Nasdaq ITCH sample files are downloaded separately (see
`data/README.md`), under Nasdaq's own terms.
