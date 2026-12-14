"""AS-2 (docs/02), the basket half: exact quotes with an inventory limit against our closed form.

(outputs/robustness/as_exact/) Each stock's in-sample calibration (gamma,
kappa, sigma, A) drives two quoters with the same lot (the quote size) and
limit (the cap, 10 lots): the headline closed form (infinite mode) and the
ergodic exact quotes of Guéant–Lehalle–Fernandez-Tapia (``glft.GLFTQuoter``).
Both are rounded passively onto the tick grid and filled by the queue model
in order mode. ``A`` is converted to per second (``glft.intensity_per_time_unit``).

Reported per stock: the share of decisions where the posted (rounded) quotes
differ, on the same states (the headline's path); fills, realized
half-spread, adverse selection / effective, net PnL per traded notional; and
separately inventory std, half-life, share of steps at the cap and |q_T|.
The reading (fixed in docs/02): exact − closed form, cluster bootstrap over
the 12 non-stress stocks, for net PnL per traded notional and for inventory
std (as a share of the cap, so stocks pool).

    .venv/Scripts/python scripts/robustness/as_exact.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
from mm_engine import glft  # noqa: E402
from mm_engine.attribution import inventory_dynamics  # noqa: E402
from mm_engine.config import make_quoter  # noqa: E402
from mm_engine.simulator import _GRID_EPS  # noqa: E402

NAME = "as_exact"
TITLE = "AS-2: exact quotes with an inventory limit (GLFT) against our closed form"
WHAT = ("Here: the headline closed-form quotes (infinite mode) and the exact ergodic quotes of "
        "Guéant–Lehalle–Fernandez-Tapia (2013), with the same calibration, lot (the quote size) and "
        "limit (10 lots), both on the tick grid with queue fills in order mode.")


def exact_quoter(st: C.Stock, cfg: dict) -> tuple[glft.GLFTQuoter, dict]:
    p, lot = st.params, float(st.sizing["quote_size"])
    max_lots = int(round(st.sizing["max_inventory"] / lot))
    A = glft.intensity_per_time_unit(p["intensity_A"], cfg["fill"]["dt"], st.df["time"].to_numpy(dtype=float))
    q = glft.GLFTQuoter(p["gamma"], p["kappa"], p["sigma"], A, lot, max_lots, horizon=st.tau,
                        mode="infinite", signal_coef=st.cfg["quoter"]["signal_coef"])
    return q, {"gamma": p["gamma"], "kappa": p["kappa"], "sigma": p["sigma"], "A_per_step": p["intensity_A"],
               "A_per_second": A, "lot": lot, "max_lots": max_lots,
               "alpha": q.solution.alpha, "eta": q.solution.eta}


def grid_quotes(bid: np.ndarray, ask: np.ndarray, best_bid: np.ndarray, best_ask: np.ndarray,
                tick: float) -> tuple[np.ndarray, np.ndarray]:
    """``simulator.quote_on_grid``, vectorized (NaN stays NaN)."""
    with np.errstate(invalid="ignore"):
        b = np.minimum(np.floor(bid / tick + _GRID_EPS), np.round(best_ask / tick) - 1) * tick
        a = np.maximum(np.ceil(ask / tick - _GRID_EPS), np.round(best_bid / tick) + 1) * tick
    return b, a


def capped(bid: np.ndarray, ask: np.ndarray, q: np.ndarray, size: float, cap: float):
    """``simulator.apply_inventory_cap``, vectorized."""
    return np.where(q + size > cap, np.nan, bid), np.where(q - size < -cap, np.nan, ask)


def decision_quotes(quoter, mid: np.ndarray, q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The quoter's raw quotes on each state (infinite mode: no clock)."""
    if isinstance(quoter, glft.GLFTQuoter):
        db, da = quoter.table(0.0)
        n, x = quoter.solution.n, q / quoter.solution.lot
        out = []
        for d in (db, da):  # as GLFTQuoter.quotes: linear between lots, NaN past the last
            ok = np.isfinite(d)
            lo, hi = n[ok][0], n[ok][-1]
            v = np.interp(x, n[ok], d[ok])
            out.append(np.where((x < lo - 1e-9) | (x > hi + 1e-9), np.nan, v))
        return mid - out[0], mid + out[1]
    skew = q * quoter.gamma * quoter.sigma**2 * quoter.tau(0.0)
    h = quoter.optimal_half_spread(0.0)
    return mid - skew - h, mid - skew + h


def share_differing(st: C.Stock, base, approx, exact) -> dict:
    """On the headline's path: at each decision (the clock advanced), do the
    two quoters post different (rounded, capped) quotes? NaN equals NaN."""
    df = st.df
    time = df["time"].to_numpy(dtype=float)
    decide = np.concatenate(([True], time[1:] > time[:-1]))
    q_in = np.concatenate(([0.0], base["q"].to_numpy(dtype=float)[:-1]))[decide]
    mid = df["mid"].to_numpy(dtype=float)[decide]
    bb, ba = df["best_bid"].to_numpy(dtype=float)[decide], df["best_ask"].to_numpy(dtype=float)[decide]
    size, cap = float(st.sim["quote_size"]), float(st.sim["max_inventory"])
    posted = []
    for quoter in (approx, exact):
        b, a = decision_quotes(quoter, mid, q_in)
        b, a = capped(b, a, q_in, size, cap)
        posted.append(grid_quotes(b, a, bb, ba, st.tick))

    def differ(x, y):
        return ~((x == y) | (np.isnan(x) & np.isnan(y)))

    db, da = differ(posted[0][0], posted[1][0]), differ(posted[0][1], posted[1][1])
    return {"decisions": int(decide.sum()), "share_differ": float(np.mean(db | da)),
            "share_bid_differ": float(np.mean(db)), "share_ask_differ": float(np.mean(da))}


def inventory_fields(st: C.Stock, res) -> dict:
    cap, size = float(st.sim["max_inventory"]), float(st.sim["quote_size"])
    inv = inventory_dynamics(res, interval=st.tau, max_inventory=cap, quote_size=size)
    q_T = float(res["q"].iloc[-1])
    return {"inventory_std": inv["clock_std"], "inventory_std_of_cap": inv["clock_std"] / cap,
            "half_life": inv["half_life"], "share_steps_at_cap": inv["share_steps_at_cap"],
            "abs_q_T": abs(q_T), "abs_q_T_notional": abs(q_T) * float(res["mid"].iloc[-1])}


def per_stock(st: C.Stock, cfg: dict) -> dict:
    approx = make_quoter(st.cfg["quoter"])
    exact, inputs = exact_quoter(st, cfg)
    out = {"inputs": inputs, "table": {f"{n:+d}": [float(b), float(a)] for n, b, a in
                                       zip(exact.solution.n, *exact.table(0.0))}}
    base, _ = C.run(st)
    out["approx"] = {**C.evaluate(st, base, cfg), **inventory_fields(st, base)}
    out["decisions"] = share_differing(st, base, approx, exact)
    del base
    res, _ = C.run(st, quoter=exact)
    out["exact"] = {**C.evaluate(st, res, cfg), **inventory_fields(st, res)}
    del res
    return out


def differences(rows: list[dict], key: str) -> list[dict]:
    """Per non-stress stock: exact − closed form of ``key``."""
    out = []
    for r in rows:
        if r["stress"]:
            continue
        a, e = r["approx"].get(key), r["exact"].get(key)
        ok = a is not None and e is not None and math.isfinite(a) and math.isfinite(e)
        out.append({"symbol": r["symbol"], "d": e - a if ok else None})
    return out


def reading(rows: list[dict]) -> dict:
    from universe_report import cluster_bootstrap  # noqa: E402 (same folder)
    out = {}
    for key in ("pnl_bps_of_notional", "inventory_std_of_cap"):
        b = cluster_bootstrap(differences(rows, key), "d")
        b["changes"] = bool(b["n_stocks"] >= 2 and (b["ci"][0] > 0 or b["ci"][1] < 0))
        out[key] = b
    return out


def _f(x, spec: str) -> str:
    return C.num(x, spec)


def report(rows: list[dict], cfg: dict) -> list[str]:
    rd = reading(rows)
    p, s = rd["pnl_bps_of_notional"], rd["inventory_std_of_cap"]

    def say(b, what):
        verdict = "CHANGES the result" if b["changes"] else "does not change the result"
        return (f"{what}: exact − closed form {b['mean']:+.3f} [{b['ci'][0]:+.3f}, {b['ci'][1]:+.3f}] over "
                f"{b['n_stocks']} non-stress stocks: the exact solution {verdict}.")
    lines = ["**Reading (fixed in docs/02):** " + say(p, "Net PnL per traded notional (bps)") + " "
             + say(s, "Inventory std (share of the cap)")
             + (" Otherwise our closed-form approximation is adequate for the purpose."
                if not (p["changes"] or s["changes"]) else ""), ""]
    for group, rs in C.split_groups(rows):
        lines += [f"## {group}", "", "### Quotes and PnL", "",
                  "| stock | quoter | posted quotes differ | fills | realized (¢) | AS / effective | "
                  "net PnL (bps of notional) |", "|---|---|---|---|---|---|---|"]
        for r in rs:
            d = r["decisions"]
            for label, key in (("closed form (headline)", "approx"), ("exact (GLFT)", "exact")):
                e = r[key]
                share = f"{100 * d['share_differ']:.1f}% of {d['decisions']:,}" if key == "exact" else ""
                lines.append(f"| {r['symbol']} | {label} | {share} | {e['n_fills']:,} | "
                             f"{C.cents(e['realized'])} | {_f(e['adverse_over_half_spread'], '.2f')} | "
                             f"{_f(e['pnl_bps_of_notional'], '+.2f')} |")
        lines += ["", "### Inventory", "",
                  "| stock | quoter | std (shares) | std (share of cap) | half-life (s) | steps at cap | |q_T| |",
                  "|---|---|---|---|---|---|---|"]
        for r in rs:
            for label, key in (("closed form (headline)", "approx"), ("exact (GLFT)", "exact")):
                e = r[key]
                lines.append(f"| {r['symbol']} | {label} | {_f(e['inventory_std'], ',.0f')} | "
                             f"{_f(e['inventory_std_of_cap'], '.3f')} | {_f(e['half_life'], ',.1f')} | "
                             f"{_f(e['share_steps_at_cap'], '.3f')} | {_f(e['abs_q_T'], ',.0f')} |")
        lines.append("")
    lines += ["Inputs per stock: A per second (from the per-event calibration), the lot (quote size) and "
              "the limit; the exact quotes' distance from the mid at q = 0 and one lot long:", "",
              "| stock | A per s | lot | limit (lots) | bid at q = 0 | bid at +1 lot | ask at +1 lot |",
              "|---|---|---|---|---|---|---|"]
    for r in rows:
        i, t = r["inputs"], r["table"]
        lines.append(f"| {r['symbol']} | {_f(i['A_per_second'], '.3g')} | {i['lot']:,.0f} | {i['max_lots']} | "
                     f"{C.cents(t['+0'][0], signed=False)} | {C.cents(t['+1'][0], signed=False)} | "
                     f"{C.cents(t['+1'][1], signed=False)} |")
    return lines + [""]


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
