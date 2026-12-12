"""Stylized facts of the configured data: is it a real-looking order book?

    python scripts/stylized_facts.py [--config PATH] [--plot PATH | --no-plot]

Prints spread, touch depth, order-sign memory, touch flow, per-step sigma and
the clock-time volatility signature, with quoter.sigma checked against the
data's sigma at the quoter's horizon, plus, for LOBSTER data, an exact
row-alignment audit. Exits non-zero if that audit finds a violation in event
time.
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from mm_engine import lob  # noqa: E402
from mm_engine.calibration import sigma_at_horizon, volatility_signature  # noqa: E402
from mm_engine.config import (  # noqa: E402
    data_tick_size,
    describe_data,
    load_config,
    load_market_data,
    resolve_config_path,
    time_unit,
)
from mm_engine.stylized_facts import MIN_FIT_R2, spread_in_ticks, stylized_facts  # noqa: E402
from mm_engine.validation import sigma_mismatch_warning  # noqa: E402

# Reference palette (dataviz skill, light mode): one series hue, one for the fit.
SERIES = "#257de0"
FIT = "#f47230"
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"
SPREAD_BUCKETS = 5  # bars for 1..4 ticks plus a "5+" bucket


def _fmt(value) -> str:
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return "nan" if math.isnan(value) else f"{value:,.4g}"
    return str(value)


def print_section(title: str, values: dict) -> None:
    print(f"\n{title}")
    shown = {k: v for k, v in values.items() if not isinstance(v, np.ndarray)}
    width = max(len(k) for k in shown)
    for key, value in shown.items():
        print(f"  {key:<{width}}  {_fmt(value)}")


def _style(ax, title: str) -> None:
    ax.set_title(title, loc="left", fontsize=10, color=TEXT)
    ax.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(TEXT_2)
    ax.tick_params(colors=TEXT_2, labelsize=8)
    ax.xaxis.label.set_color(TEXT_2)
    ax.yaxis.label.set_color(TEXT_2)


def plot_facts(df, facts, tick_size, source, label, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(2, 2, figsize=(11, 7.5))
    (ax_spread, ax_depth), (ax_acf, ax_mid) = axes

    ticks = spread_in_ticks(df, tick_size)
    capped = np.minimum(ticks, SPREAD_BUCKETS)
    shares = [np.mean(capped == k) for k in range(1, SPREAD_BUCKETS + 1)]
    names = [str(k) for k in range(1, SPREAD_BUCKETS)] + [f"{SPREAD_BUCKETS}+"]
    ax_spread.bar(names, shares, width=0.8, color=SERIES)
    ax_spread.set_xlabel("spread (ticks)")
    ax_spread.set_ylabel("share of steps")
    _style(ax_spread, "Spread distribution")

    sizes = np.concatenate([df["bid_sz"].to_numpy(), df["ask_sz"].to_numpy()])
    sizes = sizes[sizes > 0]
    bins = np.geomspace(sizes.min(), sizes.max() * 1.0001, 40)
    ax_depth.hist(sizes, bins=bins, color=SERIES, rwidth=0.85)
    ax_depth.set_xscale("log")
    ax_depth.set_xlabel("resting size at the touch, both sides (log)")
    ax_depth.set_ylabel("steps")
    _style(ax_depth, "Touch depth distribution")

    memory = facts["sign_memory"]
    acf = memory["acf"]
    lags = np.arange(1, len(acf) + 1)
    positive = acf > 0
    ax_acf.loglog(lags[positive], acf[positive], ".", ms=3, color=SERIES, label="sign ACF")
    # Only draw a fit that passed the quality gate; a line through noise implies
    # structure that is not there.
    if memory["fit_r2"] >= MIN_FIT_R2:
        lo, hi = memory["fit_lags"]
        fit_lags = np.arange(lo, hi + 1)
        fitted = memory["fit_amplitude"] * fit_lags ** -memory["gamma"]
        ax_acf.loglog(fit_lags, fitted, "-", lw=2, color=FIT,
                      label=f"power-law fit: gamma {memory['gamma']:.2f}, R² {memory['fit_r2']:.2f}")
    else:
        ax_acf.plot([], [], " ", label=f"no power-law fit (R² {memory['fit_r2']:.2f} < {MIN_FIT_R2})")
    ax_acf.axhline(memory["noise_band"], color=TEXT_2, lw=1, ls="--", label="2/√N noise band")
    ax_acf.set_ylim(bottom=memory["noise_band"] / 20)  # below this is noise
    ax_acf.set_xlabel("lag (market orders)")
    ax_acf.set_ylabel("autocorrelation (positive values)")
    ax_acf.legend(fontsize=8, frameon=False, labelcolor=TEXT, loc="lower left")
    verdict = "long memory" if memory["long_memory"] else "no long memory detected"
    _style(ax_acf, f"Market-order sign autocorrelation: {verdict}")

    if source == "lobster":
        x, xlabel = df["time"].to_numpy() / 3600.0, "time of day (hours)"
    else:
        x, xlabel = np.arange(len(df)), "step"
    ax_mid.plot(x, df["mid"].to_numpy(), lw=1.2, color=SERIES)
    ax_mid.set_xlabel(xlabel)
    ax_mid.set_ylabel("mid price")
    _style(ax_mid, "Mid price")

    fig.suptitle(label, x=0.01, ha="left", fontsize=11, color=TEXT)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", help="config YAML (default: config.yaml)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--plot", help="PNG path (default: stylized_facts.plot_path)")
    group.add_argument("--no-plot", action="store_true", help="skip the figure")
    args = parser.parse_args(argv)

    config_path = resolve_config_path(args.config, REPO_ROOT)
    cfg = load_config(config_path)
    data_cfg, sf_cfg = cfg["data"], cfg["stylized_facts"]
    source = data_cfg["source"]
    df = load_market_data(data_cfg, base_dir=REPO_ROOT)
    tick = data_tick_size(data_cfg)
    label = describe_data(data_cfg, len(df))

    facts = stylized_facts(
        df,
        tick_size=tick,
        max_lag=sf_cfg["max_lag"],
        fit_lag_min=sf_cfg["fit_lag_min"],
        fit_lag_max=sf_cfg["fit_lag_max"],
    )

    print(f"config : {config_path}")
    print(f"data   : {label}")
    print_section("Spread (ticks)", facts["spread"])
    print_section("Touch depth (resting size)", facts["depth"])
    print_section("Market-order sign memory", facts["sign_memory"])
    print_section("Touch flow (volume)", facts["touch_flow"])
    print_section("Volatility (per step)", facts["volatility"])

    unit = time_unit(data_cfg)
    print(f"\nVolatility signature (clock time; sigma per sqrt({unit}), "
          f"implied over the {df['time'].iloc[-1] - df['time'].iloc[0]:.6g}-{unit} span)")
    print(f"  {'interval':>9}  {'n':>6}  {'sigma':>10}  {'implied span vol':>16}")
    for row in volatility_signature(df, sf_cfg["signature_intervals"]):
        print(f"  {row['interval']:>8g}{unit:<1}  {row['n_intervals']:>6}  "
              f"{row['sigma']:>10.4g}  {row['implied_span_vol']:>16.4g}")

    tau = cfg["quoter"]["horizon"]
    quoter_sigma = cfg["quoter"]["sigma"]
    sigma_label = f"mid vol at the {tau:g}-{unit} horizon"
    try:
        data_sigma = sigma_at_horizon(df, tau)
    except ValueError as exc:
        print(f"\nsigma  : no data {sigma_label}: {exc}")
    else:
        print(f"\nsigma  : quoter.sigma {quoter_sigma:g} vs data {sigma_label} {data_sigma:.4g}")
        if cfg["calibration"]["enabled"]:
            print("note   : calibration.enabled: run_backtest.py sets quoter.sigma from the data")
        else:
            warning = sigma_mismatch_warning(quoter_sigma, data_sigma, sigma_label)
            if warning:
                print(warning)

    status = 0
    if source == "lobster":
        audit = lob.touch_consistency(df)
        print_section("Row-alignment audit (exact touch depth accounting)", audit)
        if data_cfg["lobster"]["bin_events"] == 1 and audit["violations"]:
            print("FAIL: depth accounting broken in event time: row alignment is wrong")
            status = 1
        elif data_cfg["lobster"]["bin_events"] > 1:
            print("note: with bin_events > 1 intra-bin touch moves also break the identity")
    elif source == "synth":
        print("\nnote: SYNTHETIC data: these facts describe the generator, not a market")

    if not args.no_plot:
        plot_path = Path(args.plot) if args.plot else REPO_ROOT / sf_cfg["plot_path"]
        plot_facts(df, facts, tick, source, label, plot_path)
        print(f"\nplot   : {plot_path}")
    return status


if __name__ == "__main__":
    sys.exit(main())
