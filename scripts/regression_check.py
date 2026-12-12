"""Regression check: a new stage leaves the Stage 3 results unchanged.

Re-runs robustness tests with the CURRENT code and the config's defaults
(every new feature OFF) into ``outputs/regression/<config stem>/``, then
compares each test's results.json with the saved one under the config's
``robustness.out_dir``, value for value, with no tolerance. Exits 1 on any
difference and prints where it is.

    .venv/Scripts/python scripts/regression_check.py --config configs/nasdaq_2019-07-30.yaml \
        [--tests bootstrap,baselines,time_of_day,queue_mode] [--compare-only]

``--compare-only`` compares an earlier re-run without running again. The
saved results it compares against must come from the Stage 3 code (the
committed outputs/robustness/<test>/results.json).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "robustness"))
import common as C  # noqa: E402
import run_all  # noqa: E402
from mm_engine.config import load_config  # noqa: E402

DEFAULT_TESTS = ("bootstrap", "baselines", "time_of_day", "queue_mode")


def differences(a, b, path: str = "") -> list[str]:
    """Every place two JSON values differ, exactly (floats included)."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = [f"{path}/{k}: only in {'saved' if k in a else 'new'}" for k in sorted(set(a) ^ set(b))]
        for k in sorted(set(a) & set(b)):
            out += differences(a[k], b[k], f"{path}/{k}")
        return out
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f"{path}: length {len(a)} saved vs {len(b)} new"]
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += differences(x, y, f"{path}[{i}]")
        return out
    return [] if a == b and type(a) is type(b) else [f"{path}: saved {a!r} vs new {b!r}"]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--config", default=str(C.DEFAULT_CONFIG))
    p.add_argument("--tests", default=",".join(DEFAULT_TESTS))
    p.add_argument("--compare-only", action="store_true")
    args = p.parse_args(argv)
    names = [s.strip() for s in args.tests.split(",") if s.strip()]
    cfg = load_config(args.config)
    saved_dir = C.REPO_ROOT / cfg["robustness"]["out_dir"]
    new_rel = f"outputs/regression/{Path(args.config).stem}"
    cfg["robustness"]["out_dir"] = new_rel
    if not args.compare_only:
        C.run_tests([run_all.MODULES[n] for n in names], cfg)
    failed = 0
    for n in names:
        saved = json.loads((saved_dir / n / "results.json").read_text(encoding="utf-8"))
        new = json.loads((C.REPO_ROOT / new_rel / n / "results.json").read_text(encoding="utf-8"))
        diff = differences(saved, new)
        stocks = len(saved.get("stocks", []))
        if diff:
            failed += 1
            print(f"{n}: {len(diff)} differences over {stocks} stocks, e.g.")
            for line in diff[:10]:
                print("   ", line)
        else:
            print(f"{n}: identical ({stocks} stocks)")
    print("REGRESSION CHECK " + ("FAILED" if failed else "PASSED") + f": {len(names) - failed} of "
          f"{len(names)} tests identical to {saved_dir.relative_to(C.REPO_ROOT)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
