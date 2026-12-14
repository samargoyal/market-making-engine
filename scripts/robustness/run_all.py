"""Run the Phase 2 robustness tests, loading each stock once.

    .venv/Scripts/python scripts/robustness/run_all.py [--config ...] [--symbols ...] [--tests a,b]

Tests (``--tests``, default all): bootstrap, sensitivity, baselines,
realism, time_of_day, queue_mode, out_of_sample, the Stage 4 ablation
toxicity, the Stage 5 signal_power and microprice, and the Stage 5
diagnostic queue_position (not in --cheap: a one-off on the 7 days in docs/02),
the Stage 6 walk_forward (run by scripts/walk_forward.py), and the
Avellaneda–Stoikov paper checks on the basket, as_exact (AS-2) and as_finite
(AS-3) (one-offs on 2019-07-30, docs/02). ``--cheap`` runs the
inexpensive subset used per stock-day in Phase 3 (bootstrap, baselines,
time_of_day, queue_mode, from Stage 4 the toxicity ablation, and from
Stage 5 signal_power and the microprice ablation). Outputs: outputs/robustness/<test>/summary.md and
results.json. ``--summaries-only`` rewrites each summary.md from its saved
results.json without running anything. ``--merge`` with ``--symbols`` adds or
re-runs those stocks and keeps the saved rows of the others.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import as_exact  # noqa: E402
import as_finite  # noqa: E402
import baselines  # noqa: E402
import bootstrap_ci  # noqa: E402
import common as C  # noqa: E402
import out_of_sample  # noqa: E402
import queue_mode  # noqa: E402
import queue_position  # noqa: E402
import realism  # noqa: E402
import microprice  # noqa: E402
import sensitivity  # noqa: E402
import signal_power  # noqa: E402
import time_of_day  # noqa: E402
import toxicity  # noqa: E402
import walk_forward  # noqa: E402
from mm_engine.config import load_config  # noqa: E402

MODULES = {m.NAME: m for m in (bootstrap_ci, sensitivity, baselines, realism, time_of_day,
                               queue_mode, out_of_sample, toxicity, signal_power, microprice,
                               queue_position, walk_forward, as_exact, as_finite)}
CHEAP = ("bootstrap", "baselines", "time_of_day", "queue_mode", "toxicity",
         "signal_power", "microprice")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--config", default=str(C.DEFAULT_CONFIG))
    p.add_argument("--symbols", help="comma-separated subset of the universe basket")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--tests", help="comma-separated: " + ", ".join(MODULES))
    g.add_argument("--cheap", action="store_true", help="only " + ", ".join(CHEAP))
    p.add_argument("--summaries-only", action="store_true",
                   help="rewrite each summary.md from its saved results.json; run nothing")
    p.add_argument("--merge", action="store_true",
                   help="fold the --symbols run into each saved results.json instead of replacing it")
    args = p.parse_args(argv)
    names = list(CHEAP) if args.cheap else [s.strip() for s in args.tests.split(",")] if args.tests \
        else list(MODULES)
    unknown = [n for n in names if n not in MODULES]
    if unknown:
        p.error(f"unknown tests {unknown}; choose from {list(MODULES)}")
    cfg = load_config(args.config)
    if args.summaries_only:
        for n in names:
            if (C.out_dir(cfg, n) / "results.json").is_file():
                C.write_summary(MODULES[n], cfg)
            else:
                print(f"skip {n}: no results.json yet")
        return 0
    C.run_tests([MODULES[n] for n in names], cfg, args.symbols, merge=args.merge)
    return 0


if __name__ == "__main__":
    sys.exit(main())
