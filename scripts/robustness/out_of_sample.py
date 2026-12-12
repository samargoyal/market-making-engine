"""Robustness 7: out of sample. Calibrate on one day, run unchanged on the next.

(outputs/robustness/out_of_sample/) Day 1 is the config's universe day; day 2
is the universe day of ``robustness.oos_config`` (the next available Nasdaq
sample day), whose universe run must have passed every check first. Per
stock:
- day 1, in-sample: the headline;
- day 2, out of sample: day 1's sizing (shares), tau, sigma, gamma, kappa and
  A, unchanged;
- day 2, in-sample: recalibrated on day 2, for comparison.

    .venv/Scripts/python scripts/robustness/out_of_sample.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
from mm_engine.config import load_config  # noqa: E402

NAME = "out_of_sample"
TITLE = "Robustness 7: out of sample (calibrate on one day, run unchanged on the next)"
WHAT = ("Here: day 1's calibrated parameters and sizing run unchanged on the next available "
        "day, next to day 2's own in-sample run.")


def day2_config(cfg: dict) -> dict | None:
    path = cfg["robustness"].get("oos_config")
    if not path or not (C.REPO_ROOT / path).is_file():
        return None
    return load_config(C.REPO_ROOT / path)


def per_stock(st: C.Stock, cfg: dict) -> dict:
    cfg2 = day2_config(cfg)
    if cfg2 is None:
        return {"skipped": f"no out-of-sample config ({cfg['robustness'].get('oos_config')})"}
    rec = C.universe_record(cfg2, st.symbol)
    if rec.get("status") != "ok":
        reason = rec.get("skip_reason") if rec else f"no universe result for {cfg2['universe']['date']}"
        return {"skipped": f"day 2 ({cfg2['universe']['date']}): {reason}"}
    uni2 = cfg2["universe"]
    out = {"date2": str(uni2["date"])}
    res, _ = C.run(st)
    out["day1"] = C.evaluate(st, res, cfg)
    del res
    oos = C.prepare(cfg2, st.symbol, st.stress, date=str(uni2["date"]), lobster_dir=uni2["lobster_dir"],
                    frozen=st)
    res, _ = C.run(oos)
    out["day2_oos"] = C.evaluate(oos, res, cfg)
    del res, oos
    ins = C.prepare(cfg2, st.symbol, st.stress, date=str(uni2["date"]), lobster_dir=uni2["lobster_dir"])
    res, _ = C.run(ins)
    out["day2_in_sample"] = {**C.evaluate(ins, res, cfg), "tau": ins.tau, "params": ins.params,
                             "sizing": ins.sizing}
    out["day1_params"] = st.params
    del res, ins
    return out


def report(rows: list[dict], cfg: dict) -> list[str]:
    ran = [r for r in rows if "skipped" not in r]
    skipped = [r for r in rows if "skipped" in r]
    if not ran:
        return ["**Not run:** " + "; ".join(f"{r['symbol']}: {r['skipped']}" for r in skipped) + "."]
    h, sep = C.metric_header()
    lines = [
        f"**Result:** out of sample (day 2, day 1's parameters), the key conclusion "
        f"{C.tally([r['day2_oos'] for r in ran])}. In-sample on day 2: "
        f"{C.tally([r['day2_in_sample'] for r in ran])}.",
        "",
    ]
    if skipped:
        lines += ["Not run: " + "; ".join(f"**{r['symbol']}** ({r['skipped']})" for r in skipped) + ".", ""]
    for group, rs in C.split_groups(ran):
        lines += [f"## {group}", "", f"| stock | run | {h} |", f"|---|---|{sep}|"]
        for r in rs:
            lines.append(f"| {r['symbol']} | {cfg['universe']['date']} in-sample (headline) | {C.metric_cells(r['day1'])} |")
            lines.append(f"| {r['symbol']} | {r['date2']} OUT OF SAMPLE | {C.metric_cells(r['day2_oos'])} |")
            lines.append(f"| {r['symbol']} | {r['date2']} in-sample | {C.metric_cells(r['day2_in_sample'])} |")
        lines.append("")
    lines += ["## Parameters: day 1 (used out of sample) vs day 2's own", "",
              "| stock | half-spread h (¢) day 1 → day 2 | sigma day 1 → day 2 | gamma day 1 → day 2 | quote / cap (sh) day 1 → day 2 |",
              "|---|---|---|---|---|"]
    for r in ran:
        p1, p2 = r["day1_params"], r["day2_in_sample"]["params"]
        s2 = r["day2_in_sample"]["sizing"]
        lines.append(f"| {r['symbol']} | {100 * p1['target_half_spread']:.3f} → {100 * p2['target_half_spread']:.3f} "
                     f"| {p1['sigma']:.4g} → {p2['sigma']:.4g} | {p1['gamma']:.4g} → {p2['gamma']:.4g} "
                     f"| {r['quote_size']} / {r['max_inventory']} → {s2['quote_size']} / {s2['max_inventory']} |")
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
