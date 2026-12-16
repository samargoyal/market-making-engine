"""Stage 5 on the December block: the pre-declared ratio beside a
ratio-of-sums version (secondary, added after the results).

User request of 2026-12-16, after the 2025-12-08 results. The primary stays
the pre-declared one: the mean over stock-days of each stock-day's adverse
selection / effective half-spread, the universe report's Stage 5 table. On
2025-12-08 one stock-day's effective half-spread under the skew is close to
0, so its ratio dominates that mean. Beside the primary, labelled
"secondary, added after the results":

- the ratio of sums: the sum over the group's stock-days of adverse
  selection (bps of price) over the sum of the effective half-spread (bps
  of price), each stock-day counting once. The comparison is the
  difference of the two runs' ratios, with the primary's cluster bootstrap
  over stocks (stocks resampled with all their days; 2000 replicates,
  seed 0, from the day configs);
- the stock-day that contributes most to the primary mean of the key
  comparison, with its effective half-spreads and the mean of the other
  stock-days (descriptive only).

Not a pass rule and not in any multiple-testing family; the December block
only. Reads each December day's ``<robustness out_dir>/microprice/
results.json``; writes ``outputs/robustness/stage5_december_secondary/``.

    .venv/Scripts/python -X utf8 scripts/robustness/stage5_secondary.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
from universe_report import cluster_bootstrap  # noqa: E402
from mm_engine.config import load_config  # noqa: E402

OUT = C.REPO_ROOT / "outputs" / "robustness" / "stage5_december_secondary"
RUNS = ("off", "signal", "placebo")
COMPARISONS = (("signal", "placebo", "signal − placebo (the key comparison)"),
               ("signal", "off", "signal − OFF"),
               ("placebo", "off", "placebo − OFF"))


def _fin(x) -> float:
    return float(x) if x is not None and math.isfinite(float(x)) else math.nan


def stock_day_rows(results: dict, ticker_map: dict | None = None) -> list[dict]:
    """One row per stock-day: per run, adverse selection and the effective
    half-spread in bps of the open mid, and the per-stock-day ratio. A
    renamed stock takes its fixed-list name (``universe.ticker_map``, e.g.
    META -> FB), as in the universe report, so the cluster bootstrap groups
    and orders stocks the same way."""
    listed = {str(k): str(v) for k, v in (ticker_map or {}).items()}
    rows = []
    for s in results["stocks"]:
        evals = {"off": s["off"], **s["runs"]}
        r = {"symbol": listed.get(s["symbol"], s["symbol"]), "date": s["date"], "stress": bool(s["stress"]),
             "tick_type": s["tick_type"]}
        for run in RUNS:
            e = evals.get(run) or {}
            r[f"{run}_adverse_bps"] = 1e4 * _fin(e.get("adverse")) / s["open_mid"]
            r[f"{run}_effective_bps"] = 1e4 * _fin(e.get("effective")) / s["open_mid"]
            r[f"{run}_ratio"] = _fin(e.get("adverse_over_half_spread"))
        for run, base, _ in COMPARISONS:
            r[f"d_{run}_{base}"] = r[f"{run}_ratio"] - r[f"{base}_ratio"]
        rows.append(r)
    return rows


def ratio_of_sums_difference(rows: list[dict], run: str, base: str, reps: int, seed: int,
                             level: float) -> dict:
    """``sum adverse / sum effective`` of ``run`` minus that of ``base`` over
    the stock-days with all four values finite, with a percentile interval
    from resampling stocks (each with all its days) with replacement."""
    keys = (f"{run}_adverse_bps", f"{run}_effective_bps", f"{base}_adverse_bps", f"{base}_effective_bps")
    use = [r for r in rows if all(math.isfinite(r[k]) for k in keys)]
    nan = {"mean": math.nan, "ci": [math.nan, math.nan], "run": math.nan, "base": math.nan,
           "n": len(use), "n_stocks": len({r["symbol"] for r in use})}
    if not use:
        return nan
    stocks = sorted({r["symbol"] for r in use})
    sums = np.array([[sum(r[k] for r in use if r["symbol"] == s) for k in keys] for s in stocks])
    tot = sums.sum(axis=0)
    if tot[1] == 0 or tot[3] == 0:
        return nan
    out = {"run": float(tot[0] / tot[1]), "base": float(tot[2] / tot[3]),
           "n": len(use), "n_stocks": len(stocks)}
    out["mean"] = out["run"] - out["base"]
    if len(stocks) < 2:
        return {**out, "ci": [math.nan, math.nan]}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(stocks), size=(reps, len(stocks)))
    b = sums[idx].sum(axis=1)  # (reps, 4)
    with np.errstate(divide="ignore", invalid="ignore"):
        boot = b[:, 0] / b[:, 1] - b[:, 2] / b[:, 3]
    boot = boot[np.isfinite(boot)]
    lo, hi = np.quantile(boot, [(1 - level) / 2, (1 + level) / 2])
    return {**out, "ci": [float(lo), float(hi)]}


def largest_contributor(rows: list[dict], key: str) -> dict | None:
    """The stock-day whose value of ``key`` lies farthest from the mean of
    the others, and that mean (descriptive)."""
    use = [r for r in rows if math.isfinite(r[key])]
    if len(use) < 2:
        return None
    vals = np.array([r[key] for r in use])
    others = (vals.sum() - vals) / (len(vals) - 1)
    i = int(np.argmax(np.abs(vals - others)))
    return {"row": use[i], "value": float(vals[i]), "mean_all": float(vals.mean()),
            "mean_others": float(others[i]), "n": len(use)}


def groups(rows: list[dict]) -> list[tuple[str, list[dict]]]:
    main = [r for r in rows if not r["stress"]]
    return [("large-tick", [r for r in main if r["tick_type"] == "large-tick"]),
            ("small-tick", [r for r in main if r["tick_type"] != "large-tick"]),
            ("all but the stress case", main)]


def _ci(b: dict, spec: str = "+.3f") -> str:
    if not b.get("n") or not math.isfinite(b["mean"]):
        return "n/a"
    return f"{C.num(b['mean'], spec)} [{C.num(b['ci'][0], spec)}, {C.num(b['ci'][1], spec)}]"


def summarise(rows: list[dict], days: list[str], reps: int, seed: int, level: float) -> tuple[list[str], dict]:
    nd = f"{len(days)} day{'s' if len(days) != 1 else ''}"
    res = {"days": days, "groups": {}}
    lines = [f"# Stage 5 on the December block: the pre-declared ratio and a ratio of sums (preliminary ({nd}))", "",
             "**Primary (pre-declared in docs/02):** the mean over stock-days of each stock-day's adverse selection / "
             "effective half-spread, differenced per stock-day (as in the universe report's Stage 5 table). "
             "**Secondary, added after the results** (user request of 2026-12-16, after the 2025-12-08 results): the "
             "ratio of sums, Σ adverse selection / Σ effective half-spread over the group's stock-days (both in bps "
             "of price, each stock-day counting once), differenced between the two runs. Both use the same cluster "
             f"bootstrap over stocks ({reps} replicates, seed {seed}). Not a pass rule and not in any family. "
             f"Days: {', '.join(days) or 'none'}.", "",
             "| group | comparison | stock-days (stocks) | primary: mean of per-stock-day ratios [95% CI] | "
             "secondary (added after the results): ratio of sums [95% CI] | ratio of sums, run / base |",
             "|---|---|---|---|---|---|"]
    for g, rs in groups(rows):
        gres = res["groups"].setdefault(g, {})
        for run, base, label in COMPARISONS:
            prim = cluster_bootstrap(rs, f"d_{run}_{base}", reps=reps, seed=seed, level=level)
            sec = ratio_of_sums_difference(rs, run, base, reps, seed, level)
            gres[f"{run}_vs_{base}"] = {"primary": prim, "secondary": sec}
            lines.append(f"| {g} | {label} | {prim['n']} ({prim['n_stocks']}) | {_ci(prim)} | {_ci(sec)} | "
                         f"{C.num(sec['run'], '.3f')} / {C.num(sec['base'], '.3f')} |")
    main = [r for r in rows if not r["stress"]]
    lc = largest_contributor(main, "d_signal_placebo")
    res["largest_contributor"] = lc
    if lc:
        r = lc["row"]
        lines += ["", "**The stock-day that moves the primary most** (signal − placebo, all but the stress case; "
                  "descriptive): "
                  f"{r['symbol']} on {r['date']} ({r['tick_type']}). Its per-stock-day ratio difference is "
                  f"{C.num(lc['value'], '+.2f')}. Its effective half-spread is "
                  f"{C.num(r['off_effective_bps'], '+.3f')} bps of price in OFF, "
                  f"{C.num(r['signal_effective_bps'], '+.3f')} under the skew and "
                  f"{C.num(r['placebo_effective_bps'], '+.3f')} under the placebo; its adverse selection is "
                  f"{C.num(r['off_adverse_bps'], '+.2f')}, {C.num(r['signal_adverse_bps'], '+.2f')} and "
                  f"{C.num(r['placebo_adverse_bps'], '+.2f')} bps. The mean over all {lc['n']} stock-days is "
                  f"{C.num(lc['mean_all'], '+.3f')}; over the other {lc['n'] - 1}, "
                  f"{C.num(lc['mean_others'], '+.3f')}. A near-zero effective half-spread makes a per-stock-day "
                  "ratio extreme whatever its adverse selection; the ratio of sums is not sensitive to one such "
                  "stock-day.", ""]
    return lines, res


def main(argv=None) -> int:
    cfgs = sorted((C.REPO_ROOT / "configs" / "top50").glob("2025-12-*.yaml"))
    rows, days, rb = [], [], None
    for p in cfgs:
        cfg = load_config(p)
        f = C.REPO_ROOT / cfg["robustness"]["out_dir"] / "microprice" / "results.json"
        if not f.is_file():
            continue
        rb = rb or cfg["robustness"]
        rs = stock_day_rows(json.loads(f.read_text(encoding="utf-8")),
                            (cfg.get("universe") or {}).get("ticker_map"))
        rows += rs
        days += sorted({r["date"] for r in rs})
    reps, seed, level = ((int(rb["bootstrap_reps"]), int(rb["bootstrap_seed"]), float(rb["ci_level"]))
                         if rb else (2000, 0, 0.95))
    lines, res = summarise(rows, days, reps, seed, level)
    OUT.mkdir(parents=True, exist_ok=True)
    C.write_json(OUT / "results.json", res)
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {(OUT / 'summary.md').relative_to(C.REPO_ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
