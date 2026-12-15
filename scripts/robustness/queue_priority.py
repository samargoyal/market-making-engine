"""Queue-priority-aware quoting (docs/02): OFF, sticky and the placebo per stock.

(outputs/.../queue_priority/) Sticky (``sim.queue_priority``) keeps a resting
order whose price is at most one tick less aggressive than OFF's new quote,
so the queue model keeps its time priority. The placebo
(``sim.queue_priority_placebo``) posts the same prices, but every order the
rule keeps where OFF would have moved it re-enters at the back of its level.
All three use the same calibration and queue fills (order mode).

Per stock and run: fills, realized half-spread, adverse selection /
effective, net PnL per traded notional (no fees); the share of decision
sides where the rule kept an order OFF would have moved; the clock-time
share at the touch; inventory half-life and share of steps at the cap. The
mechanics checks: PnL reconciles, |q| within the cap, the queue model's
priority anomalies, and an audit of every placebo re-entry (``ahead`` = the
displayed size at its price, placed just before the step's first message).

Designed on 2019 only (the 13-stock basket on 2019-07-30: design data, not
evidence). Evaluated ONLY on the December 2025 block, whose pass rule
(cluster bootstrap over stocks) is pooled by ``universe_report.py``.

    .venv/Scripts/python scripts/robustness/queue_priority.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
from mm_engine import simulator  # noqa: E402
from mm_engine.attribution import inventory_dynamics  # noqa: E402
from mm_engine.config import make_fill_model, make_quoter  # noqa: E402

NAME = "queue_priority"
TITLE = "Queue-priority-aware quoting: OFF, sticky and the placebo"
WHAT = ("Here: sticky keeps a resting order at most one tick less aggressive than OFF's new quote "
        "(time priority kept); the placebo posts the same prices but re-enters each such order at "
        "the back of its level. Same calibration and queue fills.")
RUNS = {"off": {}, "sticky": {"queue_priority": True},
        "placebo": {"queue_priority": True, "queue_priority_placebo": True}}
KEYS = ("n_fills", "realized_bps", "adverse_over_half_spread", "pnl_bps_of_notional")


class RequeueAudit:
    """Wraps the queue model; checks every placebo re-entry lands at the back."""

    def __init__(self, model):
        self.model = model
        self.requeues = 0
        self.at_back = 0

    def fills(self, *args, **kw):
        return self.model.fills(*args, **kw)

    def requeue(self, state, side):
        m = self.model
        self.model.requeue(state, side)
        s = m.bid if side == "bid" else m.ask
        if not s.resting:
            return
        self.requeues += 1
        t, sign = m._step, (1 if side == "bid" else -1)
        if s.ahead == m.flow.size_at(t, sign, s.price) and s.placed_seq == int(m.flow.first_message[t]):
            self.at_back += 1

    def __getattr__(self, name):
        return getattr(self.model, name)


def run_one(st: C.Stock, sim: dict):
    """C.run with the audit wrapped around the order-mode queue model."""
    fill_cfg = {**st.cfg["fill"], "fill_model": "queue", "queue_mode": "orders"}
    model = RequeueAudit(make_fill_model(fill_cfg, st.flow, C.flows_observed(st.df)))
    res = simulator.run(st.df, make_quoter(st.cfg["quoter"]), model, {**st.sim, **sim})
    return res, model


def time_at_touch(st: C.Stock, res) -> float:
    """Clock-time share, both sides averaged, with our quote at (or inside)
    the step's pre-state touch; each step weighted until the next one."""
    time = st.df["time"].to_numpy(dtype=float)
    w = np.diff(time)
    if not len(w) or w.sum() <= 0:
        return math.nan
    bid, ask = res["bid"].to_numpy(dtype=float)[:-1], res["ask"].to_numpy(dtype=float)[:-1]
    bb, ba = st.df["best_bid"].to_numpy(dtype=float)[:-1], st.df["best_ask"].to_numpy(dtype=float)[:-1]
    eps = 1e-9 * st.tick
    with np.errstate(invalid="ignore"):
        at = (np.nan_to_num(bid, nan=-np.inf) >= bb - eps).astype(float) \
            + (np.nan_to_num(ask, nan=np.inf) <= ba + eps).astype(float)
    return float(w @ at / (2 * w.sum()))


def per_stock(st: C.Stock, cfg: dict) -> dict:
    out = {}
    cap, size = float(st.sim["max_inventory"]), float(st.sim["quote_size"])
    for name, sim in RUNS.items():
        res, model = run_one(st, sim)
        e = C.evaluate(st, res, cfg)
        inv = inventory_dynamics(res, interval=st.tau, max_inventory=cap, quote_size=size)
        qp = res.attrs.get("queue_priority") or {}
        e.update({
            "realized_bps": 1e4 * e["realized"] / st.sizing["open_mid"]
            if e["realized"] is not None and math.isfinite(e["realized"]) else None,
            "half_life": inv["half_life"],
            "time_at_touch": time_at_touch(st, res),
            "max_abs_q": float(np.abs(res["q"].to_numpy()).max()),
            "cap_holds": bool(np.abs(res["q"].to_numpy()).max() <= cap + 1e-9),
            "priority_anomalies": int(model.priority_anomalies),
            "decision_sides": qp.get("decision_sides"), "resting_sides": qp.get("resting_sides"),
            "kept_sides": qp.get("kept_sides"),
            "kept_share": qp["kept_sides"] / qp["decision_sides"] if qp.get("decision_sides") else None,
            "requeues": model.requeues if name == "placebo" else None,
            "requeues_at_back": model.at_back if name == "placebo" else None,
        })
        out[name] = e
        del res
    return out


# --- the report --------------------------------------------------------------------

def _f(x, spec: str) -> str:
    return C.num(x, spec)


def report(rows: list[dict], cfg: dict) -> list[str]:
    lines = []
    for group, rs in C.split_groups(rows):
        lines += [f"## {group}", "", "| stock | run | fills | realized (bps) | AS / effective | "
                  "net PnL (bps of notional) | kept where OFF moved (share of decision sides) | "
                  "time at the touch | half-life (s) | steps at cap |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for r in rs:
            for name in RUNS:
                e = r[name]
                lines.append(f"| {r['symbol']} | {name} | {e['n_fills']:,} | {_f(e['realized_bps'], '+.2f')} | "
                             f"{_f(e['adverse_over_half_spread'], '.2f')} | {_f(e['pnl_bps_of_notional'], '+.2f')} | "
                             f"{_f(e['kept_share'], '.3f')} | {_f(e['time_at_touch'], '.3f')} | "
                             f"{_f(e['half_life'], ',.1f')} | {_f(e['share_steps_at_cap'], '.3f')} |")
        lines.append("")
    rec = sum(1 for r in rows for n in RUNS if r[n]["reconciled"])
    cap = sum(1 for r in rows for n in RUNS if r[n]["cap_holds"])
    req = sum(r["placebo"]["requeues"] or 0 for r in rows)
    back = sum(r["placebo"]["requeues_at_back"] or 0 for r in rows)
    anom = {n: sum(r[n]["priority_anomalies"] for r in rows) for n in RUNS}
    n = len(rows) * len(RUNS)
    lines += ["**Mechanics checks:** PnL reconciles in "
              f"{rec} of {n} runs; |q| within the cap in {cap} of {n}; placebo re-entries at the back "
              f"of their level (ahead = the displayed size, placed before the step's first message): "
              f"{back:,} of {req:,}. Priority anomalies (executions behind us with volume ahead) over "
              "all stocks: " + ", ".join(f"{k} {v:,}" for k, v in anom.items()) + ".", ""]
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
