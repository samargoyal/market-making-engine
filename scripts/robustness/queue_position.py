"""Stage 5 diagnostic: the queue position of our fills
(outputs/<robustness>/queue_position/). Descriptive.

Added 2026-12-14, AFTER the Stage 5 results, to test the explanation the
Stage 5 report offers. Definition and reading: docs/02 ("Stage 5 diagnostic"),
committed before it ran. No new strategy, nothing tuned, the engine unchanged:
``QueueTrace`` is a ``QueueCarryFill`` that also records, for every fill, the
queue state order mode already keeps (its fills are tested identical).

Each stock-day, the OFF (Stage 3) and signal (Stage 5 primary) runs. Per fill
(step and side), the shares ahead of us as a fraction of the displayed size at
our price:
- at fill: at the last step the maker could act before the fill (the start of
  the matching event that filled us; quotes are frozen inside a timestamp);
- at placement: when our order joined its level (1 = joined behind an
  existing queue, 0 = an empty or new level).
Buckets front < 1/3 <= middle < 2/3 <= back. Per run and bucket: fills,
volume, volume-weighted effective / realized half-spread and adverse
selection in bps of the fill's mid at the markout, with block-bootstrap
intervals; back − front paired on the same clock blocks. Each run is checked
against the saved Stage 5 run of its stock-day (fill count and net PnL).

Not in ``run_all --cheap``: it is a one-off diagnostic on the 7 days declared
in docs/02 (2019-01-30 to 2019-12-30).

    .venv/Scripts/python scripts/robustness/queue_position.py [--config ...] [--symbols AAPL,MSFT]
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
import microprice as M  # noqa: E402
from mm_engine.fill_model import ASK, BID, QueueCarryFill, is_quoted  # noqa: E402

NAME = "queue_position"
TITLE = "Stage 5 diagnostic: where in the queue our fills come from"
WHAT = ("Here: for every fill of the OFF (Stage 3) and signal (Stage 5 primary) runs, the shares ahead "
        "of us as a fraction of the level, at the last moment the maker could act before the fill and "
        "at placement; adverse selection by queue-position bucket (front < 1/3 ≤ middle < 2/3 ≤ "
        "back). Descriptive, added after the Stage 5 results; definition and reading in docs/02, "
        "committed before it ran. Block-bootstrap 95% intervals.")
RUNS = (("off", "OFF"), ("signal", "signal"))
MEASURES = (("at_fill", "at fill (the last decision before it)"), ("at_placement", "at placement"))
BUCKETS = ("front", "middle", "back")
EDGES = (1.0 / 3.0, 2.0 / 3.0)
_FIELDS = ("step", "sign", "fill", "decision_step", "ahead", "level", "placed_step", "ahead_placed")


class QueueTrace(QueueCarryFill):
    """Order-mode ``QueueCarryFill`` that records each fill's queue position.

    ``trace`` gets one tuple per (step, side) with a fill, in ``_FIELDS``
    order: the step, the side (+1 bid, -1 ask), the filled size, the last
    step at which the maker could act (not frozen) and, at its start after
    placement, the shares ahead of us and the displayed size at our price;
    the step our order was placed and the shares ahead of it then. Nothing
    the base class computes is changed.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        if self.mode != "orders":
            raise ValueError("QueueTrace needs order mode (an order_flow)")
        self.trace: list[tuple] = []
        self._decision = {BID: None, ASK: None}
        self._placed = {BID: None, ASK: None}

    def _place_order(self, s, px, sign, quote_size, t, other_best, frozen=False):
        kept = s.resting and is_quoted(px) and int(round(px * self.flow.price_scale)) == s.price
        super()._place_order(s, px, sign, quote_size, t, other_best, frozen)
        if s.price is None:
            self._decision[sign] = self._placed[sign] = None
            return
        if not kept:
            self._placed[sign] = (t, s.ahead)
        if not frozen:
            level = self.flow.size_at(t, sign, s.price)
            self._decision[sign] = (t, s.ahead, math.nan if level is None else level)

    def _fills_orders(self, state, bid_px, ask_px, quote_size, frozen=False):
        t = self._step
        out = super()._fills_orders(state, bid_px, ask_px, quote_size, frozen)
        for sign, fill in ((BID, out[0]), (ASK, out[1])):
            if fill > 0:
                self.trace.append((t, sign, fill, *self._decision[sign], *self._placed[sign]))
        return out


def traced_run(st: C.Stock, sim: dict | None = None):
    """One headline-configured run of ``st`` with a ``QueueTrace``, built
    exactly as ``C.run`` builds its order-mode queue model."""
    c = st.cfg
    base = C.make_fill_model({**c["fill"], "fill_model": "queue"}, st.flow, C.flows_observed(st.df))
    model = QueueTrace(order_flow=base.flow, flows_observed=base.flows_observed,
                       post_only_share=base.post_only_share, hidden_fills=base.hidden_fills)
    res = C.simulator.run(st.df, C.make_quoter(c["quoter"]), model, {**st.sim, **(sim or {})})
    return res, model


def bucket_of(frac) -> np.ndarray:
    """0 front (< 1/3), 1 middle, 2 back (>= 2/3); -1 where unknown (NaN)."""
    x = np.asarray(frac, dtype=float)
    return np.where(np.isfinite(x), np.digitize(np.nan_to_num(x), EDGES), -1)


def fill_positions(trace: list[tuple], results, df, horizon: float) -> dict:
    """Per fill with a full markout: time, volume, effective / realized /
    adverse (price units and bps of the fill's mid), the queue fractions at
    fill and at placement, and the imbalance at the decision step signed
    against our side (> 0: the book leans against us). Checks the trace
    against the results frame (every fill, the same sizes)."""
    rec = np.asarray(trace, dtype=float).reshape(-1, len(_FIELDS))
    step, sign, fill = rec[:, 0].astype(np.int64), rec[:, 1], rec[:, 2]
    dec, ahead, level, ahead_placed = rec[:, 3].astype(np.int64), rec[:, 4], rec[:, 5], rec[:, 7]
    fb, fs = results["fill_buy"].to_numpy(dtype=float), results["fill_sell"].to_numpy(dtype=float)
    if len(rec) != int((fb > 0).sum() + (fs > 0).sum()):
        raise AssertionError("the trace misses fills")
    if not np.array_equal(fill, np.where(sign > 0, fb[step], fs[step])):
        raise AssertionError("the trace disagrees with the results' fill sizes")
    time, mid = results["time"].to_numpy(dtype=float), results["mid"].to_numpy(dtype=float)
    px = np.where(sign > 0, results["bid"].to_numpy(dtype=float)[step], results["ask"].to_numpy(dtype=float)[step])
    later = C.mid_asof(time, mid, time[step] + horizon)
    m = mid[step]
    effective, realized = sign * (m - px), sign * (later - px)
    with np.errstate(invalid="ignore", divide="ignore"):
        raw = np.where(level > 0, ahead / np.where(level > 0, level, 1.0), 0.0)
    raw[~np.isfinite(level)] = np.nan  # our price beyond the visible book: unknown
    clipped = int(np.sum(raw > 1.0))
    unknown = int(np.sum(~np.isfinite(raw)))
    at_fill = np.where(np.isfinite(raw), np.clip(raw, 0.0, 1.0), np.nan)
    bsz, asz = df["bid_sz"].to_numpy(dtype=float)[dec], df["ask_sz"].to_numpy(dtype=float)[dec]
    tot = bsz + asz
    imb = np.where(tot > 0, (bsz - asz) / np.where(tot > 0, tot, 1.0), 0.0)
    known = np.isfinite(later)
    out = {
        "time": time[step], "volume": fill, "side": sign,
        "effective": effective, "realized": realized, "adverse": effective - realized,
        "effective_bps": 1e4 * effective / m, "realized_bps": 1e4 * realized / m,
        "adverse_bps": 1e4 * (effective - realized) / m,
        "at_fill": at_fill, "at_placement": (ahead_placed > 0).astype(float),
        "imbalance_against": -sign * imb,
    }
    out = {k: v[known] for k, v in out.items()}
    out["clipped"], out["unknown"] = clipped, unknown
    return out


def _wmean(w, x) -> float:
    v = float(w.sum())
    return float(w @ x / v) if v > 0 else math.nan


def bucket_stats(pos: dict, key: str, t0: float, t_end: float, cfg: dict) -> dict:
    """Per bucket of ``pos[key]``: fills, volume, shares, the volume-weighted
    split in bps, the adverse-selection interval; and back − front, paired on
    the same clock blocks."""
    rb = cfg["robustness"]
    block = max(float(rb["block_seconds"]), float(cfg["eval"]["markout_horizon"]))
    reps, seed, level = int(rb["bootstrap_reps"]), int(rb["bootstrap_seed"]), float(rb["ci_level"])
    b = bucket_of(pos[key])
    w_all = pos["volume"]
    series = [(pos["time"][b == i], (w_all * pos["adverse_bps"])[b == i], w_all[b == i]) for i in range(3)]
    boot = C.paired_bootstrap(series, t0, t_end, block, reps, seed)
    n, v = len(b), float(w_all.sum())
    out = {}
    for i, name in enumerate(BUCKETS):
        k = b == i
        w = w_all[k]
        out[name] = {
            "n": int(k.sum()), "volume": float(w.sum()),
            "share_n": float(k.sum() / n) if n else math.nan,
            "share_volume": float(w.sum() / v) if v else math.nan,
            **{f"{x}_bps": _wmean(w, pos[f"{x}_bps"][k]) for x in ("effective", "realized", "adverse")},
            "adverse_ci": C.ci_of(boot[i], level) if k.any() else [math.nan, math.nan],
        }
    d = out["back"]["adverse_bps"] - out["front"]["adverse_bps"]
    ok = out["back"]["n"] and out["front"]["n"]
    out["back_minus_front"] = {"d": d if ok else math.nan,
                               "ci": C.ci_of(boot[2] - boot[0], level) if ok else [math.nan, math.nan]}
    return out


def imbalance_table(pos: dict) -> dict:
    """Adverse selection (bps) and fills by at-fill bucket and by whether the
    book leaned against our side at the last decision (reported only)."""
    b = bucket_of(pos["at_fill"])
    out = {}
    for i, name in enumerate(BUCKETS):
        for lean, mask in (("against", pos["imbalance_against"] > 0), ("not_against", pos["imbalance_against"] <= 0)):
            k = (b == i) & mask
            out[f"{name}_{lean}"] = {"n": int(k.sum()),
                                     "adverse_bps": _wmean(pos["volume"][k], pos["adverse_bps"][k])}
    return out


def mix_only(off: dict, sig: dict) -> float:
    """The OFF run's per-bucket adverse selection (bps) weighted by the signal
    run's volume shares; NaN when the signal fills a bucket OFF never does."""
    total = 0.0
    for name in BUCKETS:
        share = sig[name]["share_volume"]
        if not share:
            continue
        a = off[name]["adverse_bps"]
        if not math.isfinite(a):
            return math.nan
        total += share * a
    return total


def _saved(cfg: dict, symbol: str) -> dict | None:
    """This stock-day's saved Stage 5 runs (off, signal), if any."""
    path = C.out_dir(cfg, M.NAME) / "results.json"
    if not path.is_file():
        return None
    for s in json.loads(path.read_text(encoding="utf-8"))["stocks"]:
        if s["symbol"] == symbol:
            return {"off": s["off"], "signal": s["runs"]["signal"]}
    return None


def per_stock(st: C.Stock, cfg: dict) -> dict:
    horizon = float(cfg["eval"]["markout_horizon"])
    time = st.df["time"].to_numpy(dtype=float)
    t0, t_end = float(time[0]), float(time[-1])
    saved = _saved(cfg, st.symbol)
    sims = {"off": None, "signal": M.run_settings(cfg)["signal"]}
    runs, arrays = {}, {}
    for run, _ in RUNS:
        res, model = traced_run(st, sims[run])
        e = C.evaluate(st, res, cfg)
        pos = fill_positions(model.trace, res, st.df, horizon)
        if len(pos["volume"]) and abs(_wmean(pos["volume"], pos["adverse"]) - e["adverse"]) > 1e-12:
            raise AssertionError("per-fill adverse selection disagrees with evaluate")
        r = {"n_fills": e["n_fills"], "n_fills_markout": int(len(pos["volume"])), "pnl_net": e["pnl_net"],
             "adverse": e["adverse"], "adverse_bps": _wmean(pos["volume"], pos["adverse_bps"]),
             "clipped": pos["clipped"], "unknown_level": pos["unknown"], "priority_anomalies": int(model.priority_anomalies),
             "matches_saved": None}
        if saved:
            r["matches_saved"] = bool(e["n_fills"] == saved[run]["n_fills"]
                                      and math.isclose(e["pnl_net"], saved[run]["pnl_net"],
                                                       rel_tol=1e-12, abs_tol=1e-9))
        for key, _ in MEASURES:
            r[key] = bucket_stats(pos, key, t0, t_end, cfg)
        r["imbalance"] = imbalance_table(pos)
        runs[run] = r
        arrays.update({f"{run}_{k}": v for k, v in pos.items() if k not in ("clipped", "unknown")})
        del res, model
    d = C.out_dir(cfg, NAME) / "fills"
    d.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(d / f"{st.symbol}.npz", **arrays)
    sig, off = runs["signal"]["at_fill"], runs["off"]["at_fill"]
    return {"runs": runs, "mix_only_bps": mix_only(off, sig),
            "back_share_diff": sig["back"]["share_n"] - off["back"]["share_n"]}


# --- the report --------------------------------------------------------------------

def _f(x, spec) -> str:
    return "n/a" if x is None or not math.isfinite(x) else f"{x:{spec}}"


def _med(vals) -> float:
    vals = [v for v in vals if v is not None and math.isfinite(v)]
    return float(np.median(vals)) if vals else math.nan


def _sig(d: dict) -> str:
    ci = d["ci"]
    if not all(c is not None and math.isfinite(c) for c in ci):
        return "n/a"
    return "> 0" if ci[0] > 0 else "< 0" if ci[1] < 0 else "n.s."


def report(rows: list[dict], cfg: dict) -> list[str]:
    checked = [r["runs"][k]["matches_saved"] for r in rows for k, _ in RUNS]
    known = [c for c in checked if c is not None]
    lines = [
        "**Descriptive; added after the Stage 5 results; definition and reading in docs/02 before it "
        "ran.** Queue position = shares ahead of us / displayed size at our price. At fill: at the last "
        "step the maker could act before the fill. At placement: 1 if our order joined an existing "
        "queue, 0 on an empty or new level. Adverse selection in bps of the fill's mid, "
        f"{cfg['eval']['markout_horizon']:g} s markout.",
        "",
        f"Runs reproduce the saved Stage 5 runs (fill count and net PnL): {sum(known)} of {len(known)} "
        f"checked ({len(checked) - len(known)} with no saved run).",
        "",
    ]
    for g, rs in C.split_groups(rows):
        lines += [f"## {g}", "",
                  "| run | measure | bucket | fills (total) | share of fills (median) | adverse sel. bps "
                  "(median over stocks) |", "|---|---|---|---|---|---|"]
        for run, rl in RUNS:
            for key, ml in MEASURES:
                for b in BUCKETS:
                    if key == "at_placement" and b == "middle":
                        continue
                    xs = [r["runs"][run][key][b] for r in rs]
                    lines.append(f"| {rl} | {ml} | {b} | {sum(x['n'] for x in xs):,} | "
                                 f"{_med(x['share_n'] for x in xs):.1%} | "
                                 f"{_f(_med(x['adverse_bps'] for x in xs), '+.3f')} |")
        lines += ["", "| stock | run | fills | at fill: front / middle / back | adverse bps: front / middle "
                  "/ back | back − front [95% CI] |", "|---|---|---|---|---|---|"]
        for r in rs:
            for run, rl in RUNS:
                a = r["runs"][run]["at_fill"]
                bmf = a["back_minus_front"]
                lines.append(
                    f"| {r['symbol']} | {rl} | {r['runs'][run]['n_fills_markout']:,} | "
                    + " / ".join(f"{a[b]['n']:,}" for b in BUCKETS) + " | "
                    + " / ".join(_f(a[b]["adverse_bps"], "+.2f") for b in BUCKETS)
                    + f" | {_f(bmf['d'], '+.2f')} [{_f(bmf['ci'][0], '+.2f')}, {_f(bmf['ci'][1], '+.2f')}] |")
        lines.append("")
    return lines


if __name__ == "__main__":
    sys.exit(C.main_for(sys.modules[__name__]))
