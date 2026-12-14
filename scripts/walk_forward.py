"""Stage 6, one command: the walk-forward on every top-50 test day, then the
aggregation (docs/02, "Stage 6 PRIMARY SPEC").

Each test day (every 2019-20 sample day with results but the first) runs
``scripts/robustness/walk_forward.py`` under the heavy lock
(``scripts/data/with_lock.sh``: one heavy job at a time), then
``universe_report.py`` and ``make_report.py`` rebuild the summaries.

    .venv/Scripts/python scripts/walk_forward.py [--days 2019-03-27,2019-07-30] [--skip-run]
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "robustness"))
import walk_forward as W  # noqa: E402

PY = sys.executable


def test_days(days_arg: str | None) -> list[tuple[str, Path]]:
    """(date, config path) of the test days: ``--days``, or every day with
    universe results except the earliest (it has no earlier day)."""
    paths = {str(p.stem): p for p in sorted((ROOT / "configs" / "top50").glob("*.yaml"))
             if p.stem <= W.MAIN_BLOCK_END}
    if days_arg:
        wanted = [d.strip() for d in days_arg.split(",") if d.strip()]
        missing = [d for d in wanted if d not in paths]
        if missing:
            raise SystemExit(f"no config for {missing}")
        return [(d, paths[d]) for d in wanted]
    with_results = [d for d, p in paths.items() if (ROOT / "outputs" / "top50" / d / "summary.md").is_file()]
    return [(d, paths[d]) for d in sorted(with_results)[1:]]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--days", help="comma-separated test days (default: every day with results but the first)")
    p.add_argument("--skip-run", action="store_true", help="only rebuild the summaries")
    p.add_argument("--log-dir", default=str(ROOT / "outputs" / "top50"), help="where each day's log goes")
    args = p.parse_args(argv)
    failed = []
    if not args.skip_run:
        for date, cfg in test_days(args.days):
            log = Path(args.log_dir) / f"{date}.walk_forward.log"
            cmd = ["bash", str(ROOT / "scripts" / "data" / "with_lock.sh"), f"stage6-walk-forward-{date}",
                   str(log), PY, "-I", "-X", "utf8", str(ROOT / "scripts" / "robustness" / "walk_forward.py"),
                   "--config", str(cfg)]
            code = subprocess.call(cmd, cwd=ROOT)
            print(f"walk-forward {date} exit {code}", flush=True)
            if code:
                failed.append(date)
    for script in ("robustness/universe_report.py", "make_report.py"):
        code = subprocess.call([PY, "-X", "utf8", str(ROOT / "scripts" / script)], cwd=ROOT)
        if code:
            failed.append(script)
    if failed:
        print(f"failed: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
