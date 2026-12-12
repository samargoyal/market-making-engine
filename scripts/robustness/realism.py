"""Robustness 4: realism options, each OFF in the headline.

(outputs/robustness/realism/) The headline runs the defaults: best case for
the maker on latency and post-only (zero latency, instant requotes, every
crossing add post-only), hidden fills off (conservative), no fees. The report
measures which way each option actually moves the result; the hidden-fills-ON
row is the one that helps the maker. Each row switches one of them:
- order latency ``robustness.latencies`` (s) in the queue model;
- a requote interval ``robustness.requote_intervals`` (s);
- the post-only share of incoming limit orders at or through our price;
- hidden-print fills;
- all of the above at their mildest setting, together;
- ASSUMED fees: a maker rebate per share on every fill
  (``robustness.maker_rebates``) and a taker fee on the exit. Fees change no
  fill, so they are evaluated on the headline run. The rebate helps the
  maker by construction: the table reports the realized half-spread net of
  it.

    .venv/Scripts/python scripts/robustness/realism.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

NAME = "realism"
TITLE = "Robustness 4: realism options (each OFF in the headline)"
WHAT = ("Here: the headline (best case for the maker on latency and post-only; hidden fills "
        "off, the conservative side) against runs that each switch one realism option on, "
        "hidden fills ON included. 'Against the maker' means the realized half-spread and the net "
        "PnL are both no better than the headline's. The rebate helps the maker by "
        "construction, so it is reported net.")


def variants(cfg: dict) -> list[tuple[str, dict, dict]]:
    rb = cfg["robustness"]
    rows = [(f"latency {1000 * x:g} ms", {"latency": float(x)}, {}) for x in rb["latencies"]]
    rows += [(f"requote every {1000 * x:g} ms", {"requote_interval": float(x)}, {})
             for x in rb["requote_intervals"]]
    rows += [(f"post-only share {x:g}", {}, {"post_only_share": float(x)}) for x in rb["post_only_shares"]]
    rows += [("hidden fills on", {}, {"hidden_fills": True})]
    rows += [("all on (mildest)", {"latency": float(min(rb["latencies"])),
                                   "requote_interval": float(min(rb["requote_intervals"]))},
              {"post_only_share": float(max(rb["post_only_shares"])), "hidden_fills": True})]
    return rows


def per_stock(st: C.Stock, cfg: dict) -> dict:
    out = {"variants": [], "fees": []}
    base, model = C.run(st)
    out["base"] = C.evaluate(st, base, cfg)
    for label, sim, fill in variants(cfg):
        res, model = C.run(st, sim=sim, fill=fill)
        e = C.evaluate(st, res, cfg)
        e.update({"label": label, "fills_from_crossing_adds": getattr(model, "fills_from_crossing_adds", 0),
                  "crossing_add_conflicts": getattr(model, "crossing_add_conflicts", 0),
                  "fills_from_hidden": getattr(model, "fills_from_hidden", 0)})
        out["variants"].append(e)
        del res
    rb = cfg["robustness"]
    for rebate in rb["maker_rebates"]:
        costs = {"terminal_impact_bps": float(cfg["sim"]["terminal_impact_bps"]),
                 "maker_rebate_per_share": float(rebate), "taker_fee_per_share": float(rb["taker_fee"])}
        e = C.evaluate(st, base, cfg, costs=costs)
        e.update({"rebate": float(rebate), "taker_fee": float(rb["taker_fee"]),
                  "realized_net_of_rebate": e["realized"] + float(rebate)})
        out["fees"].append(e)
    del base
    return out


def against_maker(e: dict, base: dict) -> bool:
    return e["realized"] <= base["realized"] + 1e-12 and e["pnl_net"] <= base["pnl_net"] + 1e-9


def direction_rows(rows: list[dict]) -> list[str]:
    """One table row per option: on how many stocks it lowers the realized
    half-spread, lowers net PnL, raises adverse selection, and keeps the
    conclusion (stocks with no fills in the variant are not counted)."""
    out = []
    labels = [e["label"] for e in rows[0]["variants"]] if rows else []
    for i, label in enumerate(labels):
        pairs = [(r["variants"][i], r["base"]) for r in rows
                 if r["variants"][i]["n_fills"] and r["base"]["n_fills"]]
        n = len(pairs)
        lower_r = sum(e["realized"] < b["realized"] for e, b in pairs)
        lower_p = sum(e["pnl_net"] < b["pnl_net"] for e, b in pairs)
        higher_a = sum(e["adverse"] > b["adverse"] for e, b in pairs)
        holds = sum(bool(e["conclusion_holds"]) for e, _ in pairs)
        out.append(f"| {label} | {lower_r} of {n} | {lower_p} of {n} | {higher_a} of {n} | {holds} of {n} |")
    return out


def report(rows: list[dict], cfg: dict) -> list[str]:
    h, sep = C.metric_header()
    evals = [r["base"] for r in rows] + [e for r in rows for e in r["variants"]]
    n_against = sum(against_maker(e, r["base"]) for r in rows for e in r["variants"])
    n_var = sum(len(r["variants"]) for r in rows)
    flips = [(r["symbol"], f["rebate"]) for r in rows for f in r["fees"] if f["realized_net_of_rebate"] > 0]
    pnl_flips = [(r["symbol"], f["rebate"]) for r in rows for f in r["fees"] if f["pnl_net"] > 0]
    lines = [
        f"**Result:** without fees, the key conclusion {C.tally(evals)}. "
        f"{n_against} of {n_var} realism runs are against the maker (realized half-spread and "
        "net PnL no better than the headline's).",
        "",
        "**Which way each option moves the result** (count of stocks, against the headline):",
        "",
        "| option | realized half-spread lower | net PnL lower | adverse selection higher | conclusion holds |",
        "|---|---|---|---|---|",
    ] + direction_rows(rows) + [
        "",
        "**Fees (assumed):** a maker rebate helps the maker by construction. "
        + ("Net of the rebate, the realized half-spread turns positive for: "
           + ", ".join(f"{s} at ${x:.4f}" for s, x in flips) + ". " if flips else
           "Net of every assumed rebate the realized half-spread stays ≤ 0. ")
        + ("Net PnL turns positive for: " + ", ".join(f"{s} at ${x:.4f}" for s, x in pnl_flips) + "."
           if pnl_flips else "Net PnL stays negative at every assumed rebate."),
        "",
    ]
    for group, rs in C.split_groups(rows):
        lines += [f"## {group}", "",
                  f"| stock | run | {h} | Δ realized vs headline (¢) | Δ net PnL | against the maker | fills from crossing adds / hidden |",
                  f"|---|---|{sep}|---|---|---|---|"]
        for r in rs:
            b = r["base"]
            lines.append(f"| {r['symbol']} | headline (defaults) | {C.metric_cells(b)} | | | | |")
            for e in r["variants"]:
                extra = f"{e['fills_from_crossing_adds']:,.0f} / {e['fills_from_hidden']:,.0f}"
                lines.append(
                    f"| {r['symbol']} | {e['label']} | {C.metric_cells(e)} "
                    f"| {100 * (e['realized'] - b['realized']):+.3f} | {C.usd(e['pnl_net'] - b['pnl_net'])} "
                    f"| {'yes' if against_maker(e, b) else '**no**'} | {extra} |")
        lines.append("")
    rb = cfg["robustness"]
    lines += [
        "## Assumed fees on the headline run",
        "",
        f"ASSUMPTIONS, not Nasdaq's schedule for any real participant: a maker rebate on every share "
        f"we fill (all our fills add liquidity) and a taker fee of ${rb['taker_fee']:.4f}/share on the "
        "exit of the final inventory. Fees sit outside the reconciliation identity.",
        "",
        "| stock | maker rebate ($/sh) | realized (¢) | realized net of rebate (¢) | net PnL before fees | fees | net PnL after fees | PnL (bps of notional) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        for f in r["fees"]:
            lines.append(
                f"| {r['symbol']} | {f['rebate']:.4f} | {C.cents(f['realized'])} | "
                f"{C.cents(f['realized_net_of_rebate'])} | {C.usd(r['base']['pnl_net'])} | {C.usd(f['fees'])} | "
                f"{C.usd(f['pnl_net'])} | {C.num(f['pnl_bps_of_notional'], '+.2f')} |")
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
