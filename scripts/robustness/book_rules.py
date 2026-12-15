"""Imbalance-timed cancels and joining newly formed levels (docs/02, item 4):
OFF, cancel, cancel placebo, join and join placebo per stock.

(outputs/.../book_rules/) Both tests start from the headline maker (OFF)
with its calibration and queue fills (order mode).

* (4a) ``sim.imbalance_cancel``: at a decision, pull the ask when the touch
  imbalance of the decision's pre-state is >= 0.8, the bid when <= -0.8; the
  placebo reads the imbalance 10 minutes earlier.
* (4b) ``sim.join_new_levels``: at a decision where a new best price has
  formed on a side, post that side at the touch when OFF's quote is within
  one tick of it; the placebo puts as many flags per side on random
  decisions (seed 0) whose level is not new.

Inputs: ``mm_engine.book_rules``; the engine options are ``simulator.run``'s
per-side ``active`` and ``join``. Per stock and run: fills, realized
half-spread, adverse selection / effective, net PnL per traded notional (no
fees); the share of decisions with a side pulled; the joins made and moved;
the share of fills at the front of the queue (``queue_position.QueueTrace``,
at the last decision before the fill) and placed alone on their level. The
mechanics checks: PnL reconciles, |q| within the cap, a pulled side holds no
order, a join never sits more than one tick from OFF's quote (recomputed
from the quoter's own output), every other quote is OFF's, and the placebo
flags never fall on a new level.

Designed on 2019-20 only (the 13-stock basket on 2019-07-30: design data,
not evidence). Evaluated ONLY on the December 2025 block (``--pool``), with
the queue-priority two-condition pass rule per test and the one-sided p of
each condition for the December Benjamini-Hochberg family.

    .venv/Scripts/python scripts/robustness/book_rules.py [--config ...] [--symbols AAPL,MSFT]
    .venv/Scripts/python scripts/robustness/book_rules.py --pool configs/top50/2025-12-08.yaml ... --out outputs/robustness/book_rules_december
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
import queue_position as QP  # noqa: E402
from mm_engine import book_rules as BR  # noqa: E402
from mm_engine import multiple_testing as M  # noqa: E402
from mm_engine import simulator  # noqa: E402
from mm_engine.config import load_config, make_fill_model, make_quoter  # noqa: E402
from mm_engine.fill_model import is_quoted  # noqa: E402

NAME = "book_rules"
TITLE = "Imbalance-timed cancels and joining newly formed levels (item 4)"
WHAT = ("Here: OFF; cancel pulls the side the touch imbalance leans against at |I| ≥ 0.8 (placebo: I 10 "
        "minutes earlier); join posts a side at a newly formed best price when OFF's quote is within one "
        "tick of it (placebo: as many joins of non-new levels, at random decisions, seed 0). Same "
        "calibration and queue fills. Pre-registered in docs/02.")
RUNS = {"off": {}, "cancel": {"imbalance_cancel": True},
        "cancel_placebo": {"imbalance_cancel": True, "imbalance_cancel_placebo": True},
        "join": {"join_new_levels": True},
        "join_placebo": {"join_new_levels": True, "join_new_levels_placebo": True}}
TESTS = {"cancel": ("cancel", "cancel_placebo"), "join": ("join", "join_placebo")}
KEYS = ("n_fills", "realized_bps", "adverse_over_half_spread", "pnl_bps_of_notional")
GROUPS = ("large-tick stocks", "small-tick stocks", "stress case")
_EPS = 1e-9


def arrays(sim: dict, df, tick: float) -> tuple[np.ndarray | None, np.ndarray | None]:
    """``(active, join)`` for ``simulator.run`` from the run's sim flags."""
    active = join = None
    if sim.get("imbalance_cancel"):
        active = BR.cancel_mask(df, lag=BR.PLACEBO_LAG if sim.get("imbalance_cancel_placebo") else 0.0)
    if sim.get("join_new_levels"):
        join = BR.placebo_join_flags(df, tick) if sim.get("join_new_levels_placebo") else BR.join_flags(df, tick)
    return active, join


class Recorder:
    """The calibrated A-S quoter, recording every ``quotes`` call (one per
    decision, ``n`` at most) so OFF's quote can be recomputed after the run."""

    def __init__(self, inner, n: int):
        self.inner = inner
        self.calls = np.full((n, 2), np.nan)
        self.count = 0

    def quotes(self, *args, **kw):
        out = self.inner.quotes(*args, **kw)
        if self.count < len(self.calls):
            self.calls[self.count] = out[0], out[1]
        self.count += 1
        return out


def run_one(st: C.Stock, active, join):
    """One run built exactly as ``C.run`` builds its order-mode queue model,
    with a ``QueueTrace`` (same fills) when the stock has order ids."""
    fill_cfg = {**st.cfg["fill"], "fill_model": "queue", "queue_mode": "orders"}
    model = make_fill_model(fill_cfg, st.flow, C.flows_observed(st.df))
    if getattr(model, "mode", None) == "orders":
        model = QP.QueueTrace(order_flow=model.flow, flows_observed=model.flows_observed,
                              post_only_share=model.post_only_share, hidden_fills=model.hidden_fills)
    quoter = Recorder(make_quoter(st.cfg["quoter"]), int(BR.decision_rows(st.df["time"].to_numpy()).sum()))
    res = simulator.run(st.df, quoter, model, st.sim, active=active, join=join)
    return res, model, quoter


def check_quotes(df, res, quoter: Recorder, tick: float, active, join) -> dict:
    """Violations of the posted quotes at the decisions, against OFF's quote
    recomputed from the quoter's own output (``quote_on_grid`` on the
    decision's book): a pulled side holding an order; a flagged side at
    neither OFF's price nor the touch with OFF's quote at most one tick
    behind it; any other side not OFF's.
    The opening hold and the inventory cap only ever pull a side."""
    dec = np.flatnonzero(BR.decision_rows(df["time"].to_numpy(dtype=float)))
    if quoter.count != len(dec):
        raise AssertionError(f"{quoter.count} quoter calls for {len(dec)} decisions")
    calls = quoter.calls
    bb, ba = df["best_bid"].to_numpy(dtype=float), df["best_ask"].to_numpy(dtype=float)
    posted = np.column_stack([res["bid"].to_numpy(dtype=float)[dec], res["ask"].to_numpy(dtype=float)[dec]])
    out = {"pulled_with_order": 0, "join_beyond_tick": 0, "other_changed": 0, "decisions": int(len(dec))}
    for k, t in enumerate(dec):
        off = simulator.quote_on_grid(calls[k][0], calls[k][1], bb[t], ba[t], tick)
        for i in range(2):
            p = posted[k, i]
            if active is not None and not active[t, i]:
                out["pulled_with_order"] += bool(is_quoted(p))
                continue
            if not is_quoted(p):
                continue
            if join is not None and join[t, i]:  # OFF's price, or the touch with OFF <= 1 tick behind it
                touch = round((bb[t] if i == 0 else ba[t]) / tick) * tick
                gap = (p - off[i]) if i == 0 else (off[i] - p)
                ok = is_quoted(off[i]) and (p == off[i] or (p == touch and 0 < gap <= tick * (1 + _EPS)))
                out["join_beyond_tick"] += not ok
            else:
                out["other_changed"] += not (is_quoted(off[i]) and p == off[i])
    return out


def queue_shares(model, res, df, horizon: float) -> dict:
    """Volume shares of the fills with a full markout: at the front of the
    queue (< 1/3 of the level ahead, at the last decision before the fill;
    of those with a known position) and placed alone on their level."""
    trace = getattr(model, "trace", None)
    if trace is None:
        return {"front_share": None, "alone_share": None}
    if not trace:
        return {"front_share": math.nan, "alone_share": math.nan}
    pos = QP.fill_positions(trace, res, df, horizon)
    w, at = pos["volume"], pos["at_fill"]
    known = np.isfinite(at)
    vk, v = float(w[known].sum()), float(w.sum())
    return {"front_share": float(w[known & (at < QP.EDGES[0])].sum() / vk) if vk > 0 else math.nan,
            "alone_share": float(w[pos["at_placement"] == 0].sum() / v) if v > 0 else math.nan}


def per_stock(st: C.Stock, cfg: dict) -> dict:
    out = {}
    cap = float(st.sim["max_inventory"])
    horizon = float(cfg["eval"]["markout_horizon"])
    time = st.df["time"].to_numpy(dtype=float)
    new, _ = BR.new_levels(st.df, st.tick)
    for name, sim in RUNS.items():
        active, join = arrays(sim, st.df, st.tick)
        res, model, quoter = run_one(st, active, join)
        e = C.evaluate(st, res, cfg)
        q = np.abs(res["q"].to_numpy())
        e.update({
            "realized_bps": 1e4 * e["realized"] / st.sizing["open_mid"]
            if e["realized"] is not None and math.isfinite(e["realized"]) else None,
            "max_abs_q": float(q.max()),
            "cap_holds": bool(q.max() <= cap + 1e-9),
            "priority_anomalies": int(getattr(model, "priority_anomalies", 0)),
            **queue_shares(model, res, st.df, horizon),
            "checks": check_quotes(st.df, res, quoter, st.tick, active, join),
        })
        if active is not None:
            e["pulled"] = BR.pulled_share(active, time)
        if join is not None:
            e["join"] = {**res.attrs["join"], "flags_bid": int(join[:, 0].sum()), "flags_ask": int(join[:, 1].sum()),
                         "flags_on_new_level": int((join & new).sum())}
        out[name] = e
        del res, model, quoter
    out["new_levels"] = {"bid": int(new[:, 0].sum()), "ask": int(new[:, 1].sum())}
    return out


# --- the per-day report ------------------------------------------------------------

def _f(x, spec: str) -> str:
    return C.num(x, spec)


def _extra(name: str, e: dict) -> str:
    if "pulled" in e:
        return f"pulled {_f(e['pulled']['any'], '.3f')}"
    if "join" in e:
        j = e["join"]
        return f"joins {j['made']:,} of {j['flagged_sides']:,} flagged ({j['moved']:,} moved)"
    return ""


def mechanics(rows: list[dict]) -> dict:
    n = len(rows) * len(RUNS)
    tot = {k: sum(r[name]["checks"][k] for r in rows for name in RUNS)
           for k in ("pulled_with_order", "join_beyond_tick", "other_changed")}
    return {"runs": n, "reconciled": sum(1 for r in rows for name in RUNS if r[name]["reconciled"]),
            "cap_holds": sum(1 for r in rows for name in RUNS if r[name]["cap_holds"]), **tot,
            "placebo_on_new": sum(r["join_placebo"]["join"]["flags_on_new_level"] for r in rows),
            "placebo_count_matches": sum(1 for r in rows
                                         if (r["join_placebo"]["join"]["flags_bid"], r["join_placebo"]["join"]["flags_ask"])
                                         == (r["join"]["join"]["flags_bid"], r["join"]["join"]["flags_ask"])),
            "stock_days": len(rows)}


def mechanics_line(m: dict) -> str:
    return (f"**Mechanics checks:** PnL reconciles in {m['reconciled']} of {m['runs']} runs; |q| within the cap in "
            f"{m['cap_holds']} of {m['runs']}; decision sides pulled but holding an order: {m['pulled_with_order']:,}; "
            f"joins more than one tick from OFF's quote: {m['join_beyond_tick']:,}; other quotes not OFF's: "
            f"{m['other_changed']:,}; placebo join flags on a new level: {m['placebo_on_new']:,}; placebo flag "
            f"counts equal to the join's in {m['placebo_count_matches']} of {m['stock_days']} stock-days.")


def report(rows: list[dict], cfg: dict) -> list[str]:
    lines = []
    for group, rs in C.split_groups(rows):
        lines += [f"## {group}", "", "| stock | run | fills | realized (bps) | AS / effective | "
                  "net PnL (bps of notional) | front of the queue | placed alone | pulled / joins |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for r in rs:
            for name in RUNS:
                e = r[name]
                lines.append(f"| {r['symbol']} | {name} | {e['n_fills']:,} | {_f(e['realized_bps'], '+.2f')} | "
                             f"{_f(e['adverse_over_half_spread'], '.2f')} | {_f(e['pnl_bps_of_notional'], '+.2f')} | "
                             f"{_f(e['front_share'], '.3f')} | {_f(e['alone_share'], '.3f')} | {_extra(name, e)} |")
        lines.append("")
    if rows:
        lines += [mechanics_line(mechanics(rows)), ""]
    return lines


# --- the pooled pass rule (December) -----------------------------------------------

def group_of(r: dict) -> str:
    if r["stress"]:
        return "stress case"
    return "large-tick stocks" if r["tick_type"] == "large-tick" else "small-tick stocks"


def _fin(x) -> float:
    return float(x) if x is not None and isinstance(x, (int, float)) and math.isfinite(x) else math.nan


def flat(r: dict) -> dict:
    """One stock-day's runs, flattened, with the two pass-rule differences per
    test: (a) X − placebo of adverse / effective, (b) X − OFF of net PnL."""
    out = {"symbol": r["symbol"], "date": r["date"], "stress": r["stress"], "group": group_of(r)}
    for name in RUNS:
        for k in KEYS + ("front_share", "alone_share"):
            out[f"{name}_{k}"] = _fin(r[name].get(k))
    for test, (x, plc) in TESTS.items():
        out[f"{test}_d_aseff"] = out[f"{x}_adverse_over_half_spread"] - out[f"{plc}_adverse_over_half_spread"]
        out[f"{test}_d_pnl"] = out[f"{x}_pnl_bps_of_notional"] - out["off_pnl_bps_of_notional"]
        for k in KEYS:
            out[f"{test}_vs_placebo_{k}"] = out[f"{x}_{k}"] - out[f"{plc}_{k}"]
            out[f"{test}_vs_off_{k}"] = out[f"{x}_{k}"] - out[f"off_{k}"]
    return out


def outcome(test: str, a: bool, b: bool) -> str:
    """The pre-declared outcomes (the queue-priority form, docs/02)."""
    if a and b:
        return "PASSES"
    what = {"cancel": "timing", "join": "new levels"}[test]
    if a:
        return f"the {what} help, but the strategy does not"
    if b:
        return f"the strategy gains, but not from the {what}"
    return "no evidence"


def pass_rule(main: list[dict], test: str, reps: int, seed: int, level: float) -> dict:
    from universe_report import cluster_bootstrap  # noqa: E402 (same folder)
    a = cluster_bootstrap(main, f"{test}_d_aseff", reps=reps, seed=seed, level=level)
    b = cluster_bootstrap(main, f"{test}_d_pnl", reps=reps, seed=seed, level=level)
    pa = M.one_sided_p(M.cluster_replicates(main, f"{test}_d_aseff", reps, seed), "below")
    pb = M.one_sided_p(M.cluster_replicates(main, f"{test}_d_pnl", reps, seed), "above")
    pass_a = bool(a["n_stocks"] >= 2 and a["ci"][1] < 0)
    pass_b = bool(b["n_stocks"] >= 2 and b["ci"][0] > 0)
    return {"a": {**a, "passes": pass_a, "p_one_sided": pa}, "b": {**b, "passes": pass_b, "p_one_sided": pb},
            "outcome": outcome(test, pass_a, pass_b)}


def _mci(b: dict, spec: str = "+.3f") -> str:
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
    res = {"label": label, "days": days, "tests": {}, "groups": {}}
    lines = [f"# Imbalance-timed cancels and joining newly formed levels ({label} ({nd}))", "",
             "Pre-registered in docs/02 (\"Imbalance-timed cancels and joining newly formed levels\"); "
             "`scripts/robustness/book_rules.py`. Both start from the headline maker (OFF) with its calibration "
             "and queue fills. Per stock-day differences, cluster bootstrap over stocks, all but the stress case. "
             f"Days: {', '.join(days) or 'none'}.", "",
             "Our exploratory data did not support either test, as the spec states before any run.", "",
             "## Pass rules (fixed before any run)", "",
             "| test | (a) X − placebo, adverse / effective [95% CI] | one-sided p | (b) X − OFF, net PnL (bps) "
             "[95% CI] | one-sided p | outcome (raw) |", "|---|---|---|---|---|---|"]
    for test in TESTS:
        pr = pass_rule(main, test, reps, seed, level)
        res["tests"][test] = pr
        lines.append(f"| {test} | {_mci(pr['a'])} ({'excludes 0 below' if pr['a']['passes'] else 'does not'}) | "
                     f"{C.num(pr['a']['p_one_sided'], '.4f')} | {_mci(pr['b'])} "
                     f"({'excludes 0 above' if pr['b']['passes'] else 'does not'}) | "
                     f"{C.num(pr['b']['p_one_sided'], '.4f')} | **{pr['outcome']}** |")
    lines += ["", "The Benjamini–Hochberg correction over the December family (these four conditions included) "
              "is applied once, at the freeze.", "",
              "## By tick group (beside the pass rule)", "",
              "| group | stock-days (stocks) | run | fills | realized (bps) | adverse / effective | "
              "net PnL (bps of notional) | front of the queue | placed alone |", "|---|---|---|---|---|---|---|---|---|"]
    for g in GROUPS:
        rs = [r for r in rows if r["group"] == g]
        if not rs:
            continue
        gs = res["groups"].setdefault(g, {"stock_days": len(rs), "stocks": len({r["symbol"] for r in rs})})
        for name in RUNS:
            cell = {k: cluster_bootstrap(rs, f"{name}_{k}", reps=reps, seed=seed, level=level)
                    for k in KEYS + ("front_share", "alone_share") if k != "n_fills"}
            cell["n_fills"] = int(sum(r[f"{name}_n_fills"] for r in rs if math.isfinite(r[f"{name}_n_fills"])))
            gs[name] = cell
            lines.append(f"| {g} | {gs['stock_days']} ({gs['stocks']}) | {name} | {cell['n_fills']:,} | "
                         f"{_mci(cell['realized_bps'], '+.2f')} | {_mci(cell['adverse_over_half_spread'], '.3f')} | "
                         f"{_mci(cell['pnl_bps_of_notional'], '+.2f')} | {C.num(cell['front_share']['mean'], '.3f')} | "
                         f"{C.num(cell['alone_share']['mean'], '.3f')} |")
    labels = (("realized_bps", "realized (bps)", "+.3f"), ("adverse_over_half_spread", "adverse / effective", "+.3f"),
              ("pnl_bps_of_notional", "net PnL (bps)", "+.3f"), ("n_fills", "fills", "+,.0f"))
    for test in TESTS:
        for ref in ("placebo", "off"):
            lines += ["", f"**{test} − {ref}** (paired per stock-day)", "",
                      "| group | " + " | ".join(lbl for _, lbl, _ in labels) + " |", "|---|" + "---|" * len(labels)]
            for g in GROUPS:
                rs = [r for r in rows if r["group"] == g]
                if not rs:
                    continue
                cells = []
                for k, _, spec in labels:
                    b = cluster_bootstrap(rs, f"{test}_vs_{ref}_{k}", reps=reps, seed=seed, level=level)
                    res["groups"][g][f"{test}_vs_{ref}_{k}"] = b
                    cells.append(_mci(b, spec))
                lines.append(f"| {g} | " + " | ".join(cells) + " |")
    pulled = {name: float(np.mean([r[name]["pulled"]["any"] for r in raw])) if raw else math.nan
              for name in ("cancel", "cancel_placebo")}
    joins = {name: {k: int(sum(r[name]["join"][k] for r in raw)) for k in ("flagged_sides", "made", "moved")}
             for name in ("join", "join_placebo")}
    res["pulled"], res["joins"] = pulled, joins
    lines += ["", "## Beside the pass rules", "",
              f"Share of decisions with a side pulled (mean over stock-days): cancel {C.num(pulled['cancel'], '.3f')}, "
              f"placebo {C.num(pulled['cancel_placebo'], '.3f')}. Joins made (flag set and OFF's quote within a tick) "
              "/ flagged decision sides (moved from OFF's price): " + "; ".join(
                  f"{n} {j['made']:,} / {j['flagged_sides']:,} ({j['moved']:,})" for n, j in joins.items()) + ".", ""]
    if raw:
        m = mechanics(raw)
        res["mechanics"] = m
        lines += [mechanics_line(m), ""]
    out.mkdir(parents=True, exist_ok=True)
    C.write_json(out / "results.json", res)
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out / 'summary.md'}")
    return res


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--pool" not in argv:
        return C.main_for(sys.modules[__name__], argv)
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--pool", nargs="+", required=True, help="day configs to pool for the pass rules")
    p.add_argument("--label", default="December 2025, preliminary")
    p.add_argument("--out", default=str(C.REPO_ROOT / "outputs" / "robustness" / f"{NAME}_december"))
    args = p.parse_args(argv)
    pool([Path(x) if Path(x).is_absolute() else C.REPO_ROOT / x for x in args.pool], Path(args.out), args.label)
    return 0


if __name__ == "__main__":
    sys.exit(main())
