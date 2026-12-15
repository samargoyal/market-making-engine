"""Stage 8a (docs/02, "Stage 8a"): Stage 8 with the order-flow imbalance (OFI)
at the touch as its fair-value input, in place of the SPY/QQQ move. No
rebates, no fees. Inputs: ``mm_engine.ofi``; everything else is Stage 8's
(``scripts/robustness/stage8.py``, imported, never changed by this runner).

``sim.fair_value`` (OFF = ``etf``, Stage 8's input): ``ofi`` is Stage 8a;
``etf+ofi`` is the variant with both inputs and their joint betas (reported
only, not in the December Benjamini–Hochberg family).

Modes (one day config each, except ``--pool``):

* ``--day-pass``: this day's OFI beta table (each stock on its own data, for
  use as a TRAINING day; the joint betas of the variant beside it) and step
  1 (``sign(beta_prior * x)`` with the OFI ``x``; the 10-min placebo). Run
  days in date order: step 1 needs the earlier tables.
* default: per stock, Stage 8a, its time-shifted placebo and the variant,
  with the headline's calibration and queue fills. OFF and Stage 8 are
  Stage 8's runs on the same stock-day.
* ``--pool CFG [CFG ...]``: the pass rule per group, the paired comparisons
  with the placebo, Stage 8 and OFF, step 1 and the mechanics checks.

    .venv/Scripts/python scripts/robustness/stage8a.py --config configs/top50/2019-03-27.yaml --day-pass
    .venv/Scripts/python scripts/robustness/stage8a.py --config configs/top50/2025-12-08.yaml
    .venv/Scripts/python scripts/robustness/stage8a.py --pool configs/top50/2025-12-08.yaml ... --out outputs/robustness/stage8a
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time as _time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
import stage8 as S8  # noqa: E402
from mm_engine import cross_asset as X  # noqa: E402
from mm_engine import multiple_testing as M  # noqa: E402
from mm_engine import ofi as O  # noqa: E402
from mm_engine.config import load_config  # noqa: E402

NAME = "stage8a"
TABLE = "stage8a_beta"
STEP1 = "stage8a_step1"
MODES = ("etf", "ofi", "etf+ofi")
# run name -> (fair-value mode, lag): Stage 8a, its placebo, the variant
RUNS = {"stage8a": ("ofi", 0.0), "placebo": ("ofi", X.PLACEBO_LAG), "etf_ofi": ("etf+ofi", 0.0)}
BETA_KEYS = ("beta", "joint_beta_etf", "joint_beta_ofi")
ORDER = ["ETFs (SPY, QQQ, IWM)", "large-tick stocks", "small-tick stocks", "stress case"]


def fair_value_mode(cfg: dict) -> str:
    """``sim.fair_value`` (default ``etf``: Stage 8's input)."""
    mode = str((cfg.get("sim") or {}).get("fair_value", "etf"))
    if mode not in MODES:
        raise ValueError(f"sim.fair_value must be one of {MODES}, not {mode!r}")
    return mode


# --- tables and the training day ----------------------------------------------------------

def read_table(date: str) -> dict | None:
    p = S8.sample_days().get(date)
    if p is None:
        return None
    path = C.REPO_ROOT / load_config(p)["robustness"]["out_dir"] / TABLE / "results.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _finite(x) -> bool:
    return x is not None and isinstance(x, (int, float)) and math.isfinite(x)


def prior(date: str, name: str) -> dict:
    """The OFI betas (and the training day's spread in ticks, for Stage 8's
    widening rule) for fixed-list ``name`` on test day ``date``: the previous
    sample day's, else the median of its earlier days', else none."""
    prev = S8.training_day(date)
    row = ((read_table(prev) if prev else None) or {}).get("stocks", {}).get(name)
    if row and _finite(row.get("beta")):
        return {**{k: row.get(k) if _finite(row.get(k)) else None for k in BETA_KEYS},
                "spread_ticks": row.get("spread_ticks"), "source": prev}
    found: dict[str, list[float]] = {k: [] for k in (*BETA_KEYS, "spread_ticks")}
    n = 0
    for d in S8.sample_days():
        if d >= date:
            break
        r = ((read_table(d) or {}).get("stocks") or {}).get(name)
        if r and _finite(r.get("beta")):
            n += 1
            for k in found:
                if _finite(r.get(k)):
                    found[k].append(r[k])
    if not n:
        return {**{k: None for k in BETA_KEYS}, "spread_ticks": None, "source": "none: no earlier day"}
    med = {k: float(np.median(v)) if v else None for k, v in found.items()}
    return {**{k: med[k] for k in BETA_KEYS}, "spread_ticks": med["spread_ticks"],
            "source": f"median of {n} earlier days"}


# --- step 1 and the beta table ------------------------------------------------------------

def step1(s: dict, flow: O.Flow, beta_prior: float | None) -> dict:
    """Stage 8's step 1 with the OFI ``x``: in-day slopes and the out-of-sample
    hit rate of sign(beta_prior * x) at each horizon, over the decisions from
    10:10 to 15:50; the placebo with ``x`` 10 minutes earlier."""
    T = np.unique(s["time"])[:-1]  # information times of the decisions
    T = T[(T >= X.STAY_OUT_UNTIL) & (T <= X.BETA_END)]
    x, xl = flow.x(T), flow.x(T - X.PLACEBO_LAG)
    now = np.log(X.asof(s["time"], s["mid"], T))
    out = {"decisions": int(len(T)), "x_nonzero": int(np.sum(np.isfinite(x) & (x != 0))), "horizons": {}}
    ok_beta = _finite(beta_prior) and beta_prior != 0
    for h in S8.HORIZONS:
        fwd = np.log(X.asof(s["time"], s["mid"], T + h)) - now
        cell = {"slope": X.beta_through_zero(x, fwd)}
        for key, xx in (("hit", x), ("placebo_hit", xl)):
            m = np.isfinite(xx) & (xx != 0) & np.isfinite(fwd) & (fwd != 0)
            cell[f"{key}_n"] = int(m.sum()) if ok_beta else 0
            cell[key] = float(np.mean(np.sign(beta_prior * xx[m]) == np.sign(fwd[m]))) \
                if ok_beta and m.any() else None
        out["horizons"][str(h)] = cell
    return out


def day_pass(cfg: dict) -> dict:
    """This day's OFI beta table and step 1 (with the prior betas)."""
    date = str(cfg["universe"]["date"])
    names = S8.fixed_names(cfg)
    etfs = S8.etf_series(cfg)
    stocks, excluded = C.selected(cfg, None)
    clock_b = X.beta_clock()
    table, rows = {}, []
    for symbol, stress in stocks:
        clock = _time.perf_counter()
        name = names.get(symbol, symbol)
        rec = C.universe_record(cfg, symbol)
        df, tick = C.load_frame(cfg, symbol)
        s = {"time": df["time"].to_numpy(dtype=float), "mid": df["mid"].to_numpy(dtype=float)}
        flow = O.Flow.from_frame(df)
        del df
        x_etf = X.etf_x(name, {e: X.log_move(*etfs[e], clock_b) for e in ("SPY", "QQQ")})
        fit = O.fit_beta(flow, (s["time"], s["mid"]), x_etf=x_etf)
        h = (rec.get("backtest") or {}).get("calibration", {}).get("target_half_spread")
        table[name] = {"ticker": symbol, **fit, "spread_ticks": 2.0 * h / tick if h else None}
        p = prior(date, name)
        rows.append({"symbol": name, "ticker": symbol, "stress": stress, "date": date,
                     "tick_type": rec.get("tick_type"), "prior": p, **step1(s, flow, p["beta"])})
        del s, flow
        print(f"{symbol:<6} stage 8a day pass {_time.perf_counter() - clock:6.1f} s", flush=True)
    C.write_json(C.out_dir(cfg, TABLE) / "results.json", C.jsonable({"date": date, "stocks": table}))
    C.write_json(C.out_dir(cfg, STEP1) / "results.json",
                 C.jsonable({"date": date, "training_day": S8.training_day(date), "excluded": excluded,
                             "stocks": rows}))
    return {"table": table, "step1": rows}


# --- the runs -----------------------------------------------------------------------------

def inputs(st: C.Stock, name: str, flow: O.Flow, etfs: dict, betas: dict, factor: float,
           lag: float = 0.0, mode: str = "ofi") -> dict:
    """The per-step shift, mask and widening for one stock-day. The mask and
    the widening are Stage 8's (``stage8.inputs``); only the shift's input
    changes: ``etf`` is Stage 8 exactly, ``ofi`` uses ``beta * x_ofi * mid``,
    ``etf+ofi`` the joint betas on both inputs. ``lag`` = 600 s for the placebo."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, not {mode!r}")
    if mode == "etf":
        return S8.inputs(st, name, etfs, betas["beta_etf"], factor, lag)
    base = S8.inputs(st, name, etfs, 0.0, factor, lag)  # mask and widening only
    time = st.df["time"].to_numpy(dtype=float)
    mid = st.df["mid"].to_numpy(dtype=float)
    Tq = X.decision_times(time) - lag
    x = flow.x(Tq)
    if mode == "ofi":
        shift = np.nan_to_num(betas["beta"] * x * mid, nan=0.0)
    else:
        xe = X.etf_x(name, {e: X.log_move(*etfs[e], Tq) for e in ("SPY", "QQQ")})
        shift = (np.nan_to_num(betas["joint_beta_etf"] * xe * mid, nan=0.0)
                 + np.nan_to_num(betas["joint_beta_ofi"] * x * mid, nan=0.0))
    return {**base, "shift": shift, "x_nonzero_share": float(np.mean(np.isfinite(x) & (x != 0)))}


def per_stock(st: C.Stock, cfg: dict, name: str, etfs: dict) -> dict:
    p = prior(st.date, name)
    if p["beta"] is None:
        return {"skipped": p["source"]}
    factor = X.widen_factor(p["spread_ticks"] if _finite(p["spread_ticks"]) else math.nan, name,
                            S8.STAGE8["widen_factor"])
    flow = O.Flow.from_frame(st.df)
    out = {"prior": p, "widen_factor": factor}
    for run, (mode, lag) in RUNS.items():
        if mode == "etf+ofi" and not (_finite(p["joint_beta_etf"]) and _finite(p["joint_beta_ofi"])):
            out[run] = None
            continue
        inp = inputs(st, name, flow, etfs, p, factor, lag, mode)
        res, _ = C.run(st, widening=inp["widening"], shift=inp["shift"], active=inp["active"])
        out[run] = {**S8.evaluate(st, res, cfg, True), "x_nonzero_share": inp["x_nonzero_share"],
                    "active_share": inp["active_share"]}
        del res, inp
    return out


def runs(cfg: dict, symbols_arg: str | None = None) -> list[dict]:
    names = S8.fixed_names(cfg)
    etfs = S8.etf_series(cfg)
    stocks, excluded = C.selected(cfg, symbols_arg)
    rows = []
    for symbol, stress in stocks:
        clock = _time.perf_counter()
        C.universe_record_cache[symbol] = C.universe_record(cfg, symbol)
        st = C.prepare(cfg, symbol, stress)
        rows.append({**C.stock_label(st), "symbol": names.get(symbol, symbol), "ticker": symbol,
                     **per_stock(st, cfg, names.get(symbol, symbol), etfs)})
        del st
        print(f"{symbol:<6} stage 8a runs {_time.perf_counter() - clock:6.1f} s", flush=True)
    C.write_json(C.out_dir(cfg, NAME) / "results.json",
                 {"date": str(cfg["universe"]["date"]), "excluded": excluded, "stocks": C.jsonable(rows)})
    return rows


# --- the pass rule, its p-value, the pool -------------------------------------------------

def pass_rule_p(rs: list[dict], run: str, reps: int, seed: int) -> float:
    """The one-sided p of the pass rule (mean above 0) from the replicates that
    give ``stage8.pass_rule``'s interval: the cluster bootstrap over stocks
    with >= 10 stocks, else the stock-days' block replicates averaged. For the
    December Benjamini–Hochberg family (docs/02)."""
    ok = [r for r in rs if r[run]["n_fills"] >= S8.MIN_FILLS and _finite(r[run]["pnl_bps_of_notional"])]
    if len({r["symbol"] for r in ok}) >= 10:
        boot = M.cluster_replicates([{"symbol": r["symbol"], "v": r[run]["pnl_bps_of_notional"]} for r in ok],
                                    "v", reps, seed)
    else:
        reps_ok = [r[run].get("pnl_bps_reps") for r in ok]
        if not ok or any(x is None for x in reps_ok):
            return math.nan
        boot = np.mean(np.asarray(reps_ok, dtype=float), axis=0)
    return M.one_sided_p(boot, "above")


def attach_stage8(rows: list[dict], s8_rows: list[dict]) -> list[dict]:
    """Each Stage 8a stock-day with OFF and Stage 8 from Stage 8's runs on the same stock-day."""
    by = {(r["date"], r["symbol"]): r for r in s8_rows if not r.get("skipped")}
    out = []
    for r in rows:
        s8 = by.get((r["date"], r["symbol"])) or {}
        out.append({**r, "off": s8.get("off"), "stage8": s8.get("stage8")})
    return out


VARIANT = {
    "name": NAME, "primary": "stage8a", "label": "Stage 8a", "placebo": "placebo", "variants": ("etf_ofi",),
    "title": "Stage 8a: the order-flow imbalance as the fair value",
    "intro": "Pre-registered in docs/02 (\"Stage 8a\"); `scripts/robustness/stage8a.py`. Stage 8a = Stage 8 with "
             "the touch order-flow imbalance over the last 5 s, divided by the 5-min median touch depth "
             "(Cont–Kukanov–Stoikov, level 1), in place of the SPY/QQQ move; selective quoting, the widening, "
             "the placebo and the pass rule are Stage 8's. No rebates or fees.",
    "timing": "the timing of the signal",
    "step1": STEP1, "step1_heading": "Step 1: does sign(beta_prior · x) predict the mid, with the OFI x?",
    "extra": None,
}


def pool(cfgs: list[Path], out: Path, label: str, v: dict | None = None) -> dict:
    """The pass rule per group (with its one-sided p for the December family),
    the paired comparisons with the placebo, Stage 8 and OFF, step 1 (if the
    variant has one) and the mechanics checks. ``v``: the variant's names and
    text (Stage 8a's by default; Stage 8b passes its own)."""
    from universe_report import cluster_bootstrap  # noqa: E402 (same folder)
    v = v or VARIANT
    prim, runs_ = v["primary"], (v["primary"], v["placebo"], *v["variants"])
    rows, step1_rows, skipped, s8_rows = [], [], [], []
    for p in cfgs:
        cfg = load_config(p)
        d = C.REPO_ROOT / cfg["robustness"]["out_dir"]
        for sub, dest in ((v["name"], rows), ("stage8", s8_rows)):
            f = d / sub / "results.json"
            if f.is_file():
                for r in json.loads(f.read_text(encoding="utf-8"))["stocks"]:
                    (skipped if sub == v["name"] and r.get("skipped") else dest).append(r)
        f = d / v["step1"] / "results.json" if v["step1"] else None
        if f is not None and f.is_file():
            step1_rows += json.loads(f.read_text(encoding="utf-8"))["stocks"]
    rows = attach_stage8(rows, s8_rows)
    rb = load_config(cfgs[0])["robustness"]
    reps, seed, level = int(rb["bootstrap_reps"]), int(rb["bootstrap_seed"]), float(rb["ci_level"])
    days = sorted({r["date"] for r in rows})
    step_days = sorted({r["date"] for r in step1_rows})
    res = {"label": label, "days": days, "step1_days": step_days, "groups": {},
           "skipped": [(r["date"], r["symbol"], r["skipped"]) for r in skipped]}
    lines = [f"# {v['title']} ({label} ({S8.day_count(days, step_days)}))", "",
             v["intro"] + " " + (f"Days: {', '.join(days) or 'none'}." if not step_days or step_days == days else
                                 f"Runs: {', '.join(days) or 'none'}. Step 1: {', '.join(step_days)}."), ""]
    lines += ["## Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)", "",
              "| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | "
              "ratio of sums (bps) | passes | one-sided p |", "|---|---|---|---|---|---|---|---|"]
    for g in ORDER:
        rs = [r for r in rows if S8.group_of(r) == g]
        if not rs:
            continue
        gs = res["groups"].setdefault(g, {"stock_days": len(rs), "stocks": len({r["symbol"] for r in rs})})
        for run in runs_:
            rr = [r for r in rs if r.get(run)]
            if not rr:
                continue
            pr = S8.pass_rule(rr, run, reps, seed, level)
            pr["p_one_sided"] = pass_rule_p(rr, run, reps, seed)
            gs[run] = pr
            lines.append(f"| {g} | {len(rr)} ({len({r['symbol'] for r in rr})}) | {run} | {S8._mci(pr)} | "
                         f"{pr['how']} | {C.num(pr['ratio_of_sums'], '+.3f')} | "
                         f"{'PASSES' if pr['passes'] else 'no'} | {C.num(pr['p_one_sided'], '.4f')} |")
        if prim in gs:
            plc = gs.get(v["placebo"])
            gs["placebo_above_zero"] = bool(plc and _finite(plc["ci"][0]) and plc["ci"][0] > 0)
            gs["verdict"] = ("PASSES" + (f" (but the placebo's interval is also above 0: the profit does not come "
                                         f"from {v['timing']})" if gs["placebo_above_zero"] else "")) \
                if gs[prim]["passes"] else "does not pass"
    lines += ["", "**Verdicts (raw; the Benjamini–Hochberg correction over the December family is applied once, "
              "at the freeze):** " + "; ".join(f"{g}: {gs.get('verdict', 'n/a')}" for g, gs in res["groups"].items())
              + ". " + ", ".join(f"`{x}`" for x in v["variants"]) + " reported only.", ""]
    lines += [f"## {v['label']} − placebo, − Stage 8, − OFF (paired per stock-day; cluster bootstrap over stocks)", "",
              "| group | comparison | " + " | ".join(lbl for _, lbl, _ in S8.DIFF_KEYS) + " |",
              "|---|---|" + "---|" * len(S8.DIFF_KEYS)]
    for g in ORDER:
        rs = [r for r in rows if S8.group_of(r) == g and r.get(prim)]
        for other in (v["placebo"], "stage8", "off") if rs else ():
            cells = []
            for k, _, spec in S8.DIFF_KEYS:
                d = [{"symbol": r["symbol"], "v": (r[prim][k] - r[other][k])
                      if r.get(other) and _finite(r[prim][k]) and _finite(r[other][k]) else None} for r in rs]
                b = cluster_bootstrap(d, "v", reps=reps, seed=seed, level=level)
                res["groups"][g][f"d_{other}_{k}"] = b
                cells.append(S8._mci(b, spec))
            lines.append(f"| {g} | {v['label']} − {other} | " + " | ".join(cells) + " |")
    lines += ["", "## Beside the pass rule", "",
              "| group | run | fills | share of time quoting | dollar PnL (sum) | max drawdown (median) | "
              "net PnL with the sqrt unwind (bps, mean) |", "|---|---|---|---|---|---|---|"]
    for g in ORDER:
        rs = [r for r in rows if S8.group_of(r) == g]
        for run in ("off", "stage8", *runs_) if rs else ():
            rr = [r[run] for r in rs if r.get(run)]
            if not rr:
                continue
            lines.append(f"| {g} | {run} | {sum(x['n_fills'] for x in rr):,} | "
                         f"{C.num(np.mean([x['quoting_share'] for x in rr]), '.3f')} | "
                         f"{C.num(sum(x['pnl_net'] for x in rr), '+,.0f')} | "
                         f"{C.num(np.median([x['max_drawdown'] for x in rr]), ',.0f')} | "
                         f"{C.num(np.nanmean([x['pnl_bps_sqrt'] if _finite(x['pnl_bps_sqrt']) else np.nan for x in rr]), '+.3f')} |")
    if v["step1"]:
        lines += ["", f"## {v['step1_heading']}", ""] + S8.step1_lines(step1_rows, reps, seed, level, res)
    if v["extra"]:
        lines += v["extra"](rows, res)
    checks = mechanics(rows, runs_)
    res["mechanics"] = checks
    lines += ["", "## Mechanics checks", "",
              f"PnL reconciles in {checks['reconciled']} of {checks['runs']} runs; |q| within the cap in "
              f"{checks['cap']} of {checks['runs']}; no quote and no fill up to 10:10 in {checks['out_1010']} of "
              f"{checks['runs']}. Stock-days without a beta: "
              + ("; ".join(f"{d} {s} ({why})" for d, s, why in res["skipped"]) or "none") + ".", ""]
    priors: dict[str, int] = {}
    for r in rows:
        priors[r["prior"]["source"]] = priors.get(r["prior"]["source"], 0) + 1
    lines += ["Training days used for beta: " + "; ".join(f"{k}: {n} stock-days" for k, n in sorted(priors.items()))
              + ". Widened (h × 2): " + (", ".join(sorted({r["symbol"] for r in rows if r["widen_factor"] != 1.0}))
                                       or "none") + ".", ""]
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    C.write_json(out / "results.json", C.jsonable(res))
    print(f"wrote {out / 'summary.md'}")
    return res


def mechanics(rows: list[dict], runs_: tuple = tuple(RUNS)) -> dict:
    """The variant's own runs (OFF and Stage 8 are checked by Stage 8's pool)."""
    xs = [r[k] for r in rows for k in runs_ if r.get(k)]
    return {"runs": len(xs), "reconciled": sum(bool(x["reconciled"]) for x in xs),
            "cap": sum(bool(x["cap_holds"]) for x in xs),
            "out_1010": sum(bool(x["out_before_1010"] and x["fills_before_1010"] == 0) for x in xs)}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--config", default=str(C.DEFAULT_CONFIG))
    p.add_argument("--symbols")
    p.add_argument("--day-pass", action="store_true", help="the OFI beta table and step 1 for this day")
    p.add_argument("--pool", nargs="+", help="day configs to pool for the pass rule")
    p.add_argument("--label", default="December 2025, preliminary")
    p.add_argument("--out", default=str(C.REPO_ROOT / "outputs" / "robustness" / "stage8a"))
    args = p.parse_args(argv)
    if args.pool:
        pool([Path(x) if Path(x).is_absolute() else C.REPO_ROOT / x for x in args.pool], Path(args.out), args.label)
        return 0
    cfg = load_config(args.config)
    if args.day_pass:
        day_pass(cfg)
    else:
        runs(cfg, args.symbols)
    return 0


if __name__ == "__main__":
    sys.exit(main())
