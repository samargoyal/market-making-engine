"""Robustness 6: proportional vs true queue position.

(outputs/robustness/queue_mode/) The headline fills on order ids (true queue
position). Proportional mode sees only the touch's aggregate flows and
assumes cancellations hit the queue uniformly. IntensityFill is shown as the
flow-blind reference.

    .venv/Scripts/python scripts/robustness/queue_mode.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

NAME = "queue_mode"
TITLE = "Robustness 6: proportional vs true queue position"
WHAT = ("Here: the same quoter and data, filled on order ids (headline), by the proportional "
        "queue model, and by IntensityFill.")


def per_stock(st: C.Stock, cfg: dict) -> dict:
    out = {}
    res, model = C.run(st)
    out["orders"] = {**C.evaluate(st, res, cfg), "priority_anomalies": model.priority_anomalies}
    res, _ = C.run(st, fill={"queue_mode": "proportional"})
    out["proportional"] = C.evaluate(st, res, cfg)
    res, _ = C.run(st, fill={"fill_model": "intensity"})
    out["intensity"] = C.evaluate(st, res, cfg)
    del res
    return out


def report(rows: list[dict], cfg: dict) -> list[str]:
    h, sep = C.metric_header()
    lines = [
        f"**Result:** true queue position: the key conclusion {C.tally([r['orders'] for r in rows])}. "
        f"Proportional: {C.tally([r['proportional'] for r in rows])}. "
        f"IntensityFill: {C.tally([r['intensity'] for r in rows])}.",
        "",
    ]
    for group, rs in C.split_groups(rows):
        lines += [f"## {group}", "", f"| stock | fill model | {h} |", f"|---|---|{sep}|"]
        for r in rs:
            for label, key in (("true queue (order ids)", "orders"), ("proportional", "proportional"),
                               ("IntensityFill", "intensity")):
                lines.append(f"| {r['symbol']} | {label} | {C.metric_cells(r[key])} |")
        lines.append("")
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
