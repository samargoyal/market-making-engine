"""The informedness map (docs/02, pre-registered 2026-12-15): descriptive, no strategy.

Every market order of the 2019–20 top-50 universe (stock-days whose universe
record is ok), its signed markouts at 1/5/60 s, cut by size, sweep, time of
day, VPIN and the prior SPY/QQQ move, per tick group; per stock-day Kyle's
lambda and PIN, and their rank correlation with our maker's adverse
selection. Reads the converted files and the universe records only: no
backtest. Nothing here may drive a quoting rule until that rule is
pre-registered and tested on held-out December 2025 data.

    .venv/Scripts/python -X utf8 scripts/informedness.py [--days 2019-01-30,...] [--aggregate-only] [--force]

Per day: outputs/informedness/days/<date>.json (a finished day is not redone
without --force). Then outputs/informedness/results.json and summary.md.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time as _time
import warnings
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "robustness"))
import common as C  # noqa: E402
from mm_engine import informedness as inf  # noqa: E402
from mm_engine import lob  # noqa: E402
from mm_engine.config import load_config  # noqa: E402

OUT = REPO_ROOT / "outputs" / "informedness"
DAYS = ("2019-01-30", "2019-03-27", "2019-07-30", "2019-08-30", "2019-10-18", "2019-10-30", "2019-12-30",
        "2020-01-30")
INDEX = ("SPY", "QQQ")
LAMBDA_SECONDS, PIN_SECONDS = 5.0, 900.0
GROUPS = ("large-tick", "small-tick")
REPS, SEED, LEVEL = 2000, 0, 0.95


def index_inputs(symbol: str, frames: dict) -> list:
    """Stage 8's input: the mean of SPY and QQQ; SPY uses QQQ alone, QQQ uses SPY alone."""
    names = [s for s in INDEX if s != symbol] if symbol in INDEX else list(INDEX)
    return [frames[s] for s in names if s in frames]


def load_day_frame(cfg: dict, symbol: str):
    msg_path, ob_path, levels, _ = C._day_paths(cfg, symbol, None, None)
    messages = lob.read_messages(msg_path)
    book = lob.read_orderbook_l1(ob_path, levels)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # the universe run records the loader's warnings
        df = lob.market_state_from_lobster(messages, book, 1)
    first, _ = lob.kept_step_messages(messages, book, 1)
    if len(first) != len(df):
        raise AssertionError(f"{symbol}: kept steps do not line up with the frame")
    visible = messages["type"].to_numpy()[first] == lob.EXEC_VISIBLE
    return df, visible


def stock_day(cfg: dict, symbol: str, stress: bool, frames: dict) -> dict:
    rec = C.universe_record(cfg, symbol)
    df, visible = load_day_frame(cfg, symbol)
    time, mid = df["time"].to_numpy(dtype=float), df["mid"].to_numpy(dtype=float)
    buy, sell = df["mo_buy_vol"].to_numpy(dtype=float), df["mo_sell_vol"].to_numpy(dtype=float)
    o = inf.market_orders(time, mid, df["bid_sz"].to_numpy(dtype=float), df["ask_sz"].to_numpy(dtype=float),
                          buy, sell, visible)
    marks = inf.markouts(time, mid, o["time"], o["sign"], o["mid0"])
    sim = cfg["sim"]
    pct, warm = inf.vpin_before(buy, sell, o["row"], int(sim["toxicity_window"]), int(sim["toxicity_min_values"]))
    move = inf.index_move(index_inputs(symbol, frames), o["time"])
    buckets = {"size": inf.size_bucket(o["size"] * o["mid0"]),
               "sweep": inf.sweep_bucket(o["visible_size"], o["depth"]),
               "time": inf.time_bucket(o["time"]),
               "vpin": inf.vpin_bucket(pct, warm),
               "index": inf.index_bucket(o["sign"], move),
               "odd_lot": inf.odd_lot_bucket(o["size"])}
    w0, w1 = (float(x) for x in cfg["universe"]["window"])
    lam = inf.kyle_lambda(time, mid, o["time"], o["sign"] * o["size"] * o["mid0"], w0, w1, LAMBDA_SECONDS)
    B, S = inf.period_counts(o["time"], o["sign"], w0, w1, PIN_SECONDS)
    ours = rec["backtest"]["queue"]["ours"]
    open_mid = float(rec["backtest"]["sizing"]["open_mid"])
    adverse, effective = ours.get("adverse_selection"), ours.get("effective_half_spread")
    total = float(o["size"].sum())
    # the fixed-list name (renames mapped, universe.ticker_map), so the cluster
    # bootstrap keeps one stock across days; the day's ticker beside it
    name = {str(k): str(v) for k, v in (cfg["universe"].get("ticker_map") or {}).items()}.get(symbol, symbol)
    return {
        "symbol": name, "ticker": symbol, "date": str(cfg["universe"]["date"]), "stress": stress,
        "tick_type": rec.get("tick_type"), "n_orders": int(o["size"].size),
        "hidden_volume_share": 1.0 - float(o["visible_size"].sum()) / total if total else math.nan,
        "index_inputs": [s for s in INDEX if s != symbol] if symbol in INDEX else list(INDEX),
        "index_known_share": float(np.mean(buckets["index"] >= 0)) if o["size"].size else math.nan,
        "all": inf.bucket_stats(marks, o["size"], np.zeros(o["size"].size, dtype=int), 1),
        "cuts": {cut: inf.bucket_stats(marks, o["size"], b, len(inf.CUTS[cut])) for cut, b in buckets.items()},
        "lambda": lam, "pin": inf.fit_pin(B, S), "pin_counts": {"B": B.tolist(), "S": S.tolist()},
        "maker": {"adverse_bps": 1e4 * adverse / open_mid if adverse is not None else math.nan,
                  "adverse_over_effective": adverse / effective if adverse is not None and effective else math.nan,
                  "n_fills": ours.get("n_fills")},
    }


def run_day(date: str, force: bool = False) -> Path | None:
    path = OUT / "days" / f"{date}.json"
    if path.is_file() and not force:
        print(f"{date}: done before, skipped (use --force)")
        return path
    cfg_path = REPO_ROOT / "configs" / "top50" / f"{date}.yaml"
    cfg = load_config(cfg_path)
    stocks = [(s, stress) for s, stress, reason in C.universe_symbols(cfg) if not reason]
    if not stocks:
        print(f"{date}: no universe results yet, skipped")
        return None
    frames = {}
    for s in INDEX:
        if s in dict(stocks):
            df, _ = load_day_frame(cfg, s)
            frames[s] = (df["time"].to_numpy(dtype=float), df["mid"].to_numpy(dtype=float))
            del df
    rows = []
    for symbol, stress in stocks:
        clock = _time.perf_counter()
        rows.append(stock_day(cfg, symbol, stress, frames))
        print(f"{date} {symbol:<6} {rows[-1]['n_orders']:>9,} orders  {_time.perf_counter() - clock:6.1f} s",
              flush=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    C.write_json(path, {"date": date, "index_available": sorted(frames), "stocks": C.jsonable(rows)})
    return path


# --- aggregation -------------------------------------------------------------------------

def group_of(r: dict) -> str:
    return "stress" if r["stress"] else ("large-tick" if r["tick_type"] == "large-tick" else "small-tick")


def _num(x) -> float:
    """A saved value (JSON stores NaN as null) as a float."""
    return math.nan if x is None else float(x)


def bucket_values(rows: list[dict], cut: str, b: int, j: int, key: str = "mean") -> list:
    """Per stock-day: the bucket's value at horizon ``j``, NaN under MIN_ORDERS orders."""
    return [_num(r["cuts"][cut][key][b][j]) if r["cuts"][cut]["n"][b][j] >= inf.MIN_ORDERS else math.nan
            for r in rows]


def aggregate(rows: list[dict]) -> dict:
    out = {"n_stock_days": len(rows), "groups": {}}
    comparisons = []
    for g in GROUPS + ("stress",):
        rs = [r for r in rows if group_of(r) == g]
        if not rs:
            continue
        syms = [r["symbol"] for r in rs]
        gd = {"stock_days": len(rs), "stocks": len(set(syms)), "orders": int(sum(r["n_orders"] for r in rs)),
              "hidden_volume_share_median": float(np.nanmedian(np.array([r["hidden_volume_share"] for r in rs],
                                                                         dtype=float))),
              "cuts": {}, "comparisons": {}}
        gd["all"] = [inf.cluster_bootstrap(syms, [_num(r["all"]["mean"][0][j]) if r["all"]["n"][0][j] >= inf.MIN_ORDERS
                                                  else math.nan for r in rs], REPS, SEED, LEVEL)
                     for j in range(len(inf.HORIZONS))]
        for cut, labels in inf.CUTS.items():
            gd["cuts"][cut] = [{"label": labels[b],
                                "pooled": [inf.cluster_bootstrap(syms, bucket_values(rs, cut, b, j), REPS, SEED, LEVEL)
                                           for j in range(len(inf.HORIZONS))],
                                "vw_mean": [float(np.nanmean(bucket_values(rs, cut, b, j, "vw_mean")))
                                            if np.isfinite(bucket_values(rs, cut, b, j, "vw_mean")).any()
                                            else math.nan for j in range(len(inf.HORIZONS))],
                                "orders": int(sum(r["cuts"][cut]["n"][b][0] for r in rs))}
                               for b in range(len(labels))]
            if cut not in inf.REFERENCE:
                continue
            ref = inf.REFERENCE[cut]
            for b in range(len(labels)):
                if b == ref or b in inf.NOT_COMPARED.get(cut, ()):
                    continue
                diffs = []
                for j in range(len(inf.HORIZONS)):
                    d = np.array(bucket_values(rs, cut, b, j)) - np.array(bucket_values(rs, cut, ref, j))
                    diffs.append(inf.cluster_bootstrap(syms, d, REPS, SEED, LEVEL))
                key = f"{cut}:{labels[b]} − {labels[ref]}"
                gd["comparisons"][key] = diffs
                if g in GROUPS:
                    comparisons.append((g, key))
        out["groups"][g] = gd
    j60 = inf.HORIZONS.index(inf.PRIMARY_HORIZON)
    p = [out["groups"][g]["comparisons"][k][j60]["p"] for g, k in comparisons]
    bh = inf.benjamini_hochberg(p, 0.05)
    out["reading"] = []
    for (g, k), keep in zip(comparisons, bh):
        c = out["groups"][g]["comparisons"][k][j60]
        lo, hi = c["ci"]
        raw = "more informed" if lo > 0 else "less informed" if hi < 0 else "no difference"
        out["reading"].append({"group": g, "comparison": k, "mean": c["mean"], "ci": c["ci"], "p": c["p"],
                               "raw": raw, "bh": bool(keep), "n_stock_days": c["n"]})
    out["n_comparisons"] = len(comparisons)
    out["per_stock_day"] = per_stock_day(rows)
    out["pin_refit_check"] = pin_refit_check(rows)
    return out


def pin_refit_check(rows: list[dict]) -> dict:
    """Post-hoc (added after the first run): Nelder-Mead restarted from every
    PIN fit; the largest moves in log likelihood and PIN (inf.pin_refit_check)."""
    checks = [inf.pin_refit_check(r["pin_counts"]["B"], r["pin_counts"]["S"], r["pin"])
              for r in rows if r.get("pin_counts") and math.isfinite(_num(r["pin"].get("pin")))]
    dl = np.array([c["d_loglik"] for c in checks], dtype=float)
    dp = np.abs(np.array([c["d_pin"] for c in checks], dtype=float))
    ok = np.isfinite(dl) & np.isfinite(dp)
    return {"n": int(ok.sum()), "max_d_loglik": float(dl[ok].max()) if ok.any() else math.nan,
            "max_abs_d_pin": float(dp[ok].max()) if ok.any() else math.nan,
            "median_abs_d_pin": float(np.median(dp[ok])) if ok.any() else math.nan}


def per_stock_day(rows: list[dict]) -> dict:
    out = {}
    sets = {g: [r for r in rows if group_of(r) == g] for g in GROUPS}
    sets["all but the stress case"] = [r for r in rows if not r["stress"]]
    for g, rs in sets.items():
        if not rs:
            continue
        syms = [r["symbol"] for r in rs]
        lam = np.array([_num(r["lambda"]["slope"]) for r in rs], dtype=float)
        pin = np.array([_num(r["pin"].get("pin")) for r in rs], dtype=float)
        d = {"stock_days": len(rs),
             "lambda_quartiles": [float(x) for x in np.nanquantile(lam, [0.25, 0.5, 0.75])]
             if np.isfinite(lam).any() else None,
             "pin_quartiles": [float(x) for x in np.nanquantile(pin, [0.25, 0.5, 0.75])]
             if np.isfinite(pin).any() else None,
             "pin_boundary": int(sum(1 for r in rs if r["pin"].get("boundary"))),
             "pin_not_converged": int(sum(1 for r in rs if not r["pin"].get("converged"))),
             "correlations": {}}
        for xname, x in (("lambda", lam), ("PIN", pin)):
            for yname in ("adverse_bps", "adverse_over_effective"):
                y = np.array([_num(r["maker"][yname]) for r in rs], dtype=float)
                d["correlations"][f"{xname} vs {yname}"] = inf.spearman_cluster(syms, x, y, REPS, SEED, LEVEL)
        out[g] = d
    return out


# --- the report ----------------------------------------------------------------------------

def _ci(c: dict, spec: str = "+.2f") -> str:
    m, (lo, hi) = c["mean"], c["ci"]
    if m is None or not math.isfinite(m):
        return "n/a"
    if lo is None or not (math.isfinite(lo) and math.isfinite(hi)):
        return format(m, spec)
    return f"{format(m, spec)} [{format(lo, spec)}, {format(hi, spec)}]"


def report(res: dict, days: list[str]) -> list[str]:
    hz = [f"{h:g} s" for h in inf.HORIZONS]
    n_bh = sum(1 for r in res["reading"] if r["bh"])
    lines = [
        "# The informedness map (descriptive; no strategy)", "",
        "Pre-registered in docs/02 before any run (2026-12-15). Every market order of the 2019–20 top-50 "
        f"universe on {len(days)} days ({', '.join(days)}): {res['n_stock_days']} stock-days. A market order is "
        "the Stage 7 trade (same-timestamp, same-sign executions merged); visible executions are signed by the "
        "side they hit, hidden ones by the quote rule. Markout = sign × (mid after every event up to t + h − "
        "pre-trade mid) / pre-trade mid, in bps. Each stock-day counts equally (buckets with fewer than "
        f"{inf.MIN_ORDERS} orders left out); 95% cluster-bootstrap intervals over stocks ({REPS} reps, seed "
        f"{SEED}).", "",
        "**No quoting rule may use any of this until that rule is pre-registered and tested on held-out "
        "December 2025 data.**", "",
        "## Reading (fixed in docs/02)", "",
        f"Each bucket against its cut's reference, 60 s markout, per tick group: {res['n_comparisons']} "
        "comparisons at the 95% level, so about one false positive is expected; the pattern is read, not "
        f"single cells. Benjamini–Hochberg at an FDR of 5% over all {res['n_comparisons']}: {n_bh} survive.", "",
        "| group | comparison (bucket − reference) | Δ 60 s markout (bps) [95% CI] | p | raw reading | "
        "survives BH | stock-days |", "|---|---|---|---|---|---|---|"]
    for r in res["reading"]:
        lines.append(f"| {r['group']} | {r['comparison']} | {_ci(r)} | {r['p']:.4f} | {r['raw']} | "
                     f"{'yes' if r['bh'] else 'no'} | {r['n_stock_days']} |")
    lines.append("")
    for g, gd in res["groups"].items():
        lines += [f"## {g}", "",
                  f"{gd['stock_days']} stock-days of {gd['stocks']} stocks, {gd['orders']:,} market orders; "
                  f"median hidden share of market-order volume {gd['hidden_volume_share_median']:.1%}.", "",
                  "All market orders: " + "; ".join(f"{h} {_ci(c)}" for h, c in zip(hz, gd["all"])) + " bps.", ""]
        ranked = sorted(((b["pooled"][2]["mean"], cut, b["label"]) for cut, bs in gd["cuts"].items() for b in bs
                         if b["pooled"][2]["mean"] is not None and math.isfinite(b["pooled"][2]["mean"])),
                        reverse=True)
        lines += ["Trade types ranked by their 60 s markout (most informed first): "
                  + "; ".join(f"{cut} {label} {m:+.2f}" for m, cut, label in ranked) + ".", ""]
        for cut, bs in gd["cuts"].items():
            lines += [f"**{cut}**", "", "| bucket | orders | " + " | ".join(f"{h} (bps) [95% CI]" for h in hz)
                      + " | 60 s volume-weighted |", "|---|---|" + "---|" * len(hz) + "---|"]
            for b in bs:
                vw = _num(b["vw_mean"][2])
                cell = f"{vw:+.2f}" if math.isfinite(vw) else "n/a"
                lines.append(f"| {b['label']} | {b['orders']:,} | " + " | ".join(_ci(c) for c in b["pooled"])
                             + f" | {cell} |")
            lines.append("")
        if gd["comparisons"]:
            lines += ["Differences from the reference, every horizon (1 s and 5 s reported, not read):", "",
                      "| comparison | " + " | ".join(hz) + " |", "|---|" + "---|" * len(hz)]
            for k, cs in gd["comparisons"].items():
                lines.append(f"| {k} | " + " | ".join(_ci(c) for c in cs) + " |")
            lines.append("")
    lines += ["## Per stock-day: Kyle's lambda and PIN", "",
              f"Kyle's lambda: OLS slope of the {LAMBDA_SECONDS:g}-s log mid change (bps) on signed market-order "
              f"dollar volume ($100,000), with an intercept. PIN: EKOP maximum likelihood on the day's "
              f"{int((57600 - 34200) / PIN_SECONDS)} {PIN_SECONDS / 60:g}-minute periods (Lin–Ke likelihood, "
              "Yan–Zhang starts). **Caveat:** intraday PIN with large counts is weakly identified; descriptive only.",
              "", "| group | stock-days | lambda quartiles (bps per $100k) | PIN quartiles | PIN at a boundary | "
              "PIN fits flagged not converged (BFGS) |", "|---|---|---|---|---|---|"]
    for g, d in res["per_stock_day"].items():
        lq = "n/a" if not d["lambda_quartiles"] else " / ".join(f"{x:.3f}" for x in d["lambda_quartiles"])
        pq = "n/a" if not d["pin_quartiles"] else " / ".join(f"{x:.3f}" for x in d["pin_quartiles"])
        lines.append(f"| {g} | {d['stock_days']} | {lq} | {pq} | {d['pin_boundary']} | {d['pin_not_converged']} |")
    chk = res.get("pin_refit_check") or {}
    if chk.get("n"):
        lines += ["", f"'Not converged' is BFGS's flag: it stops with 'precision loss' when the likelihood's scale "
                  f"(thousands of trades a period) leaves its gradient test unmet. **Post-hoc check** (added after "
                  f"the first run): Nelder–Mead restarted from each of the {chk['n']} fits raises the log likelihood "
                  f"by at most {chk['max_d_loglik']:.1e} and moves PIN by at most {chk['max_abs_d_pin']:.1e} "
                  f"(median {chk['median_abs_d_pin']:.1e}), so the fits sit at (local) optima all the same."]
    lines += ["", "Spearman rank correlation with our maker's adverse selection (the universe headline, 60 s), "
              "across stock-days, 95% cluster-bootstrap intervals over stocks:", "",
              "| group | measure | rho [95% CI] | stock-days |", "|---|---|---|---|"]
    for g, d in res["per_stock_day"].items():
        for k, c in d["correlations"].items():
            rho, (lo, hi) = c["rho"], c["ci"]
            cell = "n/a" if not math.isfinite(rho) else (
                f"{rho:+.2f} [{lo:+.2f}, {hi:+.2f}]" if math.isfinite(lo) else f"{rho:+.2f}")
            lines.append(f"| {g} | {k} | {cell} | {c['n']} |")
    return lines + [""]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--days", help="comma-separated (default: every 2019–20 day with universe results)")
    p.add_argument("--aggregate-only", action="store_true", help="rebuild results.json and summary.md only")
    p.add_argument("--force", action="store_true", help="redo days already done")
    args = p.parse_args(argv)
    days = [d.strip() for d in args.days.split(",")] if args.days else list(DAYS)
    if not args.aggregate_only:
        for d in days:
            run_day(d, args.force)
    done = [d for d in days if (OUT / "days" / f"{d}.json").is_file()]
    rows = [r for d in done for r in json.loads((OUT / "days" / f"{d}.json").read_text(encoding="utf-8"))["stocks"]]
    if not rows:
        print("no days done yet")
        return 1
    res = aggregate(rows)
    res["days"] = done
    C.write_json(OUT / "results.json", res)
    (OUT / "summary.md").write_text("\n".join(report(res, done)) + "\n", encoding="utf-8")
    print(f"wrote {OUT / 'summary.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
