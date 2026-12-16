"""The cross-entropy policy-search maker (docs/02, "Cross-entropy policy-search
maker"): a CEM search over a six-parameter linear quoting policy, trained on
2019-20 only and evaluated ONLY on the December 2025 block. Not deep RL.
Inputs: ``mm_engine.cem``; the policy is a ``quotes_for_book`` quoter, so
the engine does not change.

Modes:

* ``--train``: the search on AAPL, MSFT, FB and TSLA on 2019-07-30,
  2019-10-30 and 2019-12-30 (12 stock-days, each with its headline
  calibration and order-mode queue fills); 10 iterations of 16 candidates,
  elite 4, seed 0. Writes ``outputs/robustness/cem_maker_training/
  policy.json`` (the learned theta, the training curve, every candidate's
  reward per stock-day) and the design checks: theta_AS against OFF (the
  quotes at every step), and OFF, A-S and CEM in sample. Resumable: each
  stock-day's rewards are saved in ``checkpoint.json`` as they are
  computed, and ``--pause-file PATH`` stops the run at the next stock-day
  boundary once PATH exists (exit 3); rerunning resumes, replaying the
  saved rewards through the same seeded search.
* ``--heldout``: OFF, CEM and the placebo on the four stocks on 2020-01-30
  (design data, not evidence).
* default (``--config``, one day): OFF, CEM and the placebo per stock, the
  learned theta read from policy.json.
* ``--pool CFG [CFG ...]``: the pass rule (CEM - OFF and CEM - placebo of
  net dollar PnL per stock-day, all but the stress case) with each
  condition's one-sided p for the December Benjamini-Hochberg family.

    .venv/Scripts/python scripts/robustness/cem_maker.py --train [--pause-file PATH]
    .venv/Scripts/python scripts/robustness/cem_maker.py --heldout
    .venv/Scripts/python scripts/robustness/cem_maker.py --config configs/top50/2025-12-08.yaml
    .venv/Scripts/python scripts/robustness/cem_maker.py --pool configs/top50/2025-12-08.yaml ... --out outputs/robustness/cem_maker_december
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import math
import sys
import time as _time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
from mm_engine import cem as K  # noqa: E402
from mm_engine import multiple_testing as M  # noqa: E402
from mm_engine.attribution import attribute, inventory_dynamics  # noqa: E402
from mm_engine.config import load_config  # noqa: E402

NAME = "cem_maker"
TITLE = "Cross-entropy policy-search maker: OFF, CEM and the placebo"
WHAT = ("Here: OFF (plain A-S); CEM, the linear quoting policy learned by a cross-entropy search on "
        "2019-20 (not deep RL); the placebo, the same policy with the touch imbalance read 10 minutes "
        "earlier. Same calibration and queue fills. Pre-registered in docs/02.")
TRAIN_STOCKS = ("AAPL", "MSFT", "FB", "TSLA")
TRAIN_DAYS = ("2019-07-30", "2019-10-30", "2019-12-30")
HELDOUT_DAY = "2020-01-30"
TRAIN_DIR = C.REPO_ROOT / "outputs" / "robustness" / "cem_maker_training"
RUNS = ("off", "cem", "placebo")
KEYS = ("pnl_net", "pnl_bps_of_notional", "realized_bps", "adverse_over_half_spread", "n_fills",
        "clock_std", "half_life", "share_steps_at_cap")
GROUPS = ("large-tick stocks", "small-tick stocks", "stress case")


def day_config(day: str) -> Path:
    return C.REPO_ROOT / "configs" / "top50" / f"{day}.yaml"


def skew(cfg: dict) -> float:
    return float(cfg["calibration"]["skew_spreads_at_half_cap"])


def light(st: C.Stock) -> C.Stock:
    """The prepared stock-day without its frames: calibration and sizing only."""
    return dataclasses.replace(st, df=None, flow=None)


def reload(cfg: dict, lt: C.Stock) -> C.Stock:
    """The same stock-day with its frames, the calibration kept (same day)."""
    return C.prepare(cfg, lt.symbol, lt.stress, frozen=lt)


def policy(st: C.Stock, theta, placebo: bool = False) -> K.LinearPolicy:
    return K.LinearPolicy(theta, float(st.params["target_half_spread"]), float(st.sim["max_inventory"]),
                          K.LaggedImbalance(st.df) if placebo else None)


def net_pnl(res, cfg: dict) -> float:
    """The headline accounting: marked to the close's mid, the flat exit cost, no fees."""
    return float(attribute(res, **C.attribution_kwargs(cfg))["total_pnl_net"])


def quotes_differ(a, b) -> int:
    """Steps whose posted bid or ask differ (NaN equal to NaN)."""
    out = 0
    for col in ("bid", "ask"):
        x, y = a[col].to_numpy(dtype=float), b[col].to_numpy(dtype=float)
        out += int(np.sum(~((x == y) | (np.isnan(x) & np.isnan(y)))))
    return out


# --- training ----------------------------------------------------------------------

def training_set() -> list[tuple[dict, C.Stock]]:
    out = []
    for day in TRAIN_DAYS:
        cfg = load_config(day_config(day))
        for s in TRAIN_STOCKS:
            clock = _time.perf_counter()
            C.universe_record_cache[s] = C.universe_record(cfg, s)
            st = C.prepare(cfg, s)
            out.append((cfg, light(st)))
            print(f"prepared {day} {s} in {_time.perf_counter() - clock:.1f} s", flush=True)
            del st
    return out


def row_rewards(train: list, i: int, cands: np.ndarray) -> list[float]:
    """Training stock-day ``i``'s net PnL under each candidate, the stock-day
    loaded once."""
    cfg, lt = train[i]
    clock = _time.perf_counter()
    st = reload(cfg, lt)
    out = [net_pnl(C.run(st, quoter=policy(st, theta))[0], cfg) for theta in cands]
    print(f"  {lt.date} {lt.symbol}: {len(cands)} runs in {_time.perf_counter() - clock:.1f} s", flush=True)
    del st
    return out


class Paused(Exception):
    """Training stopped at a stock-day boundary (to free the lock for a
    December day); the rewards computed so far are saved."""


def _write_atomic(path: Path, obj) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj), encoding="utf-8")
    tmp.replace(path)


def checkpointed(row_fn, n_rows: int, path: Path, settings: dict, pause=lambda: False,
                 per: list | None = None):
    """An ``evaluate`` for ``K.search`` that saves every (iteration,
    stock-day) row of rewards to ``path`` as soon as it is computed, and
    replays the saved rows on a resumed run. ``row_fn(i, cands)`` gives
    stock-day ``i``'s reward for each candidate; the reward of a candidate
    is the mean over the stock-days, as before. ``pause()`` is checked
    before each row still to compute: if it is True, ``Paused`` is raised
    with the progress saved. The search is seeded, so a resumed run draws
    the same candidates (checked against the saved ones, exactly) and
    learns the uninterrupted run's policy. ``per`` gets each iteration's
    (stock-day x candidate) rewards. The state is on ``evaluate.state``."""
    if path.exists():
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("settings") != settings:
            raise ValueError(f"{path}: saved under other settings; remove it to start over")
    else:
        state = {"settings": settings, "seconds": 0.0, "iterations": []}
    calls = [0]

    def evaluate(cands: np.ndarray) -> np.ndarray:
        k = calls[0]
        calls[0] += 1
        its = state["iterations"]
        if k < len(its):
            if not np.array_equal(np.asarray(its[k]["candidates"], dtype=float), cands):
                raise ValueError(f"{path}: iteration {k + 1}'s saved candidates differ from the search's draw")
        else:
            its.append({"candidates": np.asarray(cands, dtype=float).tolist(), "rows": []})
        rows = its[k]["rows"]
        for i in range(len(rows), n_rows):
            if pause():
                raise Paused(f"paused in iteration {k + 1} before stock-day {i + 1} of {n_rows}")
            rows.append([float(x) for x in row_fn(i, cands)])
            _write_atomic(path, state)
        mat = np.asarray(rows, dtype=float)
        if per is not None:
            per.append(mat.tolist())
        return mat.mean(axis=0)

    evaluate.state = state
    return evaluate


def design_check(train: list, theta: np.ndarray) -> list[dict]:
    """Per training stock-day: OFF, A-S (theta_AS) and CEM net PnL, and the
    steps where theta_AS's quotes differ from OFF's (tick-rounding ties)."""
    rows = []
    for cfg, lt in train:
        st = reload(cfg, lt)
        off = C.run(st)[0]
        a = C.run(st, quoter=policy(st, K.theta_as(skew(cfg))))[0]
        c = C.run(st, quoter=policy(st, theta))[0]
        rows.append({"symbol": lt.symbol, "date": lt.date, "h": float(lt.params["target_half_spread"]),
                     "cap": float(lt.sim["max_inventory"]), "off": net_pnl(off, cfg), "theta_as": net_pnl(a, cfg),
                     "cem": net_pnl(c, cfg), "theta_as_steps_differing": quotes_differ(off, a),
                     "theta_as_fills_equal": bool((off[["fill_buy", "fill_sell"]].to_numpy()
                                                   == a[["fill_buy", "fill_sell"]].to_numpy()).all())})
        del st, off, a, c
    return rows


CHECKPOINT = TRAIN_DIR / "checkpoint.json"


def train(pause_file: Path | None = None) -> dict | None:
    """The training run; resumable. Returns None if it paused (because
    ``pause_file`` appeared), with its progress in CHECKPOINT."""
    t0 = _time.perf_counter()
    trainset = training_set()
    skews = {skew(cfg) for cfg, _ in trainset}
    if len(skews) != 1:
        raise ValueError("the training days disagree on skew_spreads_at_half_cap")
    mean0 = K.theta_as(skews.pop())
    per: list = []

    def log(rec):
        print(f"iteration {rec['iteration']}: mean reward {rec['mean_reward']:,.0f}, elite {rec['elite_reward']:,.0f}, "
              f"mean theta {np.round(rec['mean'], 3).tolist()}", flush=True)

    settings = {"stocks": list(TRAIN_STOCKS), "days": list(TRAIN_DAYS), "population": K.POPULATION,
                "elite": K.ELITE, "iterations": K.ITERATIONS, "sd0": K.SD0, "sd_floor": K.SD_FLOOR,
                "seed": K.SEED, "theta_as": mean0.tolist()}
    TRAIN_DIR.mkdir(parents=True, exist_ok=True)
    pause = (lambda: pause_file.exists()) if pause_file is not None else (lambda: False)
    evaluate = checkpointed(lambda i, c: row_rewards(trainset, i, c), len(trainset), CHECKPOINT, settings,
                            pause, per)
    try:
        res = K.search(evaluate, mean0, log=log)
    except Paused as e:
        evaluate.state["seconds"] += _time.perf_counter() - t0
        _write_atomic(CHECKPOINT, evaluate.state)
        print(f"{e}; progress saved in {CHECKPOINT}", flush=True)
        return None
    for rec, mat in zip(res["history"], per):
        rec["rewards_per_stock_day"] = mat
    theta = res["mean"]
    check = design_check(trainset, theta)
    out = {"theta": theta.tolist(), "sd": res["sd"].tolist(), "theta_as": mean0.tolist(),
           "settings": {"stocks": TRAIN_STOCKS, "days": TRAIN_DAYS, "population": K.POPULATION,
                        "elite": K.ELITE, "iterations": K.ITERATIONS, "sd0": K.SD0, "sd_floor": K.SD_FLOOR,
                        "seed": K.SEED},
           "stock_days": [f"{lt.date} {lt.symbol}" for _, lt in trainset],
           "history": res["history"], "design_check": check,
           "seconds": evaluate.state["seconds"] + _time.perf_counter() - t0}
    C.write_json(TRAIN_DIR / "policy.json", out)
    write_training_summary(out)
    CHECKPOINT.unlink(missing_ok=True)
    return out


def load_policy() -> dict:
    f = TRAIN_DIR / "policy.json"
    if not f.is_file():
        raise FileNotFoundError(f"{f} is missing: run --train first (and commit it before any December run)")
    return json.loads(f.read_text(encoding="utf-8"))


def write_training_summary(pol: dict, heldout: list[dict] | None = None) -> Path:
    th = pol["theta"]
    lines = ["# Cross-entropy policy-search maker: training (design data, not evidence)", "",
             "Pre-registered in docs/02. A cross-entropy search over a six-parameter linear quoting policy (not "
             "deep RL), trained on " + ", ".join(pol["settings"]["stocks"]) + " on " + ", ".join(pol["settings"]["days"])
             + f": {pol['settings']['iterations']} iterations of {pol['settings']['population']} candidates, elite "
             f"{pol['settings']['elite']}, seed {pol['settings']['seed']}. Reward: mean net dollar PnL per stock-day "
             f"(headline accounting). Run time {pol['seconds'] / 3600:.2f} h.", "",
             "**Learned theta** (units of h; centre: intercept, q/cap, I; half-width: intercept, |q|/cap, |I|): "
             + ", ".join(f"{x:+.3f}" for x in th) + ". Plain A–S: " + ", ".join(f"{x:+.3f}" for x in pol["theta_as"])
             + ".", "", "## Training curve", "", "| iteration | mean reward ($) | elite reward ($) | mean theta |",
             "|---|---|---|---|"]
    for rec in pol["history"]:
        lines.append(f"| {rec['iteration']} | {rec['mean_reward']:,.0f} | {rec['elite_reward']:,.0f} | "
                     + ", ".join(f"{x:+.3f}" for x in rec["mean"]) + " |")
    lines += ["", "## In sample: OFF, plain A–S as the policy, CEM (net PnL, $)", "",
              "| stock-day | h | OFF | theta_AS | CEM | theta_AS steps ≠ OFF | theta_AS fills = OFF |",
              "|---|---|---|---|---|---|---|"]
    for r in pol["design_check"]:
        lines.append(f"| {r['date']} {r['symbol']} | {r['h']:.4f} | {r['off']:,.0f} | {r['theta_as']:,.0f} | "
                     f"{r['cem']:,.0f} | {r['theta_as_steps_differing']:,} | {r['theta_as_fills_equal']} |")
    if heldout:
        lines += ["", f"## Held out: {HELDOUT_DAY} (design data, not evidence)", "",
                  "| stock | run | net PnL ($) | net PnL (bps of notional) | fills | realized (bps) | "
                  "adverse / effective |", "|---|---|---|---|---|---|---|"]
        for r in heldout:
            for run in RUNS:
                e = r[run]
                lines.append(f"| {r['symbol']} | {run} | {C.num(e['pnl_net'], ',.0f')} | "
                             f"{C.num(e['pnl_bps_of_notional'], '+.2f')} | {e['n_fills']:,} | "
                             f"{C.num(e['realized_bps'], '+.2f')} | {C.num(e['adverse_over_half_spread'], '.2f')} |")
    path = TRAIN_DIR / "summary.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {path}")
    return path


# --- per stock-day runs (held-out check and December) ------------------------------

def per_stock(st: C.Stock, cfg: dict, theta=None) -> dict:
    theta = np.asarray(load_policy()["theta"] if theta is None else theta, dtype=float)
    cap, size = float(st.sim["max_inventory"]), float(st.sim["quote_size"])
    out = {}
    for name in RUNS:
        quoter = None if name == "off" else policy(st, theta, placebo=(name == "placebo"))
        res = C.run(st, quoter=quoter)[0]
        e = C.evaluate(st, res, cfg)
        inv = inventory_dynamics(res, interval=st.tau, max_inventory=cap, quote_size=size)
        q = np.abs(res["q"].to_numpy())
        e.update({"realized_bps": 1e4 * e["realized"] / st.sizing["open_mid"]
                  if e["realized"] is not None and math.isfinite(e["realized"]) else None,
                  "clock_std": inv["clock_std"], "half_life": inv["half_life"],
                  "max_abs_q": float(q.max()), "cap_holds": bool(q.max() <= cap + 1e-9)})
        out[name] = e
        del res
    return out


def report(rows: list[dict], cfg: dict) -> list[str]:
    lines = []
    for group, rs in C.split_groups(rows):
        lines += [f"## {group}", "", "| stock | run | fills | net PnL ($) | net PnL (bps of notional) | "
                  "realized (bps) | AS / effective | inventory std | steps at cap |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for r in rs:
            for name in RUNS:
                e = r[name]
                lines.append(f"| {r['symbol']} | {name} | {e['n_fills']:,} | {C.num(e['pnl_net'], ',.0f')} | "
                             f"{C.num(e['pnl_bps_of_notional'], '+.2f')} | {C.num(e['realized_bps'], '+.2f')} | "
                             f"{C.num(e['adverse_over_half_spread'], '.2f')} | {C.num(e['clock_std'], ',.0f')} | "
                             f"{C.num(e['share_steps_at_cap'], '.3f')} |")
        lines.append("")
    if rows:
        n = len(rows) * len(RUNS)
        rec = sum(1 for r in rows for k in RUNS if r[k]["reconciled"])
        cap = sum(1 for r in rows for k in RUNS if r[k]["cap_holds"])
        lines += [f"**Mechanics checks:** PnL reconciles in {rec} of {n} runs; |q| within the cap in {cap} of {n}.", ""]
    return lines


def heldout() -> list[dict]:
    cfg = load_config(day_config(HELDOUT_DAY))
    theta = load_policy()["theta"]
    rows = []
    for s in TRAIN_STOCKS:
        C.universe_record_cache[s] = C.universe_record(cfg, s)
        st = C.prepare(cfg, s)
        rows.append({**C.stock_label(st), **per_stock(st, cfg, theta)})
        print(f"held out {s} done", flush=True)
        del st
    C.write_json(TRAIN_DIR / "heldout.json", {"day": HELDOUT_DAY, "stocks": rows})
    write_training_summary(load_policy(), rows)
    return rows


# --- the pooled pass rule (December) -----------------------------------------------

def group_of(r: dict) -> str:
    if r["stress"]:
        return "stress case"
    return "large-tick stocks" if r["tick_type"] == "large-tick" else "small-tick stocks"


def _fin(x) -> float:
    return float(x) if x is not None and isinstance(x, (int, float)) and math.isfinite(x) else math.nan


def flat(r: dict) -> dict:
    out = {"symbol": r["symbol"], "date": r["date"], "stress": r["stress"], "group": group_of(r),
           "training_stock": r["symbol"] in TRAIN_STOCKS}
    for name in RUNS:
        for k in KEYS:
            out[f"{name}_{k}"] = _fin(r[name].get(k))
    out["d_off"] = out["cem_pnl_net"] - out["off_pnl_net"]
    out["d_placebo"] = out["cem_pnl_net"] - out["placebo_pnl_net"]
    for k in KEYS:
        out[f"vs_off_{k}"] = out[f"cem_{k}"] - out[f"off_{k}"]
        out[f"vs_placebo_{k}"] = out[f"cem_{k}"] - out[f"placebo_{k}"]
    return out


def outcome(a: bool, b: bool) -> str:
    """The pre-declared outcomes (docs/02)."""
    if a and b:
        return "PASSES"
    if a:
        return "the learned policy beats A–S, but not through the imbalance"
    if b:
        return "the imbalance term helps, but the policy does not beat A–S"
    return "no evidence"


def pass_rule(main: list[dict], reps: int, seed: int, level: float) -> dict:
    from universe_report import cluster_bootstrap  # noqa: E402 (same folder)
    out = {}
    for cond, key in (("a", "d_off"), ("b", "d_placebo")):
        b = cluster_bootstrap(main, key, reps=reps, seed=seed, level=level)
        p = M.one_sided_p(M.cluster_replicates(main, key, reps, seed), "above")
        out[cond] = {**b, "passes": bool(b["n_stocks"] >= 2 and b["ci"][0] > 0), "p_one_sided": p}
    out["outcome"] = outcome(out["a"]["passes"], out["b"]["passes"])
    return out


def secondary_bps(main: list[dict], reps: int, seed: int, level: float) -> dict:
    """The secondary metric beside the dollar pass rule (user request of
    2026-12-16, before any December run): CEM − OFF and CEM − placebo of net
    PnL per traded notional (bps), paired per stock-day, cluster bootstrap
    over stocks. Not part of the pass rule, not in the BH family."""
    from universe_report import cluster_bootstrap  # noqa: E402 (same folder)
    return {cond: cluster_bootstrap(main, key, reps=reps, seed=seed, level=level)
            for cond, key in (("a", "vs_off_pnl_bps_of_notional"), ("b", "vs_placebo_pnl_bps_of_notional"))}


def _mci(b: dict, spec: str = "+,.0f") -> str:
    if not b.get("n"):
        return "n/a"
    return f"{C.num(b['mean'], spec)} [{C.num(b['ci'][0], spec)}, {C.num(b['ci'][1], spec)}]"


def pool(cfgs: list[Path], out: Path, label: str) -> dict:
    from universe_report import cluster_bootstrap  # noqa: E402 (same folder)
    raw = []
    for p in cfgs:
        f = C.REPO_ROOT / load_config(p)["robustness"]["out_dir"] / NAME / "results.json"
        if f.is_file():
            raw += json.loads(f.read_text(encoding="utf-8"))["stocks"]
    rb = load_config(cfgs[0])["robustness"]
    reps, seed, level = int(rb["bootstrap_reps"]), int(rb["bootstrap_seed"]), float(rb["ci_level"])
    rows = [flat(r) for r in raw]
    main = [r for r in rows if not r["stress"]]
    days = sorted({r["date"] for r in rows})
    nd = f"{len(days)} day{'s' if len(days) != 1 else ''}"
    pol = load_policy()
    pr = pass_rule(main, reps, seed, level)
    sec = secondary_bps(main, reps, seed, level)
    res = {"label": label, "days": days, "theta": pol["theta"], "pass_rule": pr, "secondary_bps": sec,
           "groups": {}}
    lines = [f"# Cross-entropy policy-search maker ({label} ({nd}))", "",
             "Pre-registered in docs/02; `scripts/robustness/cem_maker.py`. A cross-entropy search over a "
             "six-parameter linear quoting policy, not deep RL, trained on 2019–20 only (AAPL, MSFT, FB, TSLA on "
             "three days). Learned theta: " + ", ".join(f"{x:+.3f}" for x in pol["theta"]) + f". Days: "
             f"{', '.join(days) or 'none'}.", "",
             "## Pass rule (fixed before any run; all but the stress case)", "",
             "| condition | primary: net PnL difference, $ per stock-day [95% CI] | one-sided p | holds | "
             "secondary: net PnL difference, bps of traded notional [95% CI] |", "|---|---|---|---|---|",
             f"| (a) CEM − OFF | {_mci(pr['a'])} | {C.num(pr['a']['p_one_sided'], '.4f')} | "
             f"{'yes' if pr['a']['passes'] else 'no'} | {_mci(sec['a'], '+.3f')} |",
             f"| (b) CEM − placebo | {_mci(pr['b'])} | {C.num(pr['b']['p_one_sided'], '.4f')} | "
             f"{'yes' if pr['b']['passes'] else 'no'} | {_mci(sec['b'], '+.3f')} |", "",
             f"**Outcome (raw): {pr['outcome']}.** The Benjamini–Hochberg correction over the December family is "
             "applied once, at the freeze. The bps column is secondary (added at the user's request on 2026-12-16, "
             "before any December run): paired per stock-day like the primary, not part of the pass rule and not in "
             "the family.", "", "## By tick group (beside the pass rule)", "",
             "| group | stock-days (stocks) | run | fills | net PnL ($) | net PnL (bps of notional) | realized (bps) "
             "| adverse / effective | inventory std | steps at cap |", "|---|---|---|---|---|---|---|---|---|---|"]
    subsets = [(g, [r for r in rows if r["group"] == g]) for g in GROUPS]
    subsets.append(("training stocks (non-stress)", [r for r in main if r["training_stock"]]))
    for g, rs in subsets:
        if not rs:
            continue
        gs = res["groups"].setdefault(g, {"stock_days": len(rs), "stocks": len({r["symbol"] for r in rs})})
        for name in RUNS:
            cell = {k: cluster_bootstrap(rs, f"{name}_{k}", reps=reps, seed=seed, level=level) for k in KEYS
                    if k != "n_fills"}
            cell["n_fills"] = int(sum(r[f"{name}_n_fills"] for r in rs if math.isfinite(r[f"{name}_n_fills"])))
            gs[name] = cell
            lines.append(f"| {g} | {gs['stock_days']} ({gs['stocks']}) | {name} | {cell['n_fills']:,} | "
                         f"{_mci(cell['pnl_net'])} | {_mci(cell['pnl_bps_of_notional'], '+.2f')} | "
                         f"{_mci(cell['realized_bps'], '+.2f')} | {_mci(cell['adverse_over_half_spread'], '.3f')} | "
                         f"{C.num(cell['clock_std']['mean'], ',.0f')} | {C.num(cell['share_steps_at_cap']['mean'], '.3f')} |")
        for ref in ("off", "placebo"):
            gs[f"vs_{ref}"] = {k: cluster_bootstrap(rs, f"vs_{ref}_{k}", reps=reps, seed=seed, level=level)
                               for k in KEYS}
    lines += ["", "| group | CEM − OFF: net PnL (bps) | CEM − OFF: fills | CEM − placebo: net PnL (bps) |",
              "|---|---|---|---|"]
    for g, gs in res["groups"].items():
        lines.append(f"| {g} | {_mci(gs['vs_off']['pnl_bps_of_notional'], '+.3f')} | "
                     f"{_mci(gs['vs_off']['n_fills'], '+,.0f')} | {_mci(gs['vs_placebo']['pnl_bps_of_notional'], '+.3f')} |")
    if raw:
        n = len(raw) * len(RUNS)
        res["mechanics"] = {"runs": n, "reconciled": sum(1 for r in raw for k in RUNS if r[k]["reconciled"]),
                            "cap_holds": sum(1 for r in raw for k in RUNS if r[k]["cap_holds"])}
        lines += ["", f"**Mechanics checks:** PnL reconciles in {res['mechanics']['reconciled']} of {n} runs; |q| "
                  f"within the cap in {res['mechanics']['cap_holds']} of {n}.", ""]
    out.mkdir(parents=True, exist_ok=True)
    C.write_json(out / "results.json", res)
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out / 'summary.md'}")
    return res


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--train" in argv:
        q = argparse.ArgumentParser(description="CEM training (resumable)")
        q.add_argument("--train", action="store_true")
        q.add_argument("--pause-file", default=None,
                       help="stop at the next stock-day boundary when this file exists (exit 3; rerun to resume)")
        a = q.parse_args(argv)
        return 0 if train(Path(a.pause_file) if a.pause_file else None) is not None else 3
    if "--heldout" in argv:
        heldout()
        return 0
    if "--pool" not in argv:
        return C.main_for(sys.modules[__name__], argv)
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--pool", nargs="+", required=True, help="day configs to pool for the pass rule")
    p.add_argument("--label", default="December 2025, preliminary")
    p.add_argument("--out", default=str(C.REPO_ROOT / "outputs" / "robustness" / f"{NAME}_december"))
    args = p.parse_args(argv)
    pool([Path(x) if Path(x).is_absolute() else C.REPO_ROOT / x for x in args.pool], Path(args.out), args.label)
    return 0


if __name__ == "__main__":
    sys.exit(main())
