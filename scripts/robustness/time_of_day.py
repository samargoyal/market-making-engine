"""Robustness 5: time stability.

(outputs/robustness/time_of_day/)
- the headline run split into ``robustness.windows`` (morning, midday,
  afternoon): fills inside each window, PnL = the equity change over it;
- a run that quotes only from the open + ``trim_seconds`` to the close -
  ``trim_seconds`` (the first and last 15 minutes out), evaluated on that
  window.

    .venv/Scripts/python scripts/robustness/time_of_day.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
from mm_engine.config import make_quoter  # noqa: E402

NAME = "time_of_day"
TITLE = "Robustness 5: time stability"
WHAT = ("Here: the headline split by time of day, and a run without the first and last 15 "
        "minutes. Window PnL is the equity change over the window, marked to the mid, before "
        "exit cost.")


def per_stock(st: C.Stock, cfg: dict) -> dict:
    rb, uni = cfg["robustness"], cfg["universe"]
    out = {"windows": []}
    base, _ = C.run(st)
    time = base["time"].to_numpy()
    for name, (lo, hi) in rb["windows"].items():
        mask = (time >= lo) & (time < hi) if hi < uni["window"][1] else (time >= lo) & (time <= hi)
        if mask.sum() < 2:
            continue
        out["windows"].append({**C.evaluate(st, base, cfg, rows=mask), "window": name, "span": [lo, hi]})
    lo, hi = uni["window"][0] + rb["trim_seconds"], uni["window"][1] - rb["trim_seconds"]
    trimmed, _ = C.run(st, quoter=C.WindowQuoter(make_quoter(st.cfg["quoter"]), lo, hi))
    t = trimmed["time"].to_numpy()
    out["trimmed"] = {**C.evaluate(st, trimmed, cfg, rows=(t >= lo) & (t < hi)), "span": [lo, hi]}
    del base, trimmed
    return out


def _hhmm(sec: float) -> str:
    return f"{int(sec // 3600):d}:{int(sec % 3600 // 60):02d}"


def report(rows: list[dict], cfg: dict) -> list[str]:
    h, sep = C.metric_header()
    evals = [e for r in rows for e in r["windows"]] + [r["trimmed"] for r in rows]
    lines = [f"**Result:** over every window and every trimmed run, the key conclusion {C.tally(evals)}.", ""]
    for group, rs in C.split_groups(rows):
        lines += [f"## {group}", "", f"| stock | window | fills/min | {h} |", f"|---|---|---|{sep}|"]
        for r in rs:
            for e in r["windows"]:
                lines.append(f"| {r['symbol']} | {e['window']} {_hhmm(e['span'][0])}-{_hhmm(e['span'][1])} "
                             f"| {e['fills_per_minute']:.1f} | {C.metric_cells(e)} |")
            e = r["trimmed"]
            lines.append(f"| {r['symbol']} | trimmed run {_hhmm(e['span'][0])}-{_hhmm(e['span'][1])} "
                         f"| {e['fills_per_minute']:.1f} | {C.metric_cells(e)} |")
        lines.append("")
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
