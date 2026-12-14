"""Run one backtest and print its PnL attribution, risk metrics and acceptance bars.

    python scripts/run_backtest.py [--config PATH] [--out results.csv]

Uses config.yaml, or config.yaml.example if config.yaml is absent. With
``calibration.enabled`` the quoter and intensity fill are first fitted to the
loaded data (in-sample; Stage 6 fits on train days only). With
``fill.fill_model: queue`` it also runs the IntensityFill baseline on the same
data and quoter, the Stage 3 regression. Exits non-zero if a PnL attribution
does not reconcile; the acceptance verdicts are printed.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from mm_engine import impact, simulator  # noqa: E402
from mm_engine.adverse_selection import (  # noqa: E402
    market_spread_decomposition,
    describe_realized_curve,
    markout_curve,
    spread_decomposition,
)
from mm_engine.attribution import (  # noqa: E402
    attribute,
    holding_times,
    inventory_dynamics,
    metrics,
    reconciles,
)
from mm_engine.calibration import (  # noqa: E402
    apply_calibration, apply_finite_reference, calibrate, sigma_at_horizon, touch_half_spread)
from mm_engine.config import (  # noqa: E402
    attribution_kwargs,
    describe_data,
    flows_observed,
    load_config,
    load_market_data,
    load_order_flow,
    make_fill_model,
    make_quoter,
    queue_mode,
    resolve_config_path,
    sim_config,
    time_unit,
)
from mm_engine.validation import (  # noqa: E402
    sigma_mismatch_warning,
    stage2_acceptance,
    stage3_acceptance,
)


def _fmt(value) -> str:
    if isinstance(value, float):
        return f"{value:,.6g}"
    return str(value)


def print_section(title: str, values: dict) -> None:
    print(f"\n{title}")
    width = max(len(k) for k in values)
    for key, value in values.items():
        print(f"  {key:<{width}}  {_fmt(value)}")


def activity(df, results, unit: str) -> dict:
    """Our fills and the market's market-order steps per time unit, per side."""
    span = float(df["time"].iloc[-1] - df["time"].iloc[0])
    per = f"per_{unit}"
    return {
        f"our_bid_fills_{per}": float((results["fill_buy"] > 0).sum()) / span,
        f"our_ask_fills_{per}": float((results["fill_sell"] > 0).sum()) / span,
        f"market_bid_hit_steps_{per}": float((df["mo_sell_vol"] > 0).sum()) / span,
        f"market_ask_hit_steps_{per}": float((df["mo_buy_vol"] > 0).sum()) / span,
    }


def print_markout_curve(series: dict[str, list[dict]], horizons, unit: str) -> None:
    """Effective / realized / adverse selection at each markout horizon, per
    series (our fills under each fill model, and the market's trades), and
    where each realized half-spread reaches zero."""
    print("\nMarkout curve (half-spreads in price units; +/- is 1 s.e. of adverse selection)")
    width = max(len(name) for name in series)
    print(f"  {'horizon':>9}  {'who':<{width}}  {'effective':>10}  {'realized':>10}  "
          f"{'adverse sel.':>12}  {'+/-':>8}")
    for i, h in enumerate(horizons):
        for name, splits in series.items():
            split = splits[i]
            print(f"  {h:>8g}{unit:<1}  {name:<{width}}  "
                  f"{split['effective_half_spread']:>10.5f}  "
                  f"{split['realized_half_spread']:>10.5f}  {split['adverse_selection']:>12.5f}  "
                  f"{split['adverse_selection_se']:>8.5f}")
    for name, splits in series.items():
        where = describe_realized_curve(
            horizons, [split["realized_half_spread"] for split in splits], f" {unit}"
        )
        print(f"  realized half-spread, {name:<{width}}: {where}")


def print_verdicts(title: str, verdicts: list[dict]) -> None:
    print(f"\n{title}")
    width = max(len(v["check"]) for v in verdicts)
    for v in verdicts:
        print(f"  {v['status']:<4}  {v['check']:<{width}}  {v['detail']}")


def describe_realism(cfg: dict) -> str:
    """The realism options in force (all off by default; docs/03 reports which
    way each moves the result)."""
    sim, fill, fees = cfg["sim"], cfg["fill"], cfg.get("fees") or {}
    on = []
    hold = float(sim.get("open_hold") or 0)
    if sim.get("latency"):
        on.append(f"latency {sim['latency']:g} s")
    if sim.get("requote_interval"):
        on.append(f"requote every {sim['requote_interval']:g} s")
    if fill.get("post_only_share", 1.0) < 1.0:
        on.append(f"post-only share {fill['post_only_share']:g}")
    if fill.get("hidden_fills"):
        on.append("hidden prints can fill us")
    if fees.get("maker_rebate_per_share") or fees.get("taker_fee_per_share"):
        on.append(f"ASSUMED fees: rebate {fees.get('maker_rebate_per_share', 0):g}/sh, "
                  f"taker {fees.get('taker_fee_per_share', 0):g}/sh")
    held = f"; no quotes in the first {hold:g} time units" if hold else ""
    if not on:
        return ("the defaults: best case for the maker on latency and post-only (zero latency, "
                "instant requotes, crossing limit orders post-only); hidden fills off "
                "(conservative); no fees" + held)
    return "; ".join(on) + held


def describe_fills(fill_model, mode: str | None, observed: bool) -> str:
    if mode == "orders":
        return "QueueCarryFill, order ids (true queue position)"
    if mode == "proportional":
        flows = "observed" if observed else "inferred from net size changes"
        return f"QueueCarryFill, proportional (touch add/cancel volumes {flows})"
    return type(fill_model).__name__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", help="config YAML (default: config.yaml)")
    parser.add_argument("--out", help="write the per-step results frame to this CSV")
    args = parser.parse_args(argv)

    config_path = resolve_config_path(args.config, REPO_ROOT)
    cfg = load_config(config_path)
    df = load_market_data(cfg["data"], base_dir=REPO_ROOT)
    unit = time_unit(cfg["data"])
    tau = cfg["quoter"]["horizon"]

    print(f"config : {config_path}")
    print(f"data   : {describe_data(cfg['data'], len(df))}")
    if cfg["calibration"]["enabled"]:
        params = calibrate(
            df,
            tau=tau,
            max_inventory=cfg["sim"]["max_inventory"],
            skew_spreads_at_half_cap=cfg["calibration"]["skew_spreads_at_half_cap"],
            dt=cfg["fill"]["dt"],
        )
        cfg = apply_calibration(cfg, params)
        # AS-3 (docs/02): OFF (none) by default; the session is the frame's span
        cfg = apply_finite_reference(cfg, params, float(df["time"].iloc[-1] - df["time"].iloc[0]))
        print_section(f"Calibration (in-sample; time unit = {unit})", params)
    else:
        data_sigma = sigma_at_horizon(df, tau)
        label = f"mid vol at the {tau:g}-{unit} horizon"
        print(f"sigma  : quoter {cfg['quoter']['sigma']:g} vs data {label} {data_sigma:.4g}")
        warning = sigma_mismatch_warning(cfg["quoter"]["sigma"], data_sigma, label)
        if warning:
            print(warning)

    mode = queue_mode(cfg["fill"], cfg["data"])
    order_flow = load_order_flow(cfg["data"], REPO_ROOT) if mode == "orders" else None
    observed = flows_observed(df)
    fill_model = make_fill_model(cfg["fill"], order_flow, observed)
    sim_cfg = sim_config(cfg)
    print(f"\nfills  : {describe_fills(fill_model, mode, observed)}; quotes "
          f"{'on the tick grid, post-only' if sim_cfg['tick_size'] else 'continuous'}"
          f"{', frozen within a timestamp' if sim_cfg['freeze_within_timestamp'] else ''}")
    print(f"realism: {describe_realism(cfg)}")
    if order_flow is not None:
        print(f"orders : {len(order_flow.kind):,} order-flow events over {order_flow.n_steps:,} "
              f"steps; {order_flow.n_prefile_exec_off_book} executions of pre-file orders print "
              "off every visible level (their depth comes off the printed price)")
    if mode is None:
        print(
            "note   : IntensityFill is flow-blind; fills carry no adverse selection "
            "by construction, so this PnL is not evidence of edge"
        )

    results = simulator.run(df, make_quoter(cfg["quoter"]), fill_model, sim_cfg)
    costs = attribution_kwargs(cfg)
    attr = attribute(results, **costs)
    kind = cfg["sim"].get("unwind_cost", "linear")
    if kind != "linear":  # Stage 7 (docs/02): accounting only, OFF (linear) by default
        cost = impact.unwind_cost(kind, float(results["q"].iloc[-1]), df, touch_half_spread(df),
                                  sigma_at_horizon(df, tau), cfg["robustness"]["unwind"])
        if cost is None:
            print(f"unwind : {kind} cost unavailable (too few trades); the linear charge stays")
        else:
            attr = attribute(results, **costs, terminal_liq_cost=cost)
            print(f"unwind : {kind} cost {cost:.2f} replaces the linear charge")
    risk = metrics(results)
    horizon = cfg["eval"]["markout_horizon"]
    horizons = cfg["eval"]["markout_curve"]
    ours = spread_decomposition(results, horizon)
    market = market_spread_decomposition(df, horizon)
    inventory = inventory_dynamics(results, interval=tau, max_inventory=cfg["sim"]["max_inventory"],
                                   quote_size=cfg["sim"]["quote_size"])
    holding = holding_times(results)
    curve = markout_curve(df, results, horizons)

    print_section("PnL attribution", attr)
    print_section("Risk / activity", {**risk, **activity(df, results, unit)})
    print_section(f"Inventory dynamics (clock grid every {tau:g} {unit})", inventory)
    print_section(f"Holding time (FIFO lots, {unit}; tau = {tau:g})", holding)
    print_section(f"Harris split, OUR fills (markout {horizon:g} {unit})", ours)
    print_section(f"Harris split, MARKET trades (markout {horizon:g} {unit})", market)

    series = {"ours": [row["ours"] for row in curve]}
    reconciled = reconciles(attr)
    if mode is not None:
        # The Stage 3 regression: the flow-blind baseline on the same data,
        # calibration and quoting rules.
        baseline_fill = make_fill_model({**cfg["fill"], "fill_model": "intensity"})
        base = simulator.run(df, make_quoter(cfg["quoter"]), baseline_fill, sim_cfg)
        base_attr = attribute(base, **costs)
        base_risk = metrics(base)
        base_ours = spread_decomposition(base, horizon)
        base_holding = holding_times(base)
        series["intensity"] = [row["ours"] for row in markout_curve(df, base, horizons)]
        reconciled = reconciled and reconciles(base_attr)
        span = float(df["time"].iloc[-1] - df["time"].iloc[0])
        print_section(
            f"Queue vs IntensityFill (same data and quoter; markout {horizon:g} {unit})",
            {
                "fill_rate_queue": risk["fill_rate"],
                "fill_rate_intensity": base_risk["fill_rate"],
                f"fills_per_{unit}_queue": (risk["n_buy_fills"] + risk["n_sell_fills"]) / span,
                f"fills_per_{unit}_intensity": (base_risk["n_buy_fills"] + base_risk["n_sell_fills"]) / span,
                "adverse_selection_queue": ours["adverse_selection"],
                "adverse_selection_intensity": base_ours["adverse_selection"],
                "realized_half_spread_queue": ours["realized_half_spread"],
                "realized_half_spread_intensity": base_ours["realized_half_spread"],
                "mean_holding_time_queue": holding["mean_holding_time"],
                "mean_holding_time_intensity": base_holding["mean_holding_time"],
                "net_pnl_queue": attr["total_pnl_net"],
                "net_pnl_intensity": base_attr["total_pnl_net"],
            },
        )
    series["market"] = [row["market"] for row in curve]
    print_markout_curve(series, horizons, unit)

    print_verdicts(
        "Stage 2 bar (quoter and accounting)",
        stage2_acceptance(
            attr, risk, inventory, holding, ours, market, curve, tau,
            cfg["eval"]["acceptance"], cfg["sim"]["max_inventory"],
        ),
    )
    if mode is not None:
        print_verdicts(
            "Stage 3 acceptance (queue model vs IntensityFill)",
            stage3_acceptance(
                {"fill_rate": risk["fill_rate"], "ours": ours, "holding": holding,
                 "priority_anomalies": getattr(fill_model, "priority_anomalies", None)
                 if mode == "orders" else None},
                {"fill_rate": base_risk["fill_rate"], "ours": base_ours, "holding": base_holding},
                curve,
                cfg["eval"]["acceptance"],
            ),
        )

    if args.out:
        results.to_csv(args.out, index=False)
        print(f"\nresults written to {args.out}")

    if not reconciled:
        print(f"\nFAIL: attribution residual {attr['residual']:.3e} does not reconcile")
        return 1
    print(f"\nOK: total == spread_capture + inventory_holding_pnl (residual {attr['residual']:.1e})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
