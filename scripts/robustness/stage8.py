"""Stage 8 (docs/02, "Stage 8 PRIMARY SPEC"): one pre-declared attempt to make
pure market making profitable. No rebates, no fees.

Three components, all ON together: the cross-asset fair value (reservation
price + beta * x * mid, x = the ETF's 5-s log move), selective quoting
(spread >= its 5-min median AND 60-s volatility <= its 30-min median; out
before 10:10), and h x 2 for stocks >= 3 ticks wide on the training day.
Inputs: ``mm_engine.cross_asset``.

Modes (one day config each, except ``--pool``):

* ``--day-pass``: this day's beta table (every stock of the day, on its own
  data, for use as a TRAINING day) and step 1 (predictive power of
  ``sign(beta_prior * x)``, beta from the previous sample day; the 10-min
  placebo). Run days in date order: step 1 needs the earlier tables.
* default (``--runs``): per stock, OFF, Stage 8 and the time-shifted
  placebo with the headline's calibration and queue fills; metrics, the
  mechanics checks, the Stage 7 sqrt unwind beside the linear one.
* ``--pool CFG [CFG ...]``: the pass rule per group over those days
  (December 2025: evaluation, labelled preliminary (N days); the 2019
  basket: design data), written to ``--out``.

    .venv/Scripts/python scripts/robustness/stage8.py --config configs/top50/2019-03-27.yaml --day-pass
    .venv/Scripts/python scripts/robustness/stage8.py --config configs/top50/2025-12-08.yaml
    .venv/Scripts/python scripts/robustness/stage8.py --pool configs/top50/2025-12-08.yaml ... --out outputs/robustness/stage8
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
from mm_engine import cross_asset as X  # noqa: E402
from mm_engine import impact as I  # noqa: E402
from mm_engine.attribution import metrics  # noqa: E402
from mm_engine.config import load_config  # noqa: E402

NAME = "stage8"
HORIZONS = (1, 5, 10, 30, 60)
PRIMARY_H = 5  # beta's horizon: the step 1 reading
MIN_FILLS = 30
ETF_GROUP = ("SPY", "QQQ", "IWM")
STAGE8 = {"cross_asset": True, "selective": True, "widen_factor": 2.0}
TOP50 = C.REPO_ROOT / "configs" / "top50"


# --- days, names, tables ----------------------------------------------------------------

def sample_days() -> dict[str, Path]:
    """Every sample day (2019-20 and December), by date, with its config."""
    return {p.stem: p for p in sorted(TOP50.glob("*.yaml"))}


def training_day(date: str) -> str | None:
    earlier = [d for d in sample_days() if d < date]
    return earlier[-1] if earlier else None


def fixed_names(cfg: dict) -> dict[str, str]:
    """{day ticker: fixed-list name} (FB stays FB across days)."""
    m = {str(k): str(v) for k, v in (cfg["universe"].get("ticker_map") or {}).items()}
    return {s: m.get(s, s) for s in list(cfg["universe"]["symbols"]) + list(cfg["universe"]["stress_symbols"])}


def table_path(cfg: dict) -> Path:
    return C.out_dir(cfg, "stage8_beta") / "results.json"


def read_table(date: str) -> dict | None:
    p = sample_days().get(date)
    if p is None:
        return None
    path = C.REPO_ROOT / load_config(p)["robustness"]["out_dir"] / "stage8_beta" / "results.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def prior(date: str, name: str) -> dict:
    """beta and the training-day spread (ticks) for fixed-list ``name`` on test
    day ``date``: the previous sample day's, else the median of its earlier
    days', else none (excluded)."""
    prev = training_day(date)
    t = read_table(prev) if prev else None
    row = (t or {}).get("stocks", {}).get(name)
    if row and row.get("beta") is not None and math.isfinite(row["beta"]):
        return {"beta": row["beta"], "spread_ticks": row.get("spread_ticks"), "source": prev}
    betas, spreads = [], []
    for d in sample_days():
        if d >= date:
            break
        r = ((read_table(d) or {}).get("stocks") or {}).get(name)
        if r and r.get("beta") is not None and math.isfinite(r["beta"]):
            betas.append(r["beta"])
            if r.get("spread_ticks") is not None:
                spreads.append(r["spread_ticks"])
    if not betas:
        return {"beta": None, "spread_ticks": None, "source": "none: no earlier day"}
    return {"beta": float(np.median(betas)), "spread_ticks": float(np.median(spreads)) if spreads else None,
            "source": f"median of {len(betas)} earlier days"}


def series(cfg: dict, symbol: str) -> dict:
    df, tick = C.load_frame(cfg, symbol)
    out = {"time": df["time"].to_numpy(dtype=float), "mid": df["mid"].to_numpy(dtype=float),
           "spread": (df["best_ask"] - df["best_bid"]).to_numpy(dtype=float), "tick": tick}
    del df
    return out


def etf_series(cfg: dict) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    inv = {v: k for k, v in fixed_names(cfg).items()}
    out = {}
    for e in ("SPY", "QQQ"):
        s = series(cfg, inv.get(e, e))
        out[e] = (s["time"], s["mid"])
    return out


# --- step 1 and the beta table ------------------------------------------------------------

def step1(name: str, s: dict, etfs: dict, beta_prior: float | None) -> dict:
    """In-day slopes and the out-of-sample hit rate of sign(beta_prior * x)
    at each horizon, over the day's decisions from 10:10 to 15:50; the
    placebo with x 10 minutes earlier."""
    T = np.unique(s["time"])[:-1]  # information times of the decisions
    T = T[(T >= X.STAY_OUT_UNTIL) & (T <= X.BETA_END)]
    x = X.etf_x(name, {e: X.log_move(*etfs[e], T) for e in ("SPY", "QQQ")})
    xl = X.etf_x(name, {e: X.log_move(*etfs[e], T - X.PLACEBO_LAG) for e in ("SPY", "QQQ")})
    now = np.log(X.asof(s["time"], s["mid"], T))
    out = {"decisions": int(len(T)), "x_nonzero": int(np.sum(np.isfinite(x) & (x != 0))), "horizons": {}}
    ok_beta = beta_prior is not None and math.isfinite(beta_prior) and beta_prior != 0
    for h in HORIZONS:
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
    """This day's beta table and step 1 (with the prior betas)."""
    date = str(cfg["universe"]["date"])
    names = fixed_names(cfg)
    etfs = etf_series(cfg)
    stocks, excluded = C.selected(cfg, None)
    table, rows = {}, []
    for symbol, stress in stocks:
        clock = _time.perf_counter()
        name = names.get(symbol, symbol)
        rec = C.universe_record(cfg, symbol)
        s = series(cfg, symbol)
        fit = X.fit_beta(name, (s["time"], s["mid"]), etfs)
        h = (rec.get("backtest") or {}).get("calibration", {}).get("target_half_spread")
        table[name] = {"ticker": symbol, "beta": fit["beta"], "n": fit["n"],
                       "spread_ticks": 2.0 * h / s["tick"] if h else None}
        p = prior(date, name)
        rows.append({"symbol": name, "ticker": symbol, "stress": stress, "date": date,
                     "tick_type": rec.get("tick_type"), "prior": p, **step1(name, s, etfs, p["beta"])})
        del s
        print(f"{symbol:<6} day pass {_time.perf_counter() - clock:6.1f} s", flush=True)
    C.write_json(table_path(cfg), {"date": date, "stocks": table})
    C.write_json(C.out_dir(cfg, "stage8_step1") / "results.json",
                 {"date": date, "training_day": training_day(date), "excluded": excluded, "stocks": rows})
    return {"table": table, "step1": rows}


# --- the runs -----------------------------------------------------------------------------

def inputs(st: C.Stock, name: str, etfs: dict, beta: float, factor: float, lag: float = 0.0) -> dict:
    """Stage 8's per-step shift, mask and widening for one stock-day; ``lag``
    = 600 s for the placebo (x, the spread and both conditions read then)."""
    time = st.df["time"].to_numpy(dtype=float)
    mid = st.df["mid"].to_numpy(dtype=float)
    spread = (st.df["best_ask"] - st.df["best_bid"]).to_numpy(dtype=float)
    T = X.decision_times(time)
    Tq = T - lag
    x = X.etf_x(name, {e: X.log_move(*etfs[e], Tq) for e in ("SPY", "QQQ")})
    shift = np.nan_to_num(beta * x * mid, nan=0.0)
    clock, sg = X.one_second_grid(time, spread, time[0], time[-1])
    _, mg = X.one_second_grid(time, mid, time[0], time[-1])
    cond = X.rolling_conditions(clock, sg, mg)
    active = X.selection_mask(T, X.asof(time, spread, Tq), cond, clock_at=Tq)
    widening = np.full((len(time), 2), factor - 1.0)
    return {"shift": shift, "active": active, "widening": widening if factor != 1.0 else None,
            "x_nonzero_share": float(np.mean(np.isfinite(x) & (x != 0))),
            "active_share": float(active.mean())}


def quoting_share(st: C.Stock, res) -> float:
    """Clock-time share with at least one side resting."""
    time = st.df["time"].to_numpy(dtype=float)
    w = np.diff(time)
    on = (res["bid"].notna() | res["ask"].notna()).to_numpy()[:-1]
    return float(w @ on / w.sum()) if w.sum() > 0 else math.nan


def evaluate(st: C.Stock, res, cfg: dict, keep_reps: bool) -> dict:
    e = C.evaluate(st, res, cfg)
    risk = metrics(res)
    time = st.df["time"].to_numpy(dtype=float)
    q_T = abs(float(res["q"].iloc[-1]))
    mid_T = float(st.df["mid"].iloc[-1])
    linear = e["pnl_gross"] - e["pnl_net"]  # the flat exit charge (fees are 0)
    sqrt_cost = I.sqrt_unwind_cost(q_T, mid_T, float(st.params["target_half_spread"]), float(st.params["sigma"]),
                                   I.day_volume(st.df), Y=1.0)
    net_sqrt = e["pnl_net"] + linear - sqrt_cost
    early = time <= X.STAY_OUT_UNTIL
    e.update({
        "realized_bps": 1e4 * e["realized"] / st.sizing["open_mid"]
        if e["realized"] is not None and math.isfinite(e["realized"]) else None,
        "max_drawdown": risk["max_drawdown"], "quoting_share": quoting_share(st, res),
        "pnl_net_sqrt": net_sqrt,
        "pnl_bps_sqrt": 1e4 * net_sqrt / e["traded_notional"] if e["traded_notional"] else None,
        "cap_holds": bool(np.abs(res["q"].to_numpy()).max() <= float(st.sim["max_inventory"]) + 1e-9),
        "out_before_1010": bool(res["bid"][early].isna().all() and res["ask"][early].isna().all()),
        "fills_before_1010": float((res["fill_buy"][early] + res["fill_sell"][early]).sum()),
    })
    if keep_reps:  # the ETF group's pass rule resamples blocks within each stock-day
        rb = cfg["robustness"]
        horizon = float(cfg["eval"]["markout_horizon"])
        block = max(float(rb["block_seconds"]), horizon)
        equity = np.concatenate(([0.0], res["equity"].to_numpy(dtype=float)))
        extra = e["pnl_net"] - e["pnl_gross"]
        reps = C.block_bootstrap(time, np.diff(equity), None, block, int(rb["bootstrap_reps"]),
                                 int(rb["bootstrap_seed"]), float(time[0])) + extra
        e["pnl_bps_reps"] = (1e4 * reps / e["traded_notional"]).tolist() if e["traded_notional"] else None
    return e


def per_stock(st: C.Stock, cfg: dict, name: str, etfs: dict) -> dict:
    p = prior(st.date, name)
    if p["beta"] is None:
        return {"skipped": p["source"]}
    factor = X.widen_factor(p["spread_ticks"] if p["spread_ticks"] is not None else math.nan, name,
                            STAGE8["widen_factor"])
    keep = True  # block replicates for a group with fewer than 10 stocks (the ETFs)
    out = {"prior": p, "widen_factor": factor}
    res, _ = C.run(st)
    out["off"] = evaluate(st, res, cfg, keep)
    del res
    for run, lag in (("stage8", 0.0), ("placebo", X.PLACEBO_LAG)):
        inp = inputs(st, name, etfs, p["beta"], factor, lag)
        res, _ = C.run(st, widening=inp["widening"], shift=inp["shift"], active=inp["active"])
        out[run] = {**evaluate(st, res, cfg, keep), "x_nonzero_share": inp["x_nonzero_share"],
                    "active_share": inp["active_share"]}
        del res, inp
    return out


def runs(cfg: dict, symbols_arg: str | None = None) -> list[dict]:
    names = fixed_names(cfg)
    etfs = etf_series(cfg)
    stocks, excluded = C.selected(cfg, symbols_arg)
    rows = []
    for symbol, stress in stocks:
        clock = _time.perf_counter()
        C.universe_record_cache[symbol] = C.universe_record(cfg, symbol)
        st = C.prepare(cfg, symbol, stress)
        rows.append({**C.stock_label(st), "symbol": names.get(symbol, symbol), "ticker": symbol,
                     **per_stock(st, cfg, names.get(symbol, symbol), etfs)})
        del st
        print(f"{symbol:<6} stage 8 runs {_time.perf_counter() - clock:6.1f} s", flush=True)
    C.write_json(C.out_dir(cfg, NAME) / "results.json",
                 {"date": str(cfg["universe"]["date"]), "excluded": excluded, "stocks": C.jsonable(rows)})
    return rows


# --- the pass rule ------------------------------------------------------------------------

def group_of(r: dict) -> str:
    if r["stress"]:
        return "stress case"
    if r["symbol"] in ETF_GROUP:
        return "ETFs (SPY, QQQ, IWM)"
    return "large-tick stocks" if r["tick_type"] == "large-tick" else "small-tick stocks"


def _finite(x) -> bool:
    return x is not None and math.isfinite(x)


def pass_rule(rs: list[dict], run: str, reps: int, seed: int, level: float) -> dict:
    """Mean net PnL per traded notional over stock-days with >= 30 fills, its
    interval (cluster bootstrap over stocks with >= 10 stocks; otherwise the
    stock-days' block-bootstrap replicates averaged), and the ratio of sums
    over all stock-days."""
    from universe_report import cluster_bootstrap  # noqa: E402 (same folder)
    ok = [r for r in rs if r[run]["n_fills"] >= MIN_FILLS and _finite(r[run]["pnl_bps_of_notional"])]
    few = [f"{r['date']} {r['symbol']} ({r[run]['n_fills']} fills)" for r in rs if r[run]["n_fills"] < MIN_FILLS]
    notional = sum(r[run]["traded_notional"] or 0.0 for r in rs)
    ratio = 1e4 * sum(r[run]["pnl_net"] for r in rs) / notional if notional else math.nan
    stocks = {r["symbol"] for r in ok}
    if len(stocks) >= 10:
        b = cluster_bootstrap([{"symbol": r["symbol"], "v": r[run]["pnl_bps_of_notional"]} for r in ok], "v",
                              reps=reps, seed=seed, level=level)
        how = "cluster bootstrap over stocks"
    else:
        mean = float(np.mean([r[run]["pnl_bps_of_notional"] for r in ok])) if ok else math.nan
        reps_ok = [r[run].get("pnl_bps_reps") for r in ok]
        if ok and all(x is not None for x in reps_ok):
            boot = np.mean(np.asarray(reps_ok, dtype=float), axis=0)
            lo, hi = np.nanquantile(boot, [(1 - level) / 2, (1 + level) / 2])
            ci = [float(lo), float(hi)]
        else:
            ci = [math.nan, math.nan]
        b = {"mean": mean, "ci": ci, "n": len(ok), "n_stocks": len(stocks)}
        how = "300-s blocks within each stock-day"
    passes = bool(b["n"] > 0 and _finite(b["mean"]) and b["mean"] > 0 and _finite(b["ci"][0]) and b["ci"][0] > 0)
    return {**b, "how": how, "passes": passes, "few_fills": few, "ratio_of_sums": ratio}


DIFF_KEYS = (("pnl_bps_of_notional", "net PnL (bps of notional)", "+.3f"),
             ("realized_bps", "realized (bps)", "+.3f"),
             ("adverse_over_half_spread", "adverse / effective", "+.3f"),
             ("n_fills", "fills", "+,.0f"))


def day_count(days: list[str], step_days: list[str]) -> str:
    """'N days' when the runs and step 1 cover the same days (December);
    both counts when they differ (the design data: runs on the basket day,
    step 1 on every 2019-20 day)."""
    def n(k: int) -> str:
        return f"{k} day{'s' if k != 1 else ''}"
    return n(len(days)) if not step_days or step_days == days else \
        f"runs on {n(len(days))}, step 1 on {n(len(step_days))}"


def pool(cfgs: list[Path], out: Path, label: str) -> dict:
    from universe_report import cluster_bootstrap  # noqa: E402 (same folder)
    rows, step1_rows, skipped = [], [], []
    for p in cfgs:
        cfg = load_config(p)
        d = C.REPO_ROOT / cfg["robustness"]["out_dir"]
        f = d / NAME / "results.json"
        if f.is_file():
            for r in json.loads(f.read_text(encoding="utf-8"))["stocks"]:
                (skipped if r.get("skipped") else rows).append(r)
        f = d / "stage8_step1" / "results.json"
        if f.is_file():
            step1_rows += json.loads(f.read_text(encoding="utf-8"))["stocks"]
    cfg0 = load_config(cfgs[0])
    rb = cfg0["robustness"]
    reps, seed, level = int(rb["bootstrap_reps"]), int(rb["bootstrap_seed"]), float(rb["ci_level"])
    days = sorted({r["date"] for r in rows})
    res = {"label": label, "days": days, "groups": {}, "skipped": [(r["date"], r["symbol"], r["skipped"]) for r in skipped]}
    step_days = sorted({r["date"] for r in step1_rows})
    res["step1_days"] = step_days
    lines = [f"# Stage 8: profitability attempt, pure market making ({label} ({day_count(days, step_days)}))", "",
             "Pre-registered in docs/02 (\"Stage 8 PRIMARY SPEC\"); `scripts/robustness/stage8.py`. Stage 8 = the "
             "cross-asset fair value + selective quoting + h × 2 on stocks ≥ 3 ticks wide on the training day; "
             "the placebo takes x and both conditions from 10 minutes earlier. No rebates or fees. "
             + (f"Days: {', '.join(days) or 'none'}." if not step_days or step_days == days else
                f"Runs: {', '.join(days) or 'none'}. Step 1: {', '.join(step_days)}."), ""]
    lines += ["## Pass rule (per group; net PnL per traded notional > 0 with an interval excluding 0)", "",
              "| group | stock-days (stocks) | run | mean, stock-days with ≥ 30 fills [95% CI] | interval | "
              "ratio of sums (bps) | passes |", "|---|---|---|---|---|---|---|"]
    order = ["ETFs (SPY, QQQ, IWM)", "large-tick stocks", "small-tick stocks", "stress case"]
    for g in order:
        rs = [r for r in rows if group_of(r) == g]
        if not rs:
            continue
        gs = res["groups"].setdefault(g, {"stock_days": len(rs), "stocks": len({r["symbol"] for r in rs})})
        for run in ("off", "stage8", "placebo"):
            pr = pass_rule(rs, run, reps, seed, level)
            gs[run] = pr
            lines.append(f"| {g} | {gs['stock_days']} ({gs['stocks']}) | {run} | {_mci(pr)} | {pr['how']} | "
                         f"{C.num(pr['ratio_of_sums'], '+.3f')} | {'PASSES' if pr['passes'] else 'no'} |")
        gs["placebo_above_zero"] = bool(_finite(gs["placebo"]["ci"][0]) and gs["placebo"]["ci"][0] > 0)
        gs["verdict"] = ("PASSES" + (" (but the placebo's interval is also above 0: the profit does not come "
                                     "from the timing of the signal or the conditions)"
                                     if gs["placebo_above_zero"] else "")) if gs["stage8"]["passes"] else "does not pass"
    lines += ["", "**Verdicts:** " + "; ".join(f"{g}: {gs['verdict']}" for g, gs in res["groups"].items()) + ".", ""]
    lines += ["## Stage 8 − OFF and Stage 8 − placebo (paired per stock-day; cluster bootstrap over stocks)", "",
              "| group | comparison | " + " | ".join(lbl for _, lbl, _ in DIFF_KEYS) + " |",
              "|---|---|" + "---|" * len(DIFF_KEYS)]
    for g in order:
        rs = [r for r in rows if group_of(r) == g]
        if not rs:
            continue
        for other in ("off", "placebo"):
            cells = []
            for k, _, spec in DIFF_KEYS:
                d = [{"symbol": r["symbol"], "v": (r["stage8"][k] - r[other][k])
                      if _finite(r["stage8"][k]) and _finite(r[other][k]) else None} for r in rs]
                b = cluster_bootstrap(d, "v", reps=reps, seed=seed, level=level)
                res["groups"][g][f"d_{other}_{k}"] = b
                cells.append(_mci(b, spec))
            lines.append(f"| {g} | Stage 8 − {other} | " + " | ".join(cells) + " |")
    lines += ["", "## Beside the pass rule", "",
              "| group | run | fills | share of time quoting | dollar PnL (sum) | max drawdown (median) | "
              "net PnL with the sqrt unwind (bps, mean) |", "|---|---|---|---|---|---|---|"]
    for g in order:
        rs = [r for r in rows if group_of(r) == g]
        for run in ("off", "stage8", "placebo") if rs else ():
            lines.append(f"| {g} | {run} | {sum(r[run]['n_fills'] for r in rs):,} | "
                         f"{C.num(np.mean([r[run]['quoting_share'] for r in rs]), '.3f')} | "
                         f"{C.num(sum(r[run]['pnl_net'] for r in rs), '+,.0f')} | "
                         f"{C.num(np.median([r[run]['max_drawdown'] for r in rs]), ',.0f')} | "
                         f"{C.num(np.nanmean([r[run]['pnl_bps_sqrt'] if _finite(r[run]['pnl_bps_sqrt']) else np.nan for r in rs]), '+.3f')} |")
    lines += ["", "## Step 1: does sign(beta_prior · x) predict the mid?", ""] + step1_lines(step1_rows, reps, seed, level, res)
    checks = mechanics(rows)
    res["mechanics"] = checks
    lines += ["", "## Mechanics checks", "",
              f"PnL reconciles in {checks['reconciled']} of {checks['runs']} runs; |q| within the cap in "
              f"{checks['cap']} of {checks['runs']}; Stage 8 and the placebo hold no quote and take no fill "
              f"up to 10:10 in {checks['out_1010']} of {checks['s8_runs']} runs. Stock-days without a beta: "
              + ("; ".join(f"{d} {s} ({why})" for d, s, why in res["skipped"]) or "none") + ".", ""]
    priors = {}
    for r in rows:
        priors.setdefault(r["prior"]["source"], 0)
        priors[r["prior"]["source"]] += 1
    lines += ["Training days used for beta: " + "; ".join(f"{k}: {v} stock-days" for k, v in sorted(priors.items()))
              + ". Widened (h × 2): " + (", ".join(sorted({f"{r['symbol']}" for r in rows if r["widen_factor"] != 1.0}))
                                       or "none") + ".", ""]
    few = sorted({x for gs in res["groups"].values() for run in ("stage8",) for x in gs[run]["few_fills"]})
    lines += ["Stage 8 stock-days with fewer than 30 fills (left out of the mean, in the ratio of sums): "
              + ("; ".join(few) or "none") + ".", ""]
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    C.write_json(out / "results.json", C.jsonable(res))
    print(f"wrote {out / 'summary.md'}")
    return res


def _mci(b: dict, spec: str = "+.3f") -> str:
    if not b.get("n"):
        return "n/a"
    return f"{C.num(b['mean'], spec)} [{C.num(b['ci'][0], spec)}, {C.num(b['ci'][1], spec)}]"


def step1_lines(rows: list[dict], reps: int, seed: int, level: float, res: dict) -> list[str]:
    from universe_report import cluster_bootstrap  # noqa: E402
    rows = [r for r in rows if not r["stress"]]
    if not rows:
        return ["_Not run._"]
    lines = ["Per stock-day over decisions from 10:10 to 15:50; beta from the training day. Hit rate: "
             "sign(beta_prior · x) against the forward mid move (decisions with x ≠ 0 and a move); the "
             "placebo uses x from 10 minutes earlier. Means over stock-days, cluster bootstrap over stocks.", "",
             "| horizon (s) | in-day slope | hit rate | placebo hit rate | hit − placebo |", "|---|---|---|---|---|"]
    res["step1"] = {}
    for h in HORIZONS:
        cell = {}
        flat = []
        for r in rows:
            c = r["horizons"][str(h)]
            flat.append({"symbol": r["symbol"], "slope": c["slope"], "hit": c["hit"], "placebo": c["placebo_hit"],
                         "d": c["hit"] - c["placebo_hit"] if _finite(c["hit"]) and _finite(c["placebo_hit"]) else None})
        for k in ("slope", "hit", "placebo", "d"):
            cell[k] = cluster_bootstrap(flat, k, reps=reps, seed=seed, level=level)
        res["step1"][str(h)] = cell
        lines.append(f"| {h} | {_mci(cell['slope'], '+.3f')} | {_mci(cell['hit'], '.4f')} | "
                     f"{_mci(cell['placebo'], '.4f')} | {_mci(cell['d'], '+.4f')} |")
    p = res["step1"][str(PRIMARY_H)]
    predicts = bool(_finite(p["hit"]["ci"][0]) and (p["hit"]["ci"][0] > 0.5 or p["hit"]["ci"][1] < 0.5)
                    and _finite(p["d"]["ci"][0]) and p["d"]["ci"][0] > 0)
    res["step1_predicts"] = predicts
    lines += ["", f"**Reading (h = {PRIMARY_H} s, beta's horizon):** the signal "
              + ("PREDICTS" if predicts else "does NOT predict")
              + " out of sample (hit-rate interval excluding 50% and above the placebo's).", ""]
    return lines


def mechanics(rows: list[dict]) -> dict:
    runs = [(r, k) for r in rows for k in ("off", "stage8", "placebo")]
    s8 = [(r, k) for r in rows for k in ("stage8", "placebo")]
    return {"runs": len(runs), "reconciled": sum(bool(r[k]["reconciled"]) for r, k in runs),
            "cap": sum(bool(r[k]["cap_holds"]) for r, k in runs), "s8_runs": len(s8),
            "out_1010": sum(bool(r[k]["out_before_1010"] and r[k]["fills_before_1010"] == 0) for r, k in s8)}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--config", default=str(C.DEFAULT_CONFIG))
    p.add_argument("--symbols")
    p.add_argument("--day-pass", action="store_true", help="the beta table and step 1 for this day")
    p.add_argument("--pool", nargs="+", help="day configs to pool for the pass rule")
    p.add_argument("--label", default="December 2025, preliminary")
    p.add_argument("--out", default=str(C.REPO_ROOT / "outputs" / "robustness" / "stage8"))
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
