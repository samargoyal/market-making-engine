# outputs/robustness/

Phase 2 (scope frozen at Stage 3): make what exists bulletproof. Everything here
is generated; the scripts are in `scripts/robustness/` and the setup is
`configs/nasdaq_2019-07-30.yaml`.

| Folder | What | Reproduce |
|---|---|---|
| `phase1_audit.md`, `phase1_evidence/` | the fresh-eyes audit (Phase 1) | — |
| `phase2_report.md` | the Phase 2 report: fixes, the seven tests, decisions needed | — |
| `fixes/before_after.md` | each bug fix, isolated, with before/after numbers | universe runs with each fix switched off (`fixes/scripts/`) |
| `bootstrap/` | 1. block-bootstrap CIs for PnL, adverse selection, realized half-spread; s.e. four ways | `scripts/robustness/bootstrap_ci.py` |
| `sensitivity/` | 2. S, kappa, A, quote size, cap, tau, markout horizon × 0.5 / 1.5 / 2 | `scripts/robustness/sensitivity.py` |
| `baselines/` | 3. A–S vs join-the-touch, a random-side placebo, IntensityFill | `scripts/robustness/baselines.py` |
| `realism/` | 4. latency, requote interval, post-only share, hidden fills, assumed fees | `scripts/robustness/realism.py` |
| `time_of_day/` | 5. morning / midday / afternoon; first and last 15 min out | `scripts/robustness/time_of_day.py` |
| `queue_mode/` | 6. proportional vs true queue position | `scripts/robustness/queue_mode.py` |
| `out_of_sample/` | 7. calibrate on 2019-07-30, run unchanged on 2019-08-30 | `scripts/robustness/out_of_sample.py` (needs the 2019-08-30 universe run) |

All seven at once, each stock loaded once:
`.venv/Scripts/python scripts/robustness/run_all.py --config configs/nasdaq_2019-07-30.yaml`.
Add `--summaries-only` to rewrite every `summary.md` from its saved `results.json`
without running anything (each summary is always written that way). Add
`--merge --symbols X` to run only stock X and fold it into the saved results.

Phase 3 (the top-50 universe days, `configs/top50/`): each day's tests write under
`outputs/top50/<date>/robustness/`. `scripts/robustness/universe_report.py` reads
those saved results (it runs nothing) and writes `universe/summary.md`: per block of
days, how many stock-days the key conclusion holds on, and the means of the
normalized metrics with 95% cluster-bootstrap intervals over stocks.
