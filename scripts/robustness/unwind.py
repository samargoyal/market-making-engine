"""Stage 7: square-root-law and propagator costs of unwinding the final
inventory, against the headline's flat charge (outputs/<robustness>/unwind/).

Pre-registered in docs/02 ("Stage 7 PRIMARY SPEC" and its clarifications).
Accounting only: quotes, fills, gross PnL and the Harris split are those of
the saved headline run, so the Stage 3 conclusion cannot change; only net
PnL can. Per stock-day, from the universe record (``|q_T|``, ``h``,
``sigma``, net PnL, traded notional, the linear charge) and the day's frame
(``mid_T``, the day's volume and trades):
- ``sqrt``: ``Y`` = 0.5, 1 (primary), 2;
- ``propagator``: ``G`` fitted on the day's trades, unwind at 10%
  participation (not fitted when the day has too few trades).
Δ net PnL per traded notional (model - linear, bps) and whether net PnL
changes sign. No backtest is re-run.

    .venv/Scripts/python scripts/robustness/unwind.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
from mm_engine import impact as I  # noqa: E402
from mm_engine.config import load_config  # noqa: E402

NAME = "unwind"
TITLE = "Stage 7: square-root-law and propagator unwind cost"
WHAT = ("Here: what the final inventory costs to unwind under a square-root law (Y = 0.5, 1, 2) and "
        "a propagator fitted on the day's trades (unwind at 10% participation), against the "
        "headline's flat 1 bp. Both models charge the half-spread for crossing. Accounting only: the "
        "fills and the Stage 3 conclusion are those of the headline run. Pre-registered in docs/02.")
G_LAGS = (1, 10, 100)  # lags of the fitted kernel kept in every row (the full kernel too)


def settings(cfg: dict) -> dict:
    return cfg["robustness"]["unwind"]


def model_keys(cfg: dict) -> list[str]:
    return [f"sqrt_Y{float(y):g}" for y in settings(cfg)["Y"]] + ["propagator"]


def record_inputs(rec: dict) -> dict:
    bt = rec["backtest"]
    q = bt["queue"]
    return {"q_abs": float(q["holding"]["open_quantity_at_end"]),
            "half_spread": float(bt["calibration"]["target_half_spread"]),
            "sigma": float(bt["calibration"]["sigma"]),
            "pnl_net": float(q["attribution"]["total_pnl_net"]),
            "linear": float(q["attribution"]["terminal_liq_cost"]),
            "notional": float(q["risk"]["traded_notional"])}


def per_stock(rec: dict, df, cfg: dict) -> dict:
    """One stock-day's unwind costs from its universe record and frame."""
    s, inp = settings(cfg), record_inputs(rec)
    mid_T, volume = float(df["mid"].iloc[-1]), I.day_volume(df)
    bps = float(cfg["sim"]["terminal_impact_bps"])
    want = inp["q_abs"] * mid_T * bps * 1e-4
    linear_ok = math.isclose(inp["linear"], want, rel_tol=1e-9, abs_tol=1e-6)
    fit = I.fit_day_propagator(df["time"].to_numpy(), df["mid"].to_numpy(), df["mo_buy_vol"].to_numpy(),
                               df["mo_sell_vol"].to_numpy(), int(s["max_lag"]), int(s["trades_per_lag"]),
                               int(s["min_lag"]))
    costs = {f"sqrt_Y{float(y):g}": I.sqrt_unwind_cost(inp["q_abs"], mid_T, inp["half_spread"], inp["sigma"],
                                                       volume, Y=float(y)) for y in s["Y"]}
    costs["propagator"] = I.unwind_cost("propagator", inp["q_abs"], df, inp["half_spread"], inp["sigma"], s,
                                        propagator=fit)
    models = {}
    for k, c in costs.items():
        if c is None:
            models[k] = {"cost": math.nan, "d_net_bps": math.nan, "pnl_net": math.nan, "sign_flip": None}
            continue
        pnl = inp["pnl_net"] + inp["linear"] - c
        models[k] = {"cost": c, "pnl_net": pnl,
                     "d_net_bps": -1e4 * (c - inp["linear"]) / inp["notional"] if inp["notional"] > 0 else math.nan,
                     "sign_flip": bool((pnl > 0) != (inp["pnl_net"] > 0))}
    G = fit["G"]
    return {"q_abs": inp["q_abs"], "mid_T": mid_T, "q_notional": inp["q_abs"] * mid_T,
            "volume": volume, "q_share_of_volume": inp["q_abs"] / volume if volume > 0 else math.nan,
            "half_spread": inp["half_spread"], "sigma": inp["sigma"], "pnl_net": inp["pnl_net"],
            "traded_notional": inp["notional"], "linear": inp["linear"], "linear_matches_record": linear_ok,
            "n_trades": fit["n_trades"], "L": fit["L"], "median_trade_size": fit["median_trade_size"],
            "propagator_fitted": G is not None,
            "G_at": {str(l): float(G[l - 1]) if G is not None and l <= len(G) else math.nan for l in G_LAGS},
            "G": None if G is None else [float(g) for g in G],
            "models": models}


def run(cfg: dict, symbols_arg: str | None = None) -> list[dict]:
    import time as _time

    stocks, excluded = C.selected(cfg, symbols_arg)
    rows = []
    for symbol, stress in stocks:
        clock = _time.perf_counter()
        rec = C.universe_record(cfg, symbol)
        df, _ = C.load_frame(cfg, symbol)
        rows.append({"symbol": symbol, "stress": stress, "date": str(cfg["universe"]["date"]),
                     "tick_type": rec.get("tick_type"),
                     "open_mid": rec["backtest"]["sizing"]["open_mid"], **per_stock(rec, df, cfg)})
        del df
        print(f"{symbol:<6} unwind done in {_time.perf_counter() - clock:.1f} s", flush=True)
    C.write_json(C.out_dir(cfg, NAME) / "results.json", {"excluded": excluded, "stocks": C.jsonable(rows)})
    C.write_summary(sys.modules[__name__], cfg)
    return rows


# --- the report --------------------------------------------------------------------

def _usd(x) -> str:
    return "n/a" if x is None or not math.isfinite(x) else f"{x:,.2f}"


def report(rows: list[dict], cfg: dict) -> list[str]:
    keys = model_keys(cfg)
    lines = [f"Each linear charge equals |q_T| × mid_T × {cfg['sim']['terminal_impact_bps']:g} bp on "
             f"{sum(bool(r['linear_matches_record']) for r in rows)} of {len(rows)} stock-days. "
             f"Propagator fitted on {sum(r['propagator_fitted'] for r in rows)} of {len(rows)}.", "",
             "| stock | tick | final inventory (shares, $) | share of day's volume | trades (L) | "
             "linear $ | " + " | ".join(f"{k} $" for k in keys) + " | "
             + " | ".join(f"Δ net {k} (bps)" for k in keys) + " |",
             "|---|---|---|---|---|---|" + "---|" * (2 * len(keys))]
    for r in rows:
        m = r["models"]
        lines.append(
            f"| {r['symbol']}{' (stress)' if r['stress'] else ''} | {r['tick_type']} | "
            f"{r['q_abs']:,.0f} (${r['q_notional']:,.0f}) | {C.num(r['q_share_of_volume'], '.2e')} | "
            f"{r['n_trades']:,} ({r['L']}) | {_usd(r['linear'])} | "
            + " | ".join(_usd(m[k]['cost']) for k in keys) + " | "
            + " | ".join(C.num(m[k]['d_net_bps'], '+.3f') for k in keys) + " |")
    flips = [(r["symbol"], k) for r in rows for k in keys if r["models"][k]["sign_flip"]]
    lines += ["", "Net PnL changes sign under: "
              + (", ".join(f"{s} ({k})" for s, k in flips) if flips else "no model on any stock-day") + "."]
    return lines


def plot_kernels(results_path: Path, out_png: Path, symbols=("AAPL", "MSFT")) -> Path | None:
    """The fitted propagator of ``symbols`` from a day's saved results, in cents."""
    import json

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = {r["symbol"]: r for r in json.loads(results_path.read_text(encoding="utf-8"))["stocks"]}
    have = [s for s in symbols if rows.get(s, {}).get("G")]
    if not have:
        return None
    fig, ax = plt.subplots(figsize=(6.4, 3.8), dpi=150)
    colors = ("#2a6fdb", "#e07b00")
    for s, c in zip(have, colors):
        G = 100 * np.asarray(rows[s]["G"])
        lags = np.arange(1, G.size + 1)
        ax.plot(lags, G, color=c, linewidth=2, label=s)
        ax.annotate(s, (lags[-1], G[-1]), xytext=(4, 0), textcoords="offset points", va="center",
                    fontsize=9, color="#333333")
    ax.set_xscale("log")
    ax.axhline(0, color="#999999", linewidth=0.8)
    ax.set_xlabel("lag (trades)")
    ax.set_ylabel("G (cents per trade)")
    ax.set_title(f"Fitted propagator, {rows[have[0]]['date']}", fontsize=10)
    ax.legend(frameon=False, fontsize=9)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.grid(axis="y", color="#e5e5e5", linewidth=0.6)
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png)
    plt.close(fig)
    return out_png


def main(argv=None) -> int:
    args = C.parse_args(TITLE, argv)
    cfg = load_config(args.config)
    if args.summaries_only:
        C.write_summary(sys.modules[__name__], cfg)
    else:
        run(cfg, args.symbols)
    return 0


if __name__ == "__main__":
    sys.exit(main())
