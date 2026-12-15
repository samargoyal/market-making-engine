"""Phase 3: the key conclusion across every stock-day of a block of days.

Reads each day's saved results (nothing is re-run): the bootstrap test
(``<robustness.out_dir>/bootstrap/results.json``, one evaluation per stock,
with its own block-bootstrap intervals), the baselines and time-of-day tests
when present, and the universe run's per-stock records (export checks,
exclusions). Writes ``outputs/robustness/universe/summary.md`` and
``results.json``.

Blocks are kept apart (2019-20 main venue; December 2025 later). Within a
block, each group (large-tick, small-tick, stress) gets:
- how many stock-days the key conclusion holds on (realized <= 0 and the
  adverse-selection interval above 0, from that day's own bootstrap);
- the mean of each normalized metric across stock-days, with a 95% interval
  from a cluster bootstrap over STOCKS (a stock's days are resampled together,
  since one stock's days are not independent), 2000 replicates, seed 0:
  realized half-spread in bps of the price, adverse selection as a fraction of
  the effective half-spread, net PnL in bps of traded notional.

Stage 4: where a day has the toxicity ablation (``toxicity/results.json``),
each block also gets the ON - OFF change of the same three metrics (cluster
bootstrap over stocks), and per stock-day counts of significant changes
(paired block-bootstrap intervals from that day's run).

    .venv/Scripts/python scripts/robustness/universe_report.py \\
        --block "2019-20 main venue=configs/top50/2019-07-30.yaml,configs/top50/2019-08-30.yaml"
With no --block: every configs/top50/*.yaml whose bootstrap results exist,
as the 2019-20 main-venue block (dates up to 2020).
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
from mm_engine.config import load_config  # noqa: E402

NAME = "universe"
REPS, SEED, LEVEL = 2000, 0, 0.95
METRICS = (  # key, label, scale
    ("realized_bps", "realized half-spread (bps of price)", 1.0),
    ("adverse_over_half_spread", "adverse selection / effective half-spread", 1.0),
    ("pnl_bps_of_notional", "net PnL (bps of traded notional)", 1.0),
)
TOX_METRICS = (  # ON - OFF of each METRICS entry
    ("d_realized_bps", "Δ realized half-spread (bps of price)"),
    ("d_adverse_over_half_spread", "Δ adverse selection / effective half-spread"),
    ("d_pnl_bps_of_notional", "Δ net PnL (bps of traded notional)"),
)
TOX_VARIANTS = (("primary", "primary spec (both sides)"), ("one_sided", "one-sided (side being hit)"),
                ("random", "random timing − OFF (control, added after the results)"),
                ("timed_vs_random", "timed (primary) − random timing (control)"))


def _finite(x) -> bool:
    return x is not None and math.isfinite(x)


def toxicity_fields(t: dict | None, open_mid: float) -> dict:
    """One stock-day's Stage 4 ablation, flattened per variant as
    ``tox_<variant>_<field>`` (NaN / None without one)."""
    nan = math.nan
    out = {"has_toxicity": bool(t), "tox_warmup_seconds": (t or {}).get("warmup_seconds")}
    for name, _ in TOX_VARIANTS:
        v = ((t or {}).get("variants") or {}).get(name)
        if not v:
            out.update({f"tox_{name}_{k}": nan for k, _ in TOX_METRICS})
            out[f"tox_{name}"] = None
            continue
        on, off, d = v["eval"], v.get("base_eval") or t["off"], v["diff"]  # timed - random: base random

        def delta(key):
            return on[key] - off[key] if _finite(on[key]) and _finite(off[key]) else nan

        def sig(key, ci_key):
            ci = d.get(ci_key) or [None, None]
            if not (_finite(ci[0]) and _finite(ci[1])):
                return "n/a"
            return "lower" if ci[1] < 0 else "higher" if ci[0] > 0 else "n.s."

        out[f"tox_{name}_d_realized_bps"] = 1e4 * d["realized"] / open_mid if _finite(d["realized"]) else nan
        out[f"tox_{name}_d_adverse_over_half_spread"] = delta("adverse_over_half_spread")
        out[f"tox_{name}_d_pnl_bps_of_notional"] = delta("pnl_bps_of_notional")
        out[f"tox_{name}"] = {
            "sig": {"adverse": sig("adverse", "adverse_ci"), "realized": sig("realized", "realized_ci"),
                    "pnl_net": sig("pnl_net", "pnl_net_ci")},
            "on_holds": on["conclusion_holds"], "off_holds": off["conclusion_holds"],
            "drawdown_lower": bool(on["max_drawdown"] < off["max_drawdown"]),
            "widened_time": v.get("widened_share_time"), "fills": [off["n_fills"], on["n_fills"]],
        }
    return out

MP_COMPARISONS = (  # key, run, base, label: Stage 5 (scripts/robustness/microprice.py)
    ("signal_vs_off", "signal", "off", "signal − OFF"),
    ("placebo_vs_off", "placebo", "off", "placebo − OFF"),
    ("signal_vs_placebo", "signal", "placebo", "signal − placebo (the key comparison)"),
    ("threshold_vs_off", "threshold", "off", "thresholded (|I| ≥ 0.5) − OFF"),
    ("signal_toxicity_vs_toxicity", "signal_toxicity", "toxicity", "signal + toxicity − toxicity"),
    ("signal_toxicity_vs_off", "signal_toxicity", "off", "signal + toxicity − OFF"),
)
MP_PRESENCE = (("off", "OFF"), ("signal", "signal"), ("placebo", "placebo"), ("threshold", "thresholded"))
PRESENCE_KEYS = ("at_touch", "inside", "behind", "not_quoted")
SP_STATS = (("slope", "slope"), ("corr", "correlation"), ("hit", "hit rate"))


def _sig_of(d: dict, key: str) -> str:
    ci = d.get(f"{key}_ci") or [None, None]
    if not (_finite(ci[0]) and _finite(ci[1])):
        return "n/a"
    return "lower" if ci[1] < 0 else "higher" if ci[0] > 0 else "n.s."


def microprice_fields(m: dict | None, open_mid: float) -> dict:
    """One stock-day's Stage 5 ablation, flattened as ``mp_<comparison>_<field>``
    and ``mp_presence_<run>_<side>_<share>`` (NaN / None without one)."""
    nan = math.nan
    out = {"has_microprice": bool(m)}
    evals = {"off": m["off"], **m["runs"]} if m else {}
    for key, run, base, _ in MP_COMPARISONS:
        d = (m or {}).get("comparisons", {}).get(key)
        if not d:
            out.update({f"mp_{key}_{k}": nan for k, _ in TOX_METRICS})
            out[f"mp_{key}"] = None
            continue
        out[f"mp_{key}_d_realized_bps"] = 1e4 * d["realized"] / open_mid if _finite(d["realized"]) else nan
        out[f"mp_{key}_d_adverse_over_half_spread"] = d["adverse_over_half_spread"]
        out[f"mp_{key}_d_pnl_bps_of_notional"] = d["pnl_bps_of_notional"]
        out[f"mp_{key}"] = {
            "sig": {k: _sig_of(d, k) for k in ("adverse", "realized", "pnl_net")},
            "fills": d["fills_base_run"],
            "drawdown_lower": bool(evals[run]["max_drawdown"] < evals[base]["max_drawdown"]),
            "holds": [evals[base]["conclusion_holds"], evals[run]["conclusion_holds"]],
        }
    for run, _ in MP_PRESENCE:
        for side in ("bid", "ask"):
            p = evals[run]["presence"][side] if m else {}
            for k in PRESENCE_KEYS:
                out[f"mp_presence_{run}_{side}_{k}"] = p.get(k, nan)
    return out


def signal_power_fields(p: dict | None) -> dict:
    """One stock-day's Stage 5 step 1, flattened as ``sp_<h>_<which>_<stat>``
    and ``sp_event_<which>_hit``."""
    out = {"has_signal_power": bool(p), "sp_horizons": [h["horizon"] for h in (p or {}).get("horizons", [])]}
    for h in (p or {}).get("horizons", []):
        for which in ("signal", "placebo"):
            for k, _ in SP_STATS:
                out[f"sp_{h['horizon']:g}_{which}_{k}"] = h[which][k]
    for which in ("signal", "placebo"):
        out[f"sp_event_{which}_hit"] = (p or {}).get("event", {}).get(which, {}).get("hit", math.nan)
    out["sp_autocorr_at_lag"] = (p or {}).get("autocorr_at_lag", math.nan)
    return out


QP_RUNS = (("off", "OFF"), ("signal", "signal"))
QP_BUCKETS = ("front", "middle", "back")
QP_STATS = ("n", "share_n", "effective_bps", "realized_bps", "adverse_bps")


def queue_position_fields(qp: dict | None) -> dict:
    """One stock-day's Stage 5 queue-position diagnostic, flattened as
    ``qp_<run>_<measure>_<bucket>_<stat>`` and friends."""
    out = {"has_queue_position": bool(qp)}
    if not qp:
        return out
    for run, _ in QP_RUNS:
        r = qp["runs"][run]
        out[f"qp_{run}_n"] = r["n_fills_markout"]
        out[f"qp_{run}_adverse_bps"] = r["adverse_bps"]
        out[f"qp_{run}_matches_saved"] = r["matches_saved"]
        out[f"qp_{run}_unknown_level"] = r.get("unknown_level", 0)
        for key in ("at_fill", "at_placement"):
            for b in QP_BUCKETS:
                for k in QP_STATS:
                    out[f"qp_{run}_{key}_{b}_{k}"] = r[key][b][k]
            bmf = r[key]["back_minus_front"]
            out[f"qp_{run}_{key}_bmf"] = bmf["d"]
            out[f"qp_{run}_{key}_bmf_sig"] = _sig_of({"x_ci": bmf["ci"]}, "x")
        for k, v in r["imbalance"].items():
            out[f"qp_{run}_imb_{k}_n"] = v["n"]
            out[f"qp_{run}_imb_{k}_adverse_bps"] = v["adverse_bps"]
    out["qp_mix_only_bps"] = qp["mix_only_bps"]
    out["qp_back_share_diff"] = qp["back_share_diff"]
    return out


WF_RUNS = (("primary", "out-of-sample (previous day)"), ("expanding", "out-of-sample (median of earlier days)"))
WF_METRICS = (("realized_bps", "realized half-spread (bps of price)"),
              ("adverse_over_half_spread", "adverse selection / effective half-spread"),
              ("pnl_bps_of_notional", "net PnL (bps of traded notional)"))
WF_RATIOS = (("h", "target half-spread h"), ("sigma", "sigma"), ("tau", "tau"), ("gamma", "gamma"),
             ("kappa", "kappa"))


def walk_forward_fields(w: dict | None, open_mid: float) -> dict:
    """One stock-day's Stage 6 walk-forward, flattened as ``wf_<run>_<metric>``,
    ``wf_<run>_d_<metric>`` (out-of-sample − in-sample) and ``wf_ratio_<param>``."""
    out = {"has_walk_forward": bool(w)}
    if not w:
        return out
    out["wf_skipped"] = w.get("skipped")
    out["wf_previous_date"] = w.get("previous_date")
    if w.get("skipped"):
        return out
    out["wf_source"] = w["primary"]["source"]
    out["wf_train_dates"] = w["primary"]["dates"]
    out["wf_previous_missing"] = w["primary"].get("previous_missing")

    def bps(x):
        return 1e4 * x / open_mid if _finite(x) else math.nan

    for run in ("in_sample",) + tuple(r for r, _ in WF_RUNS):
        e = w["in_sample"] if run == "in_sample" else w[run]["eval"]
        out[f"wf_{run}_realized_bps"] = bps(e["realized"])
        out[f"wf_{run}_adverse_over_half_spread"] = e["adverse_over_half_spread"]
        out[f"wf_{run}_pnl_bps_of_notional"] = e["pnl_bps_of_notional"]
        out[f"wf_{run}_n_fills"] = e["n_fills"]
        out[f"wf_{run}_holds"] = e["conclusion_holds"]
    for run, _ in WF_RUNS:
        d = w[run]["diff"]
        out[f"wf_{run}_d_realized_bps"] = bps(d["realized"])
        out[f"wf_{run}_d_adverse_over_half_spread"] = d["adverse_over_half_spread"]
        out[f"wf_{run}_d_pnl_bps_of_notional"] = d["pnl_bps_of_notional"]
        out[f"wf_{run}_sig"] = {k: _sig_of(d, k) for k in ("adverse", "realized", "pnl_net")}
    if w["primary"]["source"] == "previous day":
        tr, te = w["primary"]["params"], w["in_sample_params"]
        for k, _ in WF_RATIOS:
            key = "target_half_spread" if k == "h" else k
            ok = _finite(tr.get(key)) and _finite(te.get(key)) and tr[key] > 0
            out[f"wf_ratio_{k}"] = te[key] / tr[key] if ok else math.nan
    return out


UW_MODELS = (("sqrt_Y1", "square-root law, Y = 1 (primary)"), ("sqrt_Y0.5", "square-root law, Y = 0.5"),
             ("sqrt_Y2", "square-root law, Y = 2"), ("propagator", "propagator"))


def unwind_fields(u: dict | None) -> dict:
    """One stock-day's Stage 7 unwind costs (scripts/robustness/unwind.py), flattened."""
    out = {"has_unwind": bool(u)}
    if not u:
        return out
    out.update(uw_q_share=u["q_share_of_volume"], uw_q_notional=u["q_notional"], uw_linear=u["linear"],
               uw_fitted=bool(u["propagator_fitted"]), uw_linear_ok=bool(u["linear_matches_record"]))
    for k, _ in UW_MODELS:
        m = u["models"].get(k) or {}
        out[f"uw_{k}_d_bps"] = m.get("d_net_bps", math.nan)
        out[f"uw_{k}_cost"] = m.get("cost", math.nan)
        out[f"uw_{k}_flip"] = m.get("sign_flip")
    return out


QPR_RUNS = ("off", "sticky", "placebo")
QPR_KEYS = ("n_fills", "realized_bps", "adverse_over_half_spread", "pnl_bps_of_notional",
            "kept_share", "time_at_touch", "half_life", "share_steps_at_cap")


def _fin(x) -> float:
    return float(x) if x is not None and math.isfinite(float(x)) else math.nan


def queue_priority_fields(d: dict | None) -> dict:
    """One stock-day's queue-priority runs (scripts/robustness/queue_priority.py), flattened."""
    out = {"has_qprio": bool(d)}
    if not d:
        return out
    for run in QPR_RUNS:
        for k in QPR_KEYS:
            out[f"qpr_{run}_{k}"] = _fin(d[run].get(k)) if d[run].get(k) is not None else math.nan
    out["qpr_d_aseff"] = out["qpr_sticky_adverse_over_half_spread"] - out["qpr_placebo_adverse_over_half_spread"]
    out["qpr_d_pnl"] = out["qpr_sticky_pnl_bps_of_notional"] - out["qpr_off_pnl_bps_of_notional"]
    return out


def queue_priority_outcome(a: bool, b: bool) -> str:
    """The pre-declared outcome (docs/02): (a) sticky − placebo lowers adverse /
    effective, (b) sticky − OFF raises net PnL per traded notional."""
    if a and b:
        return "PASSES"
    if a:
        return "priority helps, but the strategy does not"
    if b:
        return "the strategy gains, but not from priority"
    return "no evidence"


def queue_priority_lines(rows: list[dict]) -> tuple[list[str], dict]:
    rows = [r for r in rows if r.get("has_qprio")]
    if not rows:
        return [], {}
    days = sorted({r["date"] for r in rows})
    main = [r for r in rows if not r["stress"]]
    a = cluster_bootstrap(main, "qpr_d_aseff")
    b = cluster_bootstrap(main, "qpr_d_pnl")
    pass_a = bool(a["n_stocks"] >= 2 and a["ci"][1] < 0)
    pass_b = bool(b["n_stocks"] >= 2 and b["ci"][0] > 0)
    outcome = queue_priority_outcome(pass_a, pass_b)
    stats = {"days": days, "a": a, "b": b, "pass_a": pass_a, "pass_b": pass_b, "outcome": outcome,
             "groups": {}}
    lines = [f"### Queue-priority-aware quoting (preliminary ({len(days)} day{'s' if len(days) != 1 else ''}))", "",
             "Pre-registered in docs/02 (`scripts/robustness/queue_priority.py`); designed on 2019 only, "
             "evaluated only here. Sticky keeps a resting order at most one tick less aggressive than "
             "OFF's new quote; the placebo posts the same prices but re-enters each such order at the "
             "back of its level. Per stock-day differences, cluster bootstrap over stocks, all but "
             "the stress case.", "",
             f"**Pass rule, fixed before any run:** (a) sticky − placebo of adverse selection / "
             f"effective half-spread {_mean_ci(a, '+.3f')} ({a['n']} stock-days, {a['n_stocks']} "
             f"stocks): {'excludes 0 below' if pass_a else 'does not exclude 0 below'}. (b) sticky − "
             f"OFF of net PnL per traded notional (bps, no fees) {_mean_ci(b, '+.3f')}: "
             f"{'excludes 0 above' if pass_b else 'does not exclude 0 above'}. **Outcome: {outcome}.**",
             "", "| group | stock-days (stocks) | run | fills | realized (bps) | adverse / effective | "
             "net PnL (bps of notional) | kept where OFF moved | time at the touch | half-life (s) | "
             "steps at cap |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for g, rs in groups(rows):
        gs = stats["groups"].setdefault(g, {"stock_days": len(rs), "stocks": len({r["symbol"] for r in rs})})
        for run in QPR_RUNS:
            cell = {k: cluster_bootstrap(rs, f"qpr_{run}_{k}") for k in QPR_KEYS if k != "n_fills"}
            cell["n_fills"] = int(sum(r[f"qpr_{run}_n_fills"] for r in rs if math.isfinite(r[f"qpr_{run}_n_fills"])))
            gs[run] = cell
            kept = "" if run == "off" else C.num(cell["kept_share"]["mean"], ".3f")
            lines.append(f"| {g} | {gs['stock_days']} ({gs['stocks']}) | {run} | {cell['n_fills']:,} | "
                         f"{_mean_ci(cell['realized_bps'], '+.2f')} | "
                         f"{_mean_ci(cell['adverse_over_half_spread'], '.3f')} | "
                         f"{_mean_ci(cell['pnl_bps_of_notional'], '+.2f')} | {kept} | "
                         f"{C.num(cell['time_at_touch']['mean'], '.3f')} | "
                         f"{C.num(cell['half_life']['mean'], ',.1f')} | "
                         f"{C.num(cell['share_steps_at_cap']['mean'], '.3f')} |")
        gs["d_aseff"] = cluster_bootstrap(rs, "qpr_d_aseff")
        gs["d_pnl"] = cluster_bootstrap(rs, "qpr_d_pnl")
    lines += ["", "| group | sticky − placebo, adverse / effective | sticky − OFF, net PnL (bps) |",
              "|---|---|---|"]
    for g, gs in stats["groups"].items():
        lines.append(f"| {g} | {_mean_ci(gs['d_aseff'], '+.3f')} | {_mean_ci(gs['d_pnl'], '+.3f')} |")
    return lines, stats


def _med_finite(vals) -> float:
    vals = [v for v in vals if v is not None and math.isfinite(v)]
    return float(np.median(vals)) if vals else math.nan


def unwind_lines(rows: list[dict]) -> tuple[list[str], dict]:
    rows = [r for r in rows if r.get("has_unwind")]
    if not rows:
        return [], {}
    lines = ["### Stage 7: the unwind cost", "",
             "Pre-registered in docs/02 (`scripts/robustness/unwind.py`). Accounting only: the final "
             "inventory |q_T| of each headline run is charged a square-root-law cost (Y = 0.5, 1, 2) "
             "or a propagator cost (fitted on the day's trades, unwind at 10% participation) instead "
             "of the flat 1 bp; both models also pay the half-spread for crossing. Fills, the Harris "
             "split and the Stage 3 conclusion are the headline's by construction. Δ net PnL per "
             "traded notional = model − linear, in bps (negative: the model costs more); means over "
             "stock-days with 95% cluster-bootstrap intervals over stocks. 'Sign flips' counts "
             "stock-days whose net PnL changes sign.", "",
             f"The record's linear charge equals |q_T| × mid_T × 1 bp on "
             f"{sum(r['uw_linear_ok'] for r in rows)} of {len(rows)} stock-days; the propagator is "
             f"fitted on {sum(r['uw_fitted'] for r in rows)} of {len(rows)} (too few trades otherwise).", ""]
    head = ("| group | stock-days (stocks) | median final inventory ($) | median share of the day's volume | "
            + " | ".join(f"Δ net, {lbl} (bps)" for _, lbl in UW_MODELS) + " | sign flips (Y = 1 / propagator) |")
    lines += [head, "|---|---|---|---|" + "---|" * len(UW_MODELS) + "---|"]
    stats = {}
    for g, rs in groups(rows):
        st = {k: cluster_bootstrap(rs, f"uw_{k}_d_bps") for k, _ in UW_MODELS}
        flips = {k: sum(1 for r in rs if r.get(f"uw_{k}_flip")) for k, _ in UW_MODELS}
        stats[g] = {"d_bps": st, "flips": flips, "n": len(rs),
                    "median_q_notional": _med_finite(r["uw_q_notional"] for r in rs),
                    "median_q_share": _med_finite(r["uw_q_share"] for r in rs)}
        lines.append(f"| {g} | {len(rs)} ({len({r['symbol'] for r in rs})}) | "
                     f"{C.num(stats[g]['median_q_notional'], ',.0f')} | {C.num(stats[g]['median_q_share'], '.2e')} | "
                     + " | ".join(_mean_ci(st[k], "+.3f") for k, _ in UW_MODELS)
                     + f" | {flips['sqrt_Y1']} / {flips['propagator']} |")
    main = stats.get("all but the stress case")
    if main:
        verdicts = []
        for k, lbl in UW_MODELS:
            ci = main["d_bps"][k]["ci"]
            if all(math.isfinite(c) for c in ci) and (ci[0] > 0 or ci[1] < 0):
                verdicts.append(f"{lbl}: matters ({'raises' if ci[0] > 0 else 'lowers'} net PnL)")
            else:
                verdicts.append(f"{lbl}: does not matter (interval includes 0)")
        stats["reading"] = verdicts
        lines += ["", "**Reading, fixed before it ran (all but the stress case):** an unwind model matters "
                  "for net PnL only if its Δ net PnL per traded notional has an interval excluding 0. "
                  + "; ".join(verdicts) + ". The Stage 3 conclusion is unaffected by construction."]
    return lines + [""], stats


def paper_fields(rec: dict) -> dict:
    """AS-1's real-data numbers from one stock-day's universe record: what the
    Avellaneda–Stoikov paper's world assumes away (docs/02, AS-1 'Then')."""
    bt = rec.get("backtest") or {}
    q, i, sz = bt.get("queue") or {}, bt.get("intensity") or {}, bt.get("sizing") or {}
    ours = q.get("ours") or {}
    n, vol, qs = ours.get("n_fills"), ours.get("volume"), sz.get("quote_size")
    sig = sorted((s["interval"], s["sigma"], s.get("n_intervals")) for s in rec.get("volatility_signature") or []
                 if _finite(s.get("sigma")) and s["sigma"] > 0)
    spread = (rec.get("facts") or {}).get("spread") or {}
    return {
        "as1_quote_shares": qs if qs else math.nan,
        "as1_fill_share_of_quote": vol / n / qs if n and vol and qs else math.nan,
        "as1_fills_per_hit_queue": (q.get("activity") or {}).get("fills_per_market_hit_step", math.nan),
        "as1_fills_per_hit_intensity": (i.get("activity") or {}).get("fills_per_market_hit_step", math.nan),
        "as1_share_1_tick": spread.get("share_1_tick", math.nan),
        "as1_sigma_short_over_long": sig[0][1] / sig[-1][1] if len(sig) > 1 else math.nan,
        "as1_sigma_long_n": sig[-1][2] if len(sig) > 1 and sig[-1][2] else math.nan,
        "as1_sigma_intervals": [sig[0][0], sig[-1][0]] if len(sig) > 1 else None,
    }


def _med_range(vals, spec: str) -> str:
    """Median [10th, 90th percentile] over stock-days."""
    vals = [v for v in vals if v is not None and math.isfinite(v)]
    if not vals:
        return "n/a"
    p10, med, p90 = np.percentile(vals, [10, 50, 90])
    return f"{C.num(med, spec)} [{C.num(p10, spec)}, {C.num(p90, spec)}]"


def paper_lines(rows: list[dict]) -> tuple[list[str], dict]:
    """AS-1's list: each assumption of the paper's world beside what the
    headline runs find on real data."""
    rows = [r for r in rows if "as1_fill_share_of_quote" in r]
    if not rows:
        return [], {}
    gs = groups(rows)
    iv = next((r["as1_sigma_intervals"] for r in rows if r.get("as1_sigma_intervals")), None)
    lo, hi = (f"{iv[0]:g} s", f"{iv[1] / 60:g} min" if iv[1] >= 60 else f"{iv[1]:g} s") if iv else ("?", "?")
    lines = ["### AS-1: the paper's assumptions on real data", "",
             "Pre-registered in docs/02 (AS-1, 'Then'). Each row is an assumption of the "
             "Avellaneda–Stoikov paper's simulated world, beside what the headline runs find "
             "(queue model, order mode). Rows marked 'mean' are means over stock-days with 95% "
             "cluster-bootstrap intervals over stocks; the others are medians over stock-days "
             "[10th, 90th percentile]. Nothing here is a test; it describes the gap.", "",
             "| paper's assumption | measured on real data | " + " | ".join(g for g, _ in gs) + " |",
             "|---|---|" + "---|" * len(gs)]
    stats = {g: {} for g, _ in gs}

    def add(assumption: str, what: str, cell):
        cells = []
        for g, rs in gs:
            text, value = cell(rs)
            stats[g][what] = value
            cells.append(text)
        lines.append(f"| {assumption} | {what} | " + " | ".join(cells) + " |")

    def mean_ci(key, spec):
        def cell(rs):
            s = cluster_bootstrap(rs, key)
            return _mean_ci(s, spec), s
        return cell

    def med(get, spec):
        def cell(rs):
            vals = [get(r) for r in rs]
            vals = [v for v in vals if v is not None and math.isfinite(v)]
            return _med_range(vals, spec), (float(np.median(vals)) if vals else math.nan)
        return cell

    def intensity(key):
        return lambda r: (r.get("intensity") or {}).get(key)

    def ratio(r):
        a, b = r.get("as1_fills_per_hit_queue"), r.get("as1_fills_per_hit_intensity")
        return a / b if _finite(a) and _finite(b) and b > 0 else math.nan

    fills_free = "fills independent of the next price move (adverse selection 0)"
    add(fills_free, "adverse selection / effective half-spread, queue model (mean)",
        mean_ci("adverse_over_half_spread", "+.2f"))
    add(fills_free, "realized half-spread, bps of price, queue model (mean)", mean_ci("realized_bps", "+.2f"))
    add(fills_free, "adverse selection / effective half-spread, IntensityFill (flow-blind, as the paper)",
        med(intensity("adverse_over_half_spread"), "+.2f"))
    by_distance = "fill probability depends only on the distance from the mid"
    add(by_distance, "our fills per market order reaching the touch, queue model",
        med(lambda r: r.get("as1_fills_per_hit_queue"), ".3f"))
    add(by_distance, "the same, IntensityFill", med(lambda r: r.get("as1_fills_per_hit_intensity"), ".3f"))
    add(by_distance, "queue model ÷ IntensityFill", med(ratio, ".2f"))
    add("continuous prices", "share of time the spread is one tick",
        med(lambda r: r.get("as1_share_1_tick"), ".2f"))
    add("continuous prices", "large-tick stock-days (median spread one tick: the quote sits at the touch)",
        lambda rs: (f"{sum(r['tick_type'] == 'large-tick' for r in rs)} of {len(rs)}",
                    sum(r["tick_type"] == "large-tick" for r in rs)))
    add("one share per fill", "quote size, shares ($20,000 at the open)",
        med(lambda r: r.get("as1_quote_shares"), ",.0f"))
    add("one share per fill", "mean fill as a share of the quote size (partial fills)",
        med(lambda r: r.get("as1_fill_share_of_quote"), ".2f"))
    add("constant sigma (a Brownian mid)", f"sigma per √s at {lo} ÷ at {hi} (volatility signature)",
        med(lambda r: r.get("as1_sigma_short_over_long"), ".2f"))
    add("constant sigma (a Brownian mid)", f"{hi} intervals in a day (the {hi} sigma's relative sampling error is about 1/√(2n))",
        med(lambda r: r.get("as1_sigma_long_n"), ".0f"))
    add("constant sigma (a Brownian mid)", "sigma, this day ÷ the previous sample day (Stage 6 pairs)",
        med(lambda r: r.get("wf_ratio_sigma"), ".2f"))
    return lines + [""], stats


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def day_rows(cfg_path: Path) -> tuple[dict, list[dict], list[dict]]:
    """(day info, stock-day rows, excluded stock-days) of one universe day."""
    cfg = load_config(cfg_path)
    uni, rb = cfg["universe"], cfg["robustness"]
    date = str(uni["date"])
    boot = _read(C.REPO_ROOT / rb["out_dir"] / "bootstrap" / "results.json")
    base = _read(C.REPO_ROOT / rb["out_dir"] / "baselines" / "results.json") or {"stocks": []}
    tod = _read(C.REPO_ROOT / rb["out_dir"] / "time_of_day" / "results.json") or {"stocks": []}
    tox = _read(C.REPO_ROOT / rb["out_dir"] / "toxicity" / "results.json") or {"stocks": []}
    mp = _read(C.REPO_ROOT / rb["out_dir"] / "microprice" / "results.json") or {"stocks": []}
    sp = _read(C.REPO_ROOT / rb["out_dir"] / "signal_power" / "results.json") or {"stocks": []}
    qp = _read(C.REPO_ROOT / rb["out_dir"] / "queue_position" / "results.json") or {"stocks": []}
    wf = _read(C.REPO_ROOT / rb["out_dir"] / "walk_forward" / "results.json") or {"stocks": []}
    uw = _read(C.REPO_ROOT / rb["out_dir"] / "unwind" / "results.json") or {"stocks": []}
    qpr = _read(C.REPO_ROOT / rb["out_dir"] / "queue_priority" / "results.json") or {"stocks": []}
    info = {"date": date, "config": str(cfg_path.relative_to(C.REPO_ROOT)).replace("\\", "/"),
            "has_results": boot is not None}
    if boot is None:
        return info, [], []
    # universe.ticker_map: {day ticker: fixed-list name} for renames (e.g. META: FB),
    # so a stock keeps one identity across days (the cluster bootstrap groups by it)
    listed = {str(k): str(v) for k, v in (uni.get("ticker_map") or {}).items()}
    base_by = {s["symbol"]: s for s in base["stocks"]}
    tod_by = {s["symbol"]: s for s in tod["stocks"]}
    tox_by = {s["symbol"]: s for s in tox["stocks"]}
    mp_by = {s["symbol"]: s for s in mp["stocks"]}
    sp_by = {s["symbol"]: s for s in sp["stocks"]}
    qp_by = {s["symbol"]: s for s in qp["stocks"]}
    wf_by = {s["symbol"]: s for s in wf["stocks"]}
    uw_by = {s["symbol"]: s for s in uw["stocks"]}
    qpr_by = {s["symbol"]: s for s in qpr["stocks"]}
    rows = []
    for s in boot["stocks"]:
        e = s["eval"]
        rec = _read(C.REPO_ROOT / uni["out_dir"] / f"{s['symbol']}.json") or {}
        checks = rec.get("export_checks", {})
        b = base_by.get(s["symbol"], {})
        rows.append({
            "date": date, "symbol": listed.get(s["symbol"], s["symbol"]), "ticker": s["symbol"],
            "stress": s["stress"], "tick_type": s["tick_type"],
            "open_mid": s["open_mid"], "n_fills": e["n_fills"],
            "realized": e["realized"], "realized_ci": e["realized_ci"],
            "realized_bps": 1e4 * e["realized"] / s["open_mid"]
            if e["realized"] is not None and math.isfinite(e["realized"]) else math.nan,
            "adverse": e["adverse"], "adverse_ci": e["adverse_ci"], "adverse_z": e["adverse_z"],
            "adverse_over_half_spread": e["adverse_over_half_spread"],
            "pnl_net": e["pnl_net"], "pnl_ci": e["pnl_ci"],
            "pnl_bps_of_notional": e["pnl_bps_of_notional"],
            "conclusion_holds": e["conclusion_holds"],
            "join_touch_holds": (b.get("join_touch") or {}).get("conclusion_holds"),
            "intensity": {k: (b.get("intensity") or {}).get(k) for k in
                          ("conclusion_holds", "pnl_net", "pnl_bps_of_notional", "realized",
                           "adverse_over_half_spread", "n_fills")} if b.get("intensity") else None,
            "placebo_holds": [p.get("conclusion_holds") for p in b.get("placebo", [])],
            "time_of_day_holds": _tod_holds(tod_by.get(s["symbol"])),
            "midpoint_prints": checks.get("executions_at_midpoint", 0),
            "hidden_sub_penny_prints": checks.get("hidden_sub_penny", 0),
            **toxicity_fields(tox_by.get(s["symbol"]), s["open_mid"]),
            **microprice_fields(mp_by.get(s["symbol"]), s["open_mid"]),
            **signal_power_fields(sp_by.get(s["symbol"])),
            **queue_position_fields(qp_by.get(s["symbol"])),
            **walk_forward_fields(wf_by.get(s["symbol"]), s["open_mid"]),
            **unwind_fields(uw_by.get(s["symbol"])),
            **queue_priority_fields(qpr_by.get(s["symbol"])),
            **paper_fields(rec),
        })
    notes = {str(k): str(v) for k, v in (uni.get("exclusion_notes") or {}).items()}
    excluded = [{"date": date, "symbol": listed.get(sym, sym),
                 "reason": with_note(exclusion_reason(
                     C.run_error(C.REPO_ROOT / uni["out_dir"] / f"{sym}.run.json") or why
                     if why.startswith("no universe result") else why,
                     _read(C.REPO_ROOT / uni["out_dir"] / f"{sym}.json")), notes.get(listed.get(sym, sym)))}
                for sym, why in boot.get("excluded", [])]
    excluded += [{"date": date, "symbol": sym, "reason": f"not run: {why}"}
                 for sym, why in (uni.get("retired") or {}).items()]
    return info, rows, excluded


def with_note(reason: str, note: str | None) -> str:
    """The day's exclusion note (``universe.exclusion_notes``) first, then the
    run's own reason."""
    return f"excluded: {note} (the run: {reason})" if note else reason


def exclusion_reason(why: str, rec: dict | None) -> str:
    """The universe run's reason, with its evidence: the failed checks, and
    sub-dollar prices (a $0.0001 tick, off the penny grid the engine quotes on)."""
    if not rec:
        return why
    parts = [why]
    parts += [d for d in rec.get("skip_details") or []]
    checks = rec.get("export_checks") or {}
    if checks.get("displayed_below_one_dollar"):
        parts.append(f"{checks['displayed_below_one_dollar']:,} displayed messages below $1 "
                     "(sub-penny tick)")
    if checks.get("halt_messages"):
        parts.append(f"{checks['halt_messages']} halt messages")
    return "; ".join(parts)


def _tod_holds(s: dict | None):
    """Per window: does the conclusion hold (None if the test did not run)."""
    if not s:
        return None
    out = {str(w.get("window")): w.get("conclusion_holds") for w in s.get("windows") or []}
    if s.get("trimmed"):
        out["trimmed"] = s["trimmed"].get("conclusion_holds")
    return out or None


def cluster_bootstrap(rows: list[dict], key: str, reps: int = REPS, seed: int = SEED,
                      level: float = LEVEL) -> dict:
    """Mean of ``key`` over stock-days, with a percentile interval from
    resampling stocks (each with all its days) with replacement."""
    vals = [(r["symbol"], r[key]) for r in rows if r[key] is not None and math.isfinite(r[key])]
    if not vals:
        return {"mean": math.nan, "ci": [math.nan, math.nan], "n": 0, "n_stocks": 0}
    stocks = sorted({s for s, _ in vals})
    sums = np.array([sum(v for s, v in vals if s == k) for k in stocks])
    counts = np.array([sum(1 for s, _ in vals if s == k) for k in stocks], dtype=float)
    mean = float(sums.sum() / counts.sum())
    if len(stocks) < 2:
        return {"mean": mean, "ci": [math.nan, math.nan], "n": len(vals), "n_stocks": len(stocks)}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(stocks), size=(reps, len(stocks)))
    boot = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    lo, hi = np.quantile(boot, [(1 - level) / 2, (1 + level) / 2])
    return {"mean": mean, "ci": [float(lo), float(hi)], "n": len(vals), "n_stocks": len(stocks)}


def verdict(r: dict, low_fills: float) -> str:
    """One stock-day's verdict. A miss is CONTRADICTED only when the data
    significantly disagree with the conclusion (realized interval above 0, or
    adverse-selection interval below 0); otherwise it is INCONCLUSIVE. "Low
    fill count" marks a stock-day with fewer fills than ``low_fills`` (the
    block's median)."""
    if r["conclusion_holds"]:
        return "holds"
    if r["conclusion_holds"] is None:
        return "n/a (no fills)"
    rci, aci = r.get("realized_ci") or [None, None], r.get("adverse_ci") or [None, None]
    if (rci[0] is not None and rci[0] > 0) or (aci[1] is not None and aci[1] < 0):
        return "contradicted (" + C.miss_reason(r) + ")"
    low = r.get("n_fills", 0) < low_fills
    return "inconclusive (" + ("low fill count, " if low else "") + "CI includes 0)"


def group_stats(rows: list[dict]) -> dict:
    holds = [r["conclusion_holds"] for r in rows if r["conclusion_holds"] is not None]
    jt = [r["join_touch_holds"] for r in rows if r["join_touch_holds"] is not None]
    pl = [h for r in rows for h in r["placebo_holds"] if h is not None]
    td = [h for r in rows for h in (r["time_of_day_holds"] or {}).values() if h is not None]
    out = {"stock_days": len(rows), "stocks": len({r["symbol"] for r in rows}),
           "holds": int(sum(holds)), "evaluated": len(holds),
           "inconclusive": int(sum(1 for r in rows if r["conclusion_holds"] is False
                                   and verdict(r, 0).startswith("inconclusive"))),
           "contradicted": int(sum(1 for r in rows if r["conclusion_holds"] is False
                                   and verdict(r, 0).startswith("contradicted"))),
           "join_touch_holds": [int(sum(jt)), len(jt)], "placebo_holds": [int(sum(pl)), len(pl)],
           "time_of_day_holds": [int(sum(td)), len(td)],
           "adverse_positive": int(sum(1 for r in rows if r["adverse"] is not None and r["adverse"] > 0)),
           "realized_positive_significant": int(sum(1 for r in rows if r["realized_ci"]
                                                   and r["realized_ci"][0] is not None
                                                   and r["realized_ci"][0] > 0)),
           "pnl_positive_significant": int(sum(1 for r in rows if r["pnl_ci"]
                                              and r["pnl_ci"][0] is not None and r["pnl_ci"][0] > 0))}
    for key, _, _ in METRICS:
        out[key] = cluster_bootstrap(rows, key)
    return out


def toxicity_stats(rows: list[dict], variant: str) -> dict:
    """Stage 4, one variant, across the stock-days that have the ablation."""
    rs = [r for r in rows if r.get(f"tox_{variant}")]
    out = {"stock_days": len(rs), "stocks": len({r["symbol"] for r in rs})}
    for key in ("adverse", "realized", "pnl_net"):
        out[key] = {v: sum(1 for r in rs if r[f"tox_{variant}"]["sig"][key] == v)
                    for v in ("lower", "higher", "n.s.", "n/a")}
    on = [r[f"tox_{variant}"]["on_holds"] for r in rs if r[f"tox_{variant}"]["on_holds"] is not None]
    off = [r[f"tox_{variant}"]["off_holds"] for r in rs if r[f"tox_{variant}"]["off_holds"] is not None]
    out["on_holds"], out["off_holds"] = [int(sum(on)), len(on)], [int(sum(off)), len(off)]
    out["drawdown_lower"] = int(sum(r[f"tox_{variant}"]["drawdown_lower"] for r in rs))
    wide = [r[f"tox_{variant}"]["widened_time"] for r in rs if _finite(r[f"tox_{variant}"]["widened_time"])]
    out["widened_time_median"] = float(np.median(wide)) if wide else math.nan
    for key, _ in TOX_METRICS:
        out[key] = cluster_bootstrap(rs, f"tox_{variant}_{key}")
    warm = [r["tox_warmup_seconds"] for r in rs]
    out["warmup_reached"] = [sum(1 for w in warm if w is not None), len(warm)]
    reached = [w for w in warm if w is not None]
    out["warmup_median_seconds"] = float(np.median(reached)) if reached else math.nan
    return out


def toxicity_lines(rows: list[dict]) -> tuple[list[str], dict]:
    if not any(r.get("has_toxicity") for r in rows):
        return [], {}
    lines = ["### Stage 4: toxicity-aware quoting, ON − OFF", "",
             "Each stock-day run OFF (the headline) and under the pre-registered primary spec and the "
             "pre-declared one-sided variant (docs/02), same calibration and fills "
             "(`scripts/robustness/toxicity.py`). Means of the change with 95% cluster-bootstrap "
             "intervals over stocks; per stock-day, 'lower / higher' counts its paired block-bootstrap "
             "interval excluding 0 that way. Measured, not gated. The random-timing control was added "
             "AFTER these results (docs/02 fixes its design and reading): the primary's widening "
             "shuffled in time; 'timed − random' is primary minus control, and its 'OFF → ON' column "
             "reads random → primary.", "",
             "| group | run | stock-days (stocks) | warm-up reached (median min) | widened (median share "
             "of quoted time) | " + " | ".join(lbl for _, lbl in TOX_METRICS)
             + " | adverse sel. lower / higher | realized lower / higher | "
             "net PnL lower / higher | max drawdown lower | conclusion holds OFF → ON |",
             "|---|---|---|---|---|" + "---|" * len(TOX_METRICS) + "---|---|---|---|---|"]
    stats = {}
    for g, rs in groups(rows):
        for variant, label in TOX_VARIANTS:
            s = toxicity_stats(rs, variant)
            if not s["stock_days"]:
                continue
            stats.setdefault(g, {})[variant] = s
            lines.append(
                f"| {g} | {label} | {s['stock_days']} ({s['stocks']}) | {s['warmup_reached'][0]} / "
                f"{s['warmup_reached'][1]} ({C.num(s['warmup_median_seconds'], '.1f', 1 / 60)}) | "
                f"{C.num(s['widened_time_median'], '.1%')} | "
                + " | ".join(_mean_ci(s[k], "+.3f") for k, _ in TOX_METRICS)
                + "".join(f" | {s[k]['lower']} / {s[k]['higher']}" for k in ("adverse", "realized", "pnl_net"))
                + f" | {s['drawdown_lower']} / {s['stock_days']} | {s['off_holds'][0]} / {s['off_holds'][1]} → "
                f"{s['on_holds'][0]} / {s['on_holds'][1]} |")
    return lines + [""], stats


def signal_power_lines(rows: list[dict]) -> tuple[list[str], dict]:
    rows = [r for r in rows if r.get("has_signal_power")]
    if not rows:
        return [], {}
    horizons = rows[0]["sp_horizons"]
    lines = ["### Stage 5, step 1: the microprice signal's predictive power", "",
             "Per stock-day (`scripts/robustness/signal_power.py`, pre-registered in docs/02 and run "
             "before any Stage 5 trading run): on a 1 s grid, the OLS slope of the mid change over H "
             "on the signal (1 = an unbiased forecast), the correlation, and the sign hit rate; the "
             "placebo is the signal lagged by 10 min. Means over stock-days with 95% cluster-bootstrap "
             "intervals over stocks.", "",
             "| group | stock-days (stocks) | horizon | slope | correlation | hit rate | placebo slope "
             "| placebo correlation | placebo hit rate |",
             "|---|---|---|---|---|---|---|---|---|"]
    stats = {}
    for g, rs in groups(rows):
        for h in horizons:
            st = {f"{w}_{k}": cluster_bootstrap(rs, f"sp_{h:g}_{w}_{k}")
                  for w in ("signal", "placebo") for k, _ in SP_STATS}
            stats.setdefault(g, {})[f"{h:g}"] = st
            lines.append(f"| {g} | {len(rs)} ({len({r['symbol'] for r in rs})}) | {h:g} s | "
                         + " | ".join(_mean_ci(st[f"{w}_{k}"], ".3f") for w in ("signal", "placebo")
                                      for k, _ in SP_STATS) + " |")
        ev = {w: cluster_bootstrap(rs, f"sp_event_{w}_hit") for w in ("signal", "placebo")}
        stats[g]["event"] = ev
        lines.append(f"| {g} | {len(rs)} ({len({r['symbol'] for r in rs})}) | next mid change (event time) "
                     f"| | | {_mean_ci(ev['signal'], '.3f')} | | | {_mean_ci(ev['placebo'], '.3f')} |")
    return lines + [""], stats


def microprice_stats(rows: list[dict], key: str) -> dict:
    rs = [r for r in rows if r.get(f"mp_{key}")]
    out = {"stock_days": len(rs), "stocks": len({r["symbol"] for r in rs})}
    for k in ("adverse", "realized", "pnl_net"):
        out[k] = {v: sum(1 for r in rs if r[f"mp_{key}"]["sig"][k] == v) for v in ("lower", "higher", "n.s.", "n/a")}
    out["fills"] = [int(sum(r[f"mp_{key}"]["fills"][0] for r in rs)), int(sum(r[f"mp_{key}"]["fills"][1] for r in rs))]
    out["drawdown_lower"] = int(sum(r[f"mp_{key}"]["drawdown_lower"] for r in rs))
    for i, name in ((0, "base_holds"), (1, "run_holds")):
        h = [r[f"mp_{key}"]["holds"][i] for r in rs if r[f"mp_{key}"]["holds"][i] is not None]
        out[name] = [int(sum(h)), len(h)]
    for k, _ in TOX_METRICS:
        out[k] = cluster_bootstrap(rs, f"mp_{key}_{k}")
    return out


def microprice_lines(rows: list[dict]) -> tuple[list[str], dict]:
    if not any(r.get("has_microprice") for r in rows):
        return [], {}
    lines = ["### Stage 5: the microprice skew", "",
             "Each stock-day run OFF (the headline), under the pre-registered primary spec (the "
             "reservation price centred on the microprice), the 10-min lagged placebo, the pre-declared "
             "thresholded variant, the Stage 4 toxicity spec alone and both together, same calibration "
             "and fills (`scripts/robustness/microprice.py`, docs/02). Means of the change with 95% "
             "cluster-bootstrap intervals over stocks; per stock-day, 'lower / higher' counts its paired "
             "block-bootstrap interval excluding 0 that way. Fills are totals, base → run, next to every "
             "adverse-selection number. The reading fixed in advance: the skew improves the maker's "
             "fills only if signal − placebo lowers adverse selection / effective half-spread with an "
             "interval (all but the stress case) that excludes 0. Measured, not gated.", "",
             "| group | comparison (run − base) | stock-days (stocks) | fills base → run | "
             + " | ".join(lbl for _, lbl in TOX_METRICS)
             + " | adverse sel. lower / higher | realized lower / higher | net PnL lower / higher "
             "| max drawdown lower | conclusion holds base → run |",
             "|---|---|---|---|" + "---|" * len(TOX_METRICS) + "---|---|---|---|---|"]
    stats = {}
    for g, rs in groups(rows):
        for key, _, _, label in MP_COMPARISONS:
            s = microprice_stats(rs, key)
            if not s["stock_days"]:
                continue
            stats.setdefault(g, {})[key] = s
            lines.append(
                f"| {g} | {label} | {s['stock_days']} ({s['stocks']}) | {s['fills'][0]:,} → {s['fills'][1]:,} | "
                + " | ".join(_mean_ci(s[k], "+.3f") for k, _ in TOX_METRICS)
                + "".join(f" | {s[k]['lower']} / {s[k]['higher']}"
                          for k in ("adverse", "realized", "pnl_net"))
                + f" | {s['drawdown_lower']} / {s['stock_days']} | {s['base_holds'][0]} / {s['base_holds'][1]} → "
                f"{s['run_holds'][0]} / {s['run_holds'][1]} |")
    lines += ["", "**Quoting presence** (reported, not part of the reading): mean share of steps after "
              "the open hold on which each side is at the touch / inside it / behind it / not quoted.", "",
              "| group | run | bid: at / inside / behind / not quoted | ask: at / inside / behind / not quoted |",
              "|---|---|---|---|"]
    for g, rs in groups(rows):
        rs = [r for r in rs if r.get("has_microprice")]
        for run, label in MP_PRESENCE:
            cells = []
            for side in ("bid", "ask"):
                cells.append(" / ".join(
                    f"{np.nanmean([r[f'mp_presence_{run}_{side}_{k}'] for r in rs]):.1%}" for k in PRESENCE_KEYS))
            stats.setdefault(g, {}).setdefault("presence", {})[run] = cells
            lines.append(f"| {g} | {label} | {cells[0]} | {cells[1]} |")
    return lines + [""], stats


def _excludes_zero_above(c: dict) -> bool:
    lo = c["ci"][0]
    return c["n"] > 0 and lo is not None and math.isfinite(lo) and lo > 0


def queue_position_lines(rows: list[dict]) -> tuple[list[str], dict]:
    rows = [r for r in rows if r.get("has_queue_position")]
    if not rows:
        return [], {}
    stats: dict = {}
    for g, rs in groups(rows):
        st = stats.setdefault(g, {"stock_days": len(rs), "stocks": len({r["symbol"] for r in rs})})
        for run, _ in QP_RUNS:
            for key in ("at_fill", "at_placement"):
                for b in QP_BUCKETS:
                    cell = {"fills": int(sum(r[f"qp_{run}_{key}_{b}_n"] for r in rs))}
                    for k in QP_STATS[1:]:
                        cell[k] = cluster_bootstrap(rs, f"qp_{run}_{key}_{b}_{k}")
                    st[f"{run}_{key}_{b}"] = cell
                st[f"{run}_{key}_bmf"] = cluster_bootstrap(rs, f"qp_{run}_{key}_bmf")
                st[f"{run}_{key}_bmf_sig"] = {v: sum(1 for r in rs if r[f"qp_{run}_{key}_bmf_sig"] == v)
                                              for v in ("higher", "lower", "n.s.", "n/a")}
            st[f"{run}_adverse_bps"] = cluster_bootstrap(rs, f"qp_{run}_adverse_bps")
            st[f"{run}_fills"] = int(sum(r[f"qp_{run}_n"] for r in rs))
            for b in QP_BUCKETS:
                for lean in ("against", "not_against"):
                    st[f"{run}_imb_{b}_{lean}"] = {
                        "fills": int(sum(r[f"qp_{run}_imb_{b}_{lean}_n"] for r in rs)),
                        "adverse_bps": cluster_bootstrap(rs, f"qp_{run}_imb_{b}_{lean}_adverse_bps")}
        st["back_share_diff"] = cluster_bootstrap(rs, "qp_back_share_diff")
        st["mix_only_bps"] = cluster_bootstrap(rs, "qp_mix_only_bps")
    checked = [r[f"qp_{run}_matches_saved"] for r in rows for run, _ in QP_RUNS]
    known = [c for c in checked if c is not None]
    unknown = sum(int(r[f"qp_{run}_unknown_level"] or 0) for r in rows for run, _ in QP_RUNS)
    lt = stats.get("large-tick")
    a = bool(lt) and _excludes_zero_above(lt["signal_at_fill_bmf"])
    b = bool(lt) and _excludes_zero_above(lt["back_share_diff"])
    verdict = "supported" if a and b else "partly supported" if a or b else "not supported"
    stats["reading"] = {"a_back_worse": a, "b_more_back_fills": b, "verdict": verdict}

    def ci(c, spec="+.3f"):
        return _mean_ci(c, spec)

    lines = [
        "### Stage 5 diagnostic: the queue position of our fills", "",
        "Descriptive, added after the Stage 5 results; definition and reading in docs/02, committed "
        "before it ran (`scripts/robustness/queue_position.py`). For every fill of the OFF and signal "
        "runs: the shares ahead of us as a fraction of the displayed size at our price, **at fill** (the "
        "last moment the maker could act before the fill: the start of the matching event that filled "
        "us) and **at placement** (1 if our order joined an existing queue, 0 on an empty or new level). "
        "Buckets: front < 1/3 ≤ middle < 2/3 ≤ back. Effective, realized and adverse selection in bps "
        "of the fill's mid, volume-weighted per stock-day; means over the stock-days with fills in the "
        "bucket, 95% cluster-bootstrap intervals over stocks. Fills are totals (fills with a full "
        "markout). It uses the 7 days declared in docs/02, 2019-01-30 to 2019-12-30, and not 2020-01-30.", "",
        f"Each run reproduces the saved Stage 5 run of its stock-day (fill count and net PnL) on "
        f"{sum(known)} of {len(known)} runs checked; fills whose level size was unknown: {unknown}.", "",
        "**Reading, fixed before it ran (large-tick stocks):** (a) in the signal runs, back − front "
        f"adverse selection at fill above 0 with an interval excluding 0: **{'yes' if a else 'no'}**; "
        "(b) a higher share of back fills (at fill) in the signal runs than in OFF, interval excluding "
        f"0: **{'yes' if b else 'no'}**. The explanation is **{verdict}**.", "",
        "**At fill**", "",
        "| group | run | bucket | fills | share of fills | effective (bps) | realized (bps) | "
        "adverse selection (bps) |", "|---|---|---|---|---|---|---|---|"]
    for g, st in stats.items():
        if g == "reading":
            continue
        for run, label in QP_RUNS:
            for bk in QP_BUCKETS:
                c = st[f"{run}_at_fill_{bk}"]
                lines.append(f"| {g} | {label} | {bk} | {c['fills']:,} | {ci(c['share_n'], '.3f')} | "
                             f"{ci(c['effective_bps'])} | {ci(c['realized_bps'])} | {ci(c['adverse_bps'])} |")
    lines += ["", "**Back − front, and where the fills sit** (per stock-day 'higher / lower' counts its own "
              "paired block-bootstrap interval excluding 0 that way)", "",
              "| group | stock-days (stocks) | OFF: back − front adverse (bps), at fill | stock-days higher / "
              "lower | signal: back − front adverse (bps), at fill | stock-days higher / lower | "
              "share of back fills, signal − OFF | adverse, all fills: OFF → signal (bps) | OFF's "
              "per-bucket adverse on the signal's mix (bps) |", "|---|---|---|---|---|---|---|---|---|"]
    for g, st in stats.items():
        if g == "reading":
            continue
        so, ss = st["off_at_fill_bmf_sig"], st["signal_at_fill_bmf_sig"]
        lines.append(
            f"| {g} | {st['stock_days']} ({st['stocks']}) | {ci(st['off_at_fill_bmf'])} | "
            f"{so['higher']} / {so['lower']} | {ci(st['signal_at_fill_bmf'])} | {ss['higher']} / {ss['lower']} | "
            f"{ci(st['back_share_diff'], '+.3f')} | {ci(st['off_adverse_bps'])} → {ci(st['signal_adverse_bps'])} | "
            f"{ci(st['mix_only_bps'])} |")
    lines += ["", "**At placement** (no middle: an order joins at the back, or alone)", "",
              "| group | run | bucket | fills | share of fills | adverse selection (bps) | back − front (bps) |",
              "|---|---|---|---|---|---|---|"]
    for g, st in stats.items():
        if g == "reading":
            continue
        for run, label in QP_RUNS:
            for bk in ("front", "back"):
                c = st[f"{run}_at_placement_{bk}"]
                tail = ci(st[f"{run}_at_placement_bmf"]) if bk == "back" else ""
                lines.append(f"| {g} | {label} | {bk} | {c['fills']:,} | {ci(c['share_n'], '.3f')} | "
                             f"{ci(c['adverse_bps'])} | {tail} |")
    lines += ["", "**By the book's imbalance at the last decision** (reported only; 'against' = the touch "
              "imbalance leaned against our side)", "",
              "| group | run | bucket (at fill) | against: fills | against: adverse (bps) | not against: fills | "
              "not against: adverse (bps) |", "|---|---|---|---|---|---|---|"]
    for g, st in stats.items():
        if g == "reading":
            continue
        for run, label in QP_RUNS:
            for bk in QP_BUCKETS:
                x, y = st[f"{run}_imb_{bk}_against"], st[f"{run}_imb_{bk}_not_against"]
                lines.append(f"| {g} | {label} | {bk} | {x['fills']:,} | {ci(x['adverse_bps'])} | "
                             f"{y['fills']:,} | {ci(y['adverse_bps'])} |")
    return lines + [""], stats


def _gap_days(a: str, b: str) -> int:
    from datetime import date
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def walk_forward_lines(rows: list[dict]) -> tuple[list[str], dict]:
    wf = [r for r in rows if r.get("has_walk_forward")]
    if not wf:
        return [], {}
    run = [r for r in wf if not r.get("wf_skipped")]
    by_day_symbol = {(r["date"], r["symbol"]): r for r in rows}
    for r in run:  # the train - test gap: the train day's in-sample headline - this day's out-of-sample
        train = by_day_symbol.get((r["wf_train_dates"][0], r["symbol"])) \
            if r["wf_source"] == "previous day" else None
        for k, _ in WF_METRICS:
            r[f"wf_gap_{k}"] = (train[k] - r[f"wf_primary_{k}"]) if train is not None \
                and _finite(train.get(k)) and _finite(r[f"wf_primary_{k}"]) else math.nan
    stats: dict = {}
    for g, rs in groups(run):
        st = stats.setdefault(g, {"stock_days": len(rs), "stocks": len({r["symbol"] for r in rs})})
        for k, _ in WF_METRICS:
            st[f"in_sample_{k}"] = cluster_bootstrap(rs, f"wf_in_sample_{k}")
            st[f"gap_{k}"] = cluster_bootstrap(rs, f"wf_gap_{k}")
        h_in = [r["wf_in_sample_holds"] for r in rs if r["wf_in_sample_holds"] is not None]
        st["in_sample_holds"] = [int(sum(h_in)), len(h_in)]
        st["in_sample_fills"] = int(sum(r["wf_in_sample_n_fills"] for r in rs))
        for rn, _ in WF_RUNS:
            h = [r[f"wf_{rn}_holds"] for r in rs if r[f"wf_{rn}_holds"] is not None]
            st[f"{rn}_holds"] = [int(sum(h)), len(h)]
            st[f"{rn}_fills"] = int(sum(r[f"wf_{rn}_n_fills"] for r in rs))
            for k, _ in WF_METRICS:
                st[f"{rn}_{k}"] = cluster_bootstrap(rs, f"wf_{rn}_{k}")
                st[f"{rn}_d_{k}"] = cluster_bootstrap(rs, f"wf_{rn}_d_{k}")
            for k in ("adverse", "realized", "pnl_net"):
                st[f"{rn}_sig_{k}"] = {v: sum(1 for r in rs if r[f"wf_{rn}_sig"][k] == v)
                                       for v in ("lower", "higher", "n.s.", "n/a")}
        for k, _ in WF_RATIOS:
            vals = [r.get(f"wf_ratio_{k}") for r in rs]
            vals = [v for v in vals if _finite(v)]
            st[f"ratio_{k}"] = {"pairs": len(vals), "median": float(np.median(vals)) if vals else math.nan,
                                "outside": sum(1 for v in vals if not 0.5 <= v <= 2.0)}
    main = stats.get("all but the stress case")
    moved = []
    if main:
        for k in ("adverse_over_half_spread", "realized_bps"):
            c = main[f"primary_d_{k}"]
            lo, hi = c["ci"]
            if c["n"] and _finite(lo) and _finite(hi) and (lo > 0 or hi < 0):
                moved.append((k, "higher" if lo > 0 else "lower"))
    stats["reading"] = {"changes": bool(moved), "moved": moved}

    def ci(c, spec="+.3f"):
        return _mean_ci(c, spec)

    names = dict(WF_METRICS)
    verdict = ("out-of-sample calibration **changes** the Stage 3 result: out-of-sample − in-sample is "
               + "; ".join(f"{d} for {names[k]}" for k, d in moved)
               if moved else "the result **does not depend** on calibrating on the day itself: "
               "out-of-sample − in-sample includes 0 for adverse selection / effective half-spread and "
               "for the realized half-spread")
    gaps = sorted({_gap_days(r["wf_previous_date"], r["date"]) for r in wf if r.get("wf_previous_date")})
    apart = f"{gaps[0]} to {gaps[-1]} days apart" if gaps else "apart by an unknown gap"
    lines = [
        "### Stage 6: walk-forward", "",
        "Pre-registered in docs/02 before any Stage 6 run (`scripts/robustness/walk_forward.py`). Each "
        "test stock-day runs with the calibrated parameters of the previous sample day (sigma, gamma, "
        "kappa, A, tau; read from that day's universe record), unchanged; without one, the median of its "
        "earlier days (listed). Sizing comes from the test day's opening mid. Nothing is chosen by PnL. "
        f"**The train and test days are {apart}**, so this tests whether parameters fitted in "
        "one month's market carry over to another's. Means over stock-days with 95% cluster-bootstrap "
        "intervals over stocks; per stock-day, 'lower / higher' counts its paired block-bootstrap "
        "interval excluding 0 that way.", "",
        f"**Reading, fixed before it ran (all but the stress case):** {verdict}. Measured, not gated.", "",
        "**Per test day**", "",
        "| test day | train day | gap (days) | stock-days run (median fallback) | skipped | conclusion holds: "
        "in-sample → out-of-sample | realized (bps): in → out | adverse / effective: in → out | "
        "net PnL (bps): in → out | fills in → out |", "|---|---|---|---|---|---|---|---|---|---|"]
    for d in sorted({r["date"] for r in wf}):
        ds = [r for r in wf if r["date"] == d]
        rs = [r for r in ds if not r.get("wf_skipped") and not r["stress"]]
        prev = next((r["wf_previous_date"] for r in ds if r.get("wf_previous_date")), None)
        if not rs:
            lines.append(f"| {d} | {prev or '—'} | {_gap_days(prev, d) if prev else '—'} | 0 | {len(ds)} | | | | | |")
            continue
        fb = sum(1 for r in rs if r["wf_source"] != "previous day")
        cells = []
        for k, spec in (("realized_bps", "+.2f"), ("adverse_over_half_spread", ".2f"), ("pnl_bps_of_notional", "+.2f")):
            a = [r[f"wf_in_sample_{k}"] for r in rs if _finite(r[f"wf_in_sample_{k}"])]
            b = [r[f"wf_primary_{k}"] for r in rs if _finite(r[f"wf_primary_{k}"])]
            cells.append(f"{C.num(np.mean(a) if a else math.nan, spec)} → {C.num(np.mean(b) if b else math.nan, spec)}")
        hi = [r["wf_in_sample_holds"] for r in rs if r["wf_in_sample_holds"] is not None]
        ho = [r["wf_primary_holds"] for r in rs if r["wf_primary_holds"] is not None]
        lines.append(
            f"| {d} | {prev} | {_gap_days(prev, d)} | {len(rs)} ({fb}) | {sum(1 for r in ds if r.get('wf_skipped'))} | "
            f"{sum(hi)} / {len(hi)} → {sum(ho)} / {len(ho)} | " + " | ".join(cells)
            + f" | {sum(r['wf_in_sample_n_fills'] for r in rs):,} → {sum(r['wf_primary_n_fills'] for r in rs):,} |")
    lines += ["", "(Per-day means are plain means over the day's stock-days, stress case apart.)", "",
              "**Out-of-sample − in-sample on the same test day** (the primary comparison)", "",
              "| group | run | stock-days (stocks) | fills in → out | " + " | ".join(f"Δ {lbl}" for _, lbl in WF_METRICS)
              + " | adverse sel. lower / higher | realized lower / higher | net PnL lower / higher | "
              "conclusion holds in → out |", "|---|---|---|---|" + "---|" * len(WF_METRICS) + "---|---|---|---|"]
    for g, st in stats.items():
        if g == "reading":
            continue
        for rn, label in WF_RUNS:
            lines.append(
                f"| {g} | {label} | {st['stock_days']} ({st['stocks']}) | {st['in_sample_fills']:,} → "
                f"{st[rn + '_fills']:,} | " + " | ".join(ci(st[f'{rn}_d_{k}']) for k, _ in WF_METRICS)
                + "".join(f" | {st[f'{rn}_sig_{k}']['lower']} / {st[f'{rn}_sig_{k}']['higher']}"
                          for k in ("adverse", "realized", "pnl_net"))
                + f" | {st['in_sample_holds'][0]} / {st['in_sample_holds'][1]} → "
                f"{st[rn + '_holds'][0]} / {st[rn + '_holds'][1]} |")
    lines += ["", "**Train − test gap** (reported only: the train day's in-sample headline minus the test "
              "day's out-of-sample run; it mixes the parameters' staleness with the change in market "
              "between the two days; previous-day stock-days only)", "",
              "| group | " + " | ".join(lbl for _, lbl in WF_METRICS) + " |", "|---|" + "---|" * len(WF_METRICS)]
    for g, st in stats.items():
        if g == "reading":
            continue
        lines.append(f"| {g} | " + " | ".join(ci(st[f'gap_{k}']) for k, _ in WF_METRICS) + " |")
    lines += ["", "**Parameter stability** (the test day's own calibration / the previous day's, per stock; "
              "'outside' = a move of more than 2× either way. gamma moves with the price level through "
              "the cap in shares.)", "",
              "| group | parameter | pairs | median ratio | outside [0.5, 2] |", "|---|---|---|---|---|"]
    for g, st in stats.items():
        if g == "reading":
            continue
        for k, lbl in WF_RATIOS:
            c = st[f"ratio_{k}"]
            lines.append(f"| {g} | {lbl} | {c['pairs']} | {C.num(c['median'], '.3f')} | {c['outside']} |")
    listed = [r for r in wf if r.get("wf_skipped") or (not r.get("wf_skipped") and r["wf_source"] != "previous day")]
    lines += ["", "**Listed stock-days** (no saved calibration on the previous sample day)", "",
              "| test day | stock | what | reason |", "|---|---|---|---|"]
    lines += [f"| {r['date']} | {r['symbol']} | skipped | {r['wf_skipped']} |" if r.get("wf_skipped") else
              f"| {r['date']} | {r['symbol']} | median of {', '.join(r['wf_train_dates'])} | previous day "
              f"{r['wf_previous_date']}: {r['wf_previous_missing']} |" for r in listed] or ["| none | | | |"]
    return lines + [""], stats


def groups(rows: list[dict]) -> list[tuple[str, list[dict]]]:
    return [(g, rs) for g, rs in (
        ("large-tick", [r for r in rows if not r["stress"] and r["tick_type"] == "large-tick"]),
        ("small-tick", [r for r in rows if not r["stress"] and r["tick_type"] != "large-tick"]),
        ("all but the stress case", [r for r in rows if not r["stress"]]),
        ("stress case (BYND)", [r for r in rows if r["stress"]]),
    ) if rs]


def _mean_ci(s: dict, spec: str) -> str:
    return (f"{C.num(s['mean'], spec)} [{C.num(s['ci'][0], spec)}, {C.num(s['ci'][1], spec)}]"
            if s["n"] else "n/a")


def report(blocks: dict[str, list[tuple[dict, list[dict], list[dict]]]]) -> tuple[list[str], dict]:
    lines = ["# Phase 3: the key conclusion across the universe", "",
             "Generated by `scripts/robustness/universe_report.py` from each day's saved results; "
             "nothing typed in by hand.", "",
             "**Key conclusion tested, per stock-day:** with true queue position, our realized "
             "half-spread is ≤ 0 and our adverse selection is significantly > 0 (the lower end of "
             "its 95% block-bootstrap interval, from that day's own run, is above 0).", "",
             f"**Across stock-days:** means of normalized metrics, with 95% intervals from a "
             f"cluster bootstrap over stocks (a stock's days resampled together), {REPS} "
             f"replicates, seed {SEED}. Blocks are reported separately.", ""]
    data = {}
    for name, days in blocks.items():
        rows = [r for _, rs, _ in days for r in rs]
        excluded = [x for _, _, xs in days for x in xs]
        ran = [d for d, _, _ in days if d["has_results"]]
        lines += [f"## Block: {name}", ""]
        if name == BLOCK_RECENT:  # docs/02: every December-only result is labelled
            lines += [f"**Preliminary ({len(ran)} day{'s' if len(ran) != 1 else ''}).** Never pooled with "
                      "2019–20.", ""]
        lines += [
                  f"Days with results: {', '.join(d['date'] for d in ran) or 'none'} "
                  f"({len(ran)} of {len(days)} configured). Stock-days run: {len(rows)}; "
                  f"excluded: {len(excluded)} (listed below).", ""]
        stats = {}
        lines += ["| group | stock-days (stocks) | conclusion holds | inconclusive | contradicted | "
                  "adverse > 0 (point) | "
                  "realized > 0, significant | " + " | ".join(lbl for _, lbl, _ in METRICS)
                  + " | net PnL > 0, significant | join-the-touch holds | placebo holds | "
                  "time-of-day windows hold |",
                  "|---|---|---|---|---|---|---|" + "---|" * len(METRICS) + "---|---|---|---|"]
        for g, rs in groups(rows):
            s = group_stats(rs)
            stats[g] = s
            lines.append(
                f"| {g} | {s['stock_days']} ({s['stocks']}) | {s['holds']} / {s['evaluated']} | "
                f"{s['inconclusive']} | {s['contradicted']} | "
                f"{s['adverse_positive']} / {s['stock_days']} | {s['realized_positive_significant']} | "
                + " | ".join(_mean_ci(s[k], "+.2f") for k, _, _ in METRICS)
                + f" | {s['pnl_positive_significant']} | {s['join_touch_holds'][0]} / "
                f"{s['join_touch_holds'][1]} | {s['placebo_holds'][0]} / {s['placebo_holds'][1]} | "
                f"{s['time_of_day_holds'][0]} / {s['time_of_day_holds'][1]} |")
        lines += ["", "### Per day", "",
                  "| date | stock-days | holds | large-tick / small-tick | mean adverse / half-spread | "
                  "mean net PnL (bps) | stocks with visible midpoint (½-tick) executions | hidden sub-penny prints |",
                  "|---|---|---|---|---|---|---|---|"]
        for d, rs, _ in days:
            if not rs:
                lines.append(f"| {d['date']} | no results yet | | | | | | |")
                continue
            ev = [r for r in rs if r["conclusion_holds"] is not None]
            lt = sum(1 for r in rs if r["tick_type"] == "large-tick")
            aoh = [r["adverse_over_half_spread"] for r in rs if r["adverse_over_half_spread"] is not None
                   and math.isfinite(r["adverse_over_half_spread"])]
            pnl = [r["pnl_bps_of_notional"] for r in rs if r["pnl_bps_of_notional"] is not None
                   and math.isfinite(r["pnl_bps_of_notional"])]
            half = sum(1 for r in rs if r["midpoint_prints"])
            hidden = sum(int(r["hidden_sub_penny_prints"] or 0) for r in rs)
            lines.append(f"| {d['date']} | {len(rs)} | {sum(r['conclusion_holds'] for r in ev)} / {len(ev)} | "
                         f"{lt} / {len(rs) - lt} | {C.num(np.mean(aoh) if aoh else math.nan, '.2f')} | "
                         f"{C.num(np.mean(pnl) if pnl else math.nan, '+.2f')} | {half} | {hidden:,} |")
        tox_lines, tox_stats = toxicity_lines(rows)
        lines += [""] + tox_lines if tox_lines else []
        sp_lines, sp_stats = signal_power_lines(rows)
        lines += [""] + sp_lines if sp_lines else []
        mp_lines, mp_stats = microprice_lines(rows)
        lines += [""] + mp_lines if mp_lines else []
        qp_lines, qp_stats = queue_position_lines(rows)
        lines += [""] + qp_lines if qp_lines else []
        wf_lines, wf_stats = walk_forward_lines(rows)
        lines += [""] + wf_lines if wf_lines else []
        uw_lines, uw_stats = unwind_lines(rows)
        lines += [""] + uw_lines if uw_lines else []
        as1_lines, as1_stats = paper_lines(rows)
        lines += [""] + as1_lines if as1_lines else []
        qpr_lines, qpr_stats = queue_priority_lines(rows)
        lines += [""] + qpr_lines if qpr_lines else []
        misses = [r for r in rows if r["conclusion_holds"] is False]
        low = float(np.median([r["n_fills"] for r in rows])) if rows else 0.0
        lines += ["", "### Stock-days where the conclusion is not confirmed", "",
                  "A stock-day is **contradicted** only if its own intervals significantly disagree "
                  "with the conclusion (realized half-spread interval above 0, or adverse-selection "
                  "interval below 0). Otherwise it is **inconclusive**: an interval includes 0. "
                  f"'Low fill count' means fewer fills than the block's median stock-day ({low:,.0f}).",
                  "",
                  "| date | stock | tick | fills | realized ¢ [95% CI] | adverse ¢ [95% CI] | verdict |",
                  "|---|---|---|---|---|---|---|"]
        lines += [f"| {r['date']} | {r['symbol']} | {r['tick_type']} | {r['n_fills']:,} | "
                  f"{C.cents(r['realized'])} {C.cents_ci(r['realized_ci'])} | "
                  f"{C.cents(r['adverse'])} {C.cents_ci(r['adverse_ci'])} | {verdict(r, low)} |"
                  for r in misses] or ["| none | | | | | | |"]
        lines += ["", "### Excluded stock-days", "", "| date | stock | reason |", "|---|---|---|"]
        lines += [f"| {x['date']} | {x['symbol']} | {x['reason']} |" for x in excluded] or ["| none | | |"]
        lines.append("")
        data[name] = {"days": [d for d, _, _ in days], "groups": stats, "rows": rows,
                      "excluded": excluded, "toxicity": tox_stats, "signal_power": sp_stats,
                      "microprice": mp_stats, "queue_position": qp_stats,
                      "walk_forward": wf_stats, "unwind": uw_stats, "as1_real_data": as1_stats,
                      "queue_priority": qpr_stats}
    return lines, data


BLOCK_MAIN = "2019-20 main venue"
BLOCK_SELECTION = "Selection check: the day's own top 50"
BLOCK_RECENT = "Recent era (December 2025)"


def default_blocks() -> dict[str, list[Path]]:
    """The 2019-20 block (fixed list), the selection check (a day run with its
    own top 50) and the recent-era spot check, each kept apart. A block with
    no config is left out."""
    cfgs = sorted((C.REPO_ROOT / "configs" / "top50").glob("*.yaml"))
    own = sorted((C.REPO_ROOT / "configs" / "top50_own").glob("*.yaml"))
    blocks = {BLOCK_MAIN: [p for p in cfgs if p.stem <= "2020-12-31"],
              BLOCK_SELECTION: own,
              BLOCK_RECENT: [p for p in cfgs if p.stem >= "2025-01-01"]}
    return {k: v for k, v in blocks.items() if v}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--block", action="append", default=[],
                   help='"NAME=cfg.yaml,cfg.yaml" (repeatable); default: configs/top50 2019-20')
    p.add_argument("--out", default=str(C.REPO_ROOT / "outputs" / "robustness" / "universe"))
    args = p.parse_args(argv)
    blocks = default_blocks()
    if args.block:
        blocks = {}
        for spec in args.block:
            name, _, paths = spec.partition("=")
            blocks[name.strip()] = [C.REPO_ROOT / x.strip() for x in paths.split(",") if x.strip()]
    days = {name: [day_rows(Path(c)) for c in cfgs] for name, cfgs in blocks.items()}
    lines, data = report(days)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    C.write_json(out / "results.json", data)
    print(f"wrote {out / 'summary.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
