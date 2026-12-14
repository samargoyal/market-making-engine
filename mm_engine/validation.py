"""Validation: sigma checks (Stage 1), the Stage 2 acceptance bar, and the
walk-forward plan of Stage 6 (docs/02, "Stage 6 PRIMARY SPEC"; it supersedes
docs/04's grid and objective).

The Stage 2 parameter fitting itself lives in ``calibration.py``.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from mm_engine.adverse_selection import describe_realized_curve
from mm_engine.attribution import RECONCILIATION_ATOL

# The configured quoter sigma counts as mis-scaled when it is off the data's
# value by more than this factor either way.
SIGMA_MISMATCH_RATIO = 2.0


def sigma_mismatch_warning(
    quoter_sigma: float, data_sigma: float, label: str = "per-step mid vol"
) -> str | None:
    """Warning text if ``quoter_sigma`` is mis-scaled for the data, else None.

    ``label`` names what ``data_sigma`` is, e.g. the sigma at the quoter's
    horizon (``calibration.sigma_at_horizon``), which is what the quoter uses.
    """
    ratio = quoter_sigma / data_sigma if data_sigma > 0 else float("inf")
    if 1 / SIGMA_MISMATCH_RATIO <= ratio <= SIGMA_MISMATCH_RATIO:
        return None
    return (
        f"WARNING: quoter.sigma={quoter_sigma:g} is {ratio:.3g}x the data's {label} "
        f"{data_sigma:.4g}; set quoter.sigma to {data_sigma:.4g} (CLAUDE.md cheatsheet)"
    )


def calibrate_sigma(df: pd.DataFrame) -> float:
    """Per-step mid volatility of ``df``, in price units.

    Realised-volatility estimator: root-mean-square of one-step mid changes,
    not demeaned (intraday drift is unforecastable and negligible against the
    noise). "Per step" means per row of THIS frame, so the value depends on
    the loader's binning (e.g. LOBSTER ``bin_events``) and must be re-estimated
    whenever the data or the binning changes (CLAUDE.md cheatsheet).

    Calling this on the same day you trade is an in-sample estimate. That is
    fine for diagnostics; Stage 6 estimates it on train days only.
    """
    mid = df["mid"].to_numpy(dtype=float)
    if len(mid) < 2:
        raise ValueError("need at least two rows to estimate sigma")
    return float(np.sqrt(np.mean(np.diff(mid) ** 2)))


def _ratio(num: float, den: float) -> float:
    """``num / den``, NaN when the denominator is zero or not finite."""
    return num / den if den and math.isfinite(den) else math.nan


def _verdict(name: str, ok: bool | None, detail: str) -> dict:
    status = "INFO" if ok is None else ("PASS" if ok else "FAIL")
    return {"check": name, "status": status, "detail": detail}


def stage2_acceptance(
    attr: dict,
    risk: dict,
    inventory: dict,
    holding: dict,
    ours: dict,
    market: dict,
    market_curve: list[dict],
    tau: float,
    acceptance: dict,
    max_inventory: float | None,
) -> list[dict]:
    """The Stage 2 bar (docs/07), one verdict per check: PASS, FAIL or INFO.

    INFO lines are reported, not gated, by decision:

    * the per-step fill rate depends on the step size (event time here);
    * OUR effective vs realized split: the Stage 3 bar compares it across
      fill models (``stage3_acceptance``); no gate on its level or sign;
    * the MARKET's realized half-spread can be negative at a long markout (the
      mid moves against providers by more than the spread); its level and its
      zero crossing on the markout curve are diagnostics. Only effective >=
      realized is gated: that is the decomposition's sign being right;
    * the holding time is compared with tau; under the skew-target gamma the
      quotes do not depend on tau (gamma absorbs sigma^2 * tau), so a mismatch
      changes the implied risk aversion, not this run;
    * PnL: there is no profitability gate.

    ``market_curve``: ``adverse_selection.markout_curve`` rows (``horizon``,
    ``market``). ``holding``: ``attribution.holding_times``.
    """
    lo, hi = acceptance["fill_rate_band"]
    fill_rate = risk["fill_rate"]
    in_band = lo <= fill_rate <= hi
    out = [
        _verdict(
            "pnl reconciles",
            abs(attr["residual"]) <= RECONCILIATION_ATOL,
            f"residual {attr['residual']:.2e}",
        ),
        _verdict(
            "fill rate per step",
            None,
            f"{fill_rate:.4f} ({'inside' if in_band else 'outside'} the {lo:g}-{hi:g} band; "
            "per step; the step is chosen on principle, not tuned to the band)",
        ),
    ]
    if max_inventory is None:
        out.append(_verdict("inventory around zero", False, "needs sim.max_inventory"))
    else:
        mean_frac = abs(inventory["clock_mean"]) / max_inventory
        out.append(
            _verdict(
                "inventory around zero",
                mean_frac <= acceptance["max_abs_clock_mean_inventory"],
                f"|time-weighted mean| = {mean_frac:.3f} of the cap "
                f"(max {acceptance['max_abs_clock_mean_inventory']:g})",
            )
        )
        out.append(
            _verdict(
                "cap not pinned",
                inventory["share_steps_at_cap"] <= acceptance["max_share_at_cap"],
                f"{inventory['share_steps_at_cap']:.4f} of steps at the cap "
                f"(max {acceptance['max_share_at_cap']:g})",
            )
        )
    out.append(
        _verdict(
            "inventory mean-reverts",
            inventory["half_life"] <= acceptance["max_half_life"],
            f"half-life {inventory['half_life']:.4g} (AR(1) phi {inventory['ar1_phi']:.3f} per "
            f"{inventory['interval']:g}; max {acceptance['max_half_life']:g})",
        )
    )
    held = holding["mean_holding_time"]
    limit = acceptance["max_holding_tau_ratio"]
    if np.isfinite(held):
        ratio = held / tau
        near = 1 / limit <= ratio <= limit
        detail = (
            f"mean {held:.4g}, median {holding['median_holding_time']:.4g} vs tau {tau:g} "
            f"(ratio {ratio:.2f}; {'within' if near else 'OUTSIDE'} {limit:g}x"
            f"{'' if near else ': re-estimate sigma at the holding time'})"
        )
    else:
        detail = f"no round trips to time (tau {tau:g})"
    out.append(_verdict("holding time vs tau", None, detail))
    out.append(
        _verdict(
            "our effective vs realized",
            None,
            f"effective {ours['effective_half_spread']:.5g}, realized "
            f"{ours['realized_half_spread']:.5g} over {ours['n_fills']} fills; adverse "
            f"selection {ours['adverse_selection']:.3g} +/- {ours['adverse_selection_se']:.2g} "
            "(1 s.e.)",
        )
    )
    out.append(
        _verdict(
            "market effective >= realized",
            market["effective_half_spread"] >= market["realized_half_spread"],
            f"effective {market['effective_half_spread']:.5g}, realized "
            f"{market['realized_half_spread']:.5g}, adverse selection "
            f"{market['adverse_selection']:.3g} +/- {market['adverse_selection_se']:.2g}",
        )
    )
    if market_curve:
        where = "on the markout curve, " + describe_realized_curve(
            [row["horizon"] for row in market_curve],
            [row["market"]["realized_half_spread"] for row in market_curve],
        )
    else:
        where = "no markout curve"
    out.append(
        _verdict(
            "market realized half-spread",
            None,
            f"{market['realized_half_spread']:.5g} at the {market['horizon']:g} markout; {where}",
        )
    )
    out.append(
        _verdict(
            "net PnL",
            None,
            f"{attr['total_pnl_net']:.6g} (reported, never gated)",
        )
    )
    return out


def stage3_acceptance(
    queue: dict, baseline: dict, queue_curve: list[dict], acceptance: dict
) -> list[dict]:
    """The Stage 3 bar (docs/03, docs/07): the queue model against IntensityFill.

    ``queue`` and ``baseline`` describe two runs on the same data and quotes
    policy: ``fill_rate`` (``attribution.metrics``), ``ours`` (our Harris
    split at the markout horizon) and ``holding`` (``attribution.holding_times``);
    ``queue`` may add ``priority_anomalies``. ``queue_curve`` is the queue
    run's ``markout_curve``.

    Gated: the queue model fills LESS often, and its fills carry MORE adverse
    selection, by more than ``acceptance['stage3_min_z']`` combined standard
    errors (docs/03 asks for the direction; the margin keeps noise from
    passing). Reported only, by decision: our adverse selection against its
    own s.e. (docs/03 item 7), our realized half-spread (expected to go
    negative), holding times and priority anomalies. No profitability gate.
    """
    q, b = queue["ours"], baseline["ours"]
    diff = q["adverse_selection"] - b["adverse_selection"]
    z = _ratio(diff, math.hypot(q["adverse_selection_se"], b["adverse_selection_se"]))
    min_z = acceptance["stage3_min_z"]
    own_z = _ratio(q["adverse_selection"], q["adverse_selection_se"])
    out = [
        _verdict(
            "fill rate below IntensityFill's",
            queue["fill_rate"] < baseline["fill_rate"],
            f"queue {queue['fill_rate']:.5f} vs intensity {baseline['fill_rate']:.5f} per "
            f"quoted side-step (ratio {_ratio(queue['fill_rate'], baseline['fill_rate']):.3f})",
        ),
        _verdict(
            "adverse selection above IntensityFill's",
            z > min_z,
            f"queue {q['adverse_selection']:.4g} +/- {q['adverse_selection_se']:.2g} vs "
            f"intensity {b['adverse_selection']:.4g} +/- {b['adverse_selection_se']:.2g}: "
            f"difference {diff:.4g}, z = {z:.3g} (needs > {min_z:g})",
        ),
        _verdict(
            "our adverse selection vs its s.e.",
            None,
            f"{q['adverse_selection']:.4g} +/- {q['adverse_selection_se']:.2g}, z = {own_z:.3g} "
            "(docs/03 item 7; reported, not gated)",
        ),
        _verdict(
            "our effective vs realized",
            None,
            f"effective {q['effective_half_spread']:.5g}, realized "
            f"{q['realized_half_spread']:.5g} over {q['n_fills']} fills",
        ),
    ]
    if queue_curve:
        where = "on the markout curve, " + describe_realized_curve(
            [row["horizon"] for row in queue_curve],
            [row["ours"]["realized_half_spread"] for row in queue_curve],
        )
    else:
        where = "no markout curve"
    out.append(
        _verdict(
            "our realized half-spread",
            None,
            f"{q['realized_half_spread']:.5g} at the {q['horizon']:g} markout; {where}",
        )
    )
    out.append(
        _verdict(
            "holding time",
            None,
            f"queue mean {queue['holding']['mean_holding_time']:.4g} (median "
            f"{queue['holding']['median_holding_time']:.4g}) vs intensity "
            f"{baseline['holding']['mean_holding_time']:.4g} (median "
            f"{baseline['holding']['median_holding_time']:.4g})",
        )
    )
    if queue.get("priority_anomalies") is not None:
        out.append(
            _verdict(
                "queue priority anomalies",
                None,
                f"{queue['priority_anomalies']} executions behind us while volume was "
                "still ahead (they did not fill us)",
            )
        )
    return out


# --- Stage 6: walk-forward ---------------------------------------------------------

WALK_FORWARD_WINDOWS = ("previous", "expanding")
STABILITY_BAND = (0.5, 2.0)  # docs/04: a parameter that moves > 2x between days is flagged


def walk_forward_plan(dates, window: str = "previous") -> list[dict]:
    """One ``{"test": d, "train": [...]}`` per date that has an earlier one.

    ``previous``: the train set is the sample day just before ``d``;
    ``expanding``: every earlier sample day. Dates are ISO strings; the
    train set never holds ``d`` or a later day.
    """
    if window not in WALK_FORWARD_WINDOWS:
        raise ValueError(f"window must be one of {WALK_FORWARD_WINDOWS}")
    days = sorted({str(d) for d in dates})
    plan = []
    for i, d in enumerate(days[1:], start=1):
        plan.append({"test": d, "train": days[i - 1:i] if window == "previous" else days[:i]})
    return plan


def pool_params(params: list[dict], keys) -> dict:
    """Per-key median over ``params`` (one dict per earlier day): the
    expanding window, and the fallback for a missing previous day."""
    if not params:
        raise ValueError("pool_params needs at least one day's parameters")
    out = {}
    for k in keys:
        vals = [float(p[k]) for p in params if p.get(k) is not None and math.isfinite(float(p[k]))]
        out[k] = float(np.median(vals)) if vals else math.nan
    return out


def parameter_ratios(params_by_date: dict, keys) -> list[dict]:
    """For each pair of consecutive dates in ``params_by_date`` ({date: params}),
    the ratio later / earlier of each key, and whether it leaves
    ``STABILITY_BAND`` (a > 2x move either way)."""
    days = sorted(params_by_date)
    out = []
    lo, hi = STABILITY_BAND
    for a, b in zip(days, days[1:]):
        row = {"from": a, "to": b}
        for k in keys:
            x, y = params_by_date[a].get(k), params_by_date[b].get(k)
            ok = x is not None and y is not None and math.isfinite(x) and math.isfinite(y) and x > 0
            r = y / x if ok else math.nan
            row[k] = r
            row[f"{k}_outside"] = bool(ok and not lo <= r <= hi)
        out.append(row)
    return out
