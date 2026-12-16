"""Stage 9: universe selection by where passive liquidity earns (docs/02).

Selection on the 6 design days whose raw files are on disk, from the
per-symbol scans of ``scripts/data/mktscan.c`` (one pass over each day's raw
ITCH; the market's realized half-spread at 60 s for every symbol). Evaluation
on December 2025 only, with the plain Stage 3 maker (``--pool``).

    python scripts/robustness/stage9.py --validate   # the gate: scanner vs the engine
    python scripts/robustness/stage9.py --select     # eligibility, ranking, interval, top K

The scans live in ``outputs/stage9_scan/<date>_symbols.csv`` and
``<date>_blocks.csv`` (local, not committed). Results:
``outputs/robustness/stage9/{summary.md, results.json}``.

Nothing here reads a December result before ``--pool``.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

DESIGN_DAYS = ("2019-03-27", "2019-08-30", "2019-10-18", "2019-10-30", "2019-12-30", "2020-01-30")
MIN_DISPLAYED_EXECUTIONS = 1000
MIN_MEAN_PRICE = 5.0
K = 30
GATE_BPS = 0.05
HORIZON = 60.0
REPS, SEED, LEVEL = 2000, 0, 0.95
DESCRIPTIVE_BPS = 1.0

SCAN_DIR = REPO_ROOT / "outputs" / "stage9_scan"
TOP50_DIR = REPO_ROOT / "outputs" / "top50"
OUT_DIR = REPO_ROOT / "outputs" / "robustness" / "stage9"


# ---------------------------------------------------------------- scans
def read_scan(day: str, scan_dir: Path = SCAN_DIR) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One day's scan: the per-symbol table and the per-block table."""
    symbols = pd.read_csv(scan_dir / f"{day}_symbols.csv", keep_default_na=False, dtype={"symbol": str})
    blocks = pd.read_csv(scan_dir / f"{day}_blocks.csv", keep_default_na=False, dtype={"symbol": str})
    return symbols, blocks


def day_measure(symbols: pd.DataFrame, variant: str = "disp") -> pd.Series:
    """Per symbol: volume-weighted realized half-spread at 60 s, bps of the pre-trade mid."""
    vol = symbols[f"{variant}_volume"].to_numpy(dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        bps = np.where(vol > 0, symbols[f"{variant}_sum_v_real_bps"].to_numpy(dtype=float) / vol, np.nan)
    return pd.Series(bps, index=symbols["symbol"].to_numpy())


# ---------------------------------------------------------------- the gate
def saved_market(day: str, top50_dir: Path = TOP50_DIR) -> pd.DataFrame:
    """The engine's saved market measure at 60 s for each top-50 stock-day with results."""
    rows = []
    for path in sorted((top50_dir / day).glob("*.json")):
        if path.name.endswith(".run.json"):
            continue
        d = json.loads(path.read_text(encoding="utf-8"))
        bt = d.get("backtest") or {}
        curve = (bt.get("market") or {}).get("curve") or []
        at = [c for c in curve if float(c["horizon"]) == HORIZON]
        if "symbol" not in d or d.get("status") != "ok" or not at:
            continue
        rows.append({"day": day, "symbol": d["symbol"], "open_mid": float(bt["sizing"]["open_mid"]),
                     "saved_real_usd": float(at[0]["realized_half_spread"]),
                     "saved_n": int(at[0]["n_fills"]), "saved_volume": float(at[0]["volume"])})
    return pd.DataFrame(rows)


def gate_table(saved: pd.DataFrame, symbols: pd.DataFrame) -> pd.DataFrame:
    """Join the saved measure with the scanner's engine variant; difference in bps of the open mid."""
    scan = symbols.set_index("symbol")
    out = saved.copy()
    vol = out["symbol"].map(scan["eng_volume"]).astype(float)
    real = out["symbol"].map(scan["eng_sum_v_real_usd"]).astype(float)
    out["scan_n"] = out["symbol"].map(scan["eng_n"]).astype(float)
    out["scan_volume"] = vol
    out["scan_real_usd"] = real / vol
    out["diff_bps"] = (out["scan_real_usd"] - out["saved_real_usd"]).abs() / out["open_mid"] * 1e4
    out["passes"] = out["diff_bps"] <= GATE_BPS
    return out


# ---------------------------------------------------------------- selection
def eligible(per_day: dict[str, pd.DataFrame]) -> list[str]:
    """Symbols live (not test issues) with >= 1,000 displayed executions and a mean price >= $5 on every day."""
    sets = []
    for symbols in per_day.values():
        ok = ((symbols["authenticity"] == "P") & (symbols["n_displayed_rth"] >= MIN_DISPLAYED_EXECUTIONS)
              & (symbols["mean_price"] >= MIN_MEAN_PRICE) & (symbols["disp_volume"] > 0))
        sets.append(set(symbols.loc[ok, "symbol"]))
    return sorted(set.intersection(*sets)) if sets else []


def medians(per_day: dict[str, pd.DataFrame], names: list[str]) -> pd.DataFrame:
    """Each symbol's per-day measure on every day, and their median."""
    table = pd.DataFrame({day: day_measure(s).reindex(names) for day, s in per_day.items()})
    table["median"] = table[list(per_day)].median(axis=1)
    return table


def block_interval(day_blocks: list[np.ndarray], reps: int = REPS, seed: int = SEED,
                   level: float = LEVEL) -> tuple[float, float, float]:
    """Mean over days of Σv·r / Σv, resampling each day's 5-minute blocks within the day.

    ``day_blocks``: per day an array (n_blocks, 2) of [volume, Σ v·r_bps].
    Returns (point estimate, lower, upper), percentile interval.
    """
    rng = np.random.default_rng(seed)
    point = float(np.mean([b[:, 1].sum() / b[:, 0].sum() for b in day_blocks]))
    total = np.zeros(reps)
    for b in day_blocks:
        idx = rng.integers(0, len(b), size=(reps, len(b)))
        vol = b[idx, 0].sum(axis=1)
        num = b[idx, 1].sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            total += num / vol
    rep = total / len(day_blocks)
    rep = rep[np.isfinite(rep)]
    alpha = (1.0 - level) / 2.0
    return point, float(np.quantile(rep, alpha)), float(np.quantile(rep, 1.0 - alpha))


def blocks_of(blocks: pd.DataFrame, symbol: str, variant: str = "disp") -> np.ndarray:
    b = blocks[(blocks["symbol"] == symbol) & (blocks["variant"] == variant) & (blocks["volume"] > 0)]
    return b[["volume", "sum_v_real_bps"]].to_numpy(dtype=float)


def select(table: pd.DataFrame, intervals: dict[str, tuple[float, float, float]], k: int = K) -> list[str]:
    """Top k by median among symbols with median > 0 and the interval's lower end > 0."""
    ok = [s for s in table.index if table.at[s, "median"] > 0 and s in intervals and intervals[s][1] > 0]
    ranked = sorted(ok, key=lambda s: (-table.at[s, "median"], s))
    return ranked[:k]


def ranked_qualifiers(table: pd.DataFrame, intervals: dict[str, tuple[float, float, float]]) -> list[str]:
    """Every qualifying symbol in rank order (the replacements for December identity drops)."""
    return select(table, intervals, k=len(table))


def describe_medians(table: pd.DataFrame) -> dict:
    m = table["median"].dropna().to_numpy()
    q = np.quantile(m, [0.05, 0.25, 0.5, 0.75, 0.95]) if len(m) else [math.nan] * 5
    return {"eligible": int(len(m)), "median_above_0": int((m > 0).sum()),
            "median_above_1bp": int((m > DESCRIPTIVE_BPS).sum()),
            "quantiles_5_25_50_75_95": [float(x) for x in q]}


# ---------------------------------------------------------------- CLI
def _fmt(x: float, d: int = 3) -> str:
    return "n/a" if x is None or not math.isfinite(x) else f"{x:+.{d}f}"


def run_validate(days=DESIGN_DAYS) -> int:
    frames = []
    for day in days:
        symbols, _ = read_scan(day)
        frames.append(gate_table(saved_market(day), symbols))
    gate = pd.concat(frames, ignore_index=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    gate.to_csv(SCAN_DIR / "gate.csv", index=False)
    n_bad = int((~gate["passes"]).sum())
    print(f"gate: {len(gate)} stock-days, max |diff| {gate['diff_bps'].max():.4f} bps, "
          f"{n_bad} over {GATE_BPS} bps")
    if n_bad:
        print(gate.loc[~gate["passes"], ["day", "symbol", "saved_real_usd", "scan_real_usd", "diff_bps",
                                         "saved_n", "scan_n"]].to_string(index=False))
    return 0 if n_bad == 0 else 4


def run_select(days=DESIGN_DAYS) -> int:
    gate_path = SCAN_DIR / "gate.csv"
    if not gate_path.exists():
        print("the validation gate has not run: run --validate first")
        return 4
    gate = pd.read_csv(gate_path)
    if not gate["passes"].all():
        print("the validation gate failed: nothing is selected")
        return 4
    per_day, blocks = {}, {}
    for day in days:
        per_day[day], blocks[day] = read_scan(day)
    names = eligible(per_day)
    table = medians(per_day, names)
    intervals = {}
    for s in table.index[table["median"] > 0]:
        intervals[s] = block_interval([blocks_of(blocks[d], s) for d in days])
    chosen = select(table, intervals)
    qualifiers = ranked_qualifiers(table, intervals)
    desc = describe_medians(table)
    res = {
        "design_days": list(days), "k": K, "min_displayed_executions": MIN_DISPLAYED_EXECUTIONS,
        "min_mean_price": MIN_MEAN_PRICE, "horizon_s": HORIZON, "reps": REPS, "seed": SEED,
        "gate": {"stock_days": int(len(gate)), "max_diff_bps": float(gate["diff_bps"].max()),
                 "threshold_bps": GATE_BPS, "passes": True},
        "descriptive": desc,
        "selected": chosen,
        "qualifiers_in_rank_order": qualifiers,
        "symbols": {s: {"per_day_bps": {d: float(table.at[s, d]) for d in days},
                        "median_bps": float(table.at[s, "median"]),
                        "interval": intervals.get(s)} for s in qualifiers},
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "results.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    lines = [
        "# Stage 9: universe selection by where passive liquidity earns (selection, design data)",
        "",
        "Generated by `scripts/robustness/stage9.py --select` from the `mktscan` scans; nothing typed in by hand.",
        "Spec: docs/02, Stage 9. Design days: " + ", ".join(days) + ".",
        "",
        f"**Validation gate:** the scanner's engine variant matches the saved market measure on all "
        f"{len(gate)} top-50 stock-days (largest difference {gate['diff_bps'].max():.4f} bps; "
        f"threshold {GATE_BPS}).",
        "",
        f"**Eligible symbols:** {desc['eligible']} (>= {MIN_DISPLAYED_EXECUTIONS:,} displayed executions and a "
        f"mean price >= ${MIN_MEAN_PRICE:.0f} on every design day). Median above 0: "
        f"{desc['median_above_0']}. Qualifying (median > 0 and interval lower end > 0): {len(qualifiers)}. "
        f"Selected: {len(chosen)}.",
        "",
        f"**Descriptive (user request):** {desc['median_above_1bp']} eligible symbols have a median above "
        f"+{DESCRIPTIVE_BPS:g} bp, about the gap our fills trail the market by on the top 50. Quantiles of the "
        "medians (5, 25, 50, 75, 95%): " + ", ".join(_fmt(x, 2) for x in desc["quantiles_5_25_50_75_95"])
        + " bps. Not a selection rule and not a test.",
        "",
        "| rank | symbol | median (bps) | mean of days [95% interval] | " + " | ".join(days) + " |",
        "|---|---|---|---|" + "---|" * len(days),
    ]
    for i, s in enumerate(qualifiers, 1):
        p, lo, hi = intervals[s]
        mark = "" if s in chosen else " (not selected)"
        lines.append(f"| {i} | {s}{mark} | {_fmt(table.at[s, 'median'], 2)} | {_fmt(p, 2)} "
                     f"[{_fmt(lo, 2)}, {_fmt(hi, 2)}] | "
                     + " | ".join(_fmt(table.at[s, d], 2) for d in days) + " |")
    (OUT_DIR / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"eligible {desc['eligible']}, qualifying {len(qualifiers)}, selected {len(chosen)}, "
          f"median > 1 bp: {desc['median_above_1bp']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--validate", action="store_true", help="the gate: the scanner against the engine")
    g.add_argument("--select", action="store_true", help="eligibility, ranking, interval and the top K")
    a = ap.parse_args(argv)
    if a.validate:
        return run_validate()
    return run_select()


if __name__ == "__main__":
    sys.exit(main())
