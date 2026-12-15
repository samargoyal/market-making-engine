"""Stage 6: walk-forward (outputs/<robustness>/walk_forward/).

Pre-registered in docs/02 ("Stage 6 PRIMARY SPEC"), committed before any
Stage 6 run. For each stock on this config's day (the TEST day):
- ``in_sample``: the headline, calibrated on the test day itself;
- ``primary``: the calibrated parameters (sigma, gamma, kappa, A, tau) of the
  previous sample day, read from its universe record, unchanged; if that day
  has no saved calibration for the stock, the median of each parameter over
  its earlier days with one ("fallback"); with none, the stock-day is
  skipped and listed;
- ``expanding`` (sensitivity): the median over all earlier days with one
  (reuses ``primary`` when it is the same set of parameters).
Sizing (quote size and cap in shares) is the test day's, from its opening mid.
Nothing is chosen by PnL. Each out-of-sample run is compared with the
in-sample run on the same day (paired block bootstrap), as in Stage 5.

The sample days are one to two months apart (docs/02), so this tests whether
parameters fitted in one month's market carry over to another's.

    .venv/Scripts/python scripts/robustness/walk_forward.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
import microprice as M  # noqa: E402
from mm_engine.config import load_config  # noqa: E402
from mm_engine.validation import pool_params  # noqa: E402

NAME = "walk_forward"
TITLE = "Stage 6: walk-forward (parameters from earlier days, run on this day)"
WHAT = ("Here: each stock run with the calibrated parameters of the previous sample day (one to two "
        "months earlier), and with the median over all earlier days, against its in-sample headline on "
        "the same day. Pre-registered in docs/02; nothing chosen by PnL. Paired block-bootstrap 95% "
        "intervals on out-of-sample − in-sample.")
PARAM_KEYS = ("sigma", "gamma", "kappa", "intensity_A", "target_half_spread", "tau")
RUNS = (("primary", "out-of-sample (previous day)"), ("expanding", "out-of-sample (median of earlier days)"))
MAIN_BLOCK_END = "2020-12-31"  # the 2019-20 block (universe_report's BLOCK_MAIN)


def day_configs(cfg: dict) -> list[tuple[str, dict]]:
    """(date, config) of every sample day of the block, by date.
    ``robustness.walk_forward_configs`` overrides the default (configs/top50,
    the 2019-20 days)."""
    paths = (cfg.get("robustness") or {}).get("walk_forward_configs")
    if paths:
        paths = [C.REPO_ROOT / p for p in paths]
    else:
        paths = [p for p in sorted((C.REPO_ROOT / "configs" / "top50").glob("*.yaml"))
                 if p.stem <= MAIN_BLOCK_END]
    days = [(str(c["universe"]["date"]), c) for c in (load_config(p) for p in paths)]
    return sorted(days, key=lambda x: x[0])


def fixed_name(cfg: dict, ticker: str) -> str:
    return {str(k): str(v) for k, v in (cfg["universe"].get("ticker_map") or {}).items()}.get(ticker, ticker)


def record_params(day_cfg: dict, name: str) -> tuple[dict | None, str | None]:
    """The saved calibration (and tau) of fixed-list stock ``name`` on a day,
    from its universe record; (None, reason) without an ok one."""
    uni = day_cfg["universe"]
    ticker = {str(v): str(k) for k, v in (uni.get("ticker_map") or {}).items()}.get(name, name)
    note = {str(k): str(v) for k, v in (uni.get("exclusion_notes") or {}).items()}.get(name)
    path = C.REPO_ROOT / uni["out_dir"] / f"{ticker}.json"
    if not path.is_file():
        why = C.run_error(path.with_name(f"{ticker}.run.json")) or "no universe result"
        return None, f"excluded: {note} (the run: {why})" if note else why
    rec = json.loads(path.read_text(encoding="utf-8"))
    if rec.get("status") != "ok":
        why = f"{rec.get('status')}: {rec.get('skip_reason')}"
        return None, f"excluded: {note} (the run: {why})" if note else why
    b = rec["backtest"]
    return {**{k: float(v) for k, v in b["calibration"].items() if k in PARAM_KEYS}, "tau": float(b["tau"])}, None


def train_params(test_date: str, name: str, days: list[tuple[str, dict]]) -> dict:
    """The out-of-sample parameters of ``name`` on ``test_date``, from earlier
    days only (docs/02): ``primary`` and ``expanding``, or ``skipped``."""
    earlier = [(d, c) for d, c in days if d < test_date]
    if not earlier:
        return {"skipped": "no earlier sample day"}
    prev_date = earlier[-1][0]
    found = [(d, *record_params(c, name)) for d, c in earlier]
    ok = [(d, p) for d, p, _ in found if p is not None]
    prev, why = found[-1][1], found[-1][2]
    out = {"previous_date": prev_date}
    if not ok:
        out["skipped"] = f"no saved calibration on any earlier day (previous day {prev_date}: {why})"
        return out
    pooled = {"dates": [d for d, _ in ok], "params": pool_params([p for _, p in ok], PARAM_KEYS)}
    if prev is not None:
        out["primary"] = {"source": "previous day", "dates": [prev_date], "params": prev}
    else:
        out["primary"] = {"source": "fallback: median of earlier days", "previous_missing": why, **pooled}
    out["expanding"] = {"source": "median of earlier days", **pooled}
    return out


def with_params(st: C.Stock, params: dict, cfg: dict) -> C.Stock:
    """``st`` (the test day: data, sizing, tick) quoting with ``params``."""
    tau = float(params["tau"])
    c = C.apply_calibration({**cfg, "quoter": {**cfg["quoter"], "horizon": tau}}, params)
    return C.Stock(st.symbol, st.date, st.df, st.flow, st.tick, dict(st.sizing), tau, dict(params), c,
                   st.sim, st.stress)


def _same(a: dict, b: dict, keys=("sigma", "gamma", "kappa", "intensity_A", "tau")) -> bool:
    return all(math.isclose(float(a[k]), float(b[k]), rel_tol=1e-12, abs_tol=0.0) for k in keys)


def per_stock(st: C.Stock, cfg: dict) -> dict:
    days = day_configs(cfg)
    test_date = str(cfg["universe"]["date"])
    name = fixed_name(cfg, st.symbol)
    tp = train_params(test_date, name, days)
    own, _ = record_params(cfg, name)
    out = {"fixed_name": name, "tick": st.tick, "previous_date": tp.get("previous_date"),
           "in_sample_params": {**{k: st.params[k] for k in PARAM_KEYS if k in st.params}, "tau": st.tau},
           "in_sample_matches_record": bool(own is not None and _same(own, {**st.params, "tau": st.tau}))}
    if "skipped" in tp:
        return {**out, "skipped": tp["skipped"]}
    res, _ = C.run(st)
    e_is = M.measure(st, res, cfg)
    base = res[list(M.SLIM)].copy()
    del res
    out["in_sample"] = e_is
    for run, _ in RUNS:
        t = tp[run]
        if run == "expanding" and _same(t["params"], tp["primary"]["params"]):
            out[run] = {**{k: v for k, v in out["primary"].items()}, "source": t["source"],
                        "dates": t["dates"], "reused": "primary"}
            continue
        oos = with_params(st, t["params"], cfg)
        res, _ = C.run(oos)
        e = M.measure(oos, res, cfg)
        out[run] = {**{k: v for k, v in t.items() if k != "params"}, "params": t["params"], "eval": e,
                    "diff": M.pair(base, res[list(M.SLIM)], e_is, e, cfg)}
        del res, oos
    return out


# --- the report --------------------------------------------------------------------

def report(rows: list[dict], cfg: dict) -> list[str]:
    run = [r for r in rows if "skipped" not in r]
    skipped = [r for r in rows if "skipped" in r]
    fallback = [r for r in run if r["primary"]["source"] != "previous day"]
    lines = [
        "**Pre-registered in docs/02 (Stage 6) before any Stage 6 run.** Out-of-sample = the previous "
        "sample day's calibrated parameters, unchanged (or, without one, the median of earlier days); "
        "sizing from this day's opening mid. In-sample = the headline. The sample days are one to two "
        "months apart.",
        "",
        f"Stocks run: {len(run)}; previous day missing, median of earlier days used: {len(fallback)}; "
        f"skipped: {len(skipped)}. In-sample parameters equal this day's universe record: "
        f"{sum(r['in_sample_matches_record'] for r in rows)} of {len(rows)}.",
        "",
    ]
    for g, rs in C.split_groups(run):
        lines += [f"## {g}", "",
                  "| stock | train | fills in → out | Δ adverse sel. (¢) [95% CI] | Δ adverse / effective | "
                  "Δ realized (¢) [95% CI] | Δ net PnL [95% CI] | conclusion in → out |",
                  "|---|---|---|---|---|---|---|---|"]
        for r in rs:
            p, d = r["primary"], r["primary"]["diff"]
            train = ", ".join(p["dates"]) if p["source"] == "previous day" else f"median of {len(p['dates'])} days"
            lines.append(
                f"| {r['symbol']} | {train} | {d['fills_base_run'][0]:,} → {d['fills_base_run'][1]:,} | "
                f"{C.cents(d['adverse'])} {C.cents_ci(d['adverse_ci'])} | "
                f"{C.num(d['adverse_over_half_spread'], '+.3f')} | {C.cents(d['realized'])} "
                f"{C.cents_ci(d['realized_ci'])} | {C.usd(d['pnl_net'])} {C.usd_ci(d['pnl_net_ci'])} | "
                f"{C.verdict(r['in_sample']['conclusion_holds'])} → {C.verdict(p['eval']['conclusion_holds'])} |")
        lines.append("")
    if fallback or skipped:
        lines += ["## Listed stock-days", "", "| stock | what | reason |", "|---|---|---|"]
        lines += [f"| {r['symbol']} | fallback: median of {', '.join(r['primary']['dates'])} | previous day "
                  f"{r['previous_date']}: {r['primary'].get('previous_missing')} |" for r in fallback]
        lines += [f"| {r['symbol']} | skipped | {r['skipped']} |" for r in skipped]
        lines.append("")
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
