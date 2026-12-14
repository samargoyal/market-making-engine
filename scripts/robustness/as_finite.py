"""AS-3 (docs/02): finite horizon against our infinite mode on the basket.

(outputs/robustness/as_finite/) The headline quotes in infinite mode (a fixed
``tau``, the holding time). The finite quoter runs to the close, ``T - t`` with
``T`` the day's session (the frame's span, ~23,400 s), calibrated so that at
mid-session it equals the headline exactly (``calibration.finite_reference:
half_session``): the skew is up to twice the headline's at the open and fades
to 0 at the close; the half-spread narrows toward ``(1/gamma_f) ln(1 + gamma_f/kappa_f)``.
Same fills (queue, order mode) and tick grid.

Reported per stock and by hour of the day: fills, realized half-spread,
adverse selection / effective, net PnL per traded notional, inventory std,
share of steps at the cap; for the day also |q_T| and its notional. The
reading (fixed in docs/02): finite − infinite, cluster bootstrap over the 12
non-stress stocks, for net PnL per traded notional and for |q_T| notional.

    .venv/Scripts/python scripts/robustness/as_finite.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import as_exact  # noqa: E402
import common as C  # noqa: E402
from mm_engine.attribution import inventory_dynamics  # noqa: E402
from mm_engine.calibration import apply_finite_reference  # noqa: E402

NAME = "as_finite"
TITLE = "AS-3: finite horizon (to the close) against our infinite mode"
WHAT = ("Here: the headline (infinite mode, tau = the holding time) and the finite-horizon quoter "
        "(T − t to the close), calibrated to equal the headline at mid-session; the same queue fills "
        "and tick grid. Hour windows: PnL is the equity change over the hour, marked to the mid, "
        "before exit cost.")
HOUR = 3600.0


def finite_config(st: C.Stock) -> dict:
    time = st.df["time"].to_numpy(dtype=float)
    cfg = {**st.cfg, "calibration": {**st.cfg["calibration"], "finite_reference": "half_session"}}
    return apply_finite_reference(cfg, st.params, float(time[-1] - time[0]))


def hours(cfg: dict) -> list[tuple[float, float]]:
    lo, hi = (float(x) for x in cfg["universe"]["window"])
    edges = list(np.arange(lo, hi, HOUR)) + [hi]
    return list(zip(edges[:-1], edges[1:]))


def by_hour(st: C.Stock, res, cfg: dict) -> list[dict]:
    time = res["time"].to_numpy(dtype=float)
    spans = hours(cfg)
    out = []
    for i, (lo, hi) in enumerate(spans):
        mask = (time >= lo) & ((time < hi) if i < len(spans) - 1 else (time <= hi))
        if mask.sum() < 2:
            continue
        e = C.evaluate(st, res, cfg, rows=mask)
        inv = inventory_dynamics(res[mask], interval=st.tau, max_inventory=float(st.sim["max_inventory"]),
                                 quote_size=float(st.sim["quote_size"]))
        out.append({"span": [lo, hi], "n_fills": e["n_fills"], "realized": e["realized"],
                    "adverse_over_half_spread": e["adverse_over_half_spread"],
                    "pnl_bps_of_notional": e["pnl_bps_of_notional"], "inventory_std": inv["clock_std"],
                    "share_steps_at_cap": e["share_steps_at_cap"]})
    return out


def per_stock(st: C.Stock, cfg: dict) -> dict:
    c = finite_config(st)
    q = c["quoter"]
    out = {"finite_params": {k: q[k] for k in ("gamma", "kappa", "horizon")},
           "headline_params": {"gamma": st.params["gamma"], "kappa": st.params["kappa"], "tau": st.tau}}
    for key, kw in (("infinite", {}), ("finite", {"c": c})):
        res, _ = C.run(st, **kw)
        out[key] = {**C.evaluate(st, res, cfg), **as_exact.inventory_fields(st, res),
                    "hours": by_hour(st, res, cfg)}
        del res
    return out


def differences(rows: list[dict], key: str) -> list[dict]:
    return as_exact.differences([{**r, "approx": r["infinite"], "exact": r["finite"]} for r in rows], key)


def reading(rows: list[dict]) -> dict:
    from universe_report import cluster_bootstrap  # noqa: E402 (same folder)
    out = {}
    for key in ("pnl_bps_of_notional", "abs_q_T_notional"):
        b = cluster_bootstrap(differences(rows, key), "d")
        b["changes"] = bool(b["n_stocks"] >= 2 and (b["ci"][0] > 0 or b["ci"][1] < 0))
        out[key] = b
    return out


def _hhmm(sec: float) -> str:
    return f"{int(sec // 3600):d}:{int(sec % 3600 // 60):02d}"


def report(rows: list[dict], cfg: dict) -> list[str]:
    rd = reading(rows)
    p, q = rd["pnl_bps_of_notional"], rd["abs_q_T_notional"]

    def say(b, what, spec):
        verdict = "CHANGES the result" if b["changes"] else "does not change the result"
        return (f"{what}: finite − infinite {format(b['mean'], spec)} [{format(b['ci'][0], spec)}, "
                f"{format(b['ci'][1], spec)}] over {b['n_stocks']} non-stress stocks: finite mode {verdict}.")
    lines = ["**Reading (fixed in docs/02):** " + say(p, "Net PnL per traded notional (bps)", "+.3f") + " "
             + say(q, "|q_T| notional ($)", "+,.0f")
             + (" Otherwise our infinite mode loses nothing material."
                if not (p["changes"] or q["changes"]) else ""), ""]
    for group, rs in C.split_groups(rows):
        lines += [f"## {group}", "", "### The day", "",
                  "| stock | mode | fills | realized (¢) | AS / effective | net PnL (bps of notional) | "
                  "inventory std | steps at cap | |q_T| | |q_T| notional |", "|---|---|---|---|---|---|---|---|---|---|"]
        for r in rs:
            for mode in ("infinite", "finite"):
                e = r[mode]
                lines.append(f"| {r['symbol']} | {mode} | {e['n_fills']:,} | {C.cents(e['realized'])} | "
                             f"{C.num(e['adverse_over_half_spread'], '.2f')} | "
                             f"{C.num(e['pnl_bps_of_notional'], '+.2f')} | {C.num(e['inventory_std'], ',.0f')} | "
                             f"{C.num(e['share_steps_at_cap'], '.3f')} | {C.num(e['abs_q_T'], ',.0f')} | "
                             f"{C.usd(e['abs_q_T_notional'])} |")
        lines += ["", "### By hour (finite − infinite)", "",
                  "| stock | hour | fills | realized (¢) | AS / effective | net PnL (bps of notional) | "
                  "inventory std | steps at cap |", "|---|---|---|---|---|---|---|---|"]
        for r in rs:
            fin = {tuple(h["span"]): h for h in r["finite"]["hours"]}
            for h in r["infinite"]["hours"]:
                f = fin.get(tuple(h["span"]))
                if f is None:
                    continue

                def d(k, spec, scale=1.0):
                    a, b = h[k], f[k]
                    return C.num(None if a is None or b is None else scale * (b - a), spec)
                lines.append(f"| {r['symbol']} | {_hhmm(h['span'][0])}-{_hhmm(h['span'][1])} | "
                             f"{f['n_fills'] - h['n_fills']:+,} | {d('realized', '+.3f', 100)} | "
                             f"{d('adverse_over_half_spread', '+.2f')} | {d('pnl_bps_of_notional', '+.2f')} | "
                             f"{d('inventory_std', '+,.0f')} | {d('share_steps_at_cap', '+.3f')} |")
        lines.append("")
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
