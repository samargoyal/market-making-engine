"""AS-1 (docs/02): our engine in the Avellaneda–Stoikov (2008) paper's own world.

The paper's simulation (Quantitative Finance 8(3), section 3.3): the mid takes
binomial steps of ``±sigma*sqrt(dt)`` from ``S0``; at each step each side
fills one share with probability ``lambda(delta)*dt``,
``lambda(delta) = A*exp(-k*delta)``; PnL is ``X_T + q_T*S_T``. Its
"inventory" strategy is our ``ASQuoter`` in finite mode with horizon ``T``;
its "symmetric" strategy quotes the inventory strategy's average spread,
constant, centred on the mid. 1000 seeded paths, the same paths for both.

SYNTHETIC: this is the paper's model world, not market data.

    .venv/Scripts/python scripts/as_paper.py [--paths 1000]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from mm_engine import simulator  # noqa: E402
from mm_engine.avellaneda_stoikov import ASQuoter  # noqa: E402
from mm_engine.fill_model import IntensityFill  # noqa: E402
from mm_engine.simulator import quote_clock_fraction  # noqa: E402
from mm_engine.synth import as_paper_paths  # noqa: E402

OUT = REPO_ROOT / "outputs" / "robustness" / "as_paper"
WORLD = {"sigma": 2.0, "s0": 100.0, "T": 1.0, "dt": 0.005, "A": 140.0, "k": 1.5}
GAMMAS = (0.1, 0.01, 1.0)  # 0.1 primary; the paper's Tables 1-3
# The paper's Tables 1-3 (journal version, pp. 221-222), read from its text:
# average spread, profit, std(profit), final q, std(final q).
PAPER = {
    0.1: {"inventory": (1.49, 65.0, 6.6, 0.08, 2.9), "symmetric": (1.49, 68.4, 12.7, 0.26, 8.4)},
    0.01: {"inventory": (1.35, 68.6, 8.7, 0.12, 5.1), "symmetric": (1.35, 68.8, 12.8, 0.09, 8.7)},
    1.0: {"inventory": (3.02, 31.4, 5.0, 0.02, 1.7), "symmetric": (3.02, 44.0, 11.0, 0.00, 5.1)},
}
PAPER_KEYS = ("spread", "pnl_mean", "pnl_std", "q_mean", "q_std")


class SymmetricQuoter:
    """The paper's benchmark: a constant spread centred on the mid."""

    def __init__(self, spread: float) -> None:
        if spread <= 0:
            raise ValueError("spread must be > 0")
        self.half = 0.5 * float(spread)

    def quotes(self, mid, q, t_frac, signal=0.0, toxicity=0.0):
        return mid - self.half, mid + self.half


def inventory_quoter(gamma: float, world: dict = WORLD) -> ASQuoter:
    return ASQuoter(gamma=gamma, kappa=world["k"], sigma=world["sigma"], horizon=world["T"], mode="finite")


def average_spread(gamma: float, world: dict = WORLD) -> float:
    """The inventory strategy's spread averaged over the steps it quotes:
    independent of q, so the same on every path."""
    n = int(round(world["T"] / world["dt"]))
    frac = quote_clock_fraction(world["dt"] * np.arange(n))
    quoter = inventory_quoter(gamma, world)
    return float(np.mean([2 * quoter.optimal_half_spread(f) for f in frac]))


def run_path(seed: int, quoter, world: dict = WORLD, cap: float | None = None) -> dict:
    """One path: PnL marked at the terminal price, final inventory, fills, inventory path."""
    df, s_T = as_paper_paths(world["sigma"], world["s0"], world["T"], world["dt"], seed)
    fill = IntensityFill(world["A"], world["k"], world["dt"], rng=np.random.default_rng([seed, 1]),
                         probability="linear")
    res = simulator.run(df, quoter, fill, {"quote_size": 1.0, "max_inventory": cap,
                                           "use_signal": False, "use_toxicity": False})
    q_T, cash = float(res["q"].iloc[-1]), float(res["cash"].iloc[-1])
    spread = (res["ask"] - res["bid"]).to_numpy()
    return {"pnl": cash + q_T * s_T, "q_T": q_T, "spread": float(np.nanmean(spread)),
            "n_fills": int((res["fill_buy"] > 0).sum() + (res["fill_sell"] > 0).sum()),
            "q": res["q"].to_numpy()}


def summarize(paths: list[dict], cap: float | None = None) -> dict:
    pnl = np.array([p["pnl"] for p in paths])
    q_T = np.array([p["q_T"] for p in paths])
    q_all = np.concatenate([p["q"] for p in paths])
    values, counts = np.unique(q_T, return_counts=True)
    out = {"n_paths": len(paths), "spread": float(np.mean([p["spread"] for p in paths])),
           "pnl_mean": float(pnl.mean()), "pnl_std": float(pnl.std(ddof=1)),
           "q_mean": float(q_T.mean()), "q_std": float(q_T.std(ddof=1)),
           "fills_mean": float(np.mean([p["n_fills"] for p in paths])),
           "q_T_distribution": {f"{v:g}": int(c) for v, c in zip(values, counts)},
           "q_abs_quantiles_all_steps": {str(k): float(np.quantile(np.abs(q_all), k)) for k in (0.5, 0.9, 0.99)}}
    if cap is not None:
        out["share_steps_at_limit"] = float(np.mean(np.abs(q_all) >= cap))
    return out


def matches(ours: dict, paper: tuple, n: int) -> dict:
    """The pre-declared match rule (docs/02, AS-1): means within
    3*sqrt(2)*std/sqrt(n) of the paper's; standard deviations within 10%."""
    p = dict(zip(PAPER_KEYS, paper))
    tol_pnl = 3 * math.sqrt(2) * p["pnl_std"] / math.sqrt(n)
    tol_q = 3 * math.sqrt(2) * p["q_std"] / math.sqrt(n)
    return {"pnl_mean": abs(ours["pnl_mean"] - p["pnl_mean"]) <= tol_pnl,
            "q_mean": abs(ours["q_mean"] - p["q_mean"]) <= tol_q,
            "pnl_std": abs(ours["pnl_std"] / p["pnl_std"] - 1) <= 0.10,
            "q_std": abs(ours["q_std"] / p["q_std"] - 1) <= 0.10,
            "tolerance_pnl_mean": tol_pnl, "tolerance_q_mean": tol_q}


def replicate(gamma: float, n_paths: int = 1000, world: dict = WORLD) -> dict:
    spread = average_spread(gamma, world)
    quoters = {"inventory": inventory_quoter(gamma, world), "symmetric": SymmetricQuoter(spread)}
    out = {}
    for name, quoter in quoters.items():
        s = summarize([run_path(seed, quoter, world) for seed in range(n_paths)])
        paper = PAPER.get(gamma, {}).get(name)
        out[name] = {**s, "paper": dict(zip(PAPER_KEYS, paper)) if paper else None,
                     "match": matches(s, paper, n_paths) if paper else None}
    out["symmetric_spread"] = spread
    return out


def report_lines(res: dict) -> list[str]:
    lines = ["## AS-1: our engine in the paper's own world", "",
             "SYNTHETIC: the paper's model world (Avellaneda & Stoikov 2008, section 3.3), not market "
             f"data. sigma = {WORLD['sigma']:g}, S0 = {WORLD['s0']:g}, T = {WORLD['T']:g}, dt = "
             f"{WORLD['dt']:g}, A = {WORLD['A']:g}, k = {WORLD['k']:g}; one share per fill with probability "
             "lambda(delta)·dt; PnL = cash + q_T·S_T; "
             f"{res['n_paths']} seeded paths, the same for both strategies. Our quotes read the clock of the "
             "last step seen, so T − t lags the paper's by at most one step (dt). Paper: Quantitative Finance 8(3), "
             "Tables 1–3, read from the journal PDF.", "",
             "Match rule (fixed before the run): means within 3·√2·std/√1000 of the paper's; standard "
             "deviations within 10%.", "",
             "| gamma | strategy | spread (ours / paper) | profit (ours / paper) | std profit | final q | "
             "std final q | fills | matches |", "|---|---|---|---|---|---|---|---|---|"]
    for g in res["gammas"]:
        r = res["by_gamma"][f"{g:g}"]
        for name in ("inventory", "symmetric"):
            o, p, m = r[name], r[name]["paper"], r[name]["match"]
            ok = [k for k in ("pnl_mean", "pnl_std", "q_mean", "q_std") if m[k]]
            miss = [k for k in ("pnl_mean", "pnl_std", "q_mean", "q_std") if not m[k]]
            lines.append(
                f"| {g:g}{' (primary)' if g == 0.1 else ''} | {name} | {o['spread']:.2f} / {p['spread']:.2f} | "
                f"{o['pnl_mean']:.1f} / {p['pnl_mean']:.1f} | {o['pnl_std']:.1f} / {p['pnl_std']:.1f} | "
                f"{o['q_mean']:+.2f} / {p['q_mean']:.2f} | {o['q_std']:.1f} / {p['q_std']:.1f} | "
                f"{o['fills_mean']:.1f} | {'all' if not miss else 'misses: ' + ', '.join(miss)} |")
    lines += ["", "Final inventory distribution at gamma = 0.1 (paths per q_T):", ""]
    for name in ("inventory", "symmetric"):
        d = res["by_gamma"]["0.1"][name]["q_T_distribution"]
        lines.append(f"- {name}: " + ", ".join(f"{k}: {v}" for k, v in sorted(d.items(), key=lambda kv: float(kv[0]))))
    return lines + [""]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--paths", type=int, default=1000)
    args = p.parse_args(argv)
    res = {"n_paths": args.paths, "world": WORLD, "gammas": list(GAMMAS),
           "by_gamma": {f"{g:g}": replicate(g, args.paths) for g in GAMMAS}}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    (OUT / "summary.md").write_text("# Avellaneda–Stoikov paper checks\n\n" + "\n".join(report_lines(res)) + "\n",
                                    encoding="utf-8")
    print(f"wrote {OUT / 'summary.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
