"""One multiple-testing correction for the December strategy tests (docs/02,
"December strategy tests: one multiple-testing correction").

* ``one_sided_p``: from the bootstrap replicates that give a pass rule's
  interval, ``(1 + replicates on the wrong side of 0) / (B + 1)``; a
  replicate exactly at 0 counts as the wrong side.
* ``cluster_replicates``: those replicates for the cluster bootstrap over
  stocks, drawn exactly as ``scripts/robustness/universe_report.cluster_bootstrap``
  draws them (same seed, same order), so the p-value comes from the same
  replicates as the interval.
* ``benjamini_hochberg`` (the step-up rule the informedness map uses) and
  ``bh_adjusted``, at q = 0.05 over the whole family, once, at the freeze.
* ``correct``: one verdict passes after correction only if every condition
  of its pass rule passes raw AND survives Benjamini–Hochberg. The
  correction can remove a pass, never add one.
"""
from __future__ import annotations

import math

import numpy as np

from mm_engine.informedness import benjamini_hochberg

Q = 0.05
SIDES = ("above", "below")  # the pass rule asks for a difference above 0, or below it


def one_sided_p(reps, side: str) -> float:
    """``side = "above"``: the wrong side is <= 0; ``"below"``: >= 0. Non-finite
    replicates are dropped; none left: NaN."""
    if side not in SIDES:
        raise ValueError(f"side must be one of {SIDES}, not {side!r}")
    r = np.asarray(reps, dtype=float)
    r = r[np.isfinite(r)]
    if r.size == 0:
        return math.nan
    wrong = np.sum(r <= 0) if side == "above" else np.sum(r >= 0)
    return float((1 + wrong) / (r.size + 1))


def cluster_replicates(rows: list[dict], key: str, reps: int, seed: int) -> np.ndarray:
    """The replicate means of ``key`` over stock-days, resampling stocks (each
    with all its days): ``universe_report.cluster_bootstrap``'s draws. Empty
    for fewer than two stocks (that function gives no interval then)."""
    vals = [(r["symbol"], r[key]) for r in rows if r[key] is not None and math.isfinite(r[key])]
    stocks = sorted({s for s, _ in vals})
    if len(stocks) < 2:
        return np.array([])
    sums = np.array([sum(v for s, v in vals if s == k) for k in stocks])
    counts = np.array([sum(1 for s, _ in vals if s == k) for k in stocks], dtype=float)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(stocks), size=(reps, len(stocks)))
    return sums[idx].sum(axis=1) / counts[idx].sum(axis=1)


def bh_adjusted(p) -> np.ndarray:
    """Benjamini–Hochberg adjusted p-values: ``min_{j >= i} p_(j) m / j``, at
    most 1; NaN p stays NaN and is not counted in m."""
    p = np.asarray(p, dtype=float)
    out = np.full(p.size, np.nan)
    ok = np.flatnonzero(np.isfinite(p))
    if ok.size == 0:
        return out
    order = ok[np.argsort(p[ok], kind="stable")]
    m = ok.size
    scaled = p[order] * m / np.arange(1, m + 1)
    out[order] = np.minimum(1.0, np.minimum.accumulate(scaled[::-1])[::-1])
    return out


def correct(members: list[dict], q: float = Q) -> dict:
    """``members``: one dict per family member with ``verdict`` (the unit that
    passes or not, e.g. "Stage 8, large-tick stocks"), ``condition``, ``p``
    and ``raw_pass``. Returns the members with ``p_adjusted`` and
    ``bh_reject``, and per verdict ``passes_raw`` / ``passes_after``."""
    p = [m["p"] for m in members]
    rej = benjamini_hochberg(p, q)
    adj = bh_adjusted(p)
    out = [{**m, "bh_reject": bool(r), "p_adjusted": float(a)} for m, r, a in zip(members, rej, adj)]
    verdicts: dict[str, dict] = {}
    for m in out:
        v = verdicts.setdefault(m["verdict"], {"passes_raw": True, "passes_after": True, "conditions": []})
        v["conditions"].append(m["condition"])
        v["passes_raw"] &= bool(m["raw_pass"])
        v["passes_after"] &= bool(m["raw_pass"]) and m["bh_reject"]
    return {"q": q, "m": int(np.sum(np.isfinite(np.asarray(p, dtype=float)))), "members": out,
            "verdicts": verdicts}
