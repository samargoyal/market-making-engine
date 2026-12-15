"""The report's figures, drawn from saved results only (no backtest runs).

* ``fill_model_flip.png``: per stock-day net PnL per traded notional under the
  queue model against the flow-blind IntensityFill, 2019-20, all but the
  stress case, by tick group.
* ``stage_effects.png``: each option's pre-declared comparison on the
  2019-20 universe (all but the stress case), with its 95% cluster-bootstrap
  interval, in two panels: adverse selection / effective half-spread, and net
  PnL per traded notional.

Input: ``outputs/robustness/universe/results.json`` (2019-20 block). Output:
``outputs/robustness/figures/``. Colours: Okabe-Ito blue and orange.

    .venv/Scripts/python scripts/make_figures.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
RESULTS = REPO_ROOT / "outputs" / "robustness" / "universe" / "results.json"
OUT = REPO_ROOT / "outputs" / "robustness" / "figures"
BLOCK = "2019-20 main venue"
GROUP = "all but the stress case"
BLUE, ORANGE = "#0072B2", "#E69F00"
INK, MUTED, GRID = "#1F2328", "#57606A", "#D0D7DE"

# (label, (section, key path) for adverse / effective, (section, key path) for net PnL); None = not applicable
EFFECTS = (
    ("Stage 4: toxicity widening − OFF", ("toxicity", ("primary", "d_adverse_over_half_spread")),
     ("toxicity", ("primary", "d_pnl_bps_of_notional"))),
    ("Stage 4: timed − random widening (post-hoc)", ("toxicity", ("timed_vs_random", "d_adverse_over_half_spread")),
     ("toxicity", ("timed_vs_random", "d_pnl_bps_of_notional"))),
    ("Stage 5: microprice skew − placebo", ("microprice", ("signal_vs_placebo", "d_adverse_over_half_spread")),
     ("microprice", ("signal_vs_placebo", "d_pnl_bps_of_notional"))),
    ("Stage 6: out-of-sample − in-sample calibration", ("walk_forward", ("primary_d_adverse_over_half_spread",)),
     ("walk_forward", ("primary_d_pnl_bps_of_notional",))),
    ("Stage 7: square-root-law unwind (Y = 1) − linear", None, ("unwind", ("d_bps", "sqrt_Y1"))),
)


def _style(ax) -> None:
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color(MUTED)
    ax.tick_params(colors=MUTED, labelcolor=INK, labelsize=9)
    ax.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)


def _finite(x) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)


def flip_points(block: dict) -> dict:
    """Per tick group: (IntensityFill, queue) net PnL per traded notional, bps."""
    out = {"large-tick": ([], []), "small-tick": ([], [])}
    for r in block["rows"]:
        if r["stress"] or not isinstance(r.get("intensity"), dict):
            continue
        x, y = r["intensity"].get("pnl_bps_of_notional"), r.get("pnl_bps_of_notional")
        if _finite(x) and _finite(y):
            g = "large-tick" if r["tick_type"] == "large-tick" else "small-tick"
            out[g][0].append(x)
            out[g][1].append(y)
    return out


def fig_flip(block: dict, path: Path) -> dict:
    pts = flip_points(block)
    xs = [v for g in pts.values() for v in g[0]]
    ys = [v for g in pts.values() for v in g[1]]
    n = len(xs)
    quad = sum(1 for x, y in zip(xs, ys) if x > 0 and y < 0)
    fig, ax = plt.subplots(figsize=(7.2, 5.0), dpi=150)
    _style(ax)
    for (g, (x, y)), color in zip(pts.items(), (BLUE, ORANGE)):
        ax.scatter(x, y, s=22, color=color, alpha=0.75, linewidths=0.6, edgecolors="white",
                   label=f"{g} ({len(x)} stock-days)")
    ax.axhline(0, color=INK, linewidth=1.0)
    ax.axvline(0, color=INK, linewidth=1.0)
    ax.set_xlabel("IntensityFill (flow-blind): net PnL (bps of traded notional)", color=INK, fontsize=10)
    ax.set_ylabel("Queue model: net PnL (bps of traded notional)", color=INK, fontsize=10)
    ax.set_title("The same stock-days, two fill models", color=INK, fontsize=12, loc="left")
    ax.text(0.98, 0.80, f"{quad} of {n} stock-days: IntensityFill > 0, queue model < 0",
            transform=ax.transAxes, ha="right", va="top", color=INK, fontsize=9)
    ax.legend(frameon=False, fontsize=9, labelcolor=INK, loc="upper right")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)
    return {"stock_days": n, "intensity_pos_queue_neg": quad}


def _get(block: dict, spec):
    if spec is None:
        return None
    section, keys = spec
    v = block[section][GROUP]
    for k in keys:
        v = v[k]
    return v


def fig_effects(block: dict, path: Path) -> list[dict]:
    rows = []
    for label, a, p in EFFECTS:
        rows.append({"label": label, "aseff": _get(block, a), "pnl": _get(block, p)})
    fig, axes = plt.subplots(1, 2, figsize=(10.5, 3.9), dpi=150, sharey=True)
    ypos = list(range(len(rows)))[::-1]
    panels = (("aseff", "Adverse selection / effective half-spread\n(change; above 0 is worse for the maker)"),
              ("pnl", "Net PnL, bps of traded notional\n(change; above 0 is better for the maker)"))
    for ax, (key, title) in zip(axes, panels):
        _style(ax)
        ax.grid(True, axis="x", color=GRID, linewidth=0.6)
        ax.grid(False, axis="y")
        ax.axvline(0, color=INK, linewidth=1.0)
        for y, r in zip(ypos, rows):
            b = r[key]
            if not b or not _finite(b.get("mean")):
                ax.text(0, y, "  accounting only: n/a", va="center", ha="left", color=MUTED, fontsize=8)
                continue
            lo, hi = b["ci"]
            ax.plot([lo, hi], [y, y], color=BLUE, linewidth=2.0, solid_capstyle="round")
            ax.plot([b["mean"]], [y], marker="o", markersize=6, color=BLUE, markeredgecolor="white",
                    markeredgewidth=1.0)
        ax.set_title(title, color=INK, fontsize=10, loc="left")
        ax.set_ylim(-0.6, len(rows) - 0.4)
    axes[0].set_yticks(ypos)
    axes[0].set_yticklabels([r["label"] for r in rows], fontsize=9, color=INK)
    fig.suptitle("Each option's pre-declared comparison, 2019–20 universe (all but the stress case), "
                 "mean and 95% interval", color=INK, fontsize=11, x=0.01, ha="left")
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)
    return rows


def main(argv=None) -> int:
    data = json.loads(RESULTS.read_text(encoding="utf-8"))
    block = data[BLOCK]
    flip = fig_flip(block, OUT / "fill_model_flip.png")
    fig_effects(block, OUT / "stage_effects.png")
    print(f"wrote {OUT / 'fill_model_flip.png'} ({flip['stock_days']} stock-days) and {OUT / 'stage_effects.png'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
